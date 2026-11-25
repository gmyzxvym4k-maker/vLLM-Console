#!/usr/bin/env bash
# =============================================================================
# DeepSeek-V4.1-Flash 一键启动（影子源层均衡 PP4 · 4×CMP 170HX 80G · 纯显存模式）
#
#   本脚本由 lazymio / 344303947 的 PP5 配方（dsv41-pp5/start_vllm_v41_pp5.sh）
#   适配到 4 卡：PP 5/6 → PP 4，切分 10,10,10,10，其余策略沿用作者实测结论。
#
#   ◆ 引擎: wtdcode/vllm-backport 本地编译 + 影子源层补丁（本仓库源码）
#   ◆ 模型: 原版 DeepSeek-V4.1-Flash（Native FP4 专家 + FP8 dense + Engram）
#           默认 /media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017（476 GiB）
#           注意：不是 EXL3-hybrid 目录，那套是线上 8000 实例用的量化版。
#   ◆ 并行: --pp 4（默认）切分 10,10,10,10 ｜ --pipeline-parallel-size 4
#           ｜ --tensor-parallel-size 1（heads=64 / kv_heads=1 不能 TP 整除）
#   ◆ ngram: --engram-config '{"cpu_offload":true}' 把 ~203GB engram 表卸到钉住内存
#            经 UVA 读取（layers.1@rank0 / layers.14@rank1 各 ~101GB，PP4）
#
# ★ 影子源层（fork 定制，打破 KV 共享组墙）:
#   v4.1 压缩层必须读取 KV 源层（kv_source_layer_ids=[2,8,14,20]）的压缩 KV /
#   indexer K / candidate，上游要求同 rank 同组 —— 原生只允许 2,6,6,6,20 切分。
#   本 fork 让消费 rank 用源层 prefix 实例化"影子 attention"，从 PP 边界接收
#   源层注意力输入 x（[T,5120]bf16 ≈10KB/token）本地精确重算 KV。
#   影子计划按 PP 段数 + VLLM_PP_LAYER_PARTITION 自动推导（不写死段数）：
#     PP4(10,10,10,10): rank1 影子8、rank3 影子20
#       - 源 2 的消费者 3-7 全在 rank0 → 无需影子
#       - 源 8 的消费者 9-13 跨 rank0/rank1 → rank1 托管影子 8
#       - 源 14 与消费者 15-19 同在 rank1 → 无需影子
#       - 源 20 的消费者 21-39 跨 rank2/rank3 → rank3 托管影子 20
#
# ★ 4 卡适配的关键账（作者每层 ≈7.4GB，40 层）:
#   rank0(L0-9)  = 74.0 + embed1.3 + vision1.0 ≈ 76.3GB
#   rank1(L10-19)= 74.0 + 影子8  ≈ 74.2GB
#   rank2(L20-29)= 74.0 + 影子14 ≈ 74.2GB（源14 同段，影子开销仅计划态）
#   rank3(L30-39)= 74.0 + head1.3 + 影子20 ≈ 75.5GB（+dspark mtp 8.4 → 83.9GB）
#   卡 81920MiB = 85.9GB；util 0.97 → 83.3GB
#     → 默认（无投机）最紧的 rank0 余 ~7.0GB 给 KV/激活/图，比作者 PP5 的
#       1.44GiB KV 宽裕得多；KV ≈ 6.5GiB（约 7M token 量级，按 0.9KB/token 估）
#     → 开 --dspark 时末段落差 ~0.6GB，默认自动卸 4GB 专家；也可改
#       --gpu-util 0.98 不卸（余量小，长 prefill 有 OOM 风险，需实测）
#
# ★ PCIe 链路（本机与作者机器不同）:
#   作者 6 卡: GPU0/4/5 Gen2 x16、GPU2/3 Gen2 x8、GPU1 Gen2 x4（NCCL 6.7/3.3/1.7）
#   本机 4 卡: 全部 Gen3 x16，cuMemcpyPeer 实测 13.4GB/s（2026-11-23 已测）
#   → 无"窄链路末置"问题；NCCL P2P 仍默认禁用（沿用作者结论：170HX 的 BAR1
#     P2P 在 NCCL 侧有异常、走 host 反而 prefill 快 7-10%），用 --nccl-p2p 做 A/B。
#
# ★ DSpark（投机解码）: num_speculative_tokens=5（= 模型 dspark_block_size）
#   PP4 默认关闭（末段放不下 mtp，需卸载换空间）；--dspark 开启并自动卸 4GB。
#   PP>1 需要 v4.1 模型声明 supports_aux_hidden_states_over_pp（fork 已加）。
#
# 用法: ./start_vllm_v41_pp4_170hx.sh [选项]
#   --pp N          流水线并行段数（本机只支持 4；默认 4）
#   --layers L       手动指定切分（逗号分隔，和必须 40，段数=PP，末段≥3 含层 37-39）
#   --port P         API 端口（默认 9010，避开线上 8000）
#   --gpus LIST      使用的卡（默认 0,1,2,3；顺序即 PP rank 顺序）
#   --model DIR      模型目录（默认自动探测原版 476GiB 检查点）
#   --vllm-root DIR  fork 源码/安装根（默认 /home/ll/works/vllm-backport）
#   --venv DIR       Python 环境（默认 /home/ll/vllm-v41-env；不存在则回退 conda）
#   --maxlen N       上下文长度（默认 1048576=1M，模型原生上限）
#   --gpu-util N     gpu_memory_utilization（默认 0.97）
#   --dspark         启用 DSpark 投机解码 x5（默认关）
#   --plain          关闭 DSpark（默认行为，显式指定等价）
#   --offload-gb N   各 rank 专家卸载 GB（0=纯显存）
#   --offload-ranks L 逐 rank 卸载预算（逗号分隔，必须 PP 个值）
#   --max-batched N  max-num-batched-tokens（默认 8096）
#   --max-seqs N     max-num-seqs（默认 16）
#   --piecewise      cudagraph 用 PIECEWISE（省显存，decode 略慢）
#   --eager          enforce-eager 关 cudagraph（诊断用）
#   --cg16            CUDA Graph capture 上限 16（默认）
#   --cg8             退回 capture 上限 8（旧行为）
#   --long-prefill N 长 prefill 每步最多 N token（默认 2048；0=不限）
#   --spec-tokens N  DSpark 草稿 token 数（默认 5）
#   --nccl-p2p       恢复 NCCL P2P（默认禁用 P2P，走 host）
#   --no-drop-cache  跳过启动前 page cache 清理
#   --allow-any-model  跳过模型目录形态检查（专家非 fp4/层数非 40 时不报错）
#   --dry-run        只打印链路表 + env + 完整命令行后退出（不激活环境、不启动）
#   --bg             后台运行（默认前台显示日志）
#   --force          启动前强制清理本端口的旧实例（默认绝不杀任何进程）
# 日志:   ~/logs/vllm_v41_pp${PP}_*.log
# 地址:   http://0.0.0.0:$PORT/v1
# =============================================================================
set -euo pipefail

