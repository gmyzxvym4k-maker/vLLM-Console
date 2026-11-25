# DSV4.1-Flash 专属配置重算（192.168.1.127，2026-11-21）

起因：本机显卡环境当天从 **4×CMP 170HX @ 64 GiB 几何 + PCIe Gen1** 换成
**4×CMP 170HX @ 81920 MiB + PCIe Gen3 x16**（驱动 615.71.09），
DSV4.1-Flash 的启动参数仍是按上游配方的老基准（4×64 GiB、Gen2 x16、256K 上下文）留下的，
需要按新内存/新带宽重算。

结论：`MAX_SEQS 6 → 16`、`MAX_BATCHED 2048 → 4096`，其余不动（1M 上下文、DSPARK=7、P2P=auto）。
本次不动镜像、不动驱动、不动配置页（`build 1116-1345` 只是页面版本戳）。

---

## 一、先澄清"build 1116-1345"是什么

`dsv41-config/dsv41-config.html:95` 里的 `<span id="buildTag" title="页面构建标记…">build 1116-1345</span>`，
是 :8002 那个「DSV4.1-Flash 专属配置」页面的**前端版本戳**（确认浏览器加载的是最新 HTML）。
线上 / 本地都是 1116-1345。它只负责改 `.env` + 触发 `./start.sh restart`，与显卡驱动、vLLM 引擎无关，
**换卡/换驱动不需要重编这一页**。

上游仓库 `Morrowmake/dsv41-flash-cmp170hx-recipe` 最新 tag 就是 **v1.0.2**（2026-11-02），
本地镜像 `dsv41-flash:1.0.2` 的 `org.morrowmake.*` 标签与该版本一致（plugin `e11b375ab9`、
queue `e05403fdc3`、upstream `330c5bffee`），即"没有更新的代码可编"。v1.0.2 修的正是
"卡间 PCIe 不通就启动崩"（issue #3），与本机现在 P2P 不通的场景对应。

## 二、环境实测（15:2x / 15:37 两次采）

| 项 | 旧基准（上游配方假设） | 本机现状 |
| --- | --- | --- |
| 显存 | 4×64 GiB = 256 GiB | **4×81920 MiB = 320 GiB** |
| 链路 | Gen2 x16（6.3 GB/s） | **Gen3 x16（12.0 GB/s）**，`LnkCap 00457103` / `LnkSta 1103` |
| 驱动 | 580+ | 615.71.09（cmpunlocker + Gen3 capforce） |
| P2P | 可选（校验后启用） | 15:08 那次启动被判不可用（`not advertised for every ordered GPU pair`，`topo -p2p` 全 `GNS`）；15:39 冷启后**校验通过**：`P2P enabled: content check passed; pairs=12`、`topo -p2p` 全 `OK` |
| allreduce | P2P 直连 | P2P 开启后仍保留 `HOSTSHM`（小消息走宿主共享内存）+ `PYNCCL`；vLLM 自身因「>2 张纯 PCIe 卡」关闭 custom allreduce |
| 主机内存 | ~240 GiB | 251 GiB（Engram 走 ram，实测占用 207 GiB） |
| 拓扑 | 直连 root port | 4 卡挂在 Broadcom PEX 交换机后（`PXB`/`PIX`） |

P2P 的历史：`logs/p2p-stability.log` 里 2026-11-10 有 `STABLE_PASS duration_s=2100`，
说明旧驱动下 P2P 曾经可用；今天 15:08 那次启动被判不可用，15:39 冷启后又校验通过，
**同一台机器、同一镜像、同一天，P2P 结论随启动时的链路/ACS 状态翻转** ——
本次重算不依赖 P2P（`P2P=auto` 让配方自己决定），所以两种状态都能跑。

## 三、老参数的实测基线（改动前，1M 上下文配置）

```
GPU KV cache size: 6,191,995 tokens
Maximum concurrency for 1,048,576 tokens per request: 5.91x
Available KV cache memory: 19.49 GiB（每卡，4 卡合计 78 GiB）
```

换算：**13,525 B/token ≈ 13.2 KiB/token**（78 GiB ÷ 6,191,995）。
权重+激活+图占 60.4 GiB/卡，显存利用率 0.95。

## 四、为什么要改：真实流量（11-17 14:42 → 11-21 15:22，1302 条 request-traces）

| 指标 | p50 | p90 | p99 | max |
| --- | --- | --- | --- | --- |
| prompt tokens | 156,439 | 300,779 | 324,116 | 334,053 |
| gen tokens | 441 | 2,517 | 13,149 | 30,194 |
| prefill 秒 | 0.88 | 3.71 | — | 167.88 |
| **排队秒** | **0.00** | **24.12** | **160.28** | **280.70** |

- 435/1302 条请求排队 > 1s，255 条 > 10s，最长等 280.7s —— **MAX_SEQS=6 就是瓶颈**。
- 按 e2e 区间重叠估算，观测峰值并发 = **10**，已经超过 6。
- 前缀缓存命中率 p50 = **99%**（0 命中只有 85/1302）→ prefill 本身不是瓶颈，排队是。
- DSpark 命中率 p50 = 58% → `DSPARK=7` 不动。

结论：这批流量是"超长 prompt + 极短输出"，KV 占用大但并发天然不高，
真正卡住吞吐的是并发上限而不是上下文或显存。

## 五、新参数与依据

