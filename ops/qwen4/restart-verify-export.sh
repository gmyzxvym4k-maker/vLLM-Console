#!/bin/bash
# 重启 qwen4-sglang 并自动验证：MTP(NEXTN)×5 参数生效 + --export-metrics-to-file 链路
# 用法：bash /media/ll/data/qwen4/restart-verify-export.sh
# 警告：会中断正在使用该引擎的会话（含 DSH 对话）约 5~9 分钟，请择时执行。
# 2026-12-05：随 DFlash2×8 → MTP(NEXTN)×5 切换升级（加投机参数核验与日志证据步骤）。
set -u
LOG=/media/ll/data/qwen4/restart-verify-export-$(date +%Y%m%d-%H%M%S).log
exec > >(tee -a "$LOG") 2>&1
echo "[$(date -Is)] [1/6] 重启引擎（run-qwen4-sglang.sh：MTP(NEXTN)×5 + --export-metrics-to-file + /q4metrics 挂载）..."
bash /media/ll/data/qwen4/run-qwen4-sglang.sh || { echo "FAIL: 启动脚本执行失败"; exit 1; }
echo "[$(date -Is)] [2/6] 等待 /health 就绪（最长 15 分钟）..."
code=000
for i in $(seq 1 180); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8080/health 2>/dev/null)
  [ "$code" = "200" ] && break
  sleep 5
done
echo "[$(date -Is)] health=$code（等待 $((i*5)) 秒）"
if [ "$code" != "200" ]; then echo "FAIL: 引擎未健康，看 docker logs qwen4-sglang（常见原因：MTP 参数与本构建不兼容）"; exit 1; fi
echo "[$(date -Is)] [3/6] 容器 cmdline 投机参数核验（期望 NEXTN / draft-model-path=目标模型 / topk 1 / steps 4 / tokens 5）..."
docker inspect qwen4-sglang --format '{{json .Config.Cmd}}' | python3 -c "
import json,sys,re
a=json.load(sys.stdin); s=' '.join(a)
for m in re.finditer(r'--speculative[\w-]*(?:\s+\S+)?', s): print(' ', m.group(0))
"
echo "[$(date -Is)] [4/6] 发一条测试请求（API 密钥取自容器 cmdline）..."
KEY=$(docker inspect qwen4-sglang --format '{{json .Config.Cmd}}' | python3 -c "import json,sys; a=json.load(sys.stdin); print(a[a.index('--api-key')+1] if '--api-key' in a else '')" 2>/dev/null)
echo "key=***"
curl -s --max-time 180 http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer ${KEY}" -H 'Content-Type: application/json' \
  -d '{"model":"Qwen4-35b-a3b","messages":[{"role":"user","content":"请回复OK"}],"max_tokens":8}' | head -c 400
echo
echo "[$(date -Is)] [5/6] 引擎日志 MTP/NEXTN 证据 + 逐请求落盘文件..."
docker logs qwen4-sglang 2>&1 | grep -i -m4 'mtp\|nextn\|eagle' | head -4
sleep 5
ls -la /home/ll/deploy/sglang-request-metrics/ 2>/dev/null
tail -c 800 /home/ll/deploy/sglang-request-metrics/sglang-request-metrics-*.log 2>/dev/null | tail -2
echo
echo "[$(date -Is)] [6/6] 控制台侧核验（recent-requests 的 sglang_export_off 应消失；model-params 应显 NEXTN×5）..."
curl -s --max-time 25 "http://127.0.0.1:8889/v1/internal/recent-requests?limit=3" | head -c 600
echo
curl -s --max-time 25 "http://127.0.0.1:8889/v1/internal/model-params" | python3 -c "
import json,sys
d=json.load(sys.stdin)
for i in d.get('instances',[]):
    print(' port', i.get('port'), 'speculative_config =', json.dumps(i.get('speculative_config'), ensure_ascii=False))
" 2>/dev/null
echo "[$(date -Is)] 完成。有记录行 = 链路通；「最近完成请求」表将显示新完成的 SGLang 请求（不回填历史）。"