# 4 卡 CPU/GPU 混推落地（DeepSeek-V4.1-Flash PP4，2026-11-23）

把三份材料合成一套能在 **192.168.1.127 现有环境直接跑**的 4 卡混合推理：

| 来源 | 贡献 |
|---|---|
| [`344303947/dsv41-flash-pp5-170hx`](https://github.com/344303947/dsv41-flash-pp5-170hx) | SM80 适配、dspark 投机、1M 上下文、Engram 放主机内存的思路 |
| [`buliaoyin/vllm-backport`](https://github.com/buliaoyin/vllm-backport) `codex/deepseek-v41-cpu-hybrid` | `cpu_moe`（IK MXFP4 CPU 内核）、`hybrid.py` 显存/内存分层、Engram-SSD 后端 |
| [`aiultrayang/deepseek-v41-flash-cmp170hx`](https://github.com/aiultrayang/deepseek-v41-flash-cmp170hx) | 4 卡 PP4 `[6,6,6,22]` 实战参数、`check_host_headroom`、MPS/预热等踩坑 |

**关键发现：引擎已经在这台机器上了，不用编译、不用拉镜像。**

```
/media/ll/data/vllm-backport          ← buliaoyin cpu-hybrid 分支源码树（有 cpu_moe.py/hybrid.py）
/media/ll/data/vllm-backport/vllm/libdsv41_ik.so   ← 191MB，IK MXFP4 CPU 内核（10-18 编译）
/media/ll/data/vllm-backport/vllm/libdsv41_cuda.so ← 602KB
/media/ll/data/ds41-venv              ← vllm 0.31.0 editable 映射到上面这棵树
/media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017 ← 原版 476GiB（40 层 / MXFP4 专家 / FP8 dense）
```

所以这条路线**不需要**再搭 344303947 的 shadow-source 引擎（那套 PP4 要另编一套 fork）。

## 一、为什么是 PP4 `[6,6,6,22]` + Engram 上 SSD

引擎硬约束（`hybrid.py` 校验）：`sum(layers[:-1]) <= 19`，层 19-39 必须全在末段。
所以 4 卡的合法切分只有 `[6,6,6,22]`（或 `[7,6,6,21]`），不能像纯 GPU 那样 10,10,10,10 均分。

| 项 | 作者机器（aiultrayang） | 本机 | 本脚本取值 |
|---|---|---|---|
| 卡 | 4×170HX **64GB** = 256GB | 4×170HX **80GiB** = 320GiB | 多 64GB 给专家缓存 |
| CPU | EPYC 7K62 48C/96T | **E5-2696 v4 22C**（全核在线） | `cpu_threads [20,10]`（作者 `[48,24]`） |
| 内存 | 251GB | 251GiB | Engram 必须 SSD（ram 需 ~344GiB） |
| Engram 盘 | **傲腾** 343GB | 普通 NVMe（JZ-SSD2T-XW） | 随机读延迟更高，长尾待实测 |
| 链路 | Gen2 x16/x8/x4 | **Gen3 x16，P2P 13.4GB/s** | `NCCL_P2P_LEVEL=SYS`（作者也是放开 P2P） |

## 二、资源预算

```
显存  每 rank 权重：rank0-2 各 6 层 ≈44.4GB；rank3 22 层（20 层专家在主机）
      util 0.97（每卡 85.9GB → 83.3GB）→ 每卡余 30-40GB 给专家缓存/KV/workspace
主机  20 层 × 384 routed experts ≈ 137GiB（CPU 专家）
      + host_cache 12GiB + DSV41_HOST_RESERVE_GIB 64GiB + 进程开销 ≈ 220GiB
      → 启动前 MemAvailable 必须 ≥ ~220GiB（线上容器占 206GiB，必须先停）
磁盘  Engram = model-00047/00048 两个 94.4GiB 分片，O_DIRECT 直读，不复制、不占 page cache
```

80GiB 卡比作者 64GB 卡多 64GB 显存，按作者的专家字节（~17.9MiB/专家）估算，
GPU 能缓存的专家比例从 43% 提到 80-100%，**CPU 回退次数会显著低于作者的 50 tok/s 档**。

## 三、脚本

`start_vllm_v41_pp4_hybrid.sh`（已装到 `/home/ll/start_vllm_v41_pp4_hybrid.sh`）：

```bash
bash start_vllm_v41_pp4_hybrid.sh --dry-run     # 预检 + 打印命令（不动服务）
bash start_vllm_v41_pp4_hybrid.sh --check       # 只预检（要求显存/内存已释放）
bash start_vllm_v41_pp4_hybrid.sh --bg          # 后台启动 + 自动等待 /health + 8 个预热请求
bash start_vllm_v41_pp4_hybrid.sh --stop        # 停实例 + EngineCore/Worker_PP + MPS 残留
```

预检覆盖：模型形态（40 层 / expert fp4 / 48 分片）、Engram 两个分片存在且 ~94.4GiB、
venv 能 import 混合分支、`libdsv41_*.so` 在位、显存空闲、`MemAvailable ≥ 220GiB`、
CPU 线程不超物理核、层切分满足引擎硬约束。

启动命令（脚本生成，等价作者生产参数）：

```bash
/media/ll/data/ds41-venv/bin/vllm serve /media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017 \
  --served-model-name DeepSeek-V4.1-Flash --host 127.0.0.1 --port 18050 \
  --pipeline-parallel-size 4 --tensor-parallel-size 1 \
  --gpu-memory-utilization 0.97 --max-num-seqs 8 --max-num-batched-tokens 4096 \
  --max-model-len 524288 --kv-cache-tokens 524288 \
  --reasoning-parser deepseek_v41 --tool-call-parser deepseek_v41 --enable-auto-tool-choice \
  --default-chat-template-kwargs '{"reasoning_effort":50}' \
  --additional-config '{"deepseek_v41_hybrid":{"pipeline_layers":[6,6,6,22],
      "cpu_threads":[20,10],"host_cache_gib":12,"engram_storage":"ssd","engram_cache_gib":8}}' \
  --speculative-config '{"method":"dspark","num_speculative_tokens":3,"enable_adaptive_verification":true}'
```

## 四、已验证（未动线上服务）

| 项 | 结果 |
|---|---|
| 脚本语法 `bash -n` | OK |
| `--dry-run` 全预检 | 通过（仅告警 GPU/内存被线上容器占用，符合预期） |
| 引擎侧配置校验（调 `apply_hybrid_defaults`） | `pipeline_layers [6,6,6,22]` 接受；`engram_storage ssd` 强制 `safetensors_load_strategy=lazy`；`cpu_moe` 指向 `libdsv41_ik/cuda.so`；dspark 补全 `dspark_num_query_tokens=5`/`use_local_argmax_reduction` |

```
OK pipeline_layers = [6, 6, 6, 22]
OK engram_storage  = ssd cache_gib = 8
cpu_moe backend    = ik threads = 20
lib ik   = /media/ll/data/vllm-backport/vllm/libdsv41_ik.so
lib cuda = /media/ll/data/vllm-backport/vllm/libdsv41_cuda.so
safetensors_load_strategy = lazy
spec = {"method":"dspark","num_speculative_tokens":3,"enable_adaptive_verification":true,...}
```

## 五、真跑需要接受的代价

1. **停机**：先 `cd /home/ll/dsv41-flash-cmp170hx-recipe && ./start.sh stop`（释放 4 卡 + 206GiB 内存）。
2. **冷启慢**：作者实测混合加载 ~95 分钟（137GiB CPU 专家 + Engram lazy load）。期间 8000 端口不可用。
3. **回滚**：失败就 `./start.sh start`，约 6-7 分钟回到现在的 hybrid-EXL3 服务。
4. **首轮乱码**：PP4 + DSpark 启动后前几个请求可能出乱码，脚本自动发 8 个预热请求压掉（作者踩坑）。
5. **未验证点**：PP4 在这台机器从没跑过；Engram 盘不是傲腾，随机读长尾可能拖 decode；22 核 CPU 比作者 48 核慢，CPU 专家的 prefill 段会更慢。

## 六、两个已知调优旋钮

| 旋钮 | 说明 |
|---|---|
| `--layers 7,6,6,21` | 80GiB 卡可以把层 18 从末段挪到 rank0，末段少 7.4GB 权重 → 专家缓存更多；需实测 |
| `--cpu-threads [20,10]` | 作者实测 8 线程就打满内存带宽（EPYC ~99GB/s）；本机 4 通道 DDR4-1866 理论 ~60GB/s，decode 档可再降到 6-8 |

---

## 七、2026-11-23 实跑记录（PP4 混推 vs TP4 满血，均已回滚）

### 7.1 PP4 混推：能加载，但引擎在专家缓存校准处崩

首启先后遇到并修掉两处 checkpoint 格式差异（都在 `/media/ll/data/vllm-backport`，改动已留 `.bak`）：

| # | 现象 | 根因 | 修法 |
|---|---|---|---|
| 1 | `RuntimeError: CPU expert weights are incomplete` | 官方 MXFP4 checkpoint 的专家尺度张量名是 `w1.weight_scale`、dtype `F8_E8M0`；fork 的 CPU 分支把权重挂上后，尺度因「非 uint8 且无 global」永不 flush |
| 2 | 同上 | 尺度被当 NVFP4(E4M3) 转码：`to(float32)+log2` 会把列数减半且形状不符 | `weight_scale` 为 `float8_e8m0fnu` 时直接 `.view(uint8)`，跳过转码 |

修完后加载链路全通：

```
GPU KV cache: 524,288 aggregate tokens for up to 8 requests
GPU expert cache coverage=91.15% (7000/7680 routed experts, 122.566 GiB)
Hybrid startup memory budget: total=76.919 GiB ...
MemAvailable 93 GiB（CPU 专家 20 层 ≈137GiB 已进主机内存）
```

**然后在 GPU 专家缓存校准末尾崩**：

```
RuntimeError: Worker failed with error 'it->second->use_count > 0 INTERNAL ASSERT FAILED at c10/cuda/CUDACachingAllocator.h'
```

- 崩点在 `hybrid_runtime.py` 校准块（`Calibrating GPU expert cache ... layer=37..39` 之后、`barrier` 之前），是 PyTorch 缓存分配器在释放/重打包专家权重时的 use_count 断言，不是 OOM、不是 P2P。
- 想用 `DSV41_NO_GPU_EXPERT_CACHE=1` 跳过校准也不行：该变量只到 API server，**EngineCore/Worker 进程的 environ 里没有**（vLLM 的 worker 环境是过滤过的），所以 worker 仍按 GPU 缓存路径执行。
- 结论：PP4 混推在 80GiB 卡上**装得下且覆盖 91% 专家**，只差这一个引擎 bug。

### 7.2 TP4 满血（用户提议的方向）：容量不够，加载期 OOM

```
[rank0..3] CUDACachingAllocator: expandable_segments: memory mapping failed with OOM
           (free: 5-17 MB, total: 85145354240 bytes/卡)
```

- 满血权重（不含 Engram）286.4 GiB，TP4 后每卡 71.6 GiB；80GiB 卡 util 0.95 只有 76 GiB/卡，**余量 ~4.5 GiB/卡**。
- 加载期还要一份重打包/临时副本（作者 PP5 配方专门做过 staged Marlin repack 消除这份双峰），4 卡一起就顶爆了。
- Engram 走 `--engram-config '{"cpu_offload":true}'` 也没能把 189 GiB 挪下卡，**非混合路径的 engram 仍按 TP 分片落在 GPU 上**（fork 里 `engram.py:1058` 的 cpu_offload 只在 `ParallelEngramEmbedding` 生效，TP4 纯 GPU 路径没走到）——这是 OOM 的主因。
- 结论：TP4 跑满血不是调参问题，需要引擎侧支持「TP 下 Engram/专家卸载」，而本 fork 的 CPU 专家路径硬性要求 TP1。P2P 本身没问题（已实测 13.4 GB/s、数据校验 PASS），瓶颈是显存容量。

### 7.3 现场状态

- 实验进程已全部清理，线上 `dsv41-flash` 容器已重新拉起（`./start.sh start`），恢复原 TP4 + EXL3-hybrid 服务。
- 引擎源码改动只有 `models/deepseek_v4_1/nvidia/model.py` 两处（E8M0 尺度处理），备份 `model.py.bak-scalealias-*`；不影响线上容器（容器用镜像内的引擎）。
