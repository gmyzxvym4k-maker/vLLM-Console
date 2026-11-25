# DeepSeek-V4.1-Flash 四卡 CMP 170HX 满血部署复现手册

> 目标：任何人在**同规格硬件**上，照着本文从零复现一套
> `DeepSeek-V4.1-Flash`（原生 MXFP4/MXFP8 权重）TP4+EP4 推理服务，
> 1M 上下文、6 并发、四卡 180 W，接口对齐 OpenAI Chat Completions。
>
> 本文所有命令均在本机实测通过（2026-11-25）。标注 `[实测]` 的为现场取证数据，
> 标 `[推断]` 的为未直接验证、仅作参考的内容。

---

## 0. 一页纸速览（TL;DR）

```text
硬件：4× NVIDIA CMP 170HX 81,920 MiB（解锁）+ Xeon E5-2696 v4 + 251 GiB RAM
系统：Ubuntu 20.04.6 / 内核 5.15.0-139-generic / 驱动 615.71.09
镜像：localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4  (24.8 GB, sha256 fefdcd01…)
模型：DeepSeek-V4.1-Flash-1017 原生 checkpoint  476 GiB
参数：TP4 + EP4 + DCP1 + PP1 / ctx 1048576 / seqs 6 / batched 3072 / KV 2.2 GB / DSpark K=5
功耗：180 W/卡（持久化）
冷启：约 10 分钟（实测 09:32:52 → 09:43:12）
实测（180 W）：c1 531 tok/s，c6 1670 tok/s；6×32K prefill 6632 tok/s
参照（250 W）：c8 2084 tok/s；单路 prefill 64K 7795 tok/s
```

最短路径（硬件与驱动已就绪时）：

```bash
# 1) 取镜像与模型（见 §4、§5）
# 2) 写参数
sudo mkdir -p /media/ll/data/tep4
sudo tee /media/ll/data/tep4/params.json >/dev/null <<'JSON'
{
  "PORT": 8000,
  "SERVED_MODEL_NAME": "DeepSeek-V4.1-Flash",
  "API_KEY": "3124",
  "MODEL_PATH": "/models/DeepSeek-V4.1-Flash-1017",
  "MAX_MODEL_LEN": 1048576,
  "MAX_SEQS": 6,
  "MAX_BATCHED": 3072,
  "DSPARK": 5,
  "KV_CACHE_GB": 2.2,
  "POWER_LIMIT": 180,
  "EXTRA_ARGS": ""
}
JSON
# 3) 启动（脚本见 §6.2）
bash /media/ll/data/tep4/run-tep4.sh
# 4) 等健康（约 10 分钟）
until [ "$(curl -s -o /dev/null -w %{http_code} -H 'Authorization: Bearer 3124' \
        http://127.0.0.1:8000/health)" = 200 ]; do sleep 10; done; echo READY
```

---

## 1. 这套部署到底是什么

与常见的"EXL3 量化 + recipe 脚本栈"不同，本部署是**原生精度路线**：

| 维度 | 本部署（TEP4） | 旧 recipe 栈（对照） |
|---|---|---|
| 权重 | 原生 MXFP4 MoE + MXFP8 dense | EXL3 混合量化（约 3 bpw） |
| 引擎 | 官方 vLLM + TEP4 优化分支 | 社区 recipe 镜像 |
| 并行 | TP4 + EP4 + DCP1 + PP1 | TP4 + PP1 |
| 上下文 | 1,048,576 | 262,144 |
| 启动方式 | 一个 `docker run` | `./start.sh` + `.env` |

TEP4 = **T**ensor **EP**arallel 4，即四卡张量并行 + 专家并行，
是 canoziia/vllm-cmp170hx 仓库为 CMP 170HX 定制的 SM80 优化档位。

技术栈血缘（关键，决定能否复现）：

```text
上游 vLLM  0e3c8db
   └── canoziia/vllm-cmp170hx 分支 vllm   commit 5470fe0   ← 取其 vllm/ Python 源码
          └── 叠加到本机 dsv41-flash:1.0.2 基础镜像（torch 2.14 / CUDA 13.3）
                 └── 就地编译 6 个 CUDA 原生扩展
                        └── docker commit → fefdcd01aee7
```

> ⚠️ **不要直接用对方的镜像**：对方的镜像基于较旧 torch 构建，
> 与本机驱动 615.71.09 + CUDA 13.4 UMD 不匹配。
> 正确做法是**取源码，在本机基础镜像里重编**（§5）。

---

## 2. 硬件与系统基线

### 2.1 实测规格

| 项目 | 规格 | 取证命令 |
|---|---|---|
| 主机 | `ll-desktop`，Ubuntu 20.04.6 LTS | `hostnamectl` |
| 内核 | `5.15.0-139-generic` | `uname -r` |
| 主板 | HUANANZHI X99-T8 | `sudo dmidecode -t 2` |
| CPU | Xeon E5-2696 v4，22 核（DMI 报 22C/44T，当前仅 0-21 在线） | `nproc` / `lscpu` |
| 内存 | 251 GiB（`MemTotal 263807680 kB`） | `free -g` |
| GPU | 4× NVIDIA CMP 170HX，**81,920 MiB/卡** | `nvidia-smi -L` |
| 驱动 | **615.71.09**（KMD 615.71.09 / CUDA UMD 13.4） | `nvidia-smi` |
| PCIe | **Gen3 ×16**（四卡一致） | `nvidia-smi --query-gpu=pcie.link.gen.current,pcie.link.width.current` |
| GPU BDF | `07:00.0`、`0a:00.0`、`0e:00.0`、`0f:00.0`（`10de:20c2`） | `lspci -nn \| grep 20c2` |
| 数据盘 | `/media/ll/data` 1.9 TB，余量需 ≥ 520 GB（模型 476 G + 镜像 25 G） | `df -h` |
| Docker | 26.1.3，overlay2，cgroup v1 | `docker info` |

### 2.2 为什么必须是这些卡

CMP 170HX 是 GA100 核心的矿卡，出厂 8 GB / PCIe Gen1 / 无 P2P。
必须通过 **cmpunlocker** 解锁到 80 GB 几何 + Gen3 链路才能跑本部署：

```bash
# 解锁状态判据（三个都要满足）
nvidia-smi --query-gpu=name,memory.total,pcie.link.gen.current --format=csv
#   NVIDIA CMP 170HX, 81920 MiB, 3
```