| 参数 | 旧 | 新 | 依据 |
| --- | --- | --- | --- |
| `MAX_SEQS` | 6 | **16** | KV 预算：p99 prompt 324K × 13.2 KiB = 4.08 GiB/请求，16 路 = 65.3 GiB ≤ 78 GiB 池；中位数 156K 时 16 路只占 31.6 GiB。观测峰值并发 10，16 给一档余量 |
| `MAX_BATCHED` | 2048 | **4096** | 16 路 decode 挤占调度预算后，剩余 prefill 预算翻倍可把冷 prompt 的 TTFT 压一半（6.5% 的请求是冷 prefill，最慢 167.9s）；Gen3 把 allreduce 带宽翻倍，单 token 的链路成本下降，放大 chunk 更划算 |
| `MAX_MODEL_LEN` | 1048576 | 1048576 | 观测最大 prompt 334K，1M 是产品承诺，不动 |
| `DSPARK` | 7 | 7 | 命中率 58%，自适应深度已在工作 |
| `P2P` | auto | auto | 这台机器的 peer access 结论随启动翻转（15:08 关、15:39 开），`auto` 会按内容校验自己决定，两种状态都能跑 |
| `gpu_memory_utilization` | 0.95（serve.sh 写死） | 0.95 | KV 不是瓶颈（16 路只用到 84%），vLLM 建议的 0.9675 只多 5.6 GiB，风险收益不划算，留作可选 |

`MAX_MODEL_LEN` 与 `gpu_memory_utilization` 都不在页面的可编辑白名单里（前者走 `.env` 的
`EXTRA_ARGS`，后者在 `serve.sh`），本次未改，所以只动页面能管的两项。

## 六、落地记录

- 预览（`POST /api/config {"preview":true}`）确认只改 2 项，`extra_args` 仍为
  `--allowed-origins ["*"] --max-model-len 1048576`；
- 保存：`POST /api/config` + `saveAsDefault:true` → 备份
  `logs/env-backups/env-20261121-153003-before-save.env`，默认快照
  `logs/default-start.json` 同步为 16/4096（`auto_start:true`）；
- 启动：`POST /api/service {"action":"start"}`。第一次 15:37:46 发起，被 15:39 的用户手动
  `sudo reboot` 打断（容器 `Exited(137)`）；第二次 15:45:05 发起成功。
  两次冷启后 `cmp-gen3-link.service` 都自动把四卡拉回 Gen3 x16
  （`LnkCap 00456101 → 00457103`、`LnkSta 1103`，15:37:25 完成）。

## 七、验证（2026-11-21 15:45–15:53）

启动：`15:45:05` 容器起 → `15:52:35` `/health` 200，**7.5 分钟**（上次 6→7 分钟，
多出来的时间主要是 `max_num_batched_tokens` 从 2048 → 4096 后 inductor 编译范围变化 +
更多 decode 图捕获；Graph capturing 本身 30s / 0.93 GiB）。

| 项目 | 结果 |
| --- | --- |
| `/health` | **200**；`/v1/models` 返回 `DeepSeek-V4.1-Flash`，`max_model_len=1048576` |
| 生效参数 | `max_num_seqs=16`、`max_num_batched_tokens=4096`、`max_model_len=1048576`、`DSPARK=7` |
| P2P | `[p2p] enabled=1`，`content check passed`（12 对、9 种尺寸、最大 32 MiB，耗时 10.2s）；`nvidia-smi topo -p2p` 全 `OK` |
| KV 池 | **5,203,472 tokens**（17.21 GiB/卡），1M 上下文并发 **4.96×** |
| 显存占用 | 76.0 GiB/卡（idle 0%，27–30 ℃，45–47 W） |
| 单路请求 | 22 prompt + 67 completion，wall **0.94s**（thinking 关闭） |
| 3 路并发 | 49 + 39 + 56 completion，wall **1.21s**（同时刻 3 路都跑完） |

KV 池从 6,191,995 掉到 5,203,472（−16%）是预期代价：`max_num_batched_tokens` 翻倍后
prefill 激活工作区变大（`compile_ranges_endpoints` 2048 → 4096），配 16 路 decode 的图
显存预估 2.21 GiB/卡（实际保留 0.95 GiB）。换算下来
**16 × p99 prompt(324K) = 5.19M ≈ 池 5.20M**，即 16 路正好卡在 p99 并发上限，
超过 p99 的极端请求会触发抢占（观测最大 prompt 334K，仍单条可控）。

## 八、遗留

1. **P2P 状态是"当天第二次冷启才好"**：15:08 那次被判不可用、15:39 冷启后通过。
   本次不依赖它（`P2P=auto`），但若它再次翻回不可用，只有 allreduce 走 HOSTSHM 的性能差异，
   不影响启动；想固化就先跑一轮新的稳定性监控（`logs/p2p-stability.log` 里最新一条仍是 11-10 的）。
2. **`cudagraph_capture_sizes` 仍封顶 48 行**：16 路 × DSPARK 8 行 = 128 行的 decode 批次
   会落到非图路径。若之后实测高并发 decode 掉速，再评估显式给更大的捕获尺寸。
3. `gpu_memory_utilization=0.95` 在 CUDA graph profiling 下等效 0.9325；
   vLLM 建议 0.9675 才能"恢复旧版等效 KV"，本次 KV 不紧张（16 路只用到 p99 边缘），未动。

