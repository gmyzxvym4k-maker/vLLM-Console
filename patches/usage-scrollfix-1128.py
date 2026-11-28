#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[usage-scrollfix-1128] 修复「每日明细滚动条拉不动」并让滚动条可见（页面 r77）。

根因（headless Chrome 实测）：
  · .usage-scroll 本身可滚（clientH 430 / scrollH 2170，scrollTop 可写）；
  · 但「今天」那一行每 500ms 都在增长 → renderUsageStats 的签名每次都变 → renderUsageDaysTable
    每次轮询都 innerHTML 重建 → 滚动位置被打回 0（实测：设 scrollTop=200 后下一拍就回 0，
    滚轮滚 120 也被吃掉）；用户看到的就是「拉不动 / 一拉就弹回顶部」。
  · 另外 macOS 的 overlay 滚动条默认隐藏，8px 细条 + 浅灰 thumb 很难找到。

修法：
  1) 签名里掺「当前分钟」：今天/本小时的行最多每分钟触发一次重建（数值仍会更新，只是粒度到分钟）；
  2) 重建前后保存/恢复 scrollTop（两者叠加，即使恰逢分钟边界重建也不会跳回顶部）；
  3) 滚动条改为始终显示（overflow-y: scroll）+ 10px 宽 + 深一点的 thumb + 浅色 track；
  4) 每日明细汇总文案加「表内滚动」提示。

幂等：已含 [usage-scrollfix-1128] 即跳过；--check 只预演。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
INDEX = os.path.join(ROOT, "index.html")
MARK = "[usage-scrollfix-1128]"

CSS_OLD = """        .usage-scroll {
            /* 430px = 表头 + 12 整行：420 会在一行中间截断（半行看着像被裁坏） */
            max-height: 430px;
            overflow: auto;
            overscroll-behavior: contain;
            scrollbar-width: thin;
        }
        .usage-scroll::-webkit-scrollbar { width: 8px; height: 8px; }
        .usage-scroll::-webkit-scrollbar-thumb { background: var(--border); border-radius: 4px; }
        .usage-scroll::-webkit-scrollbar-track { background: transparent; }
"""
CSS_NEW = """        .usage-scroll {
            /* 430px = 表头 + 12 整行：420 会在一行中间截断（半行看着像被裁坏） */
            max-height: 430px;
            /* [usage-scrollfix-1128] 纵向一律显示滚动条：macOS 的 overlay 滚动条默认隐藏，
               8px 细条 + 浅灰 thumb 用户根本找不到（反馈「滚动条拉不动」的第一层原因） */
            overflow-y: scroll;
            overflow-x: auto;
            overscroll-behavior: contain;
            scrollbar-width: thin;
        }
        .usage-scroll::-webkit-scrollbar { width: 10px; height: 10px; }
        .usage-scroll::-webkit-scrollbar-thumb { background: rgba(128,128,128,.45); border-radius: 5px; }
        .usage-scroll::-webkit-scrollbar-thumb:hover { background: rgba(128,128,128,.65); }
        .usage-scroll::-webkit-scrollbar-track { background: rgba(128,128,128,.08); border-radius: 5px; }
"""

