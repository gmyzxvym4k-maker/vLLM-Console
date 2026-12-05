#!/bin/bash
# 停止 qwen4-sglang 容器（优雅 15s → 强制移除）。控制台停止按钮/手工均可用。
echo "[qwen4-stop] $(date -Is) 停止 qwen4-sglang ..."
docker stop -t 15 qwen4-sglang >/dev/null 2>&1 || true
docker rm -f qwen4-sglang >/dev/null 2>&1 || true
echo "[qwen4-stop] $(date -Is) 完成"
