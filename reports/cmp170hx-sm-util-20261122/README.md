# CMP 170HX 新增 SM 是否被 vLLM 用起来（192.168.1.127，2026-11-22）

一句话：**计算阶段（prefill）用上了，且提升明显（+56%）；decode 阶段用不上（显存带宽/时钟受限），
而且被 210 W 功耗墙反压，比 74 SM 时代低约 23%。四张卡 SM 数还不齐（124/124/112/108），
TP4 每步要等最慢那张，最多再浪费 ~13% 算力。**

---

## 一、现在的 SM 实况（容器内 `torch.cuda.get_device_properties`）

| GPU | SM | 相对满血 GA100(128) | 相对旧口径(74) |
| --- | --- | --- | --- |
| 0 | **124** | −4 | **+50** |
| 1 | **124** | −4 | **+50** |
| 2 | **112** | −16 | +38 |
| 3 | **108** | −20 | +34 |

旧口径 74 SM 来自 `tools/cmp170hx/README.md`（每卡 5/8 GPC、37 TPC、NVML 4736 核 = 74 SM）。
四卡**不齐**：GPU2/GPU3 分别少 12 / 16 个 SM。这一步是熔丝/几何层面写进去的，
不是运行时能改的。

## 二、引擎会不会按 SM 数自适应？——会，且不是写死 74

- 插件里 **14 处** `multi_processor_count` 参与决策，典型位点：
  - `kernels/thin_gemm/thin_gemm_gluon.py:202`：`want = max(1, int(_CTA_PER_SM_TARGET(1.8) * num_sms()))`，grid 直接按 SM 数放大
  - `kernels/attention/triton_mla_sparse.py:400`：`while num_splits < 8 and ctas*num_splits*2 <= _num_sms(...)`，SM 越多 split 越多
  - `kernels/attention/triton_mqa_logits.py:150`：`target_programs = 4 * _num_sms()`
  - `kernels/marlin_moe/prefill.py:184/198`、`kernels/exl3/dense_mma.py:115`、`dense_prefill_tc.py:203` 同源
- **两个"写死 74"的地方不影响本机**：`exl3/dense_mma.py:27` 与 `exl3/dense_prefill_tc.py:52`
  都有 `VALIDATED_SMS = 74`，`if sms != VALIDATED_SMS: return "… not 74"` 会关闭该快路径。
  但它们的 gate 里还要求 `VALIDATED_PARALLEL = (2, 1)`，即 **TP2/PP1**（Qwen3.8 形状的验证配置）；
  本机是 **TP4 + DSPARK**，这两条路径本来就关着，`VLLM_EXL3_DENSE_MMA` 等开关也未设置
  （容器 env 为空）。**所以不存在"因为 SM 不是 74 而丢了 DeepSeek 路径"这回事。**
  其余算子（thin GEMM / MLA / MoE）都按实测 SM 数扩展。

## 三、实测（2026-11-22 11:0x–11:2x，同一容器、同一 `.env`）

引擎侧真值来自 `/home/ll/deploy/request-traces.jsonl`（引擎自报 `prefill_s` / `decode_tps` / `mtp_hit_rate`），
功耗/时钟来自宿主 `nvidia-smi` 1 Hz 采样。对照基准 = 上游 README 的发布口径
（2026-11-01，4×CMP 170HX **74 SM/卡**、**180 W**、262K 上下文、recipe 默认）。

### 3.1 计算密集：冷 prefill 明显变快

| 场景 | 本次（124/112/108 SM，210 W） | 发布口径（74 SM，180 W） | 变化 |
| --- | --- | --- | --- |
| 32K 冷 prefill（uncached 32,786 tok） | 5.50s → **5,960 tok/s** | 3,824 tok/s | **+56%** |
| 105K 冷 prefill（uncached 105,880 tok） | 18.70s → **5,662 tok/s** | —（发布只给 32K） | — |
| 48K 冷 prefill | 7.87s → **6,182 tok/s** | — | — |

### 3.2 带宽+时钟敏感：decode 反而变慢

| 场景 | 本次 | 发布口径 | 变化 |
| --- | --- | --- | --- |
| 单用户 prose（400 tok，temp0，thinking off） | **130 tok/s**（mtp 62%） | 170 tok/s | **−23%** |
| 单用户 code/JSON（600 tok，temp0） | **232 tok/s**（mtp 67%） | 297 tok/s | **−22%** |
| 4 路并发（prose 400 tok） | per-stream 82–87，**合计 310 tok/s** | 8 路 868（≈108/stream） | — |

**−23% 与时钟比例几乎完全吻合**：负载下 SM 时钟实测均值 **1,325–1,352 MHz**、峰值 1,470–1,485 MHz，
标称最大 **1,695 MHz**（比例 0.80）。也就是说 decode 不是被 SM 数拖慢的，是被频率拖慢的。

### 3.3 负载下的功耗/温度（4 卡同时）