# ---- 固定约定（可在环境里覆盖）------------------------------------------------
MODEL_DIR="${MODEL_DIR:-}"
VLLM_ROOT="${VLLM_ROOT:-/home/ll/works/vllm-backport}"
VLLM_VENV="${VLLM_VENV:-/home/ll/vllm-v41-env}"
CONDA_ROOT="${CONDA_ROOT:-$HOME/miniconda3}"
ENV_NAME="${ENV_NAME:-vllm-v41}"
LOG_DIR="${LOG_DIR:-$HOME/logs}"
SUDO_PW_FILE="${SUDO_PW_FILE:-$HOME/.console-sudo}"
# 线上 recipe 的 .env：仅用于复用 API key，不改动它
RECIPE_ENV="${RECIPE_ENV:-/home/ll/dsv41-flash-cmp170hx-recipe/.env}"
API_KEY="${API_KEY:-}"

NUM_LAYERS=40

# ---- 可配置项 -----------------------------------------------------------------
PORT=9010
PP=4
GPUS=""
LAYERS=""
MAXLEN=1048576
GPU_UTIL=""
OFFLOAD_GB_ARG=""
OFFLOAD_SET=0
PP_PARTITION=""
MAX_BATCHED=8096
MAX_SEQS=16
CG16=1
LONG_PREFILL=2048
NUM_SPEC_TOKENS=5
# 170HX 的 NCCL P2P 路径有已知异常（作者在 6 卡机上实测）。本机 P2P 数据通路
# 是好的（13.4GB/s 校验通过），但 NCCL 选路未必同样好 → 默认仍走 host，
# 想 A/B 就加 --nccl-p2p。
NCCL_P2P=0
PIECEWISE=0
EAGER=0
SPEC_MODE=""
FG=1
FORCE=0
DRY=0
DROP_CACHE=1
ALLOW_ANY_MODEL=0
NAME=DeepSeek-V4.1-Flash