解锁细节（profile、寄存器根因、设备冷启动训练法）见本仓库
`docs/DEPLOY-127-20260919.md` 与技能 `cmp170hx-gen3-80g`。
关键点：

- 解锁配置落盘在 `/lib/modules/$(uname -r)/updates/cmpunlocker/`
  （`card_profile` = `mixed`，`driver_version` = `615.71.09`）；
- **内核升级后必须重跑** `/home/ll/run-cmpunlocker.sh`；
- 另有 `cmp-gpu-rescue.service`，负责开机重新枚举 BIOS 漏掉的卡（详见 §9.6）。

---

## 3. 前置条件

### 3.1 系统层

```bash
# Docker（Ubuntu 20.04 自带源版本即可）
docker --version        # 26.1.3
# NVIDIA 容器运行时
docker info --format '{{.Driver}}'   # overlay2
nvidia-smi -L           # 必须能看到 4 张卡
```

### 3.2 功耗上限（重要，默认值会咬人）

CMP 170HX 出厂默认 250 W。本部署定档 **180 W/卡**（温控与稳定性优先，
decode 几乎不受影响，prefill 约低 3–5%）。

```bash
# 立即生效
sudo /usr/local/bin/gpu-ctl pl 180 all
# 开机持久化（必须同时做，否则重启后被打回 250 W）
sudo /usr/local/bin/gpu-ctl persist-pl 180
```

`persist-pl` 会写 `/etc/systemd/system/gpu-power-limit.service.d/pl-console.conf`：

```ini
[Service]
Environment=PL=180
```

**还必须补一个开机顺序修正**（踩过坑，见 §9.5）：

```bash
sudo tee /etc/systemd/system/gpu-power-limit.service.d/pl-boot-order.conf >/dev/null <<'EOF'
[Unit]
After=cmp-gpu-rescue.service
Wants=cmp-gpu-rescue.service

[Service]
# 等 4 张卡全部出现在 NVML 再设功耗，最多 300 s
ExecStartPre=/bin/sh -c 'for i in $(seq 1 150); do n=$(/usr/bin/nvidia-smi -L 2>/dev/null | wc -l); [ "$n" -ge 4 ] && exit 0; sleep 2; done; exit 0'
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now gpu-power-limit.service
```

验证：

```bash
systemctl is-enabled gpu-power-limit.service    # enabled
journalctl -u gpu-power-limit.service -b | tail -2
#   已设置功耗上限 180W   或   功耗上限已是 180W（无需改动）
nvidia-smi --query-gpu=index,power.limit --format=csv,noheader
```

### 3.3 显存红线（必须先算清楚）

单卡 **81.9 GB**（`81920 MiB`）。实测各部分组成（`nvidia-smi memory.used`）：

| 项 | 占用（实测） | 说明 |
|---|---|---|
| 权重 + CUDA Graph + 激活 | ≈ **77 GB** | MXFP4 专家权重加载后按 4-bit 组织，显存占用远小于 checkpoint 文件体积（475.2 GiB） |
| KV 池 | **2.2 GB** | `--kv-cache-memory`，约 201 万 tokens |
| **单卡合计** | **≈ 79.3 GB** | 余量约 2.6 GB |

> 注意：**不能用「475 GiB ÷ 4 = 119 GiB」估算单卡权重**——那只是文件体积。
> 实际显存以 `nvidia-smi` 读数为准，部署后立刻量一次。

**KV 绝对不要超过 2.2 GB**。实测把 KV 设成 4.2 GB 后，单卡占用达 79.08 GiB、
只剩 114 MiB，多并发时一次 150 MiB 的临时分配就失败（详见 §9.4）。

---

## 4. 模型准备

### 4.1 需要的 checkpoint

`DeepSeek-V4.1-Flash-1017` 原生权重（**不是** EXL3 量化版）：

```bash
ls /media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017/ | head
# config.json  model-00001-of-00048.safetensors … model-00048-of-00048.safetensors
du -sh /media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017      # 476G
```

关键配置（`config.json` 实测）：

| 字段 | 值 |
|---|---|
| `architectures` | `DeepseekV41ForCausalLM` |
| `quantization_config.quant_method` | `fp8`，`weight_block_size [32,32]`，`expert_dtype = fp4` |
| `num_hidden_layers` | 40 |
| `hidden_size` | 5120 |
| `num_attention_heads` | 64 |
| `n_routed_experts` | 384 |
| `max_position_embeddings` | **1048576** |
| `vocab_size` | 129280 |

> 若拿到的是 EXL3 版本（体积约 150 GB），**不能**用于本部署——
> 本部署依赖原生 MXFP4 专家权重 + 原生 MXFP8 dense 权重。

### 4.2 目录约定

```text
/media/ll/data/dsv41-models/            # 宿主机模型根目录，容器内挂为 /models:ro
└── DeepSeek-V4.1-Flash-1017/
```

模型目录**只读挂载**，容器内路径为 `/models/DeepSeek-V4.1-Flash-1017`。

---

## 5. 镜像构建

镜像名：`localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4`
（24.8 GB，`sha256:fefdcd01aee7b6e5c17e2c92bf0b0e9338ff3e448db1b39a0fe324e542da6755`）

### 5.1 路线 A：直接导入现成镜像（最快）

```bash
# 在源机导出
docker save localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4 | zstd -T0 > tep4-image.tar.zst
# 目标机导入
zstd -d -c tep4-image.tar.zst | docker load
docker images | grep tep4
```

适合"已有同型号机器、只想复制一份"的场景。

### 5.2 路线 B：从基础镜像重建（推荐，可移植）

**基础镜像要求**（任一满足其一即可）：

| 项 | 要求 |
|---|---|
| torch | 2.14.0+cu130（本机实测） |
| CUDA | 13.3（容器内 `CUDA_VERSION=13.3.1`） |
| vLLM | 0.32.1rc1.dev515+ge05403fdc |
| Python | 3.12（`/opt/venv`） |
| 布局 | 引擎源码在 `/opt/assembly/engine/vllm` |

本机基线为 `dsv41-flash:1.0.2`（`e207e32be0be`，带上述环境）。

构建步骤：