| 指标 | 实测 |
| --- | --- |
| `utilization.gpu` | **95–97%**（4 卡同步） |
| 功耗均值 / 峰值 | **199–206 W** / 226–245 W |
| 功耗墙 | **210 W**（默认 250 W；`/home/ll/deploy/power-config.json` 里 `offsetW:45`） |
| SM 时钟 | 均值 1,325–1,352 MHz，峰值 1,470–1,485 MHz（最大 1,695） |
| 温度 | 40–42 ℃（离热墙很远） |

结论：**SM 时刻处于忙碌（util 97%），但每个 SM 分到的功率只有 74 SM 时代的 ~2/3
（210/124 vs 180/74），频率被压在 ~1.35 GHz。新增的 50 个 SM 在"抢同一份 210 W"。**

### 3.4 功耗墙 A/B：210 W → 250 W（同日 11:3x 实测，其余参数不变）

四卡 `nvidia-smi -pl 250`，`enforced.power.limit` 全部 250 W，同一套脚本重跑：

| 场景 | 210 W | 250 W | 变化 |
| --- | --- | --- | --- |
| 32K 冷 prefill | 5,960 tok/s | **6,554 tok/s** | **+10.0%** |
| 105K 冷 prefill | 5,662 tok/s | **5,944 tok/s** | +5.0% |
| 单用户 code/JSON decode（mtp 67% 两次一致） | 232.1 tok/s | **235.0 tok/s** | +1.3% |
| 单用户 prose decode（mtp 62%→28%，不可直接比） | 130.4 tok/s | 132.4 tok/s | +1.5%（噪声） |
| 4 路并发 aggregate | 310 tok/s | **316 tok/s** | +2.0% |
| 功耗均值（4 卡） | 199–206 W | 208–220 W | +5~7% |
| 功耗峰值 | 226–245 W | 305–345 W（软限，NVML 未硬拦） | — |
| SM 时钟均值 | 1,325–1,352 MHz | **1,399–1,421 MHz** | +5% |
| SM 时钟峰值 | 1,470–1,485 MHz | 1,470–1,485 MHz（**没有更高**） | 0 |
| 温度峰值 | 40–42 ℃ | 43–44 ℃ | +2~4 ℃ |

**关键读数：功耗墙放开 40 W，时钟只涨 5%，而且峰值仍卡在 1,485 MHz（标称 1,695），
`≥1650 MHz` 的采样点 0/47。** 说明 210 W 不是主瓶颈 —— 这张卡在四卡满载下的可用频率上限
就是 ~1,485 MHz；放开功耗买到的是 prefill 的 +5~10%，decode 只 +1~2%。

## 四、结构性折扣（更新）

1. **四卡 SM 不齐（124/124/112/108）→ TP4 木桶**：每层 GEMM/allreduce 同步，
   步进时间由最慢的 108 SM 卡决定。相对"四卡均 124"，计算阶段有效算力只有
   **108/124 ≈ 87%**，即 ~13% 的新增算力被同步开销吃掉（GPU0/1 在 barrier 上等）。
2. **SM 时钟天花板 ~1,485 MHz（标称 1,695，达成率 0.88）**：这是 decode 比 74 SM
   时代慢的主因，功耗墙已经排除（见 3.4）。decode 对 74 SM 口径的 0.79 = 时钟 0.88 ×
   木桶 0.87 ≈ 0.76，量级吻合。
3. **功耗墙 210 → 250 W**：只值 prefill 的 5–10%，decode 可忽略。

## 五、可执行项（已按 3.4 的 A/B 结果更新）

| # | 动作 | 实测/预期 | 风险与备注 |
| --- | --- | --- | --- |
| 1 | **功耗墙留 250 W**（已完成运行时切换，未持久化） | prefill +5~10%，decode +1~2% | 功耗均值 +10~18 W/卡、温度 +2~4 ℃；重启会被 `gpu-power-limit.service` 按 `power-config.json.gpuPlW` 打回 210 W，要固守必须改那里 |
| 2 | 并发从 `MAX_SEQS=4` 提到 8/16 | 4 路已 316 tok/s；大 batch 才吃 SM 与 KV 池 | 需重建容器 ~7 min |
| 3 | 核查 GPU2/GPU3 为何是 112/108（熔丝行 vs 硬件缺陷） | 若能补到 124，计算阶段再 +13% | OTP 不可逆，须谨慎 |
| 4 | 试 300 W（卡的 `power.max_limit`）看时钟是否还能抬 | 本次 250 W 没把时钟推到 1,485 以上，预期收益很小 | 整机 ~1.2 kW，电源/散热要确认 |
| 5 | 接受现状 | decode 的 −23% 主要来自卡可用频率上限（0.88）+ 四卡不齐（0.87），不是功耗墙 | — |

## 六、口径与坑

- 显存被引擎吃满 **81,061/81,920 MiB（99%）**，任何外部 CUDA 进程连 context 都建不起来
  （`cuDevicePrimaryCtxRetain` OOM）。以后要跑算力/带宽探针，必须先停容器或留 headroom。
- 本次 `MAX_SEQS=4`（不是昨天配的 16），所以 4 路是当前上限，8 路/16 路的收益未测。
- 发布口径的 297/170 tok/s 是 74 SM/180 W 下测的，比较时只做"同协议、同模型、同 recipe"的相对对照，
  不当作绝对值承诺。
