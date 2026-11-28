#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[usage-daypick-1128] 每日明细点选日期 → 下方「每小时用量」显示该日（页面 r78）。

需求：「每日明细选中每日，下面每小时用量就显示选中的日期的」。

做法（前端交互 + 后端保留窗口）：
  1) 每日明细每行可点击（cursor:pointer、整行高亮 + 左侧色条），默认选中今天；
  2) 「每小时用量」按选中日期过滤：图表固定画该日 00:00–23:00 共 24 根柱（无记录的小时=0，
     表示该小时确实没有用量，不是缺数据），表格只列有记录的小时；
  3) 选中日期没有小时桶时如实提示「YYYY-MM-DD 没有小时级记录」；
  4) 后端 hours 保留窗口 48 小时 → 720 小时（30 天），让选最近 30 天内的日期都能看到小时数据。

幂等：已含 [usage-daypick-1128] 即跳过；--check 只预演。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
INDEX = os.path.join(ROOT, "index.html")
SERVER = os.path.join(ROOT, "server.js")
MARK = "[usage-daypick-1128]"

# ---------------- 后端：小时桶保留 30 天 ----------------
S_OLD = """const BILLING_MAX_HOURS = 48; // [usage-hourly-1128] 每小时桶保留最近 48 小时（前端默认看 24 小时，多留一天便于跨夜核对）"""
S_NEW = """const BILLING_MAX_HOURS = 720; // [usage-hourly-1128] 每小时桶保留最近 720 小时=30 天（[usage-daypick-1128] 起：每日明细可选任意一天查看该日每小时，保留窗口必须覆盖可选范围；720 桶 ≈ 100KB）"""

# ---------------- 前端 CSS ----------------
CSS_OLD = """        /* 每小时表行数少一档，滚动区再矮一点，两张表都能在一屏里露出来 */
        #usageHoursTable .usage-scroll { max-height: 300px; }
"""
CSS_NEW = """        /* 每小时表行数少一档，滚动区再矮一点，两张表都能在一屏里露出来 */
        #usageHoursTable .usage-scroll { max-height: 300px; }
        /* ===== [usage-daypick-1128] 每日明细可选日期，选中日决定下方「每小时用量」显示哪一天 =====
           整行可点 + 选中高亮（背景 + 左侧 3px 色条）；hover 规则在上面已有，选中态选择器更具体、优先级更高。 */
        .usage-scroll tbody tr.usage-day-row { cursor: pointer; }
        .usage-scroll tbody tr.is-selected {
            background: rgba(99,102,241,.12);
            box-shadow: inset 3px 0 0 var(--accent);
        }
        .usage-scroll tbody tr.is-selected:hover { background: rgba(99,102,241,.16); }
"""

# ---------------- 前端状态 + 函数 ----------------
STATE_OLD = """let usageLastBilling = null;
let usageDaysSig = '';
let usageHoursSig = null; // [usage-hourly-1128] 每小时用量的重绘指纹（与每日分开算）；初值必须是 null——
"""
STATE_NEW = """let usageLastBilling = null;
let usageDaysSig = '';
let usageSelectedDay = ''; // [usage-daypick-1128] 每日明细里选中的日期（YYYY-MM-DD；空 = 今天）
let usageHoursSig = null; // [usage-hourly-1128] 每小时用量的重绘指纹（与每日分开算）；初值必须是 null——
"""

FUNC_ANCHOR = """// [usage-hourly-1128] 每小时用量：堆叠柱（缓存命中 / 未命中 / 输出）+ 费用折线 + 明细表。"""
FUNC_NEW = """// [usage-daypick-1128] 选中日期相关的两个小工具
function usageTodayKey() {
    const n = new Date();
    return n.getFullYear() + '-' + String(n.getMonth() + 1).padStart(2, '0') + '-' + String(n.getDate()).padStart(2, '0');
}
// 点每日明细的某一行 → 下方「每小时用量」切到该日期（再次点同一行不做任何事）
function selectUsageDay(day) {
    if (!day || day === usageSelectedDay) return;
    usageSelectedDay = day;
    usageHoursSig = null; // 强制重绘（选中日期变了，即使小时数据没变）
    if (usageLastBilling) renderUsageStats(usageLastBilling);
}

// [usage-hourly-1128] 每小时用量：堆叠柱（缓存命中 / 未命中 / 输出）+ 费用折线 + 明细表。"""

