#!/usr/bin/env bash
# =============================================================================
# DeepSeek-V4.1-Flash 4 卡 CPU/GPU 混合推理（PP4 6,6,6,22 · 显存+内存+NVMe 三级）
#
# 综合三份材料：
#   A 344303947/dsv41-flash-pp5-170hx      —— SM80 适配 / dspark / 1M 上下文 / Engram 放哪
#   B buliaoyin/vllm-backport              —— cpu_moe（IK MXFP4 内核）+ Engram-SSD 后端
#     （本机 /media/ll/data/vllm-backport 已是该分支，libdsv41_{ik,cuda}.so 已编译）
#   C aiultrayang/deepseek-v41-flash-cmp170hx —— 4 卡 PP4 混合推理的实战参数与踩坑
#
# 与作者机器（4×64GB / 48C·96T EPYC / Optane）的差异及本脚本取值：
#   显存 4×80GiB=320GiB（作者 256GiB）→ 专家 GPU 缓存更宽，CPU 回退更少
#   CPU  E5-2696 v4 22 物理核 / 4 通道 DDR4-1866 → cpu_threads [20,10]（作者 [48,24]）
#   内存 251GiB（作者 251GiB）→ Engram 必须走 SSD（ram 模式需 ~344GiB）
#   Engram 盘 = 普通 NVMe（作者傲腾）→ 随机读延迟更高，decode 长尾需实测
#
# 资源预算（本机口径）：
#   显存 每 rank 权重 6×7.4≈44.4GB（rank3 22 层但 20 层专家在主机），util 0.97
#        余下 ~30-40GB/卡给专家缓存 + KV + workspace
#   主机 20 层 × 384 专家 ≈137GiB（CPU 专家）+ host_cache 12GiB
#        + reserve 64GiB + 进程开销 ≈ 220GiB → 需要 MemAvailable ≥ ~220GiB
#        （即必须先停掉线上 dsv41-flash 容器，它占 ~206GiB）
#   磁盘 Engram 表 = 模型目录内 model-00047/00048 两个 ~94.4GiB 分片，O_DIRECT 直读，
#        不复制、不占 page cache
#
# 用法: ./start_vllm_v41_pp4_hybrid.sh [选项]
#   --check            只做预检（不启动）
#   --dry-run          预检 + 打印完整命令行（GPU 忙/内存不足只告警）
#   --stop             停掉本端口的实例 + EngineCore/Worker + 残留 MPS
#   --bg               后台运行（默认前台 tee 日志）
#   --port P           API 端口（默认 18050）
#   --layers L         层切分（默认 6,6,6,22；80GiB 卡可试 7,6,6,21，需实测）
#   --cpu-threads L    CPU 线程 [prefill,decode]（默认 20,10）
#   --maxlen N         上下文（默认 524288）
#   --kv-tokens N      KV 预算 token 数（默认 524288）
#   --max-seqs N       并发上限（默认 8）
#   --max-batched N    每步 token 上限（默认 4096）
#   --host-cache N     主存 Engram/专家 LRU GiB（默认 12，0-64）
#   --engram-cache N   GPU 侧 Engram 行缓存 GiB（默认 8）
#   --engram-storage S ssd（默认）| ram（需 ~344GiB 内存，本机不可用）
#   --force-ram        确实要用 ram 模式时再加（绕过内存门槛检查）
#   --min-mem N        预检要求的 MemAvailable GiB（默认 220）
#   --reserve N        DSV41_HOST_RESERVE_GIB（默认 64，引擎内校验用）
#   --gpus LIST        默认 0,1,2,3
#   --no-drop-cache    跳过启动前 page cache 清理
#   --warmup N         就绪后预热请求数（默认 8；PP4+DSpark 首轮乱码必须预热）
#   --plain            关闭 DSpark 投机解码
#   --piecewise        cudagraph 用 PIECEWISE（跳过 full-graph 专家缓存校准；该校准当前会崩）
#   --eager            完全关 cudagraph（最稳最慢）
#   --bg / --force     后台 / 无视忙碌告警（默认绝不杀别人的进程）
# 日志: ~/logs/vllm_v41_hybrid_*.log
# 地址: http://127.0.0.1:$PORT/v1
# =============================================================================
set -euo pipefail

VLLM_VENV="${VLLM_VENV:-/media/ll/data/ds41-venv}"
VLLM_ROOT="${VLLM_ROOT:-/media/ll/data/vllm-backport}"
MODEL_DIR="${MODEL_DIR:-/media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017}"
LOG_DIR="${LOG_DIR:-$HOME/logs}"
SUDO_PW_FILE="${SUDO_PW_FILE:-$HOME/.console-sudo}"
RECIPE_DIR="${RECIPE_DIR:-/home/ll/dsv41-flash-cmp170hx-recipe}"

