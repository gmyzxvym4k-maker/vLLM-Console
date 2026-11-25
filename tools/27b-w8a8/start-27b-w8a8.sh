#!/bin/bash
# Qwen3.8-27B-Channel-INT8-w8a8 启动脚本
# 目标机：ll-desktop (192.168.1.127)，单卡 NVIDIA CMP 170HX 80GB，vLLM 0.30.0 (/home/ll/vllm-env)
# 模型：hygon/Qwen3.8-27B-Channel-INT8-w8a8（compressed-tensors int8 w8a8 channel，64 层，1/4 全注意力 + GDN 线性注意力）
# 用法：./start-27b-w8a8.sh            # 前台 nohup 起，日志 /home/ll/deploy/vllm-27b-w8a8-8100.log
#       PORT=8101 ./start-27b-w8a8.sh  # 换端口
set -u

MODEL=${MODEL:-/media/ll/data/models/Qwen3.8-27B-Channel-INT8-w8a8}
PORT=${PORT:-8100}
SERVED_MAIN=${SERVED_MAIN:-qwen3.8-27b-w8a8}
SERVED_ALIAS=${SERVED_ALIAS:-qwen3.8-27b-channel-int8-w8a8}
MAX_MODEL_LEN=${MAX_MODEL_LEN:-262144}
GPU_MEM_UTIL=${GPU_MEM_UTIL:-0.90}
MAX_NUM_SEQS=${MAX_NUM_SEQS:-32}
MAX_BATCHED_TOKENS=${MAX_BATCHED_TOKENS:-8192}
BLOCK_SIZE=${BLOCK_SIZE:-}          # 空 = 用 vLLM 默认（混合模型按 mamba 页对齐）
SPEC=${SPEC:-}                      # 例：'{"method":"qwen3_5_mtp","num_speculative_tokens":3}'
LANGUAGE_MODEL_ONLY=${LANGUAGE_MODEL_ONLY:-1}   # 1 = 跳过视觉塔（纯文本）

VENV=/home/ll/vllm-env
LOGDIR=/home/ll/deploy
LOG=$LOGDIR/vllm-27b-w8a8-$PORT.log
PIDF=$LOGDIR/vllm-27b-w8a8-$PORT.pid

mkdir -p "$LOGDIR"

if [ ! -f "$MODEL/config.json" ]; then
  echo "模型未就绪：$MODEL/config.json 不存在（先跑 modelscope download）" >&2
  exit 1
fi
if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; then
  echo "已在运行：pid $(cat "$PIDF")（端口 $PORT）。先执行 stop-27b-w8a8.sh" >&2
  exit 1
fi

ARGS=(
  serve "$MODEL"
  --served-model-name "$SERVED_MAIN" "$SERVED_ALIAS"
  --host 0.0.0.0 --port "$PORT"
  --max-model-len "$MAX_MODEL_LEN"
  --gpu-memory-utilization "$GPU_MEM_UTIL"
  --max-num-seqs "$MAX_NUM_SEQS"
  --max-num-batched-tokens "$MAX_BATCHED_TOKENS"
  --enable-prefix-caching
  --enable-chunked-prefill
)
[ -n "$BLOCK_SIZE" ] && ARGS+=(--block-size "$BLOCK_SIZE")
[ -n "$SPEC" ] && ARGS+=(--speculative-config "$SPEC")
[ "$LANGUAGE_MODEL_ONLY" = "1" ] && ARGS+=(--language-model-only)

echo "启动：$VENV/bin/vllm ${ARGS[*]}"
echo "日志：$LOG"
cd /home/ll
nohup "$VENV/bin/vllm" "${ARGS[@]}" > "$LOG" 2>&1 &
echo $! > "$PIDF"
echo "pid $(cat "$PIDF")"
echo "等待 /v1/models 就绪（最长 15 分钟）…"
for i in $(seq 1 180); do
  if curl -sf --max-time 3 "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1; then
    echo "就绪：http://127.0.0.1:$PORT/v1/models"
    curl -s --max-time 3 "http://127.0.0.1:$PORT/v1/models"; echo
    exit 0
  fi
  if ! kill -0 "$(cat "$PIDF")" 2>/dev/null; then
    echo "进程已退出，日志尾部：" >&2
    tail -40 "$LOG" >&2
    exit 1
  fi
  sleep 5
done
echo "15 分钟未就绪，日志尾部：" >&2
tail -40 "$LOG" >&2
exit 1
