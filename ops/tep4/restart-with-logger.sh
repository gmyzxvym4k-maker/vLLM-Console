#!/usr/bin/env bash
# [dsh-logger-tep4-1124] 带逐请求追踪插件重启 TEP4 引擎，并自验（无人工介入）
# 用法：nohup bash /media/ll/data/tep4/restart-with-logger.sh >/dev/null 2>&1 &
# 结果落在 /media/ll/data/tep4/restart-logger-1124.log
set -uo pipefail
LOG=/media/ll/data/tep4/restart-logger-1124.log
exec >>"$LOG" 2>&1
echo "=== start $(date -Is) ==="

docker rm -f dsv41-tep4 >/dev/null 2>&1 || true
bash /media/ll/data/tep4/run-tep4.sh || { echo "RUN_FAILED"; exit 1; }

ok=0
for i in $(seq 1 180); do
  code=$(curl -s -o /dev/null -m 3 -w '%{http_code}' -H "Authorization: Bearer 3124" http://127.0.0.1:8000/health)
  if [ "$code" = "200" ]; then ok=1; echo "healthy after $((i*10))s"; break; fi
  sleep 10
done
[ "$ok" = "1" ] || { echo "HEALTH_TIMEOUT"; docker logs --tail 80 dsv41-tep4; exit 2; }

echo "--- logger plugin mounted? ---"
docker exec dsv41-tep4 /opt/venv/bin/python -c 'from vllm.plugins import load_plugins_by_group; print(list(load_plugins_by_group("vllm.stat_logger_plugins").keys()))' 2>&1 | tail -3

echo "--- probe request ---"
BODY='{"model":"DeepSeek-V4.1-Flash","messages":[{"role":"user","content":"ping"}],"max_tokens":16,"chat_template_kwargs":{"enable_thinking":false}}'
curl -s -m 180 -o /dev/null -w 'POST chat -> %{http_code} %{time_total}s\n' \
  -X POST http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer 3124" -H 'Content-Type: application/json' \
  -d "$BODY"
sleep 3
echo "--- trace file ---"
ls -l /home/ll/dsv41-flash-cmp170hx-recipe/cache/dsh-vllm-logger/ 2>&1
tail -2 /home/ll/dsv41-flash-cmp170hx-recipe/cache/dsh-vllm-logger/request-traces.jsonl 2>&1
echo "--- console recent-requests ---"
curl -s -m 15 "http://127.0.0.1:8889/v1/internal/recent-requests?limit=2"
echo
echo "=== done $(date -Is) ==="
