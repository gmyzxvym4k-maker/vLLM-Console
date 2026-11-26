#!/usr/bin/env bash
# DSV4.1-Flash launcher: Pure TP4 (default) or legacy TEP4, switchable image.
#   PURE_TP4=1 -> no --enable-expert-parallel, profile auto (tp4_fused)
#   PURE_TP4=0 -> --enable-expert-parallel, profile tep4_fused
set -euo pipefail
IMAGE=${IMAGE:-ghcr.io/canoziia/vllm-sm80:latest}
NAME=${NAME:-dsv41-tep4}
MODELS=${MODELS:-/media/ll/data/dsv41-models}
CACHE=${CACHE:-/media/ll/data/tep4/cache}
PARAMS_JSON=${PARAMS_JSON:-/media/ll/data/tep4/params.json}
PURE_TP4=${PURE_TP4:-1}

eval "$(python3 - "$PARAMS_JSON" <<'PY'
import json, shlex, sys
p = json.load(open(sys.argv[1], encoding="utf-8"))
keys = ["PORT","SERVED_MODEL_NAME","API_KEY","MODEL_PATH","MAX_MODEL_LEN",
        "MAX_SEQS","MAX_BATCHED","DSPARK","KV_CACHE_GB","POWER_LIMIT","EXTRA_ARGS"]
for k in keys:
    print("P_%s=%s" % (k, shlex.quote(str(p.get(k, "")))))
PY
)"

PORT=${P_PORT:-8000}
SERVED=${P_SERVED_MODEL_NAME:-DeepSeek-V4.1-Flash}
MODEL_PATH=${P_MODEL_PATH:-/models/DeepSeek-V4.1-Flash-1017}
MAX_LEN=${P_MAX_MODEL_LEN:-1048576}
MAX_SEQS=${P_MAX_SEQS:-32}
MAX_BATCHED=${P_MAX_BATCHED:-3072}
DSPARK=${P_DSPARK:-5}
KV_GB=${P_KV_CACHE_GB:-2.2}
API_KEY=${P_API_KEY:-}
EXTRA_ARGS=${P_EXTRA_ARGS:-}

KV_BYTES=$(python3 -c "print(int(float('$KV_GB') * 1e9))")
SPEC_JSON=$(python3 -c "import json;print(json.dumps({'method':'dspark','num_speculative_tokens':int('$DSPARK'),'use_local_argmax_reduction':True,'enable_adaptive_verification':True,'adaptive_verification_decay':0.95},separators=(',',':')))")
COMP_JSON='{"cudagraph_mode":"FULL_DECODE_ONLY","max_cudagraph_capture_size":192}'

if [ "$PURE_TP4" = 1 ]; then
  PAR_ARGS=(--tensor-parallel-size=4 --decode-context-parallel-size=1 --pipeline-parallel-size=1)
  PROFILE=auto
else
  PAR_ARGS=(--tensor-parallel-size=4 --enable-expert-parallel --decode-context-parallel-size=1 --pipeline-parallel-size=1)
  PROFILE=tep4_fused
fi

DISTPKG=/usr/local/lib/python3.12/dist-packages
LOGGER=/home/ll/dsv41-flash-cmp170hx-recipe/dsh-logger-pkg/dsh_vllm_logger
LOGGER_DI=/home/ll/dsv41-flash-cmp170hx-recipe/dsh-logger-pkg/dsh_vllm_logger-0.1.0.dist-info

CMD=(docker run -d --name "$NAME" --gpus all --ipc=host --network host --user 0:0
  -e CUDA_DEVICE_ORDER=PCI_BUS_ID
  -e HF_HUB_OFFLINE=1
  -e VLLM_PLUGINS=dsh_vllm_logger
  -e DSH_ENGINE_PORT="$PORT"
  -e DSH_REQUEST_TRACE_FILE=/root/.cache/dsh-vllm-logger/request-traces.jsonl
  -e DSH_LIVE_PREFILL_FILE=/root/.cache/dsh-vllm-logger/vllm-live-prefill.jsonl
  -e DSH_LIVE_STREAM_FILE=/root/.cache/dsh-vllm-logger/vllm-live-stream.jsonl
  -e VLLM_WORKER_MULTIPROC_METHOD=spawn
  -e VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=64
  -e PYTORCH_CUDA_ALLOC_CONF=expandable_segments:False
  -e NCCL_IB_DISABLE=1
  -e NCCL_P2P_LEVEL=SYS
  -e VLLM_DSV4_MXFP4_DECODE_MAX_TOKENS=192
  -e VLLM_DSV41_OPT_PROFILE="$PROFILE"
  -e VLLM_DSV41_OFFLOAD_VISION_EMBED=1
  -e VLLM_ENGINE_READY_TIMEOUT_S=3600
  -e VLLM_RPC_TIMEOUT=600000
  -e PYTHONUNBUFFERED=1
  -e TMPDIR=/root/.cache/tmp
  -v "$MODELS":/models:ro
  -v "$CACHE":/root/.cache
  -v "$LOGGER":$DISTPKG/dsh_vllm_logger:ro
  -v "$LOGGER_DI":$DISTPKG/dsh_vllm_logger-0.1.0.dist-info:ro
  -v /home/ll/dsv41-flash-cmp170hx-recipe/rt-patch:/opt/assembly/plugin-rt:ro
  -v /home/ll/dsv41-flash-cmp170hx-recipe/rt-patch/dsh-rtpatch.pth:$DISTPKG/dsh-rtpatch.pth:ro
  -v /media/ll/data/tep4/patches/decoder_replay_layers.py:/usr/local/lib/python3.12/dist-packages/vllm/models/deepseek_v41/decoder_replay_layers.py:ro \
  "$IMAGE" "$MODEL_PATH"
  --host=0.0.0.0 --port="$PORT"
  --served-model-name="$SERVED"
  --trust-remote-code --disable-custom-all-reduce --dtype=bfloat16
  "${PAR_ARGS[@]}"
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

if [ -n "$API_KEY" ]; then CMD+=(--api-key="$API_KEY"); fi
if [ -n "$EXTRA_ARGS" ]; then read -r -a _extra <<< "$EXTRA_ARGS"; CMD+=("${_extra[@]}"); fi

if [ "${DRY_RUN:-0}" = 1 ]; then printf '%q ' "${CMD[@]}"; echo; exit 0; fi
docker rm -f "$NAME" >/dev/null 2>&1 || true
"${CMD[@]}" >/dev/null
echo "started $NAME image=$IMAGE pure_tp4=$PURE_TP4 profile=$PROFILE ctx=$MAX_LEN seqs=$MAX_SEQS batched=$MAX_BATCHED dspark=$DSPARK kv=${KV_GB}GB port=$PORT"