SIG_OLD = """        // 每日明细表 + 图表（仅当 days 变化时重绘，避免 500ms 轮询空转）
        const days = (b.days && typeof b.days === 'object') ? b.days : {};
        const keys = Object.keys(days).sort();
        const sig = keys.map(k => {
            const d = days[k];
            return k + ':' + (d.tokens.cached_input || 0) + ',' + (d.tokens.uncached_input || 0) + ',' + (d.tokens.output || 0) + ',' + (d.cost.total || 0);
        }).join('|');
"""
SIG_NEW = """        // 每日明细表 + 图表（仅当 days 变化时重绘，避免 500ms 轮询空转）
        // [usage-scrollfix-1128] 今天的行每 500ms 都在增长：签名里掺「当前分钟」，让整表最多每分钟重建一次——
        // 否则每次重建都会把用户的滚动位置打回顶部（实测设 scrollTop=200 下一拍即归 0，表现为「滚动条拉不动」）。
        const _nowMin = Math.floor(Date.now() / 60000);
        const _todayK = (() => { const n = new Date(); return n.getFullYear() + '-' + String(n.getMonth() + 1).padStart(2, '0') + '-' + String(n.getDate()).padStart(2, '0'); })();
        const days = (b.days && typeof b.days === 'object') ? b.days : {};
        const keys = Object.keys(days).sort();
        const sig = keys.map(k => {
            const d = days[k];
            const v = (d.tokens.cached_input || 0) + ',' + (d.tokens.uncached_input || 0) + ',' + (d.tokens.output || 0) + ',' + (d.cost.total || 0);
            return k + ':' + (k === _todayK ? _nowMin + ':' : '') + v;
        }).join('|');
"""

HSIG_OLD = """        // [usage-hourly-1128] 每小时用量：独立签名，只有数据变化才重绘（与每日明细同一防抖口径）
        const hrs = (b.hours && typeof b.hours === 'object') ? b.hours : {};
        const hsig = Object.keys(hrs).sort().map(k => {
            const d = hrs[k] || {};
            const t = d.tokens || {}, c = d.cost || {};
            return k + ':' + (t.cached_input || 0) + ',' + (t.uncached_input || 0) + ',' + (t.output || 0) + ',' + (c.total || 0);
        }).join('|');
"""
HSIG_NEW = """        // [usage-hourly-1128] 每小时用量：独立签名，只有数据变化才重绘（与每日明细同一防抖口径）
        // [usage-scrollfix-1128] 本小时的行同理：分钟粒度重建，否则滚动位置每拍都会被重置
        const hrs = (b.hours && typeof b.hours === 'object') ? b.hours : {};
        const _curHourK = _todayK + ' ' + String(new Date().getHours()).padStart(2, '0') + ':00';
        const hsig = Object.keys(hrs).sort().map(k => {
            const d = hrs[k] || {};
            const t = d.tokens || {}, c = d.cost || {};
            const v = (t.cached_input || 0) + ',' + (t.uncached_input || 0) + ',' + (t.output || 0) + ',' + (c.total || 0);
            return k + ':' + (k === _curHourK ? _nowMin + ':' : '') + v;
        }).join('|');
"""

DAYS_HEAD_OLD = """function renderUsageDaysTable(b) {
    const box = document.getElementById('usageDaysTable');
    if (!box) return;
"""
DAYS_HEAD_NEW = """function renderUsageDaysTable(b) {
    const box = document.getElementById('usageDaysTable');
    if (!box) return;
    // [usage-scrollfix-1128] innerHTML 重建前记住滚动位置，重建后恢复
    const _prevScroll = (() => { const el = box.querySelector('.usage-scroll'); return el ? el.scrollTop : 0; })();
"""

DAYS_TAIL_OLD = """    box.innerHTML = html;
    // [usage-ui-1128] 汇总搬到标题右侧：滚动区里的合计行要拉到底才看得见
    const hintEl = document.getElementById('usageDaysHint');
    if (hintEl) hintEl.textContent = '共 ' + keys.length + ' 天 · 合计 ' + billingTokenFmt(sumAll) + ' tokens · ' + cur0 + billingFmt(sumCost);
"""
DAYS_TAIL_NEW = """    box.innerHTML = html;
    const _newScroll = box.querySelector('.usage-scroll');
    if (_newScroll && _prevScroll > 0) _newScroll.scrollTop = _prevScroll;
    // [usage-ui-1128] 汇总搬到标题右侧：滚动区里的合计行要拉到底才看得见
    const hintEl = document.getElementById('usageDaysHint');
    if (hintEl) hintEl.textContent = '共 ' + keys.length + ' 天 · 表内滚动 · 合计 ' + billingTokenFmt(sumAll) + ' tokens · ' + cur0 + billingFmt(sumCost);
"""