while [ $# -gt 0 ]; do
  case "$1" in
    --pp|-pp)      PP="$2"; shift 2 ;;
    --layers)      LAYERS="$2"; shift 2 ;;
    --port)        PORT="$2"; shift 2 ;;
    --gpus)        GPUS="$2"; shift 2 ;;
    --model)       MODEL_DIR="$2"; shift 2 ;;
    --vllm-root)   VLLM_ROOT="$2"; shift 2 ;;
    --venv)        VLLM_VENV="$2"; shift 2 ;;
    --maxlen)      MAXLEN="$2"; shift 2 ;;
    --gpu-util)    GPU_UTIL="$2"; shift 2 ;;
    --offload-gb)    OFFLOAD_GB_ARG="$2"; OFFLOAD_SET=1; shift 2 ;;
    --offload-ranks) OFFLOAD_RANKS="$2"; OFFLOAD_SET=1; shift 2 ;;
    --max-batched) MAX_BATCHED="$2"; shift 2 ;;
    --max-seqs)    MAX_SEQS="$2"; shift 2 ;;
    --piecewise)     PIECEWISE=1; shift ;;
    --cg16)          CG16=1; shift ;;
    --cg8)           CG16=0; shift ;;
    --long-prefill)  LONG_PREFILL="$2"; shift 2 ;;
    --spec-tokens)   NUM_SPEC_TOKENS="$2"; shift 2 ;;
    --nccl-p2p)      NCCL_P2P=1; shift ;;
    --eager)         EAGER=1; shift ;;
    --dspark)        SPEC_MODE=dspark; shift ;;
    --plain)         SPEC_MODE=plain; shift ;;
    --no-drop-cache) DROP_CACHE=0; shift ;;
    --allow-any-model) ALLOW_ANY_MODEL=1; shift ;;
    --dry-run)     DRY=1; shift ;;
    --bg)          FG=0; shift ;;
    --force)       FORCE=1; shift ;;
    -h|--help|-help)
      sed -n '2,/^set -euo pipefail/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done

log() { echo -e "$(date '+%F %T') [INFO]  $*"; }
die() { echo -e "$(date '+%F %T') [ERROR] $*" >&2; exit 1; }

# sudo 助手：优先免密；否则用本机既有的 ~/.console-sudo（不打印、不落盘）
_sudo() {
  if sudo -n true 2>/dev/null; then sudo "$@"; return $?; fi
  if [ -r "$SUDO_PW_FILE" ]; then sudo -S -p '' "$@" < "$SUDO_PW_FILE"; return $?; fi
  return 1
}

# ---- 0. PP 预设与切分校验 ------------------------------------------------------
case "$PP" in
  4) PP_DEFAULT="10,10,10,10"; GPUS_DEFAULT="0,1,2,3"; GPU_UTIL_DEFAULT=0.97 ;;
  *) die "本机 4 卡：--pp 只支持 4（当前 --pp $PP）。5/6 卡请用作者原脚本。" ;;
esac
[ -n "$GPUS" ] || GPUS="$GPUS_DEFAULT"
[ -n "$GPU_UTIL" ] || GPU_UTIL="$GPU_UTIL_DEFAULT"

if [ -n "$LAYERS" ]; then
  PP_PARTITION="$LAYERS"
  MODE_DESC=自定义切分
else
  PP_PARTITION="$PP_DEFAULT"
  MODE_DESC=影子均衡
fi

IFS=',' read -ra _PL <<< "$PP_PARTITION"
[ "${#_PL[@]}" -eq "$PP" ] || die "切分段数 ${#_PL[@]} != PP=$PP（$PP_PARTITION）"
_sum=0
for _p in "${_PL[@]}"; do _sum=$(( _sum + _p )); done
[ "$_sum" -eq "$NUM_LAYERS" ] || die "切分总和 $_sum != $NUM_LAYERS（$PP_PARTITION）"
[ "${_PL[$((PP - 1))]}" -ge 3 ] || die "最后一段只有 ${_PL[$((PP - 1))]} 层；DSpark 的 aux 层 37,38,39 必须全在末段 → 末段至少 3 层"