PORT=18050
GPUS="0,1,2,3"
LAYERS="6,6,6,22"
CPU_THREADS="20,10"
MAXLEN=524288
KV_TOKENS=524288
MAX_SEQS=8
MAX_BATCHED=4096
HOST_CACHE=12
ENGRAM_CACHE=8
ENGRAM_STORAGE=ssd
MIN_MEM_GIB=220
RESERVE_GIB=64
WARMUP=8
DSPARK=1
SPEC_TOKENS=3
PIECEWISE=0
EAGER=0
FG=1
FORCE=0
MODE=start
DROP_CACHE=1
FORCE_RAM=0
CHAT_KWARGS='{"reasoning_effort":50}'

while [ $# -gt 0 ]; do
  case "$1" in
    --check)        MODE=check; shift ;;
    --dry-run)      MODE=dry; shift ;;
    --stop)         MODE=stop; shift ;;
    --port)         PORT="$2"; shift 2 ;;
    --layers)       LAYERS="$2"; shift 2 ;;
    --cpu-threads)  CPU_THREADS="$2"; shift 2 ;;
    --maxlen)       MAXLEN="$2"; shift 2 ;;
    --kv-tokens)    KV_TOKENS="$2"; shift 2 ;;
    --max-seqs)     MAX_SEQS="$2"; shift 2 ;;
    --max-batched)  MAX_BATCHED="$2"; shift 2 ;;
    --host-cache)   HOST_CACHE="$2"; shift 2 ;;
    --engram-cache) ENGRAM_CACHE="$2"; shift 2 ;;
    --engram-storage) ENGRAM_STORAGE="$2"; shift 2 ;;
    --force-ram)    FORCE_RAM=1; shift ;;
    --min-mem)      MIN_MEM_GIB="$2"; shift 2 ;;
    --reserve)      RESERVE_GIB="$2"; shift 2 ;;
    --gpus)         GPUS="$2"; shift 2 ;;
    --warmup)       WARMUP="$2"; shift 2 ;;
    --spec-tokens)  SPEC_TOKENS="$2"; shift 2 ;;
    --chat-kwargs)  CHAT_KWARGS="$2"; shift 2 ;;
    --plain)        DSPARK=0; shift ;;
    --piecewise)    PIECEWISE=1; shift ;;
    --eager)        EAGER=1; shift ;;
    --no-drop-cache) DROP_CACHE=0; shift ;;
    --bg)           FG=0; shift ;;
    --force)        FORCE=1; shift ;;
    -h|--help|-help) sed -n '2,/^set -euo pipefail/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done

log() { echo -e "$(date '+%F %T') [INFO]  $*"; }
warn() { echo -e "$(date '+%F %T') [WARN]  $*" >&2; }
die() { echo -e "$(date '+%F %T') [ERROR] $*" >&2; exit 1; }

_sudo() {
  if sudo -n true 2>/dev/null; then sudo "$@"; return $?; fi
  if [ -r "$SUDO_PW_FILE" ]; then sudo -S -p '' "$@" < "$SUDO_PW_FILE"; return $?; fi
  return 1
}

PY="$VLLM_VENV/bin/python"
VLLM_BIN="$VLLM_VENV/bin/vllm"

# --stop 必须在资源预检之前处理（否则显存/内存被自家实例占着会先报错退出）
if [ "$MODE" = "stop" ]; then
  pkill -f "vllm.entrypoints.*--port ${PORT}" 2>/dev/null || true
  pkill -f "VLLM::EngineCore" 2>/dev/null || true
  pkill -f "VLLM::Worker_PP" 2>/dev/null || true
  sleep 4
  pkill -9 -f "VLLM::EngineCore" 2>/dev/null || true
  pkill -9 -f "VLLM::Worker_PP" 2>/dev/null || true
  pkill -u "$(id -u)" -f nvidia-cuda-mps-server 2>/dev/null || true
  rm -rf /tmp/dsv41-mps-* 2>/dev/null || true
  log "已停止端口 ${PORT} 的实例（含 EngineCore/Worker_PP/MPS 残留）"
  exit 0
fi

