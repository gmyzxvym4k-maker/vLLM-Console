#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[usage-ui-1128] 用量统计页界面/显示优化（纯前端，改 index.html，不需重启控制台）。

实测现状（1600px 视口，线上 r75）：
  · 页面总高 3541px：每日明细表把 68 天全量铺开、卡高 2229px，刚加的「每小时用量」被推到 y≈3018；
  · 计费单价卡与「每日 Tokens 走势」同高（363px）但内容只有 4 行 + 图例，中部大片空白；
  · 每小时卡只有 1 小时数据时，hint 显示「近 1 个有记录的小时 · 11-28 10:00 → 11-28 10:00」（首尾重复）。

改法：
  1) 长表格统一收进固定高度滚动区 .usage-scroll（表头吸顶），每日明细 2229 → 约 430px，
     每小时表同样限高；标题右侧给一行汇总（共 N 天 · 合计 tokens · 费用），不用滚到底看合计行；
  2) 计费单价卡改 flex 列、图例贴底（margin-top:auto），与走势卡等高时不再中部留白；
  3) 每小时 hint 单小时只写一次时间。

幂等：已含 [usage-ui-1128] 即跳过；--check 只预演。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
INDEX = os.path.join(ROOT, "index.html")
MARK = "[usage-ui-1128]"

# ---------- 1) CSS ----------
CSS_OLD = """        .dash-allhidden-bar {
            display: none; align-items: center; gap: 8px;
            font-size: 12px; color: var(--text-tertiary);
            padding: 10px 12px; border: 1px dashed var(--border); border-radius: 10px;
            margin-bottom: 12px;
        }
"""
CSS_NEW = CSS_OLD + """
        /* ===== [usage-ui-1128] 用量统计页显示优化 =====
           ① 每日明细原本把 68 天全量铺开（卡高 2229px），整页被撑到 3541px，每小时用量被推到 y≈3018；
              长表格统一收进固定高度滚动区，表头吸顶（th 必须有背景色，否则滚过的行会从表头底下透出来），
              整页高度降到约 1500px，两张明细表在首屏内就能看到表头与汇总。
           ② 计费单价卡与「每日 Tokens 走势」同高（363px）但内容只有 4 行 + 图例，中部大片空白——
              卡内改 flex 列、图例 margin-top:auto 贴底，与走势卡同高时不再留白。 */
        .usage-scroll {
            /* 430px = 表头 + 12 整行：420 会在一行中间截断（半行看着像被裁坏） */
            max-height: 430px;
            overflow: auto;
            overscroll-behavior: contain;
            scrollbar-width: thin;
        }
        .usage-scroll::-webkit-scrollbar { width: 8px; height: 8px; }
        .usage-scroll::-webkit-scrollbar-thumb { background: var(--border); border-radius: 4px; }
        .usage-scroll::-webkit-scrollbar-track { background: transparent; }
        .usage-scroll table thead th {
            position: sticky; top: 0; z-index: 2;
            background: var(--bg-card);
            box-shadow: inset 0 -1px 0 var(--border);
        }
        /* 行悬停高亮：6 列数字横排，靠眼睛对齐容易串行（深浅色主题用同一个半透明灰） */
        .usage-scroll tbody tr:hover { background: rgba(128,128,128,.10); }
        /* 每小时表行数少一档，滚动区再矮一点，两张表都能在一屏里露出来 */
        #usageHoursTable .usage-scroll { max-height: 300px; }
"""

