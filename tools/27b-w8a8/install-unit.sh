#!/bin/bash
# 安装 Qwen3.8-27B-Channel-INT8-w8a8 的 systemd 用户单元（开机自启 + 崩溃自拉）
# 用法： ./install-unit.sh enable | disable | status
set -u
UNIT=/home/ll/.config/systemd/user/vllm-27b-w8a8.service
mkdir -p /home/ll/.config/systemd/user

cat > "$UNIT" <<'EOF'
[Unit]
Description=vLLM Qwen3.8-27B-Channel-INT8-w8a8 (port 8100)
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/home/ll
Environment=CUDA_VISIBLE_DEVICES=0
# 引擎会再 fork EngineCore 子进程，KillMode=control-group 让 stop 能整组收掉
ExecStart=/home/ll/vllm-env/bin/vllm serve /media/ll/data/models/Qwen3.8-27B-Channel-INT8-w8a8 \
  --served-model-name qwen3.8-27b-w8a8 qwen3.8-27b-channel-int8-w8a8 \
  --host 0.0.0.0 --port 8100 \
  --max-model-len 262144 \
  --gpu-memory-utilization 0.90 \
  --max-num-seqs 32 \
  --max-num-batched-tokens 8192 \
  --enable-prefix-caching \
  --enable-chunked-prefill \
  --language-model-only
KillMode=control-group
Restart=always
RestartSec=20
TimeoutStopSec=60
# 单卡加载约 2~4 分钟；连续失败不必无限重试太快
StartLimitIntervalSec=0
StandardOutput=append:/home/ll/deploy/vllm-27b-w8a8-8100.log
StandardError=append:/home/ll/deploy/vllm-27b-w8a8-8100.log

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
case "${1:-status}" in
  enable)  systemctl --user enable --now vllm-27b-w8a8.service ;;
  disable) systemctl --user disable --now vllm-27b-w8a8.service ;;
  status)  systemctl --user status vllm-27b-w8a8.service --no-pager | head -12 ;;
esac