# ---- 0. 分层/线程参数校验 ------------------------------------------------------
IFS=',' read -ra _L <<< "$LAYERS"
[ "${#_L[@]}" -eq 4 ] || die "--layers 需要 4 段，当前 '$LAYERS'"
_sum=0; for _n in "${_L[@]}"; do _sum=$((_sum + _n)); done
[ "$_sum" -eq 40 ] || die "层数总和 $_sum != 40（$LAYERS）"
_pre=$(( _L[0] + _L[1] + _L[2] ))
[ "$_pre" -le 19 ] || die "前三段合计 $_pre > 19：引擎要求层 19-39 全在末段（hybrid.py 硬校验）"
[ "${_L[3]}" -ge 21 ] || die "末段 ${_L[3]} < 21：层级 19-39 必须在末段"
IFS=',' read -ra _T <<< "$CPU_THREADS"
[ "${#_T[@]}" -eq 2 ] || die "--cpu-threads 需要 [prefill,decode] 两个值"
_nproc=$(nproc)
[ "${_T[0]}" -le "$_nproc" ] || warn "prefill 线程 ${_T[0]} > 物理核 $_nproc，会超订"

if [ "$ENGRAM_STORAGE" = "ram" ] && [ "$FORCE_RAM" != "1" ]; then
  die "Engram ram 模式需 ~344GiB 主机内存，本机 251GiB 不够（作者机器也不行）；确需请加 --force-ram"
fi

# ---- 1. 环境与产物预检 ---------------------------------------------------------
[ -x "$PY" ] || die "找不到 venv python: $PY"
[ -x "$VLLM_BIN" ] || die "找不到 vllm CLI: $VLLM_BIN"
[ -f "$VLLM_ROOT/vllm/models/deepseek_v4_1/cpu_moe.py" ] || die "$VLLM_ROOT 不是 CPU 混合分支（缺 cpu_moe.py）"
[ -f "$VLLM_ROOT/vllm/libdsv41_ik.so" ] || die "缺 libdsv41_ik.so（原生 IK MXFP4 内核未编译）"
[ -f "$VLLM_ROOT/vllm/libdsv41_cuda.so" ] || die "缺 libdsv41_cuda.so"