```bash
# ── 0) 准备目录
sudo mkdir -p /media/ll/data/tep4 && cd /media/ll/data/tep4

# ── 1) 取上游仓库的两个分支
#   vllm  分支 = 要覆盖进镜像的 vLLM Python 源码（commit 5470fe0）
git clone --depth 1 -b vllm https://github.com/canoziia/vllm-cmp170hx.git vllm-src
#   main  分支 = native 内核源码 + 补丁 + 构建脚本
git clone --depth 1 https://github.com/canoziia/vllm-cmp170hx.git repo
#   若目标机不能直连 GitHub：在能访问的机器上下载 tarball 再 rsync 上机
(cd vllm-src && git log --oneline -1)   # 5470fe0

# ── 2) 起一个临时容器做编译环境
docker run -d --name tep4-build --gpus all --ipc=host \
  -v /media/ll/data/tep4/vllm-src:/src:ro \
  -v /media/ll/data/tep4/repo:/repo:ro \
  -v /media/ll/data/tep4/libso:/tmp/mxfp8_so \
  dsv41-flash:1.0.2 sleep infinity

# ── 3) 覆盖 Python 源码（保留镜像原有 *.so 与 _version.py）
docker exec tep4-build bash -c '
  cd / &&
  (cd /src && tar cf - --exclude="*.so" --exclude="_version.py" ./vllm) |
    (cd /opt/assembly/engine && tar xf -)'

# ── 4) 编译 6 个原生扩展（逐个调用各自的 build.sh）
docker exec -e PYTHON=/opt/venv/bin/python3 -e CUDA_HOME=/usr/local/cuda \
            -e MAX_JOBS=20 -e NVCC_APPEND_FLAGS=--std=c++20 \
            tep4-build bash -c '
  set -e
  V=/opt/assembly/engine/vllm
  N=/repo/models/deepseek-v4.1-flash/native
  bash $N/dsv4_moe/build.sh          "$V"
  bash $N/dsv41_indexer/build.sh     "$V"
  bash $N/dsv41_swa/build.sh         "$V"
  bash $N/dsv41_r2/build.sh          "$V"
  bash $N/dsv41_engram_cpu/build.sh  "$V/models/deepseek_v41/common"
  # dense_mxfp8 的产物名与目录不同，需单独拷贝
  bash $N/dsv41_dense_mxfp8/build.sh /tmp/mxfp8_so \
       --name _dsv41_dense_mxfp8 $N/dsv41_dense_mxfp8/dense_mxfp8.cu
  cp /tmp/mxfp8_so/_dsv41_dense_mxfp8.so "$V/_dsv41_dense_mxfp8.so"
  ls -l "$V"/*.so "$V"/models/deepseek_v41/common/*.so
'
#   产出（均在 /opt/assembly/engine/vllm/ 下）：
#     _dsv4_moe_C.abi3.so
#     _dsv41_indexer_C.abi3.so
#     _dsv41_dense_mxfp8.so
#     _dsv41_swa_C.abi3.so
#     _dsv41_r2_C.abi3.so
#     models/deepseek_v41/common/_dsv41_engram_cpu.so

# ── 5) 预编译字节码并固化
docker exec tep4-build /opt/venv/bin/python3 -m compileall -f -q /opt/assembly/engine/vllm
docker commit tep4-build localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4
docker rm -f tep4-build
```

编译耗时参考：单卡编译 6 个扩展约 12–18 分钟（`MAX_JOBS=20`）。

### 5.3 路线 C：只替换单一内核（调参/修 bug 时）

```bash
# 例：只重编 swa
docker run --rm --gpus all -v /media/ll/data/tep4/repo:/repo:ro \
  -e NVCC_APPEND_FLAGS=--std=c++20 -e MAX_JOBS=20 \
  localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4 \
  bash /repo/models/deepseek-v4.1-flash/native/dsv41_swa/build.sh \
       /opt/assembly/engine/vllm
# 然后在容器内拷回 + commit
```

### 5.4 torch 2.14 兼容性补丁（**必做**）

若基础镜像 torch ≥ 2.14，以下两处**不改就编不过**：

| 症状 | 处理 |
|---|---|
| `ATen.h` 报 C++20 特性缺失 | 编译时加 `NVCC_APPEND_FLAGS=--std=c++20` |
| `aoti_torch_get_current_cuda_stream` / `torch_get_current_cuda_blas_handle` 未定义 | 改 `native/dsv41_swa/torch_utils.h`：<br>用 `c10::cuda::getCurrentCUDAStream().stream()` 与 `at::cuda::getCurrentCUDABlasHandle()` |

> 原生内核以 `torch.ops.load_library` 装载（**没有 `PyInit_`**），
> 直接 `import` 会报 `PyInit` 缺失——这是正常现象，不是构建失败。

### 5.5 构建自检

```bash
docker run --rm --gpus all localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4 \
  /opt/venv/bin/python -c "
import torch, vllm
print('vllm', vllm.__version__)
print('torch', torch.__version__, torch.version.cuda)
for n in ['_dsv4_moe_C','_dsv41_indexer_C','_dsv41_swa_C','_dsv41_r2_C']:
    torch.ops.load_library('/opt/assembly/engine/vllm/%s.abi3.so' % n)
torch.ops.load_library('/opt/assembly/engine/vllm/_dsv41_dense_mxfp8.so')
torch.ops.load_library('/opt/assembly/engine/vllm/models/deepseek_v41/common/_dsv41_engram_cpu.so')
print('natives OK')
"
```

预期输出：`0.32.1rc1.dev515+ge05403fdc` / `2.14.0+cu130 13.0` / `natives OK`。

---

## 6. 启动

### 6.1 参数文件（唯一可改的地方）

`/media/ll/data/tep4/params.json`：

```json
{
  "PORT": 8000,
  "SERVED_MODEL_NAME": "DeepSeek-V4.1-Flash",
  "API_KEY": "3124",
  "MODEL_PATH": "/models/DeepSeek-V4.1-Flash-1017",
  "MAX_MODEL_LEN": 1048576,
  "MAX_SEQS": 6,
  "MAX_BATCHED": 3072,
  "DSPARK": 5,
  "KV_CACHE_GB": 2.2,
  "POWER_LIMIT": 180,
  "EXTRA_ARGS": ""
}
```

字段含义与安全范围：

