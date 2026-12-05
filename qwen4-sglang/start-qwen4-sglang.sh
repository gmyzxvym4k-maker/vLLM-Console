#!/bin/bash
# 控制台快启 wrapper · qwen4-sglang（Qwen4-35B-A3B-FP8 · SGLang SM80 补丁容器 · GPU0:8080）
# 输入：server.js scriptModelLaunchPlan 下发的 FN_* 环境变量（控制台快启/弹窗），或手工运行用缺省值。
# 动作：解析 FN_SPEC → 宿主路径映射容器路径（/media/ll/data/* → /data/*）→ 写 launch.env（每次覆写）
#       → 调 /media/ll/data/qwen4/run-qwen4-sglang.sh（docker run -d，立即返回）。
# 手工启动缺省 = GPU0 · 1M · DFlash2×8（12-05 A/B 实测 378 tok/s，1.66× MTP×5 的生产定档）。
# 演练：QW4_DRY_RUN=1 bash start-qwen4-sglang.sh  （只打印映射结果，不动 docker）
set -uo pipefail
BASE=/home/ll/deploy/qwen4-sglang
RUN=/media/ll/data/qwen4/run-qwen4-sglang.sh
ENVF=$BASE/launch.env
mkdir -p "$BASE"

FN_MODEL_PATH=${FN_MODEL_PATH:-/media/ll/data/models/Qwen4-35B-A3B-FP8}
FN_PORT=${FN_PORT:-8080}
FN_SERVED=${FN_SERVED:-Qwen4-35b-a3b}
FN_MAXLEN=${FN_MAXLEN:-1048576}
FN_GPUMEM=${FN_GPUMEM:-0.92}
FN_SEQS=${FN_SEQS:-4}
FN_CUDA_VISIBLE_DEVICES=${FN_CUDA_VISIBLE_DEVICES:-0}
SPEC_JSON=${FN_SPEC:-}

# 投机缺省：DFlash2×8（12-05 A/B 定档）；FN_SPEC 由控制台 plan 下发时以其为准
SPEC=dflash; DRAFT=/media/ll/data/models/Qwen4-35B-A3B-Dflash2; DFLASH_BLOCK=8
case "$SPEC_JSON" in
  "" ) ;;  # 未下发：用缺省 dflash
  none | NONE | None ) SPEC=none ;;  # plan 显式无投机
  * )
  eval "$(QW4_SPEC_JSON="$SPEC_JSON" python3 -c '
import json, shlex, os
raw = os.environ.get("QW4_SPEC_JSON", "")
try:
    s = json.loads(raw)
except Exception:
    s = {}
m = str(s.get("method", "dflash")).lower()
if m not in ("mtp", "dflash", "none"):
    m = "dflash"
try:
    n = max(1, min(8, int(s.get("num_speculative_tokens") or 8)))
except Exception:
    n = 8
draft = str(s.get("model") or "/media/ll/data/models/Qwen4-35B-A3B-Dflash2")
print("SPEC=%s" % shlex.quote(m))
print("DFLASH_BLOCK=%d" % n)
print("DRAFT=%s" % shlex.quote(draft))
')"
  ;;
esac

to_container() { case "$1" in /media/ll/data/*) echo "/data/${1#/media/ll/data/}";; *) echo "$1";; esac; }
MODEL_C=$(to_container "$FN_MODEL_PATH")
DRAFT_C=$(to_container "$DRAFT")

echo "[qwen4-launch] $(date -Is) port=$FN_PORT ctx=$FN_MAXLEN memfrac=$FN_GPUMEM seqs=$FN_SEQS gpu=$FN_CUDA_VISIBLE_DEVICES spec=$SPEC(block=$DFLASH_BLOCK) model=$MODEL_C draft=$DRAFT_C"

if [ "${QW4_DRY_RUN:-0}" = "1" ]; then
  echo "DRY-RUN 映射结果（未动 docker）:"
  echo "  NAME=qwen4-sglang PORT=$FN_PORT MODEL=$MODEL_C CTX=$FN_MAXLEN MEMFRAC=$FN_GPUMEM"
  echo "  MAXSEQS=$FN_SEQS SERVED=$FN_SERVED GPUS=device=$FN_CUDA_VISIBLE_DEVICES"
  echo "  SPEC=$SPEC DRAFT=$DRAFT_C DFLASH_BLOCK=$DFLASH_BLOCK"
  exit 0
fi

# launch.env 每次覆写（审计 + 手工重放；JSON 值用 %q 转义防 source 碎）
{
  echo "# qwen4-sglang launch.env — $(date -Is)（控制台快启或手工启动落盘）"
  echo "FN_MODEL_PATH=$FN_MODEL_PATH"
  echo "FN_PORT=$FN_PORT"
  echo "FN_SERVED=$FN_SERVED"
  echo "FN_MAXLEN=$FN_MAXLEN"
  echo "FN_GPUMEM=$FN_GPUMEM"
  echo "FN_SEQS=$FN_SEQS"
  echo "FN_CUDA_VISIBLE_DEVICES=$FN_CUDA_VISIBLE_DEVICES"
  printf 'FN_SPEC=%q\n' "${SPEC_JSON:-none}"
  echo "SPEC=$SPEC"
  echo "MODEL_CONTAINER=$MODEL_C"
  echo "DRAFT_CONTAINER=$DRAFT_C"
  echo "DFLASH_BLOCK=$DFLASH_BLOCK"
} > "$ENVF"

NAME=qwen4-sglang PORT="$FN_PORT" MODEL="$MODEL_C" CTX="$FN_MAXLEN" MEMFRAC="$FN_GPUMEM" \
  MAXSEQS="$FN_SEQS" SERVED="$FN_SERVED" GPUS="device=$FN_CUDA_VISIBLE_DEVICES" \
  SPEC="$SPEC" DRAFT="$DRAFT_C" DFLASH_BLOCK="$DFLASH_BLOCK" \
  bash "$RUN"
rc=$?
echo "[qwen4-launch] $(date -Is) run 脚本退出码=$rc"
exit $rc
