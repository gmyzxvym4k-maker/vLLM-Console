#!/usr/bin/env bash
# 重启 dsv41-tep4 使其带上 rt-patch#11 绑定挂载，并自动验收并发卡每路真值。
# 用法（ll@192.168.1.127，独立于任何 SSH 会话）：
#   setsid nohup bash /media/ll/data/tep4/restart-and-verify.sh >/dev/null 2>&1 &
# 日志：/media/ll/data/tep4/restart-rt-<ts>.log
set -uo pipefail

DIR=/media/ll/data/tep4
TS=$(date +%Y%m%d-%H%M%S)
LOG="$DIR/restart-rt-$TS.log"
exec >>"$LOG" 2>&1
echo "=== restart-and-verify-rt $TS ==="
date

DELAY=${DELAY:-0}
if [ "$DELAY" -gt 0 ]; then
  echo "delayed ${DELAY}s before restart (留给当前对话收尾)"
  sleep "$DELAY"
fi

# 0) 留档旧容器日志
docker logs --tail 60 dsv41-tep4 >"$DIR/pre-restart-$TS.log" 2>&1 || true

# 1) 停
echo "[1/5] stop dsv41-tep4"
docker rm -f dsv41-tep4 >/dev/null 2>&1 || true
sleep 2

# 2) 用打了 rt-patch 挂载的启动脚本重建
echo "[2/5] start with rt-patch mounts"
cd "$DIR" || exit 1
bash run-tep4.sh
RC=$?
echo "run-tep4 rc=$RC"

# 3) 等健康（最多 20 分钟）
echo "[3/5] wait health"
HEALTH=0
for i in $(seq 1 240); do
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 3 \
        -H "Authorization: Bearer 3124" http://127.0.0.1:8000/health 2>/dev/null || true)
  if [ "$CODE" = "200" ]; then HEALTH=1; echo "health ok after ${i}x5s"; break; fi
  if ! docker ps --format '{{.Names}}' | grep -qx dsv41-tep4; then
    echo "container exited before healthy; last logs:"
    docker ps -a --format '{{.Names}} {{.Status}}' | grep dsv41-tep4 || true
    break
  fi
  sleep 5
done

if [ "$HEALTH" != "1" ]; then
  echo "[!] 健康检查未通过，回滚到未挂载 rt-patch 的启动脚本"
  BAK=$(ls -t "$DIR"/run-tep4.sh.bak-rtpatch-* 2>/dev/null | head -1)
  if [ -n "$BAK" ]; then
    cp -a "$BAK" "$DIR/run-tep4.sh.rollback-use"
    echo "rollback backup: $BAK"
    cd "$DIR" && bash run-tep4.sh.rollback-use
    for i in $(seq 1 120); do
      CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 3 \
            -H "Authorization: Bearer 3124" http://127.0.0.1:8000/health 2>/dev/null || true)
      [ "$CODE" = "200" ] && { echo "rollback healthy after ${i}x5s"; break; }
      sleep 5
    done
  else
    echo "找不到回滚备份，请手工 ./start.sh start"
  fi
  echo "RESULT: FAIL(启动失败，已回滚)"
  exit 1
fi

# 4) rt-patch 装载判据
echo "[4/5] rt-patch loader logs"
docker logs dsv41-tep4 2>&1 | grep -E "rt-patch-stream|已搭车" | head -8 || echo "(未找到 rt-patch 日志)"
docker inspect dsv41-tep4 --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}' \
  | grep -E "plugin-rt|rtpatch" || echo "(挂载缺失!)"

# 5) 并发验收
echo "[5/5] concurrency verify"
sleep 10
python3 "$DIR/verify-rt.py"
VRC=$?
echo "verify rc=$VRC"
echo "RESULT: $([ $VRC -eq 0 ] && echo PASS || echo FAIL)"
date
