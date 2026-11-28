#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[cpu-persist-1128] cpu-ctl 增加开机持久化：persist-save / persist-apply / persist-clear / persist-status。

背景：cpu-ctl 的所有设置都是运行时写 sysfs，重启回 BIOS 默认。用户要求「开机重启配置不变」，
并希望「127 默认开机就全线程 CPU 运行」。

做法：
  · persist-save   把当前运行时状态快照到 /etc/cpu-ctl/persist.json
                   （在线核集合 / 调速器 / 逐核频率上下限 / 睿频开关），并 systemctl enable 开机服务；
  · persist-apply  开机由 cpu-ctl-persist.service（oneshot）调用：先上线目标核、再下线多余核，
                   然后恢复 governor / 频率上下限 / 睿频；
  · persist-clear  删除快照并 disable 服务（当前运行时不变，只是重启后不再恢复）；
  · persist-status 人读的状态摘要；
  · status --json  增加 persist 块，供控制台「CPU 控制」页直接渲染。

幂等：已含 [cpu-persist-1128] 即跳过；--check 只预演。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TARGET = os.path.join(ROOT, "cpu-ctl")
MARK = "[cpu-persist-1128]"
BAK = TARGET + ".bak-persist-1128"

CONST_OLD = """STATE=/var/lib/cpu-ctl
"""
CONST_NEW = """STATE=/var/lib/cpu-ctl
# [cpu-persist-1128] 开机持久化：快照文件 + 开机应用服务（单元由 ops/install-cpu-ctl-persist-127.sh 安装）
PERSIST_DIR=/etc/cpu-ctl
PERSIST_FILE=$PERSIST_DIR/persist.json
PERSIST_SVC=cpu-ctl-persist.service
"""

STATUS_OLD = """print(json.dumps(out, ensure_ascii=False))
PYEOF
}"""
STATUS_NEW = """# [cpu-persist-1128] 开机持久化状态（控制台「CPU 控制」页直接渲染）
import subprocess
_pc = None
try:
    with open('/etc/cpu-ctl/persist.json') as _f:
        _pc = json.load(_f)
except Exception:
    _pc = None
try:
    _svc = subprocess.run(['systemctl', 'is-enabled', 'cpu-ctl-persist.service'],
                          capture_output=True, text=True, timeout=3).stdout.strip() or 'unknown'
except Exception:
    _svc = 'unknown'
_pmin = min((_pc or {}).get('minKhz', {}).values()) if (_pc or {}).get('minKhz') else None
_pmax = max((_pc or {}).get('maxKhz', {}).values()) if (_pc or {}).get('maxKhz') else None
out['persist'] = {
    'enabled': bool(_pc),
    'savedAt': (_pc or {}).get('savedAt'),
    'service': _svc,
    'onlineCount': len((_pc or {}).get('online') or []),
    'governor': (_pc or {}).get('governor'),
    'minKhz': _pmin,
    'maxKhz': _pmax,
    'turbo': (_pc or {}).get('turbo'),
    'file': '/etc/cpu-ctl/persist.json',
}
print(json.dumps(out, ensure_ascii=False))
PYEOF
}"""