# ---------------- renderUsageStats：签名掺选中日期 ----------------
SIG_OLD = """        const _todayK = (() => { const n = new Date(); return n.getFullYear() + '-' + String(n.getMonth() + 1).padStart(2, '0') + '-' + String(n.getDate()).padStart(2, '0'); })();
        const days = (b.days && typeof b.days === 'object') ? b.days : {};
        const keys = Object.keys(days).sort();
        const sig = keys.map(k => {
            const d = days[k];
            const v = (d.tokens.cached_input || 0) + ',' + (d.tokens.uncached_input || 0) + ',' + (d.tokens.output || 0) + ',' + (d.cost.total || 0);
            return k + ':' + (k === _todayK ? _nowMin + ':' : '') + v;
        }).join('|');
"""
SIG_NEW = """        const _todayK = (() => { const n = new Date(); return n.getFullYear() + '-' + String(n.getMonth() + 1).padStart(2, '0') + '-' + String(n.getDate()).padStart(2, '0'); })();
        const _selDay = usageSelectedDay || _todayK; // [usage-daypick-1128] 选中日变化也要重绘（更新高亮）
        const days = (b.days && typeof b.days === 'object') ? b.days : {};
        const keys = Object.keys(days).sort();
        const sig = _selDay + '#' + keys.map(k => {
            const d = days[k];
            const v = (d.tokens.cached_input || 0) + ',' + (d.tokens.uncached_input || 0) + ',' + (d.tokens.output || 0) + ',' + (d.cost.total || 0);
            return k + ':' + (k === _todayK ? _nowMin + ':' : '') + v;
        }).join('|');
"""

HSIG_OLD = """        const hsig = Object.keys(hrs).sort().map(k => {
            const d = hrs[k] || {};
            const t = d.tokens || {}, c = d.cost || {};
            const v = (t.cached_input || 0) + ',' + (t.uncached_input || 0) + ',' + (t.output || 0) + ',' + (c.total || 0);
            return k + ':' + (k === _curHourK ? _nowMin + ':' : '') + v;
        }).join('|');
"""
HSIG_NEW = """        const hsig = _selDay + '#' + Object.keys(hrs).sort().map(k => {
            const d = hrs[k] || {};
            const t = d.tokens || {}, c = d.cost || {};
            const v = (t.cached_input || 0) + ',' + (t.uncached_input || 0) + ',' + (t.output || 0) + ',' + (c.total || 0);
            return k + ':' + (k === _curHourK ? _nowMin + ':' : '') + v;
        }).join('|');
"""

# ---------------- 每日明细行：可点选 + 高亮 ----------------
ROW_OLD = """    const _now = new Date();
    const localToday = _now.getFullYear() + '-' + String(_now.getMonth() + 1).padStart(2, '0') + '-' + String(_now.getDate()).padStart(2, '0');
    let html = '<div class="usage-scroll" style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:12px">' +
        '<thead><tr style="color:var(--text-tertiary);text-align:left">' +
        '<th style="padding:6px 8px">日期</th>' +
"""
ROW_NEW = """    const _now = new Date();
    const localToday = _now.getFullYear() + '-' + String(_now.getMonth() + 1).padStart(2, '0') + '-' + String(_now.getDate()).padStart(2, '0');
    const selKey = usageSelectedDay || localToday; // [usage-daypick-1128] 高亮哪一行
    let html = '<div class="usage-scroll" style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:12px">' +
        '<thead><tr style="color:var(--text-tertiary);text-align:left">' +
        '<th style="padding:6px 8px">日期</th>' +
"""

ROWTR_OLD = """        sumAll += inTok + outTok; sumCost += (d.cost.total || 0);
        html += '<tr style="border-top:1px solid var(--border)">' +
            '<td style="padding:6px 8px;font-weight:600' + (isToday ? ';color:var(--green)' : '') + '">' + k + (isToday ? ' <span style="font-size:10px;font-weight:400">今天</span>' : '') + '</td>' +
"""
ROWTR_NEW = """        sumAll += inTok + outTok; sumCost += (d.cost.total || 0);
        const isSel = k === selKey;
        html += '<tr class="usage-day-row' + (isSel ? ' is-selected' : '') + '" data-day="' + k + '"' +
            ' onclick="selectUsageDay(\\'' + k + '\\')" title="点击查看 ' + k + ' 的每小时用量" style="border-top:1px solid var(--border)">' +
            '<td style="padding:6px 8px;font-weight:600' + (isToday ? ';color:var(--green)' : '') + '">' + k + (isToday ? ' <span style="font-size:10px;font-weight:400">今天</span>' : '') + '</td>' +
"""

# ---------------- 每日汇总文案 ----------------
HINT_OLD = """    if (hintEl) hintEl.textContent = '共 ' + keys.length + ' 天 · 表内滚动 · 合计 ' + billingTokenFmt(sumAll) + ' tokens · ' + cur0 + billingFmt(sumCost);"""
HINT_NEW = """    if (hintEl) hintEl.textContent = '共 ' + keys.length + ' 天 · 表内滚动 · 点日期查看该日每小时 · 合计 ' + billingTokenFmt(sumAll) + ' tokens · ' + cur0 + billingFmt(sumCost);"""