# 各段层区间（影子/engram/链路提示用）
declare -a SEG_START SEG_END
_s=0
for _i in "${!_PL[@]}"; do
  SEG_START[$_i]=$_s
  SEG_END[$_i]=$(( _s + _PL[_i] - 1 ))
  _s=$(( _s + _PL[_i] ))
done

# ---- 0b. 模型目录探测（必须是原版 476GiB 检查点）------------------------------
if [ -z "$MODEL_DIR" ]; then
  for _c in /media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017 \
            /model/DeepSeek-V4.1-Flash \
            "$HOME/models/DeepSeek-V4.1-Flash"; do
    [ -d "$_c" ] && MODEL_DIR="$_c" && break
  done
fi
[ -n "$MODEL_DIR" ] && [ -d "$MODEL_DIR" ] || die "找不到原版模型目录；用 --model /path 指定（例如 /media/ll/data/dsv41-models/DeepSeek-V4.1-Flash-1017）"

if [ "$ALLOW_ANY_MODEL" = "0" ]; then
  _cfg="$MODEL_DIR/config.json"
  if [ -r "$_cfg" ]; then
    python3 - "$_cfg" <<'PY' || die "模型目录形态不对：需要原版 DeepSeek-V4.1-Flash（40 层 / MXFP4 专家 / FP8 dense）。确要用别的目录请加 --allow-any-model"