# ---------- 2) 计费单价卡（flex 列、图例贴底） ----------
PRICE_OLD = """                <div class="card">
                    <div class="card-header"><h3 style="font-size:14px;font-weight:600">计费单价（每 1M tokens）</h3></div>
                    <div class="card-body" style="padding:var(--space-3) var(--space-4)">
                        <div id="usagePriceRow" style="display:flex;flex-direction:column;gap:var(--space-2)">--</div>
                        <div style="margin-top:var(--space-3);padding-top:var(--space-3);border-top:1px solid var(--border)">
"""
PRICE_NEW = """                <div class="card" style="display:flex;flex-direction:column">
                    <div class="card-header"><h3 style="font-size:14px;font-weight:600">计费单价（每 1M tokens）</h3></div>
                    <div class="card-body" style="padding:var(--space-3) var(--space-4);display:flex;flex-direction:column;flex:1">
                        <div id="usagePriceRow" style="display:flex;flex-direction:column;gap:var(--space-2)">--</div>
                        <div style="margin-top:auto;padding-top:var(--space-3);border-top:1px solid var(--border)">
"""

# ---------- 3) 每日明细卡头：加汇总位 ----------
DAYS_HEAD_OLD = """            <!-- 每日明细表 -->
            <div class="card">
                <div class="card-header"><h3 style="font-size:14px;font-weight:600">每日明细</h3></div>
                <div class="card-body" style="padding:var(--space-2) var(--space-4) var(--space-4)">
                    <div id="usageDaysTable"></div>
                </div>
            </div>
"""
DAYS_HEAD_NEW = """            <!-- 每日明细表（[usage-ui-1128] 68 天全量铺开会把页面撑到 3500px：改成固定高度滚动区、
                 表头吸顶，标题右侧给一行汇总，不用滚到底去看合计行） -->
            <div class="card">
                <div class="card-header">
                    <h3 style="font-size:14px;font-weight:600">每日明细</h3>
                    <span id="usageDaysHint" style="font-size:11px;color:var(--text-tertiary)"></span>
                </div>
                <div class="card-body" style="padding:var(--space-2) var(--space-4) var(--space-4)">
                    <div id="usageDaysTable"></div>
                </div>
            </div>
"""

# ---------- 4) 每日明细：无数据清空汇总 ----------
DAYS_EMPTY_OLD = """    if (!keys.length) {
        box.innerHTML = '<div style="font-size:12px;color:var(--text-tertiary);padding:12px">暂无每日用量记录（产生请求后自动按天记录）</div>';
        return;
    }
"""
DAYS_EMPTY_NEW = """    if (!keys.length) {
        box.innerHTML = '<div style="font-size:12px;color:var(--text-tertiary);padding:12px">暂无每日用量记录（产生请求后自动按天记录）</div>';
        const hintEl = document.getElementById('usageDaysHint');
        if (hintEl) hintEl.textContent = '';
        return;
    }
"""

# ---------- 5) 每日明细：表格滚动容器 + 汇总 ----------
DAYS_HTML_OLD = """    let html = '<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:12px">' +
        '<thead><tr style="color:var(--text-tertiary);text-align:left">' +
        '<th style="padding:6px 8px">日期</th>' +
        '<th style="padding:6px 8px;text-align:right">缓存命中输入</th>' +
"""
DAYS_HTML_NEW = """    let html = '<div class="usage-scroll" style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:12px">' +
        '<thead><tr style="color:var(--text-tertiary);text-align:left">' +
        '<th style="padding:6px 8px">日期</th>' +
        '<th style="padding:6px 8px;text-align:right">缓存命中输入</th>' +
"""

DAYS_TAIL_OLD = """        '</tr></tfoot></table></div>';
    box.innerHTML = html;
}
function renderUsageChart(b) {
"""
DAYS_TAIL_NEW = """        '</tr></tfoot></table></div>';
    box.innerHTML = html;
    // [usage-ui-1128] 汇总搬到标题右侧：滚动区里的合计行要拉到底才看得见
    const hintEl = document.getElementById('usageDaysHint');
    if (hintEl) hintEl.textContent = '共 ' + keys.length + ' 天 · 合计 ' + billingTokenFmt(sumAll) + ' tokens · ' + cur0 + billingFmt(sumCost);
}
function renderUsageChart(b) {
"""