| 字段 | 范围 | 说明 |
|---|---|---|
| `PORT` | 1024–65535 | 改端口要同步改客户端 Base URL |
| `SERVED_MODEL_NAME` | 字母数字 `._/-` | 客户端 `model` 字段必须一致 |
| `API_KEY` | 非空则启用鉴权 | 留空 = 不鉴权 |
| `MODEL_PATH` | 容器内绝对路径 | |
| `MAX_MODEL_LEN` | 8192–1048576 | 模型原生支持 1M |
| `MAX_SEQS` | 1–6（建议） | 受 KV 池与图捕获约束 |
| `MAX_BATCHED` | 256–8192 | 越大 prefill 越快、单步延迟越高 |
| `DSPARK` | 0–7 | 0 关闭投机；5–7 自适应 |
| `KV_CACHE_GB` | **1.0–2.2** | 超 2.2 会 OOM，见 §9.4 |
| `POWER_LIMIT` | 100–300 | 仅作展示/联动，实际由 `gpu-ctl` 设 |

### 6.2 启动脚本

`/media/ll/data/tep4/run-tep4.sh`（完整内容，可直接复制）：

```bash
#!/usr/bin/env bash
# TEP4 launcher. All user-tunable values live in params.json (page :8002 edits it).
#   DRY_RUN=1 -> print the docker command instead of running it.
set -euo pipefail
IMAGE=${IMAGE:-localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4}
NAME=dsv41-tep4
MODELS=/media/ll/data/dsv41-models
CACHE=/media/ll/data/tep4/cache
PARAMS_JSON=${PARAMS_JSON:-/media/ll/data/tep4/params.json}

eval "$(python3 - "$PARAMS_JSON" <<'PY'
import json, shlex, sys
p = json.load(open(sys.argv[1], encoding="utf-8"))
keys = ["PORT", "SERVED_MODEL_NAME", "API_KEY", "MODEL_PATH", "MAX_MODEL_LEN",
        "MAX_SEQS", "MAX_BATCHED", "DSPARK", "KV_CACHE_GB", "POWER_LIMIT", "EXTRA_ARGS"]
for k in keys:
    print("P_%s=%s" % (k, shlex.quote(str(p.get(k, "")))))
PY
)"

PORT=${P_PORT:-8000}
SERVED=${P_SERVED_MODEL_NAME:-DeepSeek-V4.1-Flash}
MODEL_PATH=${P_MODEL_PATH:-/models/DeepSeek-V4.1-Flash-1017}
MAX_LEN=${P_MAX_MODEL_LEN:-1048576}
MAX_SEQS=${P_MAX_SEQS:-6}
MAX_BATCHED=${P_MAX_BATCHED:-3072}
DSPARK=${P_DSPARK:-5}
KV_GB=${P_KV_CACHE_GB:-2.2}
API_KEY=${P_API_KEY:-}
EXTRA_ARGS=${P_EXTRA_ARGS:-}

KV_BYTES=$(python3 -c "print(int(float('$KV_GB') * 1e9))")
SPEC_JSON=$(python3 -c "import json,sys;print(json.dumps({'method':'dspark','num_speculative_tokens':int('$DSPARK'),'use_local_argmax_reduction':True,'enable_adaptive_verification':True,'adaptive_verification_decay':0.95},separators=(',',':')))")
COMP_JSON=$(python3 -c "import json;n=int('$MAX_SEQS');sizes=sorted(set(list(range(1,min(n,8)+1))+[x for x in (8,16,24,32,48,64,96,128,192) if x<=n]));print(json.dumps({'cudagraph_mode':'FULL_DECODE_ONLY','decode_cudagraph_capture_request_sizes':sizes},separators=(',',':')))")

CMD=(docker run -d --name "$NAME" --gpus all --ipc=host --network host --user 0:0
  -e CUDA_DEVICE_ORDER=PCI_BUS_ID
  -e HF_HUB_OFFLINE=1
  -e PYTHONPATH=/opt/assembly/engine
  -e VLLM_PLUGINS=dsh_vllm_logger
  -e DSH_ENGINE_PORT="$PORT"
  -e VLLM_WORKER_MULTIPROC_METHOD=spawn
  -e VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=64
  -e PYTORCH_CUDA_ALLOC_CONF=expandable_segments:False
  -e NCCL_IB_DISABLE=1
  -e NCCL_P2P_LEVEL=SYS
  -e VLLM_DSV4_MXFP4_DECODE_MAX_TOKENS=192
  -e VLLM_DSV41_OPT_PROFILE=tep4_fused
  -e VLLM_DSV41_OFFLOAD_VISION_EMBED=1
  -e VLLM_ENGINE_READY_TIMEOUT_S=3600
  -e VLLM_RPC_TIMEOUT=600000
  -e PYTHONUNBUFFERED=1
  -e TMPDIR=/root/.cache/tmp
  -v "$MODELS":/models:ro
  -v "$CACHE":/root/.cache
  -v /home/ll/dsv41-flash-cmp170hx-recipe/cache:/cache
  -v /home/ll/dsv41-flash-cmp170hx-recipe/dsh-logger-pkg/dsh_vllm_logger:/opt/venv/lib/python3.12/site-packages/dsh_vllm_logger:ro
  -v /home/ll/dsv41-flash-cmp170hx-recipe/dsh-logger-pkg/dsh_vllm_logger-0.1.0.dist-info:/opt/venv/lib/python3.12/site-packages/dsh_vllm_logger-0.1.0.dist-info:ro
  --entrypoint /opt/venv/bin/vllm
  "$IMAGE" serve "$MODEL_PATH"
  --host=0.0.0.0 --port="$PORT"
  --served-model-name="$SERVED"
  --trust-remote-code --disable-custom-all-reduce --dtype=bfloat16
  --tensor-parallel-size=4 --enable-expert-parallel --decode-context-parallel-size=1 --pipeline-parallel-size=1
  --max-model-len="$MAX_LEN" --max-num-seqs="$MAX_SEQS" --max-num-batched-tokens="$MAX_BATCHED"
  --kv-cache-dtype=auto --kv-cache-memory="$KV_BYTES"
  --prefix-cache-retention-interval=1024 --enable-prefix-caching --enable-prompt-tokens-details
  '--engram-config={"cpu_offload":true}'
  --speculative-config="$SPEC_JSON"
  --per-request-spec-decode-metrics=detailed
  --tokenizer-mode=deepseek_v41 --enable-auto-tool-choice
  '--structured-outputs-config={"backend":"auto","disable_any_whitespace":false}'
  --tool-call-parser=deepseek_v41 --reasoning-parser=deepseek_v41
  --sse-keep-alive-interval=15
  --compilation-config="$COMP_JSON")

if [ -n "$API_KEY" ]; then
  CMD+=(--api-key="$API_KEY")
fi
if [ -n "$EXTRA_ARGS" ]; then
  read -r -a _extra <<< "$EXTRA_ARGS"
  CMD+=("${_extra[@]}")
fi

if [ "${DRY_RUN:-0}" = 1 ]; then
  printf '%q ' "${CMD[@]}"
  echo
  exit 0
fi

docker rm -f "$NAME" >/dev/null 2>&1 || true
"${CMD[@]}" >/dev/null
echo "started $NAME on port $PORT (ctx=$MAX_LEN seqs=$MAX_SEQS batched=$MAX_BATCHED dspark=$DSPARK kv=${KV_GB}GB)"
```

