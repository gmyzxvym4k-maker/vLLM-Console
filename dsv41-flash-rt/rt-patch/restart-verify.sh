#!/bin/bash
# dsv41-flash 重启后自动验证 rt-patch #11（每请求实时流）是否生效。
# 独立于 DSH 会话运行：ssh 断开/对话中断都不影响，结果写 /tmp/restart-verify.log。
# 判据：① 容器日志出现 [rt-patch-stream] 已搭车
#       ② /cache/.../vllm-live-stream.jsonl 生成且有行
#       ③ 3 路并发时 /v1/internal/stats 各行 speed_src 变 v3-exact 且数值不同
LOG=/tmp/restart-verify.log
exec >> "$LOG" 2>&1
echo "===== $(date -Is) 排程重启（15 秒后执行）====="
sleep 15
echo "[$(date +%T)] docker restart dsv41-flash ..."
docker restart -t 60 dsv41-flash
echo "[$(date +%T)] restart 返回（此后引擎加载中）"

KEY=$(grep -E '^API_KEY=' /home/ll/dsv41-flash-cmp170hx-recipe/.env 2>/dev/null | cut -d= -f2)
[ -z "$KEY" ] && KEY=3124
STREAM=/home/ll/dsv41-flash-cmp170hx-recipe/cache/dsh-vllm-logger/vllm-live-stream.jsonl

echo "[$(date +%T)] 等待引擎就绪（最多 33 分钟）..."
READY=0
for i in $(seq 1 200); do
  code=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $KEY" --max-time 5 http://127.0.0.1:8000/v1/models)
  if [ "$code" = "200" ]; then READY=1; echo "[$(date +%T)] 引擎就绪（/v1/models 200，等待 $((i*10))s）"; break; fi
  sleep 10
done
if [ "$READY" != "1" ]; then echo "[$(date +%T)] 引擎 33 分钟内未就绪，放弃验证"; exit 1; fi

echo "--- 判据① 容器日志钩子装载 ---"
docker logs --tail 600 dsv41-flash 2>&1 | grep -E "rt-patch-stream|已搭车" | tail -5
echo "--- 判据② stream 文件 ---"
ls -l "$STREAM" 2>&1 || echo "(文件不存在！)"
[ -f "$STREAM" ] && echo "现有行数：$(wc -l < "$STREAM")"

MID=$(curl -s -H "Authorization: Bearer $KEY" http://127.0.0.1:8000/v1/models | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"][0]["id"])')
echo "model id = $MID"

echo "--- 3 路并发请求（不同 prompt 长度，直连 8000，不经 8889）---"
for n in 1 2 3; do
  PAD=$(python3 -c "print('请逐条列出技术要点，编号从 1 开始，每条不少于两行说明，尽量详细展开。' * $((n*30)))")
  curl -s -o "/tmp/rv-$n.json" -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
    -d "{\"model\":\"$MID\",\"messages\":[{\"role\":\"user\",\"content\":\"$PAD\"}],\"max_tokens\":400,\"temperature\":0.7}" \
    http://127.0.0.1:8000/v1/chat/completions &
  sleep 0.8
done

echo "--- 采样 stats 90 秒（每 2s 一拍）---"
: > /tmp/rv-stats.samples
for i in $(seq 1 45); do
  line=$(curl -s --max-time 6 http://127.0.0.1:8889/v1/internal/stats)
  [ -n "$line" ] && printf '%s\n' "$line" >> /tmp/rv-stats.samples
  sleep 2
done
wait
echo "[$(date +%T)] 并发请求完成"

echo "--- 判据③ 逐拍 speed_src / 各行速度（只打印有活跃行的拍）---"
python3 - <<'PY'
import json
seen = 0
for line in open('/tmp/rv-stats.samples'):
    line = line.strip()
    if not line:
        continue
    try:
        d = json.loads(line)
    except Exception:
        continue
    ar = d.get('active_requests') or []
    if not ar:
        continue
    rows = [(r.get('id'), r.get('speed_src'), r.get('avg_speed_3s'), r.get('tok_last_sec'), r.get('tokens_generated')) for r in ar]
    print('rows:', rows)
    seen += 1
    if seen >= 12:
        break
print('有活跃行的采样拍数:', seen, '/ 45')
PY

echo "--- 完成请求实测（usage 与内容片段，顺带查乱码/复读）---"
python3 - <<'PY'
import json, glob
for f in sorted(glob.glob('/tmp/rv-*.json')):
    try:
        d = json.load(open(f))
    except Exception as e:
        print(f, '解析失败', e); continue
    if 'error' in d:
        print(f, 'ERROR', json.dumps(d['error'], ensure_ascii=False)[:200]); continue
    u = d.get('usage') or {}
    c = ((d.get('choices') or [{}])[0].get('message') or {}).get('content') or ''
    print(f, 'completion_tokens=', u.get('completion_tokens'), 'chars=', len(c), 'head=', c[:80].replace('\n', ' '))
PY

echo "--- stream 尾行（真值样本）---"
tail -n 5 "$STREAM" 2>&1
echo "===== $(date -Is) 验证结束 ====="