[ -d "$MODEL_DIR" ] || die "模型目录不存在: $MODEL_DIR"
_cfg="$MODEL_DIR/config.json"
[ -r "$_cfg" ] || die "缺 config.json: $_cfg"
"$PY" - "$_cfg" <<'PY' || die "模型形态不对：需要原版 40 层 / MXFP4 专家 / FP8 dense"
import json, sys
c = json.load(open(sys.argv[1]))
t = c.get("text_config", c)
q = c.get("quantization_config") or {}
layers, exp = t.get("num_hidden_layers"), q.get("expert_dtype")
print(f"model check: layers={layers} expert_dtype={exp} -> {'OK' if (layers == 40 and exp == 'fp4') else 'MISMATCH'}")
sys.exit(0 if (layers == 40 and exp == "fp4") else 1)
PY
_n_shard=$(ls "$MODEL_DIR"/*.safetensors 2>/dev/null | wc -l)
[ "$_n_shard" -ge 40 ] || warn "safetensors 只有 $_n_shard 个（原版应为 48 个）"

# Engram 表 = 末两个分片；SSD 模式靠 O_DIRECT 直读，必须存在且够大
if [ "$ENGRAM_STORAGE" = "ssd" ]; then
  for _f in model-00047-of-00048.safetensors model-00048-of-00048.safetensors; do
    _p="$MODEL_DIR/$_f"
    [ -f "$_p" ] || die "Engram SSD 模式缺分片: $_p"
    _sz=$(stat -c %s "$_p" 2>/dev/null || echo 0)
    [ "$_sz" -gt 80000000000 ] || warn "$_f 只有 $((_sz/1024/1024/1024))GiB，作者环境是 ~94.4GiB"
  done
  log "Engram 存储 = SSD（O_DIRECT 直读），GPU 行缓存 ${ENGRAM_CACHE}GiB"
else
  log "Engram 存储 = RAM（需 ~344GiB 余量）"
fi

# 原生库可加载 + 混合分支在 import 层面可用
"$PY" -B - <<'PY' || die "venv 里 import 不到混合分支的 vllm（检查 ds41-venv 的 editable 映射）"
import vllm
from vllm.models.deepseek_v4_1 import cpu_moe, hybrid
print("vllm", vllm.__version__, "->", vllm.__file__)
print("cpu_moe/hybrid import OK")
PY

# ---- 2. GPU 与内存预检 ---------------------------------------------------------
MEM_AVAIL_GIB=$(awk '/^MemAvailable:/ {printf "%d", $2/1048576}' /proc/meminfo)
log "MemAvailable = ${MEM_AVAIL_GIB}GiB（要求 ≥ ${MIN_MEM_GIB}GiB；引擎内另留 ${RESERVE_GIB}GiB reserve）"
BUSY=""
for g in ${GPUS//,/ }; do
  used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i "$g" 2>/dev/null || echo 0)
  [ -n "$used" ] && [ "$used" -gt 4096 ] && BUSY="$BUSY $g(${used}MiB)"
done

if [ "$MODE" != "dry" ]; then
  [ "$MEM_AVAIL_GIB" -ge "$MIN_MEM_GIB" ] || die "内存不足：MemAvailable ${MEM_AVAIL_GIB}GiB < ${MIN_MEM_GIB}GiB。先停线上容器：cd $RECIPE_DIR && ./start.sh stop（容器占 ~206GiB），必要时 drop_caches"
  if [ -n "$BUSY" ]; then
    if [ "$FORCE" = "1" ]; then warn "GPU 仍被占用:${BUSY}（--force 继续）"
    else die "GPU 被占用:${BUSY}。先停线上容器：cd $RECIPE_DIR && ./start.sh stop"; fi
  fi
else
  [ "$MEM_AVAIL_GIB" -ge "$MIN_MEM_GIB" ] || warn "[dry-run] 内存不足: ${MEM_AVAIL_GIB} < ${MIN_MEM_GIB}GiB（实际启动前须停容器）"
  [ -n "$BUSY" ] && warn "[dry-run] GPU 被占用:${BUSY}（实际启动前须停容器）"
fi

# ---- 3. 停止模式 ---------------------------------------------------------------
stop_instance() {
  log "停止端口 ${PORT} 的实例……"
  pkill -f "vllm.entrypoints.*--port ${PORT}" 2>/dev/null || true
  pkill -f "VLLM::EngineCore" 2>/dev/null || true
  pkill -f "VLLM::Worker_PP" 2>/dev/null || true
  sleep 3
  pkill -9 -f "VLLM::EngineCore" 2>/dev/null || true
  pkill -9 -f "VLLM::Worker_PP" 2>/dev/null || true
  # MPS：每轮 PP4 启动会派生 nvidia-cuda-mps-server，旧实例不退出会吃 1~1.5GB
  pkill -u "$(id -u)" -f nvidia-cuda-mps-server 2>/dev/null || true
  rm -rf /tmp/dsv41-mps-* 2>/dev/null || true
  log "已停止（含 EngineCore/Worker_PP/MPS 残留）"
}
if [ "$MODE" = "stop" ]; then stop_instance; exit 0; fi

# ---- 4. page cache 清理 --------------------------------------------------------
if [ "$DROP_CACHE" = "1" ] && [ "$MODE" = "start" ]; then
  if _sudo sh -c 'echo 1 > /proc/sys/vm/drop_caches' 2>/dev/null; then
    log "已清理 page cache"
  else
    warn "跳过 page cache 清理（sudo 不可用；可用 --no-drop-cache 静默）"
  fi
fi

# ---- 5. 环境变量 ---------------------------------------------------------------
export CUDA_DEVICE_ORDER=PCI_BUS_ID
export CUDA_VISIBLE_DEVICES="$GPUS"
export CUDA_DEVICE_MAX_CONNECTIONS=16
export VLLM_WORKER_MULTIPROC_METHOD=spawn
# P2P：本机 2026-11-23 实测 cuMemcpyPeer 13.4GB/s + 数据校验 PASS，走 P2P
export NCCL_P2P_LEVEL=SYS
export NCCL_PROTO=Simple
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=128
export DSV41_CPU_START_LAYER=20          # 层 20-39 的 routed experts 走 CPU
export DSV41_HOST_RESERVE_GIB="$RESERVE_GIB"

# ---- 6. 组装参数 ---------------------------------------------------------------
SPEC_JSON=''
if [ "$DSPARK" = "1" ]; then
  SPEC_JSON="{\"method\":\"dspark\",\"num_speculative_tokens\":${SPEC_TOKENS},\"enable_adaptive_verification\":true}"
fi
HYBRID_JSON="{\"deepseek_v41_hybrid\":{\"pipeline_layers\":[${LAYERS}],\"cpu_threads\":[${CPU_THREADS}],\"host_cache_gib\":${HOST_CACHE},\"engram_storage\":\"${ENGRAM_STORAGE}\",\"engram_cache_gib\":${ENGRAM_CACHE}}}"

mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/vllm_v41_hybrid_$(date +%Y%m%d_%H%M%S).log"

if [ "$EAGER" = "1" ]; then
  COMPILE_CFG='{"cudagraph_mode":"NONE"}'
elif [ "$PIECEWISE" = "1" ]; then
  COMPILE_CFG='{"cudagraph_mode":"PIECEWISE"}'
else
  # 默认 FULL_DECODE_ONLY 会触发 GPU 专家缓存校准（当前 fork 在收尾处 allocator 断言崩溃）
  COMPILE_CFG='{"cudagraph_mode":"PIECEWISE"}'
fi

CMD=(
  "$VLLM_BIN" serve "$MODEL_DIR"
  --served-model-name DeepSeek-V4.1-Flash
  --host 127.0.0.1 --port "$PORT"
  --pipeline-parallel-size 4 --tensor-parallel-size 1
  --gpu-memory-utilization 0.97
  --max-num-seqs "$MAX_SEQS"
  --max-num-batched-tokens "$MAX_BATCHED"
  --max-model-len "$MAXLEN"
  --kv-cache-tokens "$KV_TOKENS"
  --reasoning-parser deepseek_v41
  --tool-call-parser deepseek_v41
  --enable-auto-tool-choice
  --default-chat-template-kwargs "$CHAT_KWARGS"
  --additional-config "$HYBRID_JSON"
  --compilation-config "$COMPILE_CFG"
)
[ -n "$SPEC_JSON" ] && CMD+=( --speculative-config "$SPEC_JSON" )

log "启动 DeepSeek-V4.1-Flash PP4($LAYERS) 混合推理  GPU=${GPUS}  端口=${PORT}"
log "cpu_threads=[${CPU_THREADS}] host_cache=${HOST_CACHE}GiB engram=${ENGRAM_STORAGE}/${ENGRAM_CACHE}GiB dspark=${DSPARK} spec=${SPEC_TOKENS}"
log "maxlen=${MAXLEN} kv_tokens=${KV_TOKENS} seqs=${MAX_SEQS} batched=${MAX_BATCHED}  日志=${LOG_FILE}"

if [ "$MODE" = "dry" ] || [ "$MODE" = "check" ]; then
  echo "-------- 预检通过，实际命令如下 --------"
  printf ' %q' "${CMD[@]}"; echo
  echo "-------- 预计资源 --------"
  echo "  显存: 每卡权重 ~44-52GB（util 0.97 of 80GiB），余量给专家缓存/KV/workspace"
  echo "  主机: CPU 专家 ~137GiB + host_cache ${HOST_CACHE}GiB + reserve ${RESERVE_GIB}GiB"
  echo "  Engram: ${ENGRAM_STORAGE}（SSD 模式直读 model-00047/48，各 ~94.4GiB）"
  exit 0
fi

# ---- 7. 启动 ---------------------------------------------------------------
run_warmup() {
  [ "$WARMUP" -le 0 ] && return 0
  log "等待 /health（混合加载很慢，冷启可能 60-100 分钟，超时 7200s）……"
  local i=0
  while [ "$i" -lt 720 ]; do
    if curl -s -o /dev/null -m 5 "http://127.0.0.1:${PORT}/health"; then break; fi
    i=$((i + 1)); sleep 10
  done
  if [ "$i" -ge 720 ]; then warn "7200s 内未就绪，跳过预热（检查日志）"; return 1; fi
  log "/health OK，发 ${WARMUP} 个预热请求（PP4+DSpark 首轮乱码问题，作者实测必做）"
  local n=0
  while [ "$n" -lt "$WARMUP" ]; do
    curl -s -m 120 "http://127.0.0.1:${PORT}/v1/chat/completions" \
      -H 'Content-Type: application/json' \
      -d '{"model":"DeepSeek-V4.1-Flash","messages":[{"role":"user","content":"hi"}],"max_tokens":32,"temperature":0}' \
      >/dev/null && n=$((n + 1)) || { warn "预热请求失败，重试"; sleep 3; }
  done
  log "预热完成 ${WARMUP}/${WARMUP}"
}

if [ "$FG" = "1" ]; then
  echo "----- 命令开始 -----"
  "${CMD[@]}" 2>&1 | tee "$LOG_FILE"
else
  nohup "${CMD[@]}" >"$LOG_FILE" 2>&1 &
  echo $! > "$LOG_FILE.pid"
  log "后台启动 PID=$(cat "$LOG_FILE.pid")，日志: $LOG_FILE"
  run_warmup || true
fi
