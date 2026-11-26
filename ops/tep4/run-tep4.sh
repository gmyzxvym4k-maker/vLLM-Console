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
  -e DSH_REQUEST_TRACE_FILE=/root/.cache/dsh-vllm-logger/request-traces.jsonl
  -e DSH_LIVE_PREFILL_FILE=/root/.cache/dsh-vllm-logger/vllm-live-prefill.jsonl
  -e DSH_LIVE_STREAM_FILE=/root/.cache/dsh-vllm-logger/vllm-live-stream.jsonl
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
  -v /home/ll/dsv41-flash-cmp170hx-recipe/rt-patch:/opt/assembly/plugin-rt:ro
  -v /home/ll/dsv41-flash-cmp170hx-recipe/rt-patch/dsh-rtpatch.pth:/opt/venv/lib/python3.12/site-packages/dsh-rtpatch.pth:ro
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
