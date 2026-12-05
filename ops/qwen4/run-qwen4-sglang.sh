#!/bin/bash
# Qwen4-35B-A3B-FP8 · SGLang (SM80 补丁版) 启动脚本 — 参数化版（12-05 控制台快启接入）
# SPEC 三分支：mtp（NEXTN×5，12-05 16:31 档）| dflash（DFLASH 块验证，11-03 bak-mtp5 档）| none
# 全部参数可环境变量覆盖（控制台 wrapper start-qwen4-sglang.sh 消费 FN_* 后映射传入）：
#   NAME IMG MODEL DRAFT TOKENMAP PORT API_KEY GPUS CTX MEMFRAC SERVED MAXSEQS SPEC DFLASH_BLOCK
# 铁律：镜像内置 Entrypoint=[vllm,serve]，必须 --entrypoint "$VENV/bin/python"（丢了即 argparse exit 2，12-05 三次启动全崩实锤）。
set -euo pipefail

NAME=${NAME:-qwen4-sglang}
IMG=${IMG:-ghcr.io/canoziia/vllm-sm80:latest}
VENV=/data/sglang-qwen4-env
MODEL=${MODEL:-/data/models/Qwen4-35B-A3B-FP8}
DRAFT=${DRAFT:-/data/models/Qwen4-35B-A3B-Dflash2}
TOKENMAP=${TOKENMAP:-$VENV/qwen4_token_map_148k.pt}
PORT=${PORT:-8080}
API_KEY=${API_KEY:-qwen4-3124}
GPUS=${GPUS:-device=0}
CTX=${CTX:-1048576}
MEMFRAC=${MEMFRAC:-0.92}
SERVED=${SERVED:-Qwen4-35b-a3b}
MAXSEQS=${MAXSEQS:-4}
SPEC=${SPEC:-mtp}
DFLASH_BLOCK=${DFLASH_BLOCK:-8}

# 投机解码参数（三分支；none = 无投机）
SPEC_ARGS=()
case "$SPEC" in
  mtp)
    SPEC_ARGS=(--speculative-algorithm NEXTN
      --speculative-draft-model-path "$MODEL"
      --speculative-eagle-topk 1
      --speculative-num-steps 4
      --speculative-num-draft-tokens 5)
    ;;
  dflash)
    SPEC_ARGS=(--speculative-algorithm DFLASH
      --speculative-draft-model-path "$DRAFT"
      --speculative-dflash-block-size "$DFLASH_BLOCK"
      --speculative-draft-window-size 2048
      --speculative-draft-kv-cache-dtype bf16
      --speculative-use-block-verification
      --speculative-token-map "$TOKENMAP")
    ;;
  none)
    ;;
  *)
    echo "[run-qwen4-sglang] 未知 SPEC=$SPEC（mtp|dflash|none），回落 mtp" >&2
    SPEC_ARGS=(--speculative-algorithm NEXTN
      --speculative-draft-model-path "$MODEL"
      --speculative-eagle-topk 1
      --speculative-num-steps 4
      --speculative-num-draft-tokens 5)
    ;;
esac

echo "[run-qwen4-sglang] $(date -Is) name=$NAME port=$PORT gpus=$GPUS ctx=$CTX memfrac=$MEMFRAC spec=$SPEC(block=$DFLASH_BLOCK) seqs=$MAXSEQS served=$SERVED"
docker rm -f "$NAME" >/dev/null 2>&1 || true
# 逐请求指标导出目录（控制台「最近完成请求」SGLang 行的数据源，文件名与控制台 glob 精确匹配）
mkdir -p /home/ll/deploy/sglang-request-metrics

docker run -d --name "$NAME" \
  --gpus "$GPUS" --ipc=host --network host --shm-size=16g --user 0:0 --restart no \
  -v /media/ll/data:/data \
  -v /home/ll/deploy/sglang-request-metrics:/q4metrics \
  -e PATH="/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
  -e CUDA_HOME=/usr/local/cuda \
  -e PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True" \
  -e TRITON_CACHE_DIR=/data/qwen4-cache/triton \
  -e TORCHINDUCTOR_CACHE_DIR=/data/qwen4-cache/inductor \
  -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
  -e SGLANG_OPT_DFLASH_AUX_GRAPH=1 \
  -e SGLANG_OPT_DFLASH_BATCHED_SMALL_COPY=1 \
  -e SGLANG_OPT_CUDA_GRAPH_FILL_FAST_PATH=1 \
  -e SGLANG_OPT_SMALL_FIELD_COPY_VECTORIZED=1 \
  -e SGLANG_OPT_DFLASH_COMMIT_METADATA=1 \
  -e SGLANG_OPT_SPEC_VERIFY_REUSE_STAGED_INPUTS=1 \
  -e SGLANG_OPT_SPEC_COMPACT_VERIFY_SAMPLING=1 \
  -e SGLANG_OPT_SPEC_VERIFY_FUSION=1 \
  -e SGLANG_OPT_GDN_VERIFY_CONV_CUDA=1 \
  --entrypoint "$VENV/bin/python" \
  "$IMG" \
  -m sglang.launch_server \
  --model-path "$MODEL" \
  --served-model-name "$SERVED" \
  --trust-remote-code \
  --tp-size 1 \
  --moe-runner-backend humming \
  --attention-backend triton \
  --speculative-draft-attention-backend triton \
  --sampling-backend pytorch \
  --context-length "$CTX" \
  --kv-cache-dtype bf16 \
  --qsa-indexer-dtype bfloat16 \
  --mamba-ssm-dtype bfloat16 \
  --ple-offload-embedding \
  "${SPEC_ARGS[@]}" \
  --reasoning-parser qwen4 \
  --tool-call-parser qwen4 \
  --max-running-requests "$MAXSEQS" \
  --cuda-graph-max-bs-decode "$MAXSEQS" \
  --disable-prefill-cuda-graph \
  --mem-fraction-static "$MEMFRAC" \
  --chunked-prefill-size 16384 \
  --max-prefill-tokens 16384 \
  --enable-cache-report \
  --enable-metrics \
  --export-metrics-to-file \
  --export-metrics-to-file-dir /q4metrics \
  --host 0.0.0.0 \
  --api-key "$API_KEY" \
  --port "$PORT" >/dev/null

echo "[run-qwen4-sglang] started: $(docker ps --filter name="^/$NAME$" --format '{{.ID}} {{.Status}}')"