FUNCS_ANCHOR = """# ---------- 入口 ----------"""
FUNCS_NEW = """# ---------- 开机持久化 [cpu-persist-1128] ----------
# 快照内容 = 当前运行时状态（在线核集合 / 调速器 / 逐核频率上下限 / 睿频开关）。
# 开机由 cpu-ctl-persist.service 调 persist-apply 恢复；服务以 root 运行，不走 sudo 提权。
persist_collect_json() {
  python3 - <<'PYEOF'
import glob, json, os
from datetime import datetime
CPU = '/sys/devices/system/cpu'
def rd(p, d=None):
    try:
        with open(p) as f: return f.read().strip()
    except OSError: return d
present = sorted(int(x[3:]) for x in os.listdir(CPU) if x.startswith('cpu') and x[3:].isdigit())
def is_on(n):
    f = f'{CPU}/cpu{n}/online'
    return (not os.path.exists(f)) or rd(f) == '1'
on = [n for n in present if is_on(n)]
first = present[0] if present else 0
gov = rd(f'{CPU}/cpu{first}/cpufreq/scaling_governor', '')
mins, maxs = {}, {}
for n in present:
    f = f'{CPU}/cpu{n}/cpufreq'
    lo, hi = rd(f + '/scaling_min_freq'), rd(f + '/scaling_max_freq')
    if lo: mins[str(n)] = int(lo)
    if hi: maxs[str(n)] = int(hi)
nt = rd(f'{CPU}/intel_pstate/no_turbo')
bg = rd(f'{CPU}/cpufreq/boost')
if nt is not None:
    turbo = 'on' if nt == '0' else 'off'
elif bg is not None:
    turbo = 'on' if bg == '1' else 'off'
else:
    turbo = None
print(json.dumps({
    'version': 1,
    'savedAt': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    'present': present,
    'online': on,
    'governor': gov,
    'minKhz': mins,
    'maxKhz': maxs,
    'turbo': turbo,
}, ensure_ascii=False))
PYEOF
}

do_persist_save() {
  mkdir -p "$PERSIST_DIR" || { echo "无法创建 $PERSIST_DIR" >&2; return 1; }
  local json
  json=$(persist_collect_json) || { echo "采集当前 CPU 状态失败" >&2; return 1; }
  printf '%s\\n' "$json" > "$PERSIST_FILE" || { echo "写入 $PERSIST_FILE 失败" >&2; return 1; }
  chmod 644 "$PERSIST_FILE" 2>/dev/null
  if [[ -f /etc/systemd/system/$PERSIST_SVC ]]; then
    systemctl daemon-reload >/dev/null 2>&1
    systemctl enable "$PERSIST_SVC" >/dev/null 2>&1
  fi
  local n gov turbo svc
  n=$(python3 -c "import json;print(len(json.load(open('$PERSIST_FILE')).get('online') or []))" 2>/dev/null || echo '?')
  gov=$(python3 -c "import json;print(json.load(open('$PERSIST_FILE')).get('governor') or '?')" 2>/dev/null || echo '?')
  turbo=$(python3 -c "import json;print(json.load(open('$PERSIST_FILE')).get('turbo') or '?')" 2>/dev/null || echo '?')
  if [[ -f /etc/systemd/system/$PERSIST_SVC ]]; then
    svc=$(systemctl is-enabled "$PERSIST_SVC" 2>/dev/null || echo '未启用')
  else
    svc='服务未安装（先跑 ops/install-cpu-ctl-persist-127.sh）'
  fi
  echo "已保存开机配置 → $PERSIST_FILE"
  echo "  在线核 $n · 调速器 $gov · 睿频 $turbo · 开机服务: $svc"
}

do_persist_apply() {
  if [[ ! -s $PERSIST_FILE ]]; then
    echo "没有已保存的开机配置（$PERSIST_FILE），跳过"
    return 0
  fi
  python3 - "$PERSIST_FILE" <<'PYEOF'
import json, os, sys
CPU = '/sys/devices/system/cpu'
cfg = json.load(open(sys.argv[1]))
def rd(p, d=None):
    try:
        with open(p) as f: return f.read().strip()
    except OSError: return d
def wr(p, v):
    try:
        with open(p, 'w') as f: f.write(str(v))
        return True
    except OSError:
        return False
present = sorted(int(x[3:]) for x in os.listdir(CPU) if x.startswith('cpu') and x[3:].isdigit())
target = set(cfg.get('online') or present)
# 1) 先把目标核全部上线（cpu0 无 online 文件），再下线多余核 —— 顺序保证不会出现中间态缺核
for n in present:
    if n in target and os.path.exists(f'{CPU}/cpu{n}/online'):
        wr(f'{CPU}/cpu{n}/online', '1')
for n in present:
    if n not in target and os.path.exists(f'{CPU}/cpu{n}/online'):
        wr(f'{CPU}/cpu{n}/online', '0')
# 2) 调速器
gov = cfg.get('governor')
if gov:
    for n in sorted(target):
        f = f'{CPU}/cpu{n}/cpufreq/scaling_governor'
        if rd(f) is not None:
            wr(f, gov)
# 3) 频率上下限：先抬上限再设下限（否则「下限 > 当前上限」会被内核拒绝）
maxs = cfg.get('maxKhz') or {}
mins = cfg.get('minKhz') or {}
for n in sorted(target):
    v = maxs.get(str(n))
    if v:
        f = f'{CPU}/cpu{n}/cpufreq/scaling_max_freq'
        if rd(f) is not None: wr(f, v)
for n in sorted(target):
    v = mins.get(str(n))
    if v:
        f = f'{CPU}/cpu{n}/cpufreq/scaling_min_freq'
        if rd(f) is not None: wr(f, v)
# 4) 睿频（两通道都写，存在哪个写哪个）
turbo = cfg.get('turbo')
if turbo in ('on', 'off'):
    nt = f'{CPU}/intel_pstate/no_turbo'
    if rd(nt) is not None: wr(nt, '0' if turbo == 'on' else '1')
    bg = f'{CPU}/cpufreq/boost'
    if rd(bg) is not None: wr(bg, '1' if turbo == 'on' else '0')
print('已应用开机配置：%d 个核在线 · governor=%s · 睿频=%s' % (len(target), gov or '?', turbo or '?'))
PYEOF
}

do_persist_clear() {
  rm -f "$PERSIST_FILE"
  if [[ -f /etc/systemd/system/$PERSIST_SVC ]]; then
    systemctl disable "$PERSIST_SVC" >/dev/null 2>&1
  fi
  echo "已关闭开机持久化（删除 $PERSIST_FILE，systemd 服务 disable；当前运行时设置不变）"
}

do_persist_status() {
  local svc=missing
  [[ -f /etc/systemd/system/$PERSIST_SVC ]] && svc=$(systemctl is-enabled "$PERSIST_SVC" 2>/dev/null || echo unknown)
  if [[ -s $PERSIST_FILE ]]; then
    echo "开机持久化：已启用（$PERSIST_FILE）· systemd=$svc"
    python3 -c "import json;d=json.load(open('$PERSIST_FILE'));print('  保存于',d.get('savedAt'),'| 在线核',len(d.get('online') or []),'| governor',d.get('governor'),'| 睿频',d.get('turbo'))"
  else
    echo "开机持久化：未启用（没有 $PERSIST_FILE）· systemd=$svc"
  fi
}

# ---------- 入口 ----------"""

