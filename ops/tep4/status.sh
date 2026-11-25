#!/usr/bin/env bash
set +e
echo "== $(date -Is) =="
docker ps -a --format "{{.Names}}\t{{.Image}}\t{{.Status}}" | grep -E "dsv41" || echo "no dsv41 container"
for c in dsv41-tep4 dsv41-flash; do
  if docker ps --format "{{.Names}}" | grep -qx "$c"; then
    code=$(curl -s -o /dev/null -w "%{http_code}" -m 5 -H "Authorization: Bearer 3124" http://127.0.0.1:8000/health)
    echo "$c health=$code"
  fi
done
echo "== deploy.log tail =="; tail -15 /media/ll/data/tep4/deploy.log 2>/dev/null
echo "== gpu =="; nvidia-smi --query-gpu=index,memory.used,temperature.gpu --format=csv,noheader 2>/dev/null | head -4
echo "== mem =="; free -g | sed -n 2p
