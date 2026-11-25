#!/bin/bash
# Qwen3.8-27B-Channel-INT8-w8a8 停止脚本：先按 pidfile，再按端口兜底
set -u
PORT=${PORT:-8100}
PIDF=/home/ll/deploy/vllm-27b-w8a8-$PORT.pid

if [ -f "$PIDF" ]; then
  PID=$(cat "$PIDF")
  if kill -0 "$PID" 2>/dev/null; then
    echo "停止 pid $PID…"
    kill "$PID" 2>/dev/null
    for i in $(seq 1 30); do kill -0 "$PID" 2>/dev/null || break; sleep 1; done
    kill -9 "$PID" 2>/dev/null || true
  fi
  rm -f "$PIDF"
fi

# 兜底：按端口找到监听进程（含 EngineCore 子进程）
PIDS=$(ss -lntp 2>/dev/null | awk -v p=":$PORT" '$4 ~ p {print}' | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u)
for p in $PIDS; do
  echo "按端口清理 pid $p"
  kill "$p" 2>/dev/null || true
done

# 兜底：按 cmdline 匹配（加载中未监听也能杀）
for p in $(ps -eo pid,cmd | grep -F "vllm serve" | grep -F -- "--port $PORT" | grep -v grep | awk '{print $1}'); do
  echo "按 cmdline 清理 pid $p"
  kill "$p" 2>/dev/null || true
done

sleep 2
nvidia-smi --query-gpu=index,memory.used --format=csv
echo "已停止（端口 $PORT）"