import json, sys
c = json.load(open(sys.argv[1]))
t = c.get("text_config", c)
layers = t.get("num_hidden_layers")
q = c.get("quantization_config") or {}
exp = q.get("expert_dtype")
ok = (layers == 40) and (exp == "fp4")
print(f"model check: layers={layers} expert_dtype={exp} -> {'OK' if ok else 'MISMATCH'}")
sys.exit(0 if ok else 1)
PY
  else
    die "$MODEL_DIR/config.json 不可读；确认模型目录完整"
  fi
  # 原版是 48 个 shard；hybrid/EXL3 目录形态不同，误用会加载出半套权重
  _n=$(ls "$MODEL_DIR"/*.safetensors 2>/dev/null | wc -l)
  [ "$_n" -ge 40 ] || log "⚠ 只有 $_n 个 safetensors，原版应为 48 个（继续但请确认目录）"
fi

# ---- 0c. 投机解码与卸载预算（按 PP 落定）---------------------------------------
if [ -n "$SPEC_MODE" ]; then
  :
else
  # PP4 末段 10 层已 ≈75.5GB，再加 mtp 8.4GB 会顶到 util 上限 → 默认不开
  SPEC_MODE=plain
fi
PLAIN=1; [ "$SPEC_MODE" = "dspark" ] && PLAIN=0

if [ -n "$OFFLOAD_GB_ARG" ]; then
  _repeated="$OFFLOAD_GB_ARG"
  for _i in $(seq 2 "$PP"); do _repeated="$_repeated,$OFFLOAD_GB_ARG"; done
  OFFLOAD_RANKS="$_repeated"
  OFFLOAD_SET=1
fi
if [ "$OFFLOAD_SET" = "0" ]; then
  if [ "$PLAIN" = "0" ]; then
    # 末段（rank3）加 mtp ≈8.4GB，util 0.97 下约差 0.6GB；卸 4GB 留长 prefill 尖峰余量。
    # 卸载后该 rank 的专家走 host UVA（PCIe 随机读），decode 会变慢，属已知代价。
    OFFLOAD_RANKS="0,0,0,4"
  else
    _zeros="0"
    for _i in $(seq 2 "$PP"); do _zeros="$_zeros,0"; done
    OFFLOAD_RANKS="$_zeros"
  fi
fi
IFS=',' read -ra _OR <<< "$OFFLOAD_RANKS"
[ "${#_OR[@]}" -eq "$PP" ] || die "卸载预算 ${#_OR[@]} 个值 != PP=$PP（$OFFLOAD_RANKS）；缺值的 rank 会静默回落到全局最大值"
# 全局值 = 各 rank 预算最大值（仅用于激活 UVA 后端；实际按 rank 覆盖）
OFFLOAD_GB=0
for _o in "${_OR[@]}"; do
  [ "$_o" -gt "$OFFLOAD_GB" ] 2>/dev/null && OFFLOAD_GB="$_o"
done

# ---- 0d. 卡数校验（PP 必须恰好 PP 张）-----------------------------------------
IFS=',' read -ra GPU_IDS <<< "$GPUS"
if [ "${#GPU_IDS[@]}" -ne "$PP" ]; then
  die "PP$PP 需要恰好 $PP 张 GPU，当前 --gpus='$GPUS' 给了 ${#GPU_IDS[@]} 张"
fi
if ! command -v nvidia-smi >/dev/null 2>&1; then die "未找到 nvidia-smi"; fi

# ---- 0e. PCIe 链路表（rank 顺序 = --gpus 顺序）---------------------------------
declare -a LINK_G LINK_W
for _i in "${!GPU_IDS[@]}"; do
  _g="${GPU_IDS[$_i]}"
  _gen=""; _width=0
  if ! read -r _gen _width < <(nvidia-smi --query-gpu=pcie.link.gen.current,pcie.link.width.current \
      --format=csv,noheader,nounits -i "$_g" 2>/dev/null | tr -d ','); then
    _gen="?"; _width=0
  fi
  # 卡不存在时 nvidia-smi 会把错误文本写到 stdout（"No devices were found"）
  case "$_gen" in ''|*[!0-9]*) _gen="?" ;; esac
  case "$_width" in ''|*[!0-9]*) _width=0 ;; esac
  LINK_G[$_i]="$_gen"; LINK_W[$_i]="$_width"
done

# 影子源层计划（与 vllm/models/deepseek_v4_1/nvidia/model.py:_plan_shadow_sources 同规则）
SRC=(2 8 14 20)
declare -A SRC_UPPER
for _i in "${!SRC[@]}"; do
  if [ $(( _i + 1 )) -lt "${#SRC[@]}" ]; then SRC_UPPER[${SRC[$_i]}]=$(( SRC[_i + 1] - 1 )); else SRC_UPPER[${SRC[$_i]}]=$(( NUM_LAYERS - 1 )); fi
done
_shadows_of() {  # $1 = rank，输出该 rank 需托管的影子源层
  local r=$1 s=${SEG_START[$1]} out="" S
  for S in "${SRC[@]}"; do
    if [ "$S" -lt "$s" ] && [ "$s" -le "${SRC_UPPER[$S]}" ]; then out="$out $S"; fi
  done
  echo "${out# }"
}

echo "——————————————————————————————————————————————————————————————————————"
printf '  %-4s %-5s %-12s %-9s %s\n' rank gpu pcie layers 备注
for _i in "${!GPU_IDS[@]}"; do
  _note=""
  for _e in 1 14; do
    if [ "${SEG_START[$_i]}" -le "$_e" ] && [ "$_e" -le "${SEG_END[$_i]}" ]; then _note="$_note engram-L$_e"; fi
  done
  _sh="$(_shadows_of "$_i")"
  [ -n "$_sh" ] && _note="$_note 影子$(echo "$_sh" | tr ' ' '/')"
  [ "$_i" -eq $(( PP - 1 )) ] && [ "$PLAIN" = "0" ] && _note="$_note mtp/dspark"
  [ "$_i" -eq 0 ] && _note="$_note embed/vision"
  [ "$_i" -eq $(( PP - 1 )) ] && _note="$_note head"
  printf '  %-4s %-5s gen%-2s x%-6s L%-8s%s\n' "$_i" "${GPU_IDS[$_i]}" \
    "${LINK_G[$_i]}" "${LINK_W[$_i]}" "${SEG_START[$_i]}-${SEG_END[$_i]}" "$_note"
done

# 告警 1: 最窄链路的卡不在最后一段
_min_i=0; _maxw=0; _narrow=0
for _i in "${!LINK_W[@]}"; do
  [ "${LINK_W[$_i]}" -lt "${LINK_W[$_min_i]}" ] && _min_i=$_i
  [ "${LINK_W[$_i]}" -gt "$_maxw" ] && _maxw="${LINK_W[$_i]}"
done
for _w in "${LINK_W[@]}"; do [ "$_w" -lt "$_maxw" ] && _narrow=1; done
if [ "$_narrow" = "1" ] && [ "$_min_i" -ne $(( PP - 1 )) ]; then
  echo "  ⚠ GPU ${GPU_IDS[$_min_i]}(x${LINK_W[$_min_i]}, rank$_min_i) 是链路最窄的卡，但它不在最后一段。"
  echo "    中间段要收发两次、末段只收一次，且末段层数最少；建议把它放到 --gpus 末尾。"
fi
# 告警 2: engram 层落在窄链路卡上（engram 表经 UVA 走 PCIe 随机读）
for _i in "${!GPU_IDS[@]}"; do
  for _e in 1 14; do
    if [ "${SEG_START[$_i]}" -le "$_e" ] && [ "$_e" -le "${SEG_END[$_i]}" ] \
       && [ "${LINK_W[$_i]}" -gt 0 ] && [ "${LINK_W[$_i]}" -lt "$_maxw" ]; then
      echo "  ⚠ engram L$_e 在 rank$_i（GPU ${GPU_IDS[$_i]}，x${LINK_W[$_i]}），不是最宽链路(x$_maxw)。"
      echo "    engram 表 ~101GB 常驻主机内存、每 token 经 UVA 随机读；建议把 x$_maxw 的卡换到 rank$_i。"
    fi
  done
done
echo "——————————————————————————————————————————————————————————————————————"

# ---- 1. 预检：卡存在性与显存占用（默认只警告退出，绝不代杀进程）----------------
for _i in "${!GPU_IDS[@]}"; do
  if ! nvidia-smi --query-gpu=index --format=csv,noheader -i "${GPU_IDS[$_i]}" >/dev/null 2>&1; then
    if [ "$DRY" = "1" ]; then
      log "[dry-run] GPU ${GPU_IDS[$_i]} 查询失败"
    else
      die "GPU ${GPU_IDS[$_i]} 不存在或不可查询（PP$PP 需要 $PP 张卡）"
    fi
  fi
done
BUSY=""
if [ "$DRY" = "0" ]; then
  for g in "${GPU_IDS[@]}"; do
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i "$g" 2>/dev/null || echo 0)
    if [ -n "$used" ] && [ "$used" -gt 4096 ]; then
      BUSY="$BUSY $g(${used}MiB)"
    fi
  done
fi
if [ -n "$BUSY" ]; then
  echo "——————————————————————————————————————————————————————————————————————"
  echo "  GPU ${GPU_IDS[*]} 中有卡显存已被占用:${BUSY}"
  echo "  PP$PP 需要这 $PP 张卡都基本空闲，否则会 OOM。默认【不代劳终止任何进程】。"
  echo "  请先手动停止占用卡片的旧实例（如线上 8000 的 dsv41-flash）后重试；"
  echo "  确认无误可加 --force（仅清理本端口 $PORT 的旧 vllm 实例）。"
  echo "——————————————————————————————————————————————————————————————————————"
  [ "$FORCE" = "1" ] || exit 1
fi

# ---- 1b. 清 page cache（消除加载期 direct reclaim 干扰）------------------------
# 4 个 rank 并行加载 + 两个 engram rank 各 94GB 冷读，本机只有 251GiB 内存，
# 内核 direct reclaim 会反复回收刚读入的页（作者实测有效读速掉到 ~60MB/s）。
# 需要 sudo（免密或 ~/.console-sudo），不可用则跳过（不影响启动，只是可能慢）。
if [ "$DRY" = "0" ] && [ "$DROP_CACHE" = "1" ]; then
  if _sudo sh -c 'echo 1 > /proc/sys/vm/drop_caches' 2>/dev/null; then
    log "已清理 page cache（减少加载期内存回收干扰）"
  else
    log "跳过 page cache 清理（sudo 不可用，用 --no-drop-cache 静默）"
  fi
fi

# ---- 2. 环境 -------------------------------------------------------------------
if [ "$DRY" = "0" ]; then
  if [ -f "$VLLM_VENV/bin/activate" ]; then
    # shellcheck disable=SC1091
    . "$VLLM_VENV/bin/activate"
  elif [ -f "$CONDA_ROOT/etc/profile.d/conda.sh" ]; then
    # shellcheck disable=SC1091
    . "$CONDA_ROOT/etc/profile.d/conda.sh"
    conda activate "$ENV_NAME"
  else
    die "找不到 Python 环境：$VLLM_VENV 不存在且 $CONDA_ROOT 无 conda。先按 fork 说明编译，或 --venv 指定。"
  fi
  cd "$VLLM_ROOT"     # 必须 cd 到 repo 根，避免父目录 vllm/ 命名空间包遮蔽
  python -c "import vllm" >/dev/null 2>&1 || die "环境里 import vllm 失败（VLLM_ROOT=$VLLM_ROOT），请先完成 fork 编译/安装"
  python - <<'PY' || die "当前 vllm 不是带影子源层的 fork（缺 deepseek_v4_1.shadow_source），装错版本了"
import importlib, sys
try:
    importlib.import_module("vllm.models.deepseek_v4_1.shadow_source")
except Exception:
    sys.exit(1)
PY
fi

# ---- 3. 环境变量 ----------------------------------------------------------------
export CUDA_DEVICE_ORDER=PCI_BUS_ID
export CUDA_VISIBLE_DEVICES="$GPUS"
export VLLM_WORKER_MULTIPROC_METHOD=spawn
export HF_HUB_OFFLINE=1
export NCCL_ALGO=Ring
export NCCL_PROTO=Simple
# 170HX P2P：默认禁用（作者结论）；本机数据通路 13.4GB/s 正常，--nccl-p2p 可 A/B
if [ "$NCCL_P2P" = "1" ]; then export NCCL_P2P_DISABLE=0; else export NCCL_P2P_DISABLE=1; fi
# 稀疏 indexer 的 logits 临时张量上限（默认 512MB）。全驻留下显存余量小，
# 长序列 prefill 的 chunk logits 会 OOM；128MB 让 chunk 切得更细（稍慢但稳）。
export VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=128
# 全驻留显存临界（加载期 20MB 分配曾差 1MB 碎片 OOM），开可扩展段消除碎片
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export CUDA_HOME="${CUDA_HOME:-/usr/local/cuda}"
export PATH="$CUDA_HOME/bin:$PATH"
# PP 切分（影子模式下均分合法；本机不再提供 2,6,6,6,20 legacy 模式）
export VLLM_PP_LAYER_PARTITION="$PP_PARTITION"
# 每 rank 专家卸载预算，必须 PP 个值
export VLLM_CPU_OFFLOAD_GB_PER_RANK="$OFFLOAD_RANKS"
# engram 表精确尺寸 pinned（作者实测省 75GiB 主机内存；本机 251GiB 更需要）
export VLLM_ENGRAM_EXACT_PIN="${VLLM_ENGRAM_EXACT_PIN:-1}"

# ---- 4. 清理本端口旧实例（仅 --force）-----------------------------------------
if [ "$FORCE" = "1" ] && [ "$DRY" = "0" ]; then
  pkill -f "vllm.entrypoints.openai.api_server.*--port $PORT" 2>/dev/null || true
  sleep 2
fi

# ---- 5. 组装参数 ----------------------------------------------------------------
if [ "$PIECEWISE" = "1" ]; then
  _CG="PIECEWISE"
else
  _CG="FULL_AND_PIECEWISE"
fi
if [ "$CG16" = "1" ]; then
  COMPILE_CFG="{\"cudagraph_mode\":\"$_CG\",\"cudagraph_capture_sizes\":[1,2,4,8,16],\"max_cudagraph_capture_size\":16}"
else
  COMPILE_CFG="{\"cudagraph_mode\":\"$_CG\",\"cudagraph_capture_sizes\":[1,2,4,8],\"max_cudagraph_capture_size\":8}"
fi
if [ "$PLAIN" = "1" ]; then
  SPEC_DESC="(无投机)"
else
  SPEC_DESC="+ DSpark(x$NUM_SPEC_TOKENS)"
fi

# API key：优先环境变量，其次线上 recipe 的 .env；都没有就不加 --api-key（仅内网测试）
if [ -z "$API_KEY" ] && [ -r "$RECIPE_ENV" ]; then
  API_KEY=$(grep -m1 -aE '^API_KEY=' "$RECIPE_ENV" 2>/dev/null | cut -d= -f2- || true)
fi

mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/vllm_v41_pp${PP}_$(date +%Y%m%d_%H%M%S).log"

log "启动 DeepSeek-V4.1-Flash  PP${PP}($PP_PARTITION·$MODE_DESC) $SPEC_DESC  GPU=${GPU_IDS[*]}  端口=$PORT  maxlen=$MAXLEN  gpu-util=$GPU_UTIL  专家offload=${OFFLOAD_RANKS}GB/rank"
log "模型=$MODEL_DIR  engram cpu_offload=ON(ngram→内存)  cudagraph=$([ "$PIECEWISE" = 1 ] && echo PIECEWISE || echo FULL_AND_PIECEWISE)  日志=$LOG_FILE"

CMD=(
  vllm serve "$MODEL_DIR"
  --host 0.0.0.0 --port "$PORT"
  --served-model-name "$NAME"
  --pipeline-parallel-size "$PP"
  --tensor-parallel-size 1
  --max-model-len "$MAXLEN"
  --max-num-batched-tokens "$MAX_BATCHED"
  --max-num-seqs "$MAX_SEQS"
  --gpu-memory-utilization "$GPU_UTIL"
  --kv-cache-dtype fp8_ds_mla
  --trust-remote-code
  --engram-config '{"cpu_offload":true}'
)
if [ "$OFFLOAD_GB" != "0" ]; then
  # 注意: --cpu-offload-params 是 nargs=* 裸词列表，必须写 experts（不带 JSON 花括号），
  # 否则整个 '{"experts"}' 被当成一个词、匹配不到任何参数、卸载不生效。
  CMD+=( --cpu-offload-gb "$OFFLOAD_GB" --cpu-offload-params experts )
fi
CMD+=(
  --enable-prefix-caching
  --disable-custom-all-reduce
  --compilation-config "$COMPILE_CFG"
  --tokenizer-mode deepseek_v41
  --enable-auto-tool-choice --tool-call-parser deepseek_v41 --reasoning-parser deepseek_v41
)
[ -n "$API_KEY" ] && CMD+=( --api-key "$API_KEY" )
[ "$EAGER" = "1" ] && CMD+=( --enforce-eager )
if [ "$LONG_PREFILL" != "0" ]; then CMD+=( --long-prefill-token-threshold "$LONG_PREFILL" ); fi
[ "$PLAIN" = "0" ] && CMD+=( --speculative-config "{\"method\":\"dspark\",\"num_speculative_tokens\":$NUM_SPEC_TOKENS,\"use_local_argmax_reduction\":true}" )

if [ "$DRY" = "1" ]; then
  echo "MODEL_DIR=$MODEL_DIR"
  echo "VLLM_ROOT=$VLLM_ROOT"
  echo "VLLM_VENV=$VLLM_VENV"
  echo "VLLM_PP_LAYER_PARTITION=$PP_PARTITION"
  echo "VLLM_CPU_OFFLOAD_GB_PER_RANK=$OFFLOAD_RANKS"
  echo "CUDA_VISIBLE_DEVICES=$GPUS"
  echo "API_KEY=$([ -n "$API_KEY" ] && echo '(已设置，命令行按 *** 显示)' || echo '(空，不加 --api-key)')"
  # dry-run 打印时把 key 脱敏，避免密钥进日志/截图
  _disp=(); _mask=0
  for _a in "${CMD[@]}"; do
    if [ "$_mask" = "1" ]; then _disp+=("***"); _mask=0; continue; fi
    if [ "$_a" = "--api-key" ]; then _disp+=("$_a"); _mask=1; continue; fi
    _disp+=("$_a")
  done
  printf ' %q' "${_disp[@]}"; echo
  exit 0
fi

# ---- 6. 启动 -------------------------------------------------------------------
if [ "$FG" = "1" ]; then
  "${CMD[@]}" 2>&1 | tee "$LOG_FILE"
else
  nohup "${CMD[@]}" >"$LOG_FILE" 2>&1 &
  echo $! > "$LOG_FILE.pid"
  log "已后台启动 PID=$(cat "$LOG_FILE.pid")，跟踪: tail -f $LOG_FILE"
fi