**先干跑核对参数**（不发车）：

```bash
DRY_RUN=1 bash /media/ll/data/tep4/run-tep4.sh | tr ' ' '\n' | grep -E 'max-num-seqs|max-model-len|kv-cache-memory|compilation-config|engram'
```

### 6.3 等价的手写命令（不用脚本时）

```bash
docker run -d --name dsv41-tep4 --gpus all --ipc=host --network host --user 0:0 \
  -e CUDA_DEVICE_ORDER=PCI_BUS_ID -e HF_HUB_OFFLINE=1 \
  -e PYTHONPATH=/opt/assembly/engine -e VLLM_PLUGINS=dsh_vllm_logger \
  -e DSH_ENGINE_PORT=8000 -e VLLM_WORKER_MULTIPROC_METHOD=spawn \
  -e VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=64 \
  -e PYTORCH_CUDA_ALLOC_CONF=expandable_segments:False \
  -e NCCL_IB_DISABLE=1 -e NCCL_P2P_LEVEL=SYS \
  -e VLLM_DSV4_MXFP4_DECODE_MAX_TOKENS=192 \
  -e VLLM_DSV41_OPT_PROFILE=tep4_fused \
  -e VLLM_DSV41_OFFLOAD_VISION_EMBED=1 \
  -e VLLM_ENGINE_READY_TIMEOUT_S=3600 -e VLLM_RPC_TIMEOUT=600000 \
  -e PYTHONUNBUFFERED=1 -e TMPDIR=/root/.cache/tmp \
  -v /media/ll/data/dsv41-models:/models:ro \
  -v /media/ll/data/tep4/cache:/root/.cache \
  --entrypoint /opt/venv/bin/vllm \
  localhost/vllm-main-sm80:deepseek-v4.1-flash-tep4 \
  serve /models/DeepSeek-V4.1-Flash-1017 \
  --host=0.0.0.0 --port=8000 \
  --served-model-name=DeepSeek-V4.1-Flash \
  --trust-remote-code --disable-custom-all-reduce --dtype=bfloat16 \
  --tensor-parallel-size=4 --enable-expert-parallel \
  --decode-context-parallel-size=1 --pipeline-parallel-size=1 \
  --max-model-len=1048576 --max-num-seqs=6 --max-num-batched-tokens=3072 \
  --kv-cache-dtype=auto --kv-cache-memory=2200000000 \
  --prefix-cache-retention-interval=1024 --enable-prefix-caching \
  --enable-prompt-tokens-details \
  '--engram-config={"cpu_offload":true}' \
  '--speculative-config={"method":"dspark","num_speculative_tokens":5,"use_local_argmax_reduction":true,"enable_adaptive_verification":true,"adaptive_verification_decay":0.95}' \
  --per-request-spec-decode-metrics=detailed \
  --tokenizer-mode=deepseek_v41 --enable-auto-tool-choice \
  '--structured-outputs-config={"backend":"auto","disable_any_whitespace":false}' \
  --tool-call-parser=deepseek_v41 --reasoning-parser=deepseek_v41 \
  --sse-keep-alive-interval=15 \
  '--compilation-config={"cudagraph_mode":"FULL_DECODE_ONLY","decode_cudagraph_capture_request_sizes":[1,2,3,4,5,6]}' \
  --api-key=3124
```

### 6.4 关键参数逐条解释

| 参数 | 作用 | 为什么这么选 |
|---|---|---|
| `--tensor-parallel-size=4` | 权重四卡切分 | 单卡放不下 476 GB 模型 |
| `--enable-expert-parallel` | MoE 专家按 EP4 分布 | 384 专家均摊到 4 卡 |
| `--disable-custom-all-reduce` | 禁用自研 all-reduce | CMP 卡 + 该拓扑下不稳 |
| `--kv-cache-memory=2200000000` | KV 池显存**字节数** | 见 §3.3 红线 |
| `--max-num-seqs=6` | 并发上限 | 1M 上下文下 KV 只够约 2 路满长，6 路短请求是平衡点 |
| `--max-num-batched-tokens=3072` | 单步 token 上限 | 与 DSpark K=5 匹配 |
| `--speculative-config`（dspark K=5） | 投机解码 | 实测每步接受 5.88 token，吞吐翻倍主因 |
| `--enable-adaptive-verification` | 按负载自适应验证 | 高并发时降 K，防拖慢 |
| `--engram-config={"cpu_offload":true}` | Engram 表放 CPU | 显存不够；访存由 CPU 侧承担 |
| `--compilation-config` | CUDA Graph | **必须用 `decode_cudagraph_capture_request_sizes`**，见 §9.3 |
| `--sse-keep-alive-interval=15` | 流式保活 | 长思考时防网关断开 |

### 6.5 环境变量解释

| 变量 | 作用 |
|---|---|
| `PYTHONPATH=/opt/assembly/engine` | 让 `vllm` 走覆盖后的源码 |
| `VLLM_PLUGINS=dsh_vllm_logger` | **必须显式点名**；设为空串会禁用全部 entry-point 插件 |
| `VLLM_WORKER_MULTIPROC_METHOD=spawn` | 四卡 worker 隔离，避免 fork 继承 CUDA 上下文 |
| `VLLM_DSV41_OPT_PROFILE=tep4_fused` | 启用 TEP4 融合内核档 |
| `VLLM_DSV4_MXFP4_DECODE_MAX_TOKENS=192` | MXFP4 解码分块 |
| `VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=64` | 稀疏索引器显存上限 |
| `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:False` | 关可扩展段，减少长上下文碎片 |
| `NCCL_P2P_LEVEL=SYS` | 四卡全互联走 P2P |
| `VLLM_ENGINE_READY_TIMEOUT_S=3600` | 冷启动约 10 分钟，超时放宽 |

---

## 7. 验证清单

### 7.1 就绪判据

