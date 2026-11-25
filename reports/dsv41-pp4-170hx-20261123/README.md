# DeepSeek-V4.1-Flash PP4 适配（4×CMP 170HX 80G，2026-11-23）

把 [`344303947/dsv41-flash-pp5-170hx`](https://github.com/344303947/dsv41-flash-pp5-170hx)
的 5 卡 PP5 配方改成 4 卡 PP4。**只改脚本层**，引擎/模型/影子源层补丁沿用作者的 fork。

## 交付物

| 文件 | 说明 |
|---|---|
| `start_vllm_v41_pp4_170hx.sh` | 4 卡启动脚本（PP4 / 10,10,10,10） |
| `pp5-to-pp4.diff` | 相对作者 `start_vllm_v41_pp5.sh` 的完整 diff |

## 为什么能改：总显存对得上

| | 作者 PP5 | 本机 PP4 |
|---|---|---|
| 卡 | 5×170HX **63 GiB** = 315 GiB | 4×170HX **80 GiB** = 320 GiB |
| 链路 | Gen2 x16/x8/x4（NCCL 6.7/3.3/1.7 GB/s） | 全部 **Gen3 x16**，P2P 实测 13.4 GB/s |
| 主机内存 | 503 GB | 251 GiB（Engram 精确 pin 189 GiB） |

层数 40，PP4 正好 10 层/段；每层 ≈7.4 GB（作者实测口径）。

## 改动清单

| # | 项 | PP5 原值 | PP4 适配 |
|---|---|---|---|
| 1 | PP 预设 | `5 → 8,8,8,8,8`；`6 → 7,7,7,7,7,5` | `4 → 10,10,10,10`，只允许 4 |
| 2 | GPU 默认 | `0,4,5,3,2`（6 卡机器混宽） | `0,1,2,3`（全 x16，无窄链路问题） |
| 3 | 影子源层 | rank2 影子14、rank3/4 影子20 | **rank1 影子8、rank3 影子20**（自动推导结果，见下） |
| 4 | 卸载默认 | 全驻留 `0,0,0,0,0`；dspark 时末卡 9 | 全驻留 `0,0,0,0`；dspark 时末卡 **4** |
| 5 | 投机解码 | PP5 默认关、PP6 默认开 | **默认关**（末段 10 层已 ≈75.5GB，+mtp 8.4GB 顶到 83.9GB > util 上限 83.3GB） |
| 6 | 模型路径 | `/model/DeepSeek-V4.1-Flash` | 自动探测 `/media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017`，可 `--model` 覆盖 |
| 7 | Python 环境 | conda `vllm-v41` @ `/home/sean/miniconda3` | 优先 venv `/home/ll/vllm-v41-env`，回退 conda；本机**没有 conda** |
| 8 | API key | 脚本里硬编码 | 环境变量 → 线上 recipe `.env` → 都没有就不加 `--api-key`；dry-run 脱敏 |
| 9 | 端口 | 9004 | **9010**（避开线上 8000） |
| 10 | 模型形态检查 | 无 | 启动前校验 `num_hidden_layers==40` 且 `expert_dtype=="fp4"`，防止误指到 EXL3-hybrid 目录 |
| 11 | 引擎形态检查 | 无 | 启动前 `import vllm.models.deepseek_v4_1.shadow_source`，确认不是装错版本 |
| 12 | sudo | 仅 `sudo -n` | 回退 `~/.console-sudo`（本机既有的用法） |
| 13 | page cache | 固定清理 | `--no-drop-cache` 可关（本机 251GiB 内存，清理收益更大，默认保留） |
| 14 | legacy 模式 | `--legacy-offload` 2,6,6,6,20 | **移除**（20 层独占一段 ≈148GB，4 卡放不下） |

### 影子源层为什么落在 rank1/rank3

规则（与 fork 的 `_plan_shadow_sources` 同）：源层 S 的消费者若跨 PP 边界，则由**跨越后的那段**托管影子。

```
源 2  → 消费者 3-7   全在 rank0        → 无需影子
源 8  → 消费者 9-13  跨 rank0/rank1    → rank1 影子 8
源 14 → 消费者 15-19 与源同在 rank1    → 无需影子
源 20 → 消费者 21-39 跨 rank2/rank3    → rank3 影子 20
```

这打破了上游“只能 2,6,6,6,20”的 KV 共享组限制，所以 10,10,10,10 均分合法。

## 显存预算（util 0.97，卡 81920 MiB = 85.9 GB → 83.3 GB）

| rank | 层 | 权重 | 其它 | 合计 | KV/激活余量 |
|---|---|---|---|---|---|
| 0 | L0-9 | 74.0 | embed 1.3 + vision 1.0 | 76.3 | ~7.0 GB |
| 1 | L10-19 | 74.0 | 影子 8 ≈0.2 | 74.2 | ~9.1 GB |
| 2 | L20-29 | 74.0 | — | 74.0 | ~9.3 GB |
| 3 | L30-39 | 74.0 | head 1.3 + 影子 20 ≈0.2 | 75.5 | ~7.8 GB |
| 3（--dspark） | | 74.0 | +mtp 8.4 +head +影子 | 83.9 | **-0.6 → 卸 4GB** |

对比作者 PP5：8 层/段 61.5GB 只余 1.44GiB KV；本机 PP4 单卡更大，KV 池反而更宽
（按作者 0.9KB/token 口径，≈7M token 量级，以实测为准）。

## 已验证（目标机 192.168.1.127，2026-11-23）

```bash
bash -n start_vllm_v41_pp4_170hx.sh          # 语法 OK
bash start_vllm_v41_pp4.sh --dry-run         # 只读，不激活环境、不启动
```

输出：

```
model check: layers=40 expert_dtype=fp4 -> OK
——————————————————————————————————————————————————————————————————————
  rank gpu   pcie         layers    备注
  0    0     gen3  x16     L0-9      engram-L1 embed/vision
  1    1     gen3  x16     L10-19    engram-L14 影子8
  2    2     gen3  x16     L20-29
  3    3     gen3  x16     L30-39    影子20 head
——————————————————————————————————————————————————————————————————————
VLLM_PP_LAYER_PARTITION=10,10,10,10
VLLM_CPU_OFFLOAD_GB_PER_RANK=0,0,0,0
 vllm serve /media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017 ... --pipeline-parallel-size 4 ...
   --gpu-memory-utilization 0.97 ... --api-key *** ...
```

其它分支：`--pp 5` 正确报错；`--dspark` 自动变 `0,0,0,4` 并追加 dspark 配置；
`--layers 8,8,12,12` 影子计划正确变成 rank2 影子14、rank3 影子20。

## 还差什么才能真跑

1. **引擎**：本机没有 fork 的构建产物。两条路：
   - 拉 `lazymio/vllm-backport:latest-sm80`（`registry-1.docker.io` 直连不通，但机器上配了
     daocloud / 1ms.run / dockerproxy.net 三个 mirror，需实测；拉下来要把它塞进 `--venv` 等价的运行方式）；
   - 或在本机编译 fork（CUDA 12.9 已装，需 torch 匹配 + flashinfer/deepgemm，约 1–2 小时）。
2. **内存**：251 GiB 要同时容纳 189 GiB pinned Engram + 加载期 page cache + OS，
   加载阶段最危险；脚本已保留 `drop_caches` 和 `expandable_segments`。
3. **PP4 未经验证**：作者只跑过 5/6 卡；影子计划推导正确 ≠ 加载/KV 池/长 prefill 都 OK，
   真机首启要盯 `KV cache size`、各 rank 峰值显存、96K/896K prompt。
4. **API key**：脚本默认复用线上 recipe 的 `API_KEY`（该值只有 4 位，dry-run 已按 `***` 脱敏）；
   真要对外开 9010，建议用 `API_KEY=... ./start...` 传一个强 key，别沿用现网那个。
5. **性能预期**：作者 5×A100 PP5 实测 decode 41 tok/s；PP4 每段 10 层，关键路径更长，
   预计 30–40 tok/s，低于线上 hybrid + DSPARK 的 112 tok/s。满血版换的是质量不是速度。

## 回退

停掉 9010 实例即可，线上 8000（`dsv41-flash:1.0.2`）完全没被改动：

```bash
pkill -f "vllm.entrypoints.openai.api_server.*--port 9010"
```

原脚本仍可从上游仓库 `dsv41-pp5/start_vllm_v41_pp5.sh` 取回。