# ---------------- 每小时：按选中日期过滤 ----------------
HOUR_HEAD_OLD = """function renderUsageHours(b) {
    const hours = (b && b.hours && typeof b.hours === 'object') ? b.hours : {};
    const allKeys = Object.keys(hours).sort();
    const view = allKeys.slice(-24);
    const cur0 = (b && b.currency && b.currency !== 'CNY') ? b.currency + ' ' : '¥';
"""
HOUR_HEAD_NEW = """function renderUsageHours(b) {
    const hours = (b && b.hours && typeof b.hours === 'object') ? b.hours : {};
    const allKeys = Object.keys(hours).sort();
    // [usage-daypick-1128] 只看「每日明细」选中的那一天：图表固定画该日 00:00–23:00 共 24 根柱，
    // 无记录的小时按 0 画（表示该小时确实没有用量，不是缺数据）；整日无桶时走空态提示。
    const selDay = usageSelectedDay || usageTodayKey();
    const dayKeys = allKeys.filter(k => k.startsWith(selDay + ' '));
    const dayHas = dayKeys.length > 0;
    const view = dayHas ? Array.from({ length: 24 }, (_, h) => selDay + ' ' + String(h).padStart(2, '0') + ':00') : [];
    const cur0 = (b && b.currency && b.currency !== 'CNY') ? b.currency + ' ' : '¥';
"""

EMPTY_OLD = """        if (!view.length) {
            ctx.fillStyle = 'rgba(128,128,128,.5)';
            ctx.font = '13px sans-serif';
            ctx.textAlign = 'center';
            ctx.fillText('暂无每小时用量数据（本功能上线后开始累积）', W / 2, H / 2);
            if (hint) hint.textContent = '近 24 小时 · 按服务器本地时间归桶';
        } else {
            if (hint) hint.textContent = view.length === 1
                ? ('1 个有记录的小时 · ' + view[0].slice(5))
                : ('近 ' + view.length + ' 个有记录的小时 · ' + view[0].slice(5) + ' → ' + view[view.length - 1].slice(5));
            const data = view.map(k => {
"""
EMPTY_NEW = """        if (!view.length) {
            ctx.fillStyle = 'rgba(128,128,128,.5)';
            ctx.font = '13px sans-serif';
            ctx.textAlign = 'center';
            ctx.fillText(selDay + ' 没有小时级记录（小时桶自上线起累积）', W / 2, H / 2);
            if (hint) hint.textContent = selDay + ' · 无小时级记录';
        } else {
            if (hint) {
                let dayTok = 0;
                for (const k of dayKeys) {
                    const t = (hours[k] || {}).tokens || {};
                    dayTok += (t.cached_input || 0) + (t.uncached_input || 0) + (t.output || 0);
                }
                hint.textContent = selDay + ' · 24 小时中 ' + dayKeys.length + ' 小时有记录 · 合计 ' + billingTokenFmt(dayTok) + ' tokens';
            }
            const data = view.map(k => {
"""

TABLE_OLD = """    // 明细表：最近 48 个有记录的小时（与后端 BILLING_MAX_HOURS 一致），倒序
    const box = document.getElementById('usageHoursTable');
    if (!box) return;
    const _prevScroll = (() => { const el = box.querySelector('.usage-scroll'); return el ? el.scrollTop : 0; })();
    const rows = allKeys.slice(-48).reverse();
    if (!rows.length) {
        box.innerHTML = '<div style="font-size:12px;color:var(--text-tertiary);padding:8px 0">暂无每小时用量记录（产生请求后自动按小时记录）</div>';
        return;
    }
"""
TABLE_NEW = """    // 明细表：选中日期里有记录的小时，倒序（[usage-daypick-1128] 不再是「最近 48 小时」全局窗口）
    const box = document.getElementById('usageHoursTable');
    if (!box) return;
    const _prevScroll = (() => { const el = box.querySelector('.usage-scroll'); return el ? el.scrollTop : 0; })();
    const rows = dayKeys.slice().reverse();
    if (!rows.length) {
        box.innerHTML = '<div style="font-size:12px;color:var(--text-tertiary);padding:8px 0">' + selDay + ' 没有小时级记录（产生请求后自动按小时记录；小时桶只保留最近 30 天）</div>';
        return;
    }
"""