```bash
# 1) 容器在跑
docker ps --format '{{.Names}}\t{{.Status}}' | grep dsv41-tep4

# 2) 健康检查（注意：必须带 Key）
curl -s -o /dev/null -w '%{http_code}\n' \
  -H 'Authorization: Bearer 3124' http://127.0.0.1:8000/health      # 200

# 3) 模型信息
curl -s -H 'Authorization: Bearer 3124' http://127.0.0.1:8000/v1/models
#   {"data":[{"id":"DeepSeek-V4.1-Flash","max_model_len":1048576,...}]}

# 4) 真实参数（读容器内进程 cmdline，是唯一真值）
docker exec dsv41-tep4 sh -c "ps -eo args | grep 'vllm serve' | grep -v grep" \
  | tr ' ' '\n' | grep -E 'max-num-seqs|max-model-len|kv-cache-memory|api-key'
```

### 7.2 KV 池与运行指标

```bash
curl -s http://127.0.0.1:8000/metrics | grep -E \
  'kv_cache_size_tokens|num_gpu_blocks|num_requests_running|num_preemptions_total'
```

预期：`kv_cache_size_tokens` ≈ **2,014,502**（KV 2.2 GB 时）。

### 7.3 冒烟推理

```bash
curl -s http://127.0.0.1:8000/v1/chat/completions \
  -H 'Authorization: Bearer 3124' -H 'Content-Type: application/json' \
  -d '{"model":"DeepSeek-V4.1-Flash","messages":[{"role":"user","content":"用一句话说明你是什么模型"}],"max_tokens":64}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["choices"][0]["message"]["content"])'
```

### 7.4 客户端接入（OpenAI SDK）

服务对 OpenAI 协议兼容，直接把 `base_url` 指过来即可：

```python
from openai import OpenAI

client = OpenAI(base_url="http://192.168.1.127:8000/v1", api_key="3124")

resp = client.chat.completions.create(
    model="DeepSeek-V4.1-Flash",
    messages=[{"role": "user", "content": "介绍一下你自己"}],
    max_tokens=512,
    stream=True,
)
for chunk in resp:
    d = chunk.choices[0].delta
    if getattr(d, "content", None):
        print(d.content, end="", flush=True)
```

注意三点：

- `model` 必须是 `DeepSeek-V4.1-Flash`（等于 `--served-model-name`）；
- `max_tokens` 与 prompt 之和不得超过 `--max-model-len`；
- 该服务支持 tool calling 与结构化输出，`tool-call-parser=deepseek_v41`。

### 7.5 性能基准（仓库自带 `bench.mjs`）

```bash
export VLLM_API_KEY=3124 VLLM_BASE_URL=http://127.0.0.1:8000
node /media/ll/data/tep4/bench.mjs --mode counting --concurrency 1,2,4,6 --max-tokens 500
node /media/ll/data/tep4/bench.mjs --mode code     --concurrency 1,4,6   --max-tokens 500
node /media/ll/data/tep4/bench.mjs --mode prose    --concurrency 1,4,6   --max-tokens 500
node /media/ll/data/tep4/bench.mjs --mode prefill  --input-tokens 32768 --concurrency 1
```

字段口径：
`per_request_tok_s` = 单路 decode 速度；`full_batch_tok_s` = 整批聚合速度；
`output_tok_s` = 含首 token 的端到端速度；`accepted_tokens_per_step` = DSpark 每步接受数。

---

## 8. 性能基线 `[实测]`

环境：4×CMP 170HX，Gen3×16，`bench.mjs`，输出 500 token，无前缀缓存命中。

### 8.1 180 W 定档（当前生产配置）

**测试时引擎空闲（`num_requests_running = 0`）**。

| 负载 | 并发 | 单路 tok/s | 整批 tok/s | TTFT |
|---|---|---|---|---|
| counting | 1 | 531.5 | 531.5 | 0.19 s |
| counting | 4 | 336.2 | **1,388** | 0.35 s |
| counting | 6 | 274.4 | **1,670** | 0.43 s |
| 6×1000 token 持续输出 | 6 | 273.1 | 1,670 | 0.66 s |
| 6×32K prefill | 6 | — | **6,632**（prefill 速率） | 16.1 s |

> ⚠️ **测速必须独占引擎**。同一台机器上若有其它客户端（包括正在对话的
> AI 会话本身）在发请求，并发测试会被抢占污染：本机实测污染时
> c2 可从 916 tok/s 掉到 11.7 tok/s。测前先确认
> `curl /metrics | grep num_requests_running` 为 0。

### 8.2 250 W 参照（对比用，非当前配置）

| 负载 | c1 | c2 | c4 | c6 | c8 | c16 | c32 |
|---|---|---|---|---|---|---|---|
| counting | 546.3 | 916.2 | 1,487.6 | — | 2,084.4 | 2,259.7 | 2,741.1 |
| code | 493.6 | 779.7 | 1,169.5 | — | 1,781.1 | 2,004.8 | 2,457.7 |
| prose | 211.6 | 358.4 | 541.4 | — | 804.7 | 1,056.8 | 1,240.1 |

### 8.3 预填充（单路，250 W）

| 输入 | prefill tok/s | TTFT |
|---|---|---|
| 8 K | 2,634 | 2.56 s |
| 32 K | 7,298 | 3.68 s |
| 64 K | 7,795 | 6.89 s |
| 128 K | 7,850 | 13.67 s |

### 8.4 与上游项目 README 的对齐度

以对方 250 W 参考值为 100%：

| 场景 | 本机 | 占参考 |
|---|---|---|
| counting c1 | 546.3 | 96.2% |
| counting c4 | 1,487.6 | 100.5% |
| counting c8 | 2,084.4 | 99.5% |
| counting c16 | 2,259.7 | 85.2% |
| code c1 | 493.6 | 100.4% |
| prose c1 | 211.6 | 99.8% |
| prefill 64K | 7,795 | 78.6% |

结论：单路与 4 路吞吐与参考基本持平，**瓶颈在 decode 阶段**；
高并发（c16/c32）偏低属调度与图捕获档位差异，非硬件问题。

---

## 9. 已知坑与规避（**复现时必须逐条核对**）

按踩坑频率排序。每一条都是本机真实发生过的故障。

### 9.1 JSON 参数被 shell 撑开 → `Invalid JSON`

**症状**

```
vllm serve: error: argument --engram-config: 1 validation error for EngramConfig
  Invalid JSON: key must be a string at line 1 column 2
  [type=json_invalid, input_value='{cpu_offload:true}', input_type=str]
```

