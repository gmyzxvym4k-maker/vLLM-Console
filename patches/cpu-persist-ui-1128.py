#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[cpu-persist-ui-1128] 「CPU 控制」页新增「开机持久化」卡片 + server.js 白名单。

- server.js：/v1/internal/cpuctl/cmd 增加 persist_save / persist_apply / persist_clear 三个 action，
  转发到 cpu-ctl 的 persist-save / persist-apply / persist-clear（白名单 + 超时，无任意命令注入）。
- cpu.html：调速器卡之后新增「开机持久化」卡片——状态 / 保存内容 / 保存时间 + 三个按钮
  （保存当前配置并启用 / 立即应用 / 关闭持久化），渲染读 cpu-ctl status --json 的 persist 块。

幂等：已含 [cpu-persist-ui-1128] 即跳过；--check 只预演。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "server.js")
CPUHTML = os.path.join(ROOT, "cpu.html")
MARK = "[cpu-persist-ui-1128]"

# ---------------- server.js：action 白名单 ----------------
S_OLD = """    case 'all_on': return { args: ['core', 'all-on'], timeout: 90000 };
"""
S_NEW = """    case 'all_on': return { args: ['core', 'all-on'], timeout: 90000 };
    // [cpu-persist-ui-1128] 开机持久化：保存当前配置 / 立即应用 / 关闭（写 /etc/cpu-ctl/persist.json，
    // cpu-ctl 自提权；apply 会逐核写 sysfs，给足超时）
    case 'persist_save':  return { args: ['persist-save'],  timeout: 60000 };
    case 'persist_apply': return { args: ['persist-apply'], timeout: 120000 };
    case 'persist_clear': return { args: ['persist-clear'], timeout: 60000 };
"""

# ---------------- cpu.html：顶部说明 ----------------
TOP_OLD = """  <span style="font-size:11.5px;color:var(--tx3)">运行时软控制 sysfs，重启回 BIOS 默认（平台信息实时读取）</span>"""
TOP_NEW = """  <span style="font-size:11.5px;color:var(--tx3)">运行时软控制 sysfs；「开机持久化」可把当前配置保存为重启后自动恢复（平台信息实时读取）</span>"""

# ---------------- cpu.html：新卡片（调速器卡之后） ----------------
CARD_OLD = """      <div class="hint">vLLM 推理场景常用 performance（消除调度器犹豫的升频延迟）；可选调速器列表按 sysfs 实时读取（intel_pstate / acpi-cpufreq / amd-pstate 通用）。</div>
    </div>
  </div>
</div>
"""
CARD_NEW = """      <div class="hint">vLLM 推理场景常用 performance（消除调度器犹豫的升频延迟）；可选调速器列表按 sysfs 实时读取（intel_pstate / acpi-cpufreq / amd-pstate 通用）。</div>
    </div>

    <!-- [cpu-persist-ui-1128] 开机持久化：把当前 CPU 配置保存成开机快照，重启后由 cpu-ctl-persist.service 恢复 -->
    <div class="card">
      <h3>开机持久化（重启后保持当前 CPU 配置）</h3>
      <div class="kv"><span class="k">状态</span><span class="v" id="cpuPersistState">–</span></div>
      <div class="kv"><span class="k">保存内容</span><span class="v" id="cpuPersistDetail">–</span></div>
      <div class="kv"><span class="k">保存时间</span><span class="v" id="cpuPersistSavedAt">–</span></div>
      <div class="btns">
        <button class="btn primary" onclick="cpuPersistSave()">保存当前配置并启用</button>
        <button class="btn" onclick="cpuPersistApply()">立即应用</button>
        <button class="btn warn" onclick="cpuPersistClear()">关闭持久化</button>
      </div>
      <div class="hint">
        启用后由 <code>cpu-ctl-persist.service</code>（systemd，开机 oneshot）按快照恢复：
        <b>在线核集合 / 调速器 / 频率上下限 / 睿频开关</b>。快照 = 点「保存」时的当前运行时状态；
        保存后再改这些项，重启会回到快照（想改就再点一次保存）。
      </div>
    </div>
  </div>
</div>
"""