# ---------------- 版本号 ----------------
VER_OLD = "const PAGE_VERSION = '20261128-r77'; // r77 = 修复每日明细「滚动条拉不动」+ 滚动条可见[usage-scrollfix-1128]"
VER_NEW = ("const PAGE_VERSION = '20261128-r78'; "
           "// r78 = 每日明细可选日期，下方「每小时用量」跟随所选日期[usage-daypick-1128]"
           "（需求=「每日明细选中每日，下面每小时用量就显示选中的日期的」）。"
           "① 每日明细整行可点（cursor:pointer、选中行背景高亮 + 左侧 3px 色条），默认选中今天；"
           "② 「每小时用量」按选中日期过滤：图表固定画该日 00:00–23:00 共 24 根柱（无记录的小时=0，表示该小时确实没有用量），"
           "表格只列有记录的小时，标题写明「YYYY-MM-DD · 24 小时中 N 小时有记录 · 合计 X tokens」；"
           "③ 该日无小时桶时如实显示「YYYY-MM-DD 没有小时级记录」；④ 后端小时桶保留窗口 48 小时 → 720 小时（30 天），"
           "让每日明细里最近 30 天的日期都能查到小时数据。 "
           "// r77 = 修复每日明细「滚动条拉不动」+ 滚动条可见[usage-scrollfix-1128]")

PAIRS = [
    ("每日明细行可点选", ROW_OLD, ROW_NEW),
    ("每日行 tr 选中态", ROWTR_OLD, ROWTR_NEW),
    ("每日汇总文案", HINT_OLD, HINT_NEW),
    ("每小时按选中日过滤", HOUR_HEAD_OLD, HOUR_HEAD_NEW),
    ("每小时空态/hint", EMPTY_OLD, EMPTY_NEW),
    ("每小时表格按日", TABLE_OLD, TABLE_NEW),
]


def patch_index(dry=True):
    with open(INDEX, "r", encoding="utf-8") as f:
        txt = f.read()
    if MARK in txt:
        print("[skip] index.html 已含 %s" % MARK)
        return 0
    for name, old, new in PAIRS:
        n = txt.count(old)
        if n != 1:
            print("[fail] index.html「%s」命中 %d 次（应为 1）——未做任何修改" % (name, n))
            return 2
    # 额外三处（状态变量 / 函数 / 签名）；先做 CSS 与状态
    for name, old, new in [
        ("状态变量", STATE_OLD, STATE_NEW),
        ("selectUsageDay 函数", FUNC_ANCHOR, FUNC_NEW),
        ("每日签名掺选中日", SIG_OLD, SIG_NEW),
        ("每小时签名掺选中日", HSIG_OLD, HSIG_NEW),
        ("CSS 选中态", CSS_OLD, CSS_NEW),
        ("PAGE_VERSION r78", VER_OLD, VER_NEW),
    ]:
        n = txt.count(old)
        if n != 1:
            print("[fail] index.html「%s」命中 %d 次（应为 1）——未做任何修改" % (name, n))
            return 2
        txt = txt.replace(old, new, 1)
    for name, old, new in PAIRS:
        txt = txt.replace(old, new, 1)
    if dry:
        print("[check] index.html 预演通过（%d 处替换）" % (len(PAIRS) + 6))
        return 0
    bak = INDEX + ".bak-daypick-1128"
    if not os.path.exists(bak):
        shutil.copy2(INDEX, bak)
        print("[bak] index.html -> %s" % os.path.basename(bak))
    with open(INDEX, "w", encoding="utf-8") as f:
        f.write(txt)
    print("[done] index.html 已写入（%d 处替换）" % (len(PAIRS) + 6))
    return 0


def patch_server(dry=True):
    with open(SERVER, "r", encoding="utf-8") as f:
        txt = f.read()
    if S_NEW in txt:
        print("[skip] server.js 已是 720 小时窗口")
        return 0
    n = txt.count(S_OLD)
    if n != 1:
        print("[fail] server.js「BILLING_MAX_HOURS」命中 %d 次（应为 1）——未做任何修改" % n)
        return 2
    if dry:
        print("[check] server.js 预演通过（48 → 720）")
        return 0
    bak = SERVER + ".bak-daypick-1128"
    if not os.path.exists(bak):
        shutil.copy2(SERVER, bak)
        print("[bak] server.js -> %s" % os.path.basename(bak))
    with open(SERVER, "w", encoding="utf-8") as f:
        f.write(txt.replace(S_OLD, S_NEW, 1))
    print("[done] server.js 已写入（BILLING_MAX_HOURS 48 → 720）")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    rc = patch_index(dry=args.check)
    if rc:
        return rc
    return patch_server(dry=args.check)


if __name__ == "__main__":
    sys.exit(main())
