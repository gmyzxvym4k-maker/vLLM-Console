#!/usr/bin/env bash
set -uo pipefail
LOG=/media/ll/data/tep4/deploy.log
exec >>"$LOG" 2>&1
echo "=== swap start $(date -Is) ==="
docker stop -t 120 dsv41-flash >/dev/null 2>&1 || true
bash /media/ll/data/tep4/run-tep4.sh || { echo RUN_FAILED; bash /media/ll/data/tep4/rollback.sh; echo ROLLED_BACK; exit 1; }
sleep 15
if ! docker ps --format "{{.Names}}" | grep -qx dsv41-tep4; then echo CONTAINER_GONE; docker logs --tail 200 dsv41-tep4 > /media/ll/data/tep4/tep4-last.log 2>&1; bash /media/ll/data/tep4/rollback.sh; echo ROLLED_BACK; exit 1; fi
code=000
for i in $(seq 1 480); do
  code=$(curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer 3124" http://127.0.0.1:8000/health || true)
  if [ $((i % 6)) -eq 0 ]; then echo "$(date +%H:%M:%S) health=$code"; fi
  [ "$code" = "200" ] && break
  if ! docker ps --format "{{.Names}}" | grep -qx dsv41-tep4; then echo CONTAINER_EXITED; code=000; break; fi
  sleep 5
done
if [ "$code" = "200" ]; then
  echo "HEALTH_OK $(date -Is)"
  curl -s -H "Authorization: Bearer 3124" http://127.0.0.1:8000/v1/models > /media/ll/data/tep4/models.json 2>/dev/null || true
  echo "== models =="; cat /media/ll/data/tep4/models.json; echo
  VLLM_API_KEY=3124 VLLM_BASE_URL=http://127.0.0.1:8000 timeout 900 node /media/ll/data/tep4/bench.mjs --mode counting --concurrency 1,2,4 --max-tokens 500 --output /media/ll/data/tep4/bench-tep4-counting.jsonl 2>&1 | tail -5
  echo "SWAP_COMPLETE_OK"
else
  echo "HEALTH_FAIL $(date -Is)"
  docker logs --tail 300 dsv41-tep4 > /media/ll/data/tep4/tep4-last.log 2>&1 || true
  bash /media/ll/data/tep4/rollback.sh
  echo "ROLLED_BACK"
fi
