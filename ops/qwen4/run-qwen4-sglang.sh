#!/bin/bash
# Qwen4-35B-A3B-FP8 · SGLang (SM80 补丁版) 启动脚本
# 依据：sglang-sm80-patches-only.tar.gz 附带的 start-qwen4-35b-a3b-fp8.sh，路径适配到本机
# 2026-12-05 投机解码 DFlash2×8 → 内置 MTP（NEXTN）×5（用户指定）。依据：模型 config.json
#   text_config.mtp 含 1 层 MTP 预测头，本构建有 Qwen4ExpForCausalLMMTP 模型类；参数按控制台
#   SGLang MTP 约定（server.js isMtp 块）：topk=1 时 num_draft_tokens = num_steps + 1，
#   N=5 → steps=4 / tokens=5，草稿模型路径 = 目标模型自身。
#   回滚 DFlash2：恢复 run-qwen4-sglang.sh.bak-mtp5-* 备份后重跑本脚本即可。
set -euo pipefail

NAME=${NAME:-qwen4-sglang}
IMG=${IMG:-ghcr.io/canoziia/vllm-sm80:latest}
VENV=/data/sglang-qwen4-env
MODEL=${MODEL:-/data/models/Qwen4-35B-A3B-FP8}
DRAFT=${DRAFT:-/data/models/Qwen4-35B-A3B-Dflash2}
TOKENMAP=$VENV/qwen4_token_map_148k.pt
PORT=${PORT:-8080}
API_KEY=${API_KEY:-qwen4-3124}
GPUS=${GPUS:-device=0}
CTX=${CTX:-1048576}
MEMFRAC=${MEMFRAC:-0.92}

echo "[run-qwen4-sglang] $(date -Is) name=$NAME port=$PORT gpus=$GPUS ctx=$CTX memfrac=$MEMFRAC"
docker rm -f "$NAME" >/dev/null 2>&1 || true
# 逐请求指标导出目录（控制台「最近完成请求」SGLang 行的数据源，文件名 sglang-request-metrics-*.log
# 与控制台 glob 精确匹配；12-05 加，下次重启生效）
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
  "$IMG" \
  "$VENV/bin/python" -m sglang.launch_server \
  --model-path "$MODEL" \
  --served-model-name Qwen4-35b-a3b \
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
  --speculative-algorithm NEXTN \
  --speculative-draft-model-path "$MODEL" \
  --speculative-eagle-topk 1 \
  --speculative-num-steps 4 \
  --speculative-num-draft-tokens 5 \
  --reasoning-parser qwen4 \
  --tool-call-parser qwen4 \
  --max-running-requests 4 \
  --cuda-graph-max-bs-decode 4 \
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