HOUR_HEAD_OLD = """    // 明细表：最近 48 个有记录的小时（与后端 BILLING_MAX_HOURS 一致），倒序
    const box = document.getElementById('usageHoursTable');
    if (!box) return;
"""
HOUR_HEAD_NEW = """    // 明细表：最近 48 个有记录的小时（与后端 BILLING_MAX_HOURS 一致），倒序
    const box = document.getElementById('usageHoursTable');
    if (!box) return;
    const _prevScroll = (() => { const el = box.querySelector('.usage-scroll'); return el ? el.scrollTop : 0; })();
"""

HOUR_TAIL_OLD = """    box.innerHTML = html;
}

async function resetBilling(scope) {
"""
HOUR_TAIL_NEW = """    box.innerHTML = html;
    const _newScroll = box.querySelector('.usage-scroll');
    if (_newScroll && _prevScroll > 0) _newScroll.scrollTop = _prevScroll;
}

async function resetBilling(scope) {
"""

VER_OLD = "const PAGE_VERSION = '20261128-r76'; // r76 = 用量统计页界面/显示优化[usage-ui-1128]"
VER_NEW = ("const PAGE_VERSION = '20261128-r77'; "
           "// r77 = 修复每日明细「滚动条拉不动」+ 滚动条可见[usage-scrollfix-1128]"
           "（用户反馈=「每日明细 滚动条 无法下拉」）。"
           "根因：滚动区本身可滚（clientH 430 / scrollH 2170），但「今天」那一行每 500ms 增长 → 表格签名每拍都变 → "
           "renderUsageDaysTable 每次轮询 innerHTML 重建 → 滚动位置被打回 0（实测设 scrollTop=200 下一拍即归 0），"
           "叠加 macOS overlay 滚动条默认隐藏 + 8px 浅灰 thumb 找不到。"
           "修法：① 签名里掺「当前分钟」，今天/本小时最多每分钟重建一次；② 重建前后保存/恢复 scrollTop；"
           "③ overflow-y: scroll 始终显示、滚动条加宽到 10px、thumb 加深；④ 每日汇总文案加「表内滚动」。 "
           "// r76 = 用量统计页界面/显示优化[usage-ui-1128]")

PAIRS = [
    ("CSS 滚动条可见化", CSS_OLD, CSS_NEW),
    ("每日签名分钟粒度", SIG_OLD, SIG_NEW),
    ("每小时签名分钟粒度", HSIG_OLD, HSIG_NEW),
    ("每日表记录滚动位置", DAYS_HEAD_OLD, DAYS_HEAD_NEW),
    ("每日表恢复滚动位置 + 文案", DAYS_TAIL_OLD, DAYS_TAIL_NEW),
    ("每小时表记录滚动位置", HOUR_HEAD_OLD, HOUR_HEAD_NEW),
    ("每小时表恢复滚动位置", HOUR_TAIL_OLD, HOUR_TAIL_NEW),
    ("PAGE_VERSION r77", VER_OLD, VER_NEW),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    with open(INDEX, "r", encoding="utf-8") as f:
        txt = f.read()
    if MARK in txt:
        print("[skip] 已含 %s" % MARK)
        return 0
    for name, old, new in PAIRS:
        n = txt.count(old)
        if n != 1:
            print("[fail] 「%s」命中 %d 次（应为 1）——未做任何修改" % (name, n))
            return 2
    for name, old, new in PAIRS:
        txt = txt.replace(old, new, 1)
    print("[ok] %d 处替换全部命中" % len(PAIRS))
    if args.check:
        print("[check] 预演完成，未写盘")
        return 0
    bak = INDEX + ".bak-scrollfix-1128"
    if not os.path.exists(bak):
        shutil.copy2(INDEX, bak)
        print("[bak] index.html -> %s" % os.path.basename(bak))
    with open(INDEX, "w", encoding="utf-8") as f:
        f.write(txt)
    print("[done] index.html 已写入")
    return 0


if __name__ == "__main__":
    sys.exit(main())