**根因**：bash 对未加引号的 `{...}` 做花括号展开，双引号被吃掉。

**修法**：所有 JSON 类参数**加单引号**：

```bash
'--engram-config={"cpu_offload":true}'
'--structured-outputs-config={"backend":"auto","disable_any_whitespace":false}'
```

用 `DRY_RUN=1` 干跑检查时，正确形态是 `{\"cpu_offload\":true}`（保留转义）。

### 9.2 `VLLM_PLUGINS=` 置空 → 插件全灭

**症状**：`AttributeError: 'GraphMemWorker' object has no attribute 'use_v2_model_runner'`
（镜像自带的 `vllm_sm80` entry-point 插件与本栈不兼容）

**修法**：显式点名，不要留空：

```bash
-e VLLM_PLUGINS=dsh_vllm_logger
```

空串会被解析成 `[""]`（只允许名字为空的插件），结果**所有**插件都不装载。

### 9.3 CUDA Graph 尺寸的两个坑（最隐蔽）

**坑 A：与旧参数互斥**

```
Value error, The deprecated cudagraph_capture_sizes and max_cudagraph_capture_size
cannot be combined with the prefill and decode CUDA graph capture sizes;
set only the latter.
```

→ `max_cudagraph_capture_size` 与 `decode_cudagraph_capture_request_sizes`
**不能同时出现**，只能用后者。

**坑 B：默认尺寸缺档，高并发掉进 eager**

`--max-num-seqs=6` 时，vLLM 默认把 decode 图捕获为 `[1, 2, 4]`，日志会提示：

```
Dropping [8, 16, 32] from decode_cudagraph_capture_request_sizes: outside [1, 6].
```

第 5、6 路拿不到图，退化为 eager 执行，**单步从 16 ms 掉到 179 ms**，
整批吞吐从 1771 tok/s 暴跌到 200 tok/s（约 1/9）。

**修法**：按并发数显式生成完整档位（`run-tep4.sh` 已内置）：

```bash
'--compilation-config={"cudagraph_mode":"FULL_DECODE_ONLY",
 "decode_cudagraph_capture_request_sizes":[1,2,3,4,5,6]}'
```

**验证**：改前/后分别跑 `--concurrency 5` 与 `6`，吞吐应相差在 15% 以内。

### 9.4 KV 池开太大 → 多并发 OOM（本机真实崩溃）

**症状**

```
torch.OutOfMemoryError: CUDA out of memory.
Tried to allocate 150.00 MiB. GPU 0 has a total capacity of 79.30 GiB
of which 114.06 MiB is free. This process has 79.08 GiB memory in use.
...
vllm.v1.engine.exceptions.EngineDeadError
```

随后四卡报 `Xid 31 / MMU Fault`（**这是 OOM 的连带，不是根因**），容器退出。

**根因**：KV 被设成 4.2 GB/卡（池 3,845,995 tokens）。
权重+图/激活约 74.9 GB，加 KV 4.2 GB 后单卡占用 **79.08 GiB**，
只剩 114 MiB 余量，多并发时一次 150 MiB 临时分配即失败。

**修法**：

```bash
# 改回 2.2 GB 后重启
curl -s -X POST http://127.0.0.1:8002/api/tep4 \
  -H 'Content-Type: application/json' -H 'X-Admin-Key: 3124' \
  -d '{"action":"save","values":{"KV_CACHE_GB":2.2}}'
bash /media/ll/data/tep4/run-tep4.sh
```

**红线**：`KV_CACHE_GB ≤ 2.2`。若要更大 KV，必须同时降
`MAX_MODEL_LEN`（如 512K）或降并发。

### 9.5 开机功耗被打回 250 W

**症状**：手动设了 180 W，重启后 `nvidia-smi` 显示 250 W。
`journalctl -u gpu-power-limit.service` 却显示"已设置功耗上限 180W"。

**根因**：开机时该服务在 09:31:10 就执行，而 GPU 直到 09:32:07 才初始化完，
**后初始化的卡会重置回默认 250 W**。

**修法**：加开机顺序修正（§3.2 的 `pl-boot-order.conf`），
等四卡全部出现后再设。

### 9.6 开机少一张卡（GSP Booter 0x31）

**症状**：`nvidia-smi -L` 只有 3 张卡，启动时报

```
Value error, World size (4) is larger than the number of available GPUs (3)
```

dmesg 中可见：

```
NVRM: GPU0 s_executeBooterUcode_TU102: Booter failed with non-zero error code: 0x31
```

**修法（不必断电）**：PCI 移除 + 重新枚举

```bash
# 找到缺的卡（无 driver 绑定或 NVML 缺失的那个 BDF）
for b in 07 0a 0e 0f; do printf '%s: ' $b; \
  readlink -f /sys/bus/pci/devices/0000:$b:00.0/driver 2>/dev/null | xargs -r basename || echo MISSING; done

# 用仓库脚本恢复（会等待 4 卡全部回来）
bash /media/ll/data/tep4/recover-gpu.sh 0000:0e:00.0
```

若两次 PCI rescan 仍不回来，才需要**完全断电冷启动**（warm reboot 无效）。

### 9.7 旧容器抢占显卡

recipe 栈的 `dsv41-flash` 容器常带 `restart=unless-stopped`，
开机会自动拉起并占满四卡，导致 TEP4 报 GPU 数不足。

```bash
docker update --restart no dsv41-flash
docker rm -f dsv41-flash
```

### 9.8 MCE 硬件报错导致整机重启

**症状**：`dmesg` 出现多条 `mce: [Hardware Error]: Machine check events logged`，
随后整机失联重启（本机 11-25 09:29 发生过）。

**排查**

```bash
sudo ras-mc-ctl --summary     # 内存是否报错
sudo ras-mc-ctl --errors | head -30
```

本机实测：`No Memory errors`，但 PCIe AER 大量集中在 `0000:00:03.0`
（`Completion Timeout` / `Receiver Error`）。

**建议**：检查四卡转接线/延长线是否松动、插槽供电、电源余量；
PCIe 链路异常会以 MCE 形式拖垮整机。

### 9.9 其它环境陷阱