# ---------- 6) 每小时：表格滚动容器 ----------
HOUR_HTML_OLD = """    let html = '<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:12px">' +
        '<thead><tr style="color:var(--text-tertiary);text-align:left">' +
        '<th style="padding:6px 8px">时间</th>' +
"""
HOUR_HTML_NEW = """    let html = '<div class="usage-scroll" style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:12px">' +
        '<thead><tr style="color:var(--text-tertiary);text-align:left">' +
        '<th style="padding:6px 8px">时间</th>' +
"""

# ---------- 7) 每小时 hint：单小时不写两遍 ----------
HOUR_HINT_OLD = """            if (hint) hint.textContent = '近 ' + view.length + ' 个有记录的小时 · ' + view[0].slice(5) + ' → ' + view[view.length - 1].slice(5);
"""
HOUR_HINT_NEW = """            if (hint) hint.textContent = view.length === 1
                ? ('1 个有记录的小时 · ' + view[0].slice(5))
                : ('近 ' + view.length + ' 个有记录的小时 · ' + view[0].slice(5) + ' → ' + view[view.length - 1].slice(5));
"""

# ---------- 8) 版本号 ----------
VER_OLD = "const PAGE_VERSION = '20261128-r75'; // r75 = 用量统计新增「每小时用量」[usage-hourly-1128]"
VER_NEW = ("const PAGE_VERSION = '20261128-r76'; "
           "// r76 = 用量统计页界面/显示优化[usage-ui-1128]"
           "（需求=「优化界面和显示」）。"
           "① 页面被 68 行每日明细撑到 3541px、每小时用量被推到 y≈3018：`.usage-scroll` 固定高度滚动区（每日 420px / 每小时 300px、"
           "表头吸顶、细滚动条），每日明细卡高 2229→约 430px，整页降到约 1500px；标题右侧新增汇总「共 N 天 · 合计 X tokens · ¥Y」，"
           "不用滚到底看合计行。② 计费单价卡与每日走势卡同高（363px）但内容少、中部大片空白：卡内改 flex 列、图例贴底。"
           "③ 每小时 hint 单小时只写一次时间（原来首尾重复同一时刻）。④ 滚动区高度取 430px（= 表头 + 12 整行，420 会在行中间截断），表格行加悬停高亮（深浅色主题同用半透明灰）。纯前端改动，取数与轮询零改动。 "
           "// r75 = 用量统计新增「每小时用量」[usage-hourly-1128]")

PAIRS = [
    ("CSS（滚动区 + sticky 表头）", CSS_OLD, CSS_NEW),
    ("计费单价卡 flex 布局", PRICE_OLD, PRICE_NEW),
    ("每日明细卡头汇总位", DAYS_HEAD_OLD, DAYS_HEAD_NEW),
    ("每日明细无数据清空汇总", DAYS_EMPTY_OLD, DAYS_EMPTY_NEW),
    ("每日明细滚动容器", DAYS_HTML_OLD, DAYS_HTML_NEW),
    ("每日明细写汇总", DAYS_TAIL_OLD, DAYS_TAIL_NEW),
    ("每小时表滚动容器", HOUR_HTML_OLD, HOUR_HTML_NEW),
    ("每小时 hint 单小时", HOUR_HINT_OLD, HOUR_HINT_NEW),
    ("PAGE_VERSION r76", VER_OLD, VER_NEW),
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
    print("[ok] 9 处替换全部命中")
    if args.check:
        print("[check] 预演完成，未写盘")
        return 0
    bak = INDEX + ".bak-usageui-1128"
    if not os.path.exists(bak):
        shutil.copy2(INDEX, bak)
        print("[bak] index.html -> %s" % os.path.basename(bak))
    with open(INDEX, "w", encoding="utf-8") as f:
        f.write(txt)
    print("[done] index.html 已写入")
    return 0


if __name__ == "__main__":
    sys.exit(main())