# ---------------- cpu.html：渲染 ----------------
R_OLD = """  const tb = document.getElementById('cpuTurboBtn');
  if (tb) { tb.textContent = nt === '0' ? '关闭睿频' : '开启睿频'; tb.disabled = (nt !== '0' && nt !== '1'); }
"""
R_NEW = """  const tb = document.getElementById('cpuTurboBtn');
  if (tb) { tb.textContent = nt === '0' ? '关闭睿频' : '开启睿频'; tb.disabled = (nt !== '0' && nt !== '1'); }

  // [cpu-persist-ui-1128] 开机持久化状态（cpu-ctl status --json 的 persist 块）
  const ps = d.persist || {};
  const psOn = !!ps.enabled;
  const psSvc = ps.service || 'unknown';
  set('cpuPersistState',
    psOn ? ('已启用 · ' + (psSvc === 'enabled' ? 'systemd 开机自启' : '服务状态 ' + psSvc))
         : ('未启用 · 服务 ' + psSvc),
    psOn ? 'var(--ok)' : 'var(--tx2)');
  set('cpuPersistDetail', psOn
    ? ((ps.onlineCount || 0) + ' 核在线 · ' + (ps.governor || '?') + ' · '
       + (ps.minKhz ? cpuGHz(ps.minKhz) : '?') + ' ~ ' + (ps.maxKhz ? cpuGHz(ps.maxKhz) : '?') + ' GHz · 睿频 ' + (ps.turbo || '?'))
    : '–');
  set('cpuPersistSavedAt', psOn ? (ps.savedAt || '–') : '–');
"""

# ---------------- cpu.html：按钮函数 ----------------
F_OLD = """function cpuBench() {"""
F_NEW = """// [cpu-persist-ui-1128] 开机持久化：保存当前配置 / 立即应用 / 关闭
function cpuPersistSave() {
  if (!confirm('把当前 CPU 配置保存为开机默认？\\n（在线核集合 / 调速器 / 频率上下限 / 睿频；保存后每次开机自动应用）')) return;
  cpuCmd('persist_save', {}, '保存开机配置');
}
function cpuPersistApply() {
  if (!confirm('立即应用已保存的开机配置？\\n（会按快照覆盖当前 CPU 设置）')) return;
  cpuCmd('persist_apply', {}, '立即应用开机配置');
}
function cpuPersistClear() {
  if (!confirm('关闭开机持久化并删除已保存的配置？\\n（当前运行时设置不变，只是重启后不再自动恢复）')) return;
  cpuCmd('persist_clear', {}, '关闭开机持久化');
}

function cpuBench() {"""


def patch_file(path, pairs, dry):
    with open(path, "r", encoding="utf-8") as f:
        txt = f.read()
    if MARK in txt:
        print("[skip] %s 已含 %s" % (os.path.basename(path), MARK))
        return 0
    for name, old, new in pairs:
        n = txt.count(old)
        if n != 1:
            print("[fail] %s「%s」命中 %d 次（应为 1）——未做任何修改" % (os.path.basename(path), name, n))
            return 2
    for name, old, new in pairs:
        txt = txt.replace(old, new, 1)
    print("[ok] %s %d 处替换" % (os.path.basename(path), len(pairs)))
    if dry:
        return 0
    bak = path + ".bak-cpupersist-1128"
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    rc = patch_file(SERVER, [("cpuctl action 白名单", S_OLD, S_NEW)], args.check)
    if rc:
        return rc
    rc = patch_file(CPUHTML, [
        ("顶部说明", TOP_OLD, TOP_NEW),
        ("持久化卡片", CARD_OLD, CARD_NEW),
        ("渲染 persist", R_OLD, R_NEW),
        ("按钮函数", F_OLD, F_NEW),
    ], args.check)
    if rc:
        return rc
    print("[%s] 全部完成" % ("check" if args.check else "done"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