| 现象 | 原因 | 处理 |
|---|---|---|
| `docker: unknown flag --gpus` | 未装 nvidia-container-toolkit | 装 toolkit 后重启 docker |
| 容器内读不到模型 | 挂载路径写错 | `-v /media/ll/data/dsv41-models:/models:ro` |
| 客户端 401 | 未带 Key | `/v1/models`、`/health` 也需要 `Authorization: Bearer 3124` |
| 客户端 404 model not found | `model` 字段与 `--served-model-name` 不一致 | 用 `DeepSeek-V4.1-Flash` |
| 冷启动超时 | 默认超时太短 | `VLLM_ENGINE_READY_TIMEOUT_S=3600` |

---

## 10. 日常运维

### 10.1 脚本清单

| 脚本 | 用途 |
|---|---|
| `run-tep4.sh` | 启动（支持 `DRY_RUN=1` 干跑） |
| `status.sh` | 一键状态（容器/健康/GPU/内存/日志尾） |
| `swap.sh` | 从旧栈切到 TEP4（含健康等待、失败自动回滚、基准冒烟） |
| `rollback.sh` | 回滚到旧 recipe 栈 |
| `recover-gpu.sh` | 掉卡恢复（PCI remove + rescan） |
| `bench.mjs` | 基准测试（counting / code / prose / prefill） |

> 脚本内 `rollback.sh` 的 recipe 路径 `/home/ll/dsv41-flash-cmp170hx-recipe`
> 是本机既有部署的路径，移植到新机器时按实际位置改；
> 若新机器没有旧栈，`rollback.sh` 不需要也不应执行。

### 10.2 停止与重启

```bash
# 停止
docker stop -t 120 dsv41-tep4

# 重启（等价于停止 + 启动，冷启约 10 分钟）
docker rm -f dsv41-tep4 && bash /media/ll/data/tep4/run-tep4.sh
```

> ⚠️ 若引擎同时是你的对话后端，重启会**中断正在进行的会话**。
> 建议先把验证脚本挂到后台跑，再重启。

### 10.3 回滚到旧 EXL3 栈

```bash
bash /media/ll/data/tep4/rollback.sh
# 行为：删 TEP4 容器 → 若 dsv41-flash 容器存在则 start，否则 ./start.sh start 重建
```

### 10.4 开机自启（可选）

当前 `dsv41-tep4` 为 `restart=no`，开机会**不会**自动拉起。
需要自启时建议写成"等条件满足再起"的服务，而不是简单 `--restart`：

```ini
# /etc/systemd/system/dsv41-tep4.service
[Unit]
Description=DeepSeek-V4.1-Flash TEP4 engine
After=docker.service network-online.target gpu-power-limit.service cmp-gpu-rescue.service
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStartPre=/bin/sh -c 'for i in $(seq 1 60); do [ "$(nvidia-smi -L 2>/dev/null | wc -l)" -ge 4 ] && exit 0; sleep 5; done; exit 1'
ExecStart=/bin/bash /media/ll/data/tep4/run-tep4.sh
ExecStop=/usr/bin/docker stop -t 120 dsv41-tep4
TimeoutStartSec=120

[Install]
WantedBy=multi-user.target
```

### 10.5 日志与现场保留

```bash
# 引擎日志
docker logs --tail 200 dsv41-tep4
# 崩溃现场（示例）
docker logs dsv41-tep4 > /media/ll/data/tep4/crash-$(date +%Y%m%d-%H%M).log 2>&1
```

---

## 11. 附录

### 11.1 文件清单（目标机）

```text
/media/ll/data/tep4/
├── params.json              # 运行参数（唯一可改）
├── run-tep4.sh              # 启动脚本
├── swap.sh / rollback.sh / status.sh / recover-gpu.sh
├── bench.mjs                # 基准测试
├── cache/                   # 容器 /root/.cache 挂载点（编译缓存，建议保留）
├── repo/                    # 上游仓库（native 源码 + 补丁）
├── vllm-src/                # 覆盖用的 vllm Python 源码
└── *.log / *.jsonl          # 部署与基准现场
```

### 11.2 版本指纹（核对用）

| 组件 | 版本 / 哈希 |
|---|---|
| 引擎 | `0.32.1rc1.dev515+ge05403fdc` |
| torch | `2.14.0+cu130`（CUDA UMD 13.4） |
| 基础镜像 | `dsv41-flash:1.0.2` = `sha256:e207e32be0be…` |
| TEP4 镜像 | `sha256:fefdcd01aee7b6e5c17e2c92bf0b0e9338ff3e448db1b39a0fe324e542da6755` |
| 上游 vLLM | `0e3c8dbdae9d55149b0fba4e6c1014b4b08c9c73` |
| 优化分支 | `canoziia/vllm-cmp170hx` @ `5470fe0735fa7719fb92819b4c9b4d136e331794` |
| 驱动 | `615.71.09` |
| 模型 | `DeepSeek-V4.1-Flash-1017`（476 GiB，48 shards） |

### 11.3 最小复现核对表

复现完成后逐项打勾：

- [ ] `nvidia-smi -L` 显示 4 张 CMP 170HX，各 81,920 MiB
- [ ] 四卡 `power.limit = 180 W`，且 `systemctl is-enabled gpu-power-limit` = enabled
- [ ] 镜像 `sha256` 与 §11.2 一致，或 6 个 `.so` 齐全
- [ ] `params.json` 中 `KV_CACHE_GB ≤ 2.2`
- [ ] `/health` 返回 200（带 Key）
- [ ] `/v1/models` 返回 `DeepSeek-V4.1-Flash`，`max_model_len = 1048576`
- [ ] `kv_cache_size_tokens` ≈ 2,014,502
- [ ] 容器内 cmdline 含 `--max-num-seqs=6` 与 `decode_cudagraph_capture_request_sizes:[1,2,3,4,5,6]`
- [ ] counting c1 ≥ 500 tok/s，c6 ≥ 1,500 tok/s
- [ ] prefill 32K ≥ 6,000 tok/s

### 11.4 相关文档

| 文档 | 内容 |
|---|---|
| `docs/TEP4-deploy-20261124.md` | 本次部署全过程记录（含构建日志） |
| `docs/TEP4-验收报告-20261124.md` | 验收项与结论 |
| `docs/TEP4-250W-对照与可移植性评估-20261124.md` | 与上游项目的逐项对照 |
| `docs/DEPLOY-127-20260919.md` | GPU 解锁与驱动层 |
| `docs/PITFALLS.md` | 本项目累计踩坑库 |

---

*文档基线：2026-11-25 10:00，引擎 `dsv41-tep4` 运行中（6 并发 / 1M / KV 2.2 GB / 180 W）。*