CASE_OLD = """  bench)  shift; do_bench "$@" ;;
  ""|help|-h|--help)"""
CASE_NEW = """  bench)  shift; do_bench "$@" ;;
  persist-save)   shift; do_persist_save "$@" ;;
  persist-apply)  shift; do_persist_apply "$@" ;;
  persist-clear)  shift; do_persist_clear "$@" ;;
  persist-status) shift; do_persist_status "$@" ;;
  ""|help|-h|--help)"""

HELP_OLD = """  cpu-ctl bench [秒]           性能测试: 逐线程单线程体质 ×3 轮 + 多核并行
"""
HELP_NEW = """  cpu-ctl bench [秒]           性能测试: 逐线程单线程体质 ×3 轮 + 多核并行

  —— 开机持久化（[cpu-persist-1128]）——
  cpu-ctl persist-save         把当前配置（在线核/调速器/频率上下限/睿频）存为开机默认并 enable 服务
  cpu-ctl persist-apply        立即应用已保存的开机配置（开机由 cpu-ctl-persist.service 自动调用）
  cpu-ctl persist-clear        删除开机配置并 disable 服务（当前运行时不变）
  cpu-ctl persist-status       查看开机持久化状态
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    with open(TARGET, "r", encoding="utf-8") as f:
        txt = f.read()
    if MARK in txt:
        print("[skip] cpu-ctl 已含 %s" % MARK)
        return 0
    pairs = [
        ("常量块", CONST_OLD, CONST_NEW),
        ("status JSON persist 块", STATUS_OLD, STATUS_NEW),
        ("持久化函数块", FUNCS_ANCHOR, FUNCS_NEW),
        ("入口 case", CASE_OLD, CASE_NEW),
        ("help 文案", HELP_OLD, HELP_NEW),
    ]
    for name, old, new in pairs:
        n = txt.count(old)
        if n != 1:
            print("[fail] cpu-ctl「%s」命中 %d 次（应为 1）——未做任何修改" % (name, n))
            return 2
    for name, old, new in pairs:
        txt = txt.replace(old, new, 1)
    print("[ok] cpu-ctl %d 处替换全部命中" % len(pairs))
    if args.check:
        print("[check] 预演完成，未写盘")
        return 0
    if not os.path.exists(BAK):
        shutil.copy2(TARGET, BAK)
        print("[bak] cpu-ctl -> %s" % os.path.basename(BAK))
    with open(TARGET, "w", encoding="utf-8") as f:
        f.write(txt)
    print("[done] cpu-ctl 已写入（%d -> %d 字节）" % (len(txt.encode('utf-8')) - 0, len(txt.encode('utf-8'))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
