#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[usage-hourly-1128] 用量统计：每日用量之下新增「每小时用量」。

后端（server.js）
  · billing-state.json 新增 hours 桶（键 = `YYYY-MM-DD HH:00`，服务器本地时间），
    与每日同口径、同单价，只保留最近 48 个小时；
  · /v1/internal/stats 的 billing 增加 hours 字段（vLLM / SGLang 两条分支都加）；
前端（index.html）
  · 「每日明细」卡之后新增「每小时用量」卡：堆叠柱图（缓存命中/未命中/输出 + 费用线）
    + 小时明细表（最近 48 个有记录的小时，倒序）；数据源 s.billing.hours。

幂等：文件内已含 [usage-hourly-1128] 即跳过；--check 只预演不写盘。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "server.js")
INDEX = os.path.join(ROOT, "index.html")
MARK = "[usage-hourly-1128]"

# ============================ server.js ============================

S1_OLD = """const BILLING_MAX_DAYS = 120; // 最多保留最近 120 个有费用的日期
const BILLING_DAY_FIELDS = ['cached_input', 'uncached_input', 'output'];
"""
S1_NEW = """const BILLING_MAX_DAYS = 120; // 最多保留最近 120 个有费用的日期
const BILLING_MAX_HOURS = 48; // [usage-hourly-1128] 每小时桶保留最近 48 小时（前端默认看 24 小时，多留一天便于跨夜核对）
const BILLING_DAY_FIELDS = ['cached_input', 'uncached_input', 'output'];
"""

S2_OLD = """function ensureBillingDay(st, date) {
  if (!st.days || typeof st.days !== 'object') st.days = {};
  if (!st.days[date] || typeof st.days[date].cost !== 'object') st.days[date] = BILLING_ZERO_BUCKET();
  return st.days[date];
}
"""
S2_NEW = S2_OLD + """
// [usage-hourly-1128] 每小时用量：桶键 = 服务器本地时间 `YYYY-MM-DD HH:00`。
// 与每日桶同构（cost/tokens 三字段），同一笔增量进 day 桶时顺带记一份到这里。
function billingHourKey(d) {
  const t = d || new Date();
  const p = n => String(n).padStart(2, '0');
  return t.getFullYear() + '-' + p(t.getMonth() + 1) + '-' + p(t.getDate()) + ' ' + p(t.getHours()) + ':00';
}

function ensureBillingHour(st, hour) {
  if (!st.hours || typeof st.hours !== 'object') st.hours = {};
  if (!st.hours[hour] || typeof st.hours[hour].cost !== 'object') st.hours[hour] = BILLING_ZERO_BUCKET();
  return st.hours[hour];
}
"""

S3_OLD = """// 09-06 性能修复：billing-state.json 原来每次 stats 请求都 readFileSync+writeFileSync"""
S3_NEW = """// [usage-hourly-1128] 输出用：附加 total（与 buildBillingDays 同构），键为 `YYYY-MM-DD HH:00`。
function buildBillingHours(st) {
  const hours = {};
  for (const [hour, bk] of Object.entries((st && st.hours) || {})) {
    const c = bk.cost || {}, tk = bk.tokens || {};
    hours[hour] = {
      cost: {
        cached_input: c.cached_input || 0,
        uncached_input: c.uncached_input || 0,
        output: c.output || 0,
        total: (c.cached_input || 0) + (c.uncached_input || 0) + (c.output || 0)
      },
      tokens: {
        cached_input: tk.cached_input || 0,
        uncached_input: tk.uncached_input || 0,
        output: tk.output || 0
      }
    };
  }
  return hours;
}

// 09-06 性能修复：billing-state.json 原来每次 stats 请求都 readFileSync+writeFileSync"""

S4_OLD = """      if (!st.days || typeof st.days !== 'object') st.days = {};
      __billingStateMem = st;
"""
S4_NEW = """      if (!st.days || typeof st.days !== 'object') st.days = {};
      if (!st.hours || typeof st.hours !== 'object') st.hours = {}; // [usage-hourly-1128]
      __billingStateMem = st;
"""

S5_OLD = """  const st = { current: BILLING_ZERO_BUCKET(), history: BILLING_ZERO_BUCKET(), lastRaw: {} };
  st.days = {};
"""
S5_NEW = """  const st = { current: BILLING_ZERO_BUCKET(), history: BILLING_ZERO_BUCKET(), lastRaw: {} };
  st.days = {};
  st.hours = {}; // [usage-hourly-1128]
"""

S6_OLD = """    // 只保留最近 BILLING_MAX_DAYS 个有费用的日期
    const dayKeys = Object.keys(st.days).sort();
    while (dayKeys.length > BILLING_MAX_DAYS) delete st.days[dayKeys.shift()];
"""
S6_NEW = """    // 只保留最近 BILLING_MAX_DAYS 个有费用的日期
    const dayKeys = Object.keys(st.days).sort();
    while (dayKeys.length > BILLING_MAX_DAYS) delete st.days[dayKeys.shift()];
    // [usage-hourly-1128] 同一笔增量再记一份到「当前小时」桶，并裁掉过老的桶
    const hour = ensureBillingHour(st, billingHourKey());
    for (const f of BILLING_DAY_FIELDS) {
      hour.cost[f] = (hour.cost[f] || 0) + delta[f] / 1e6 * p[f];
      hour.tokens[f] = (hour.tokens[f] || 0) + delta[f];
    }
    const hourKeys = Object.keys(st.hours).sort();
    while (hourKeys.length > BILLING_MAX_HOURS) delete st.hours[hourKeys.shift()];
"""

S7_OLD = """              b.days = buildBillingDays(st); // 每日费用明细（持久化，可手动删除）
              sg.billing = b;
"""
S7_NEW = """              b.days = buildBillingDays(st); // 每日费用明细（持久化，可手动删除）
              b.hours = buildBillingHours(st); // [usage-hourly-1128] 每小时用量（最近 48 小时）
              sg.billing = b;
"""

S8_OLD = """            b.days = buildBillingDays(st); // 每日费用明细（持久化，可手动删除）
            result.billing = b;
"""
S8_NEW = """            b.days = buildBillingDays(st); // 每日费用明细（持久化，可手动删除）
            b.hours = buildBillingHours(st); // [usage-hourly-1128] 每小时用量（最近 48 小时）
            result.billing = b;
"""

S9_OLD = """        res.end(JSON.stringify({ success: true, deleted, days: buildBillingDays(st) }));"""
S9_NEW = """        res.end(JSON.stringify({ success: true, deleted, days: buildBillingDays(st), hours: buildBillingHours(st) }));"""

# ============================ index.html ============================

H1_OLD = """            <!-- 每日明细表 -->
            <div class="card">
                <div class="card-header"><h3 style="font-size:14px;font-weight:600">每日明细</h3></div>
                <div class="card-body" style="padding:var(--space-2) var(--space-4) var(--space-4)">
                    <div id="usageDaysTable"></div>
                </div>
            </div>
        </div>
"""
H1_NEW = """            <!-- 每日明细表 -->
            <div class="card">
                <div class="card-header"><h3 style="font-size:14px;font-weight:600">每日明细</h3></div>
                <div class="card-body" style="padding:var(--space-2) var(--space-4) var(--space-4)">
                    <div id="usageDaysTable"></div>
                </div>
            </div>

            <!-- 每小时用量（[usage-hourly-1128]）：在每日明细之下再给一层「按小时」的粒度。
                 数据源 = /v1/internal/stats 的 s.billing.hours（后端 billing-state.json 的 hours 桶，
                 与每日同口径：cached / uncached / output + 按入账时点单价算出的费用，服务器本地时间归桶）。
                 图表只画「有记录的小时」（最近 24 个）：hours 从本功能上线起累积，补空桶会画出一条假平线；
                 明细表列最近 48 个有记录的小时（与后端 BILLING_MAX_HOURS 保留窗口一致）。 -->
            <div class="card" style="margin-top:var(--space-3)">
                <div class="card-header">
                    <h3 style="font-size:14px;font-weight:600">每小时用量</h3>
                    <span id="usageHourHint" style="font-size:11px;color:var(--text-tertiary)">近 24 小时 · 按服务器本地时间归桶</span>
                </div>
                <div class="card-body" style="padding:var(--space-3) var(--space-4)">
                    <canvas id="usageHourChart" width="900" height="220" style="width:100%;height:220px"></canvas>
                    <div id="usageHoursTable" style="margin-top:var(--space-3)"></div>
                </div>
            </div>
        </div>
"""

H2_OLD = """let usageLastBilling = null;
let usageDaysSig = '';
"""
H2_NEW = """let usageLastBilling = null;
let usageDaysSig = '';
let usageHoursSig = null; // [usage-hourly-1128] 每小时用量的重绘指纹（与每日分开算）；初值必须是 null——
// hours 桶从本功能上线才开始累积，首次渲染时 hsig 也是空串，若初值写 '' 会与空数据「相等」而永不渲染，卡片一片空白
"""

H3_OLD = """        if (sig !== usageDaysSig) {
            usageDaysSig = sig;
            renderUsageDaysTable(b);
            renderUsageChart(b);
        }
"""
H3_NEW = """        if (sig !== usageDaysSig) {
            usageDaysSig = sig;
            renderUsageDaysTable(b);
            renderUsageChart(b);
        }
        // [usage-hourly-1128] 每小时用量：独立签名，只有数据变化才重绘（与每日明细同一防抖口径）
        const hrs = (b.hours && typeof b.hours === 'object') ? b.hours : {};
        const hsig = Object.keys(hrs).sort().map(k => {
            const d = hrs[k] || {};
            const t = d.tokens || {}, c = d.cost || {};
            return k + ':' + (t.cached_input || 0) + ',' + (t.uncached_input || 0) + ',' + (t.output || 0) + ',' + (c.total || 0);
        }).join('|');
        if (hsig !== usageHoursSig) {
            usageHoursSig = hsig;
            renderUsageHours(b);
        }
"""

H4_OLD = """async function resetBilling(scope) {"""

H4_NEW = """// [usage-hourly-1128] 每小时用量：堆叠柱（缓存命中 / 未命中 / 输出）+ 费用折线 + 明细表。
// 只画「有记录的小时」（最多 24 个），不补空桶——hours 桶从本功能上线才开始累积，
// 补 0 会在图上画出一条「有 24 小时、但大部分是 0」的假平线，比空图更容易误读。
function renderUsageHours(b) {
    const hours = (b && b.hours && typeof b.hours === 'object') ? b.hours : {};
    const allKeys = Object.keys(hours).sort();
    const view = allKeys.slice(-24);
    const cur0 = (b && b.currency && b.currency !== 'CNY') ? b.currency + ' ' : '¥';
    const canvas = document.getElementById('usageHourChart');
    const hint = document.getElementById('usageHourHint');
    // 无 2d 上下文（元素异常/环境不支持）时只跳过绘图，下面的明细表照常渲染
    const ctx = (canvas && canvas.getContext) ? canvas.getContext('2d') : null;
    if (ctx) {
        const W = canvas.width, H = canvas.height;
        ctx.clearRect(0, 0, W, H);
        if (!view.length) {
            ctx.fillStyle = 'rgba(128,128,128,.5)';
            ctx.font = '13px sans-serif';
            ctx.textAlign = 'center';
            ctx.fillText('暂无每小时用量数据（本功能上线后开始累积）', W / 2, H / 2);
            if (hint) hint.textContent = '近 24 小时 · 按服务器本地时间归桶';
        } else {
            if (hint) hint.textContent = '近 ' + view.length + ' 个有记录的小时 · ' + view[0].slice(5) + ' → ' + view[view.length - 1].slice(5);
            const data = view.map(k => {
                const d = hours[k] || {};
                const t = d.tokens || {}, c = d.cost || {};
                return {
                    k: k,
                    cached: t.cached_input || 0,
                    uncached: t.uncached_input || 0,
                    output: t.output || 0,
                    cost: c.total != null ? c.total : ((c.cached_input || 0) + (c.uncached_input || 0) + (c.output || 0))
                };
            });
            const padL = 56, padR = 56, padT = 16, padB = 34;
            const plotW = W - padL - padR, plotH = H - padT - padB;
            const maxTok = Math.max(1, ...data.map(d => d.cached + d.uncached + d.output));
            const maxCost = Math.max(1e-9, ...data.map(d => d.cost));
            const n = data.length;
            const slot = plotW / n;
            const barW = Math.min(28, slot * 0.6);
            // 网格 + 左轴（tokens）
            ctx.strokeStyle = 'rgba(128,128,128,.15)';
            ctx.fillStyle = 'rgba(128,128,128,.7)';
            ctx.font = '10px sans-serif';
            ctx.lineWidth = 1;
            for (let i = 0; i <= 4; i++) {
                const y = padT + plotH - plotH * i / 4;
                ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
                ctx.textAlign = 'right';
                ctx.fillText(billingTokenFmt(maxTok * i / 4), padL - 6, y + 3);
            }
            // 堆叠柱
            const colors = { cached: '#34d399', uncached: '#fb923c', output: '#a78bfa' };
            data.forEach((d, i) => {
                const x = padL + slot * i + (slot - barW) / 2;
                let yCursor = padT + plotH;
                const segs = [[d.cached, colors.cached], [d.uncached, colors.uncached], [d.output, colors.output]];
                for (const seg of segs) {
                    const h = plotH * seg[0] / maxTok;
                    if (h > 0) { ctx.fillStyle = seg[1]; ctx.fillRect(x, yCursor - h, barW, h); yCursor -= h; }
                }
                if (n <= 14 || i % Math.ceil(n / 10) === 0 || i === n - 1) {
                    ctx.fillStyle = 'rgba(128,128,128,.7)';
                    ctx.textAlign = 'center';
                    ctx.fillText(d.k.slice(11, 16), x + barW / 2, H - padB + 14);
                }
            });
            // 费用折线（右轴）：没有单价配置时费用恒 0，不画线也不画右轴，避免 0/0 造出假刻度
            if (maxCost > 0) {
                ctx.strokeStyle = '#60a5fa';
                ctx.lineWidth = 2;
                ctx.beginPath();
                data.forEach((d, i) => {
                    const x = padL + slot * i + slot / 2;
                    const y = padT + plotH - plotH * d.cost / maxCost;
                    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
                });
                ctx.stroke();
                ctx.fillStyle = '#60a5fa';
                ctx.textAlign = 'left';
                for (let i = 0; i <= 4; i++) {
                    const y = padT + plotH - plotH * i / 4;
                    ctx.fillText((maxCost * i / 4).toFixed(2), W - padR + 6, y + 3);
                }
            }
        }
    }
    // 明细表：最近 48 个有记录的小时（与后端 BILLING_MAX_HOURS 一致），倒序
    const box = document.getElementById('usageHoursTable');
    if (!box) return;
    const rows = allKeys.slice(-48).reverse();
    if (!rows.length) {
        box.innerHTML = '<div style="font-size:12px;color:var(--text-tertiary);padding:8px 0">暂无每小时用量记录（产生请求后自动按小时记录）</div>';
        return;
    }
    const _now = new Date();
    const todayPrefix = _now.getFullYear() + '-' + String(_now.getMonth() + 1).padStart(2, '0') + '-' + String(_now.getDate()).padStart(2, '0');
    const nowHour = String(_now.getHours()).padStart(2, '0');
    let html = '<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:12px">' +
        '<thead><tr style="color:var(--text-tertiary);text-align:left">' +
        '<th style="padding:6px 8px">时间</th>' +
        '<th style="padding:6px 8px;text-align:right">缓存命中输入</th>' +
        '<th style="padding:6px 8px;text-align:right">未命中输入</th>' +
        '<th style="padding:6px 8px;text-align:right">输出</th>' +
        '<th style="padding:6px 8px;text-align:right">总 Tokens</th>' +
        '<th style="padding:6px 8px;text-align:right">费用</th>' +
        '</tr></thead><tbody>';
    let sumAll = 0, sumCost = 0;
    for (const k of rows) {
        const d = hours[k] || {};
        const tk = d.tokens || {}, c = d.cost || {};
        const inTok = (tk.cached_input || 0) + (tk.uncached_input || 0);
        const outTok = tk.output || 0;
        const cTot = c.total != null ? c.total : ((c.cached_input || 0) + (c.uncached_input || 0) + (c.output || 0));
        sumAll += inTok + outTok; sumCost += cTot;
        const isNow = k === (todayPrefix + ' ' + nowHour + ':00');
        html += '<tr style="border-top:1px solid var(--border)">' +
            '<td style="padding:6px 8px;font-weight:600' + (isNow ? ';color:var(--green)' : '') + '">' + k + (isNow ? ' <span style="font-size:10px;font-weight:400">本小时</span>' : '') + '</td>' +
            '<td style="padding:6px 8px;text-align:right;color:var(--green);font-variant-numeric:tabular-nums">' + billingTokenFmt(tk.cached_input || 0) + '</td>' +
            '<td style="padding:6px 8px;text-align:right;color:var(--orange);font-variant-numeric:tabular-nums">' + billingTokenFmt(tk.uncached_input || 0) + '</td>' +
            '<td style="padding:6px 8px;text-align:right;color:var(--violet);font-variant-numeric:tabular-nums">' + billingTokenFmt(outTok) + '</td>' +
            '<td style="padding:6px 8px;text-align:right;font-weight:700;color:var(--blue);font-variant-numeric:tabular-nums">' + billingTokenFmt(inTok + outTok) + '</td>' +
            '<td style="padding:6px 8px;text-align:right;font-weight:700;color:var(--blue);font-variant-numeric:tabular-nums">' + cur0 + billingFmt(cTot) + '</td>' +
            '</tr>';
    }
    html += '</tbody><tfoot><tr style="border-top:2px solid var(--border);font-weight:700">' +
        '<td style="padding:6px 8px">合计（' + rows.length + ' 小时）</td>' +
        '<td colspan="3"></td>' +
        '<td style="padding:6px 8px;text-align:right;color:var(--blue);font-variant-numeric:tabular-nums">' + billingTokenFmt(sumAll) + '</td>' +
        '<td style="padding:6px 8px;text-align:right;color:var(--blue);font-variant-numeric:tabular-nums">' + cur0 + billingFmt(sumCost) + '</td>' +
        '</tr></tfoot></table></div>';
    box.innerHTML = html;
}

async function resetBilling(scope) {"""

H5_OLD = "const PAGE_VERSION = '20261128-r74'; // r74 = 卡片内所有进度条统一到同一条水平线[kpi-bar-align-1128]"
H5_NEW = ("const PAGE_VERSION = '20261128-r75'; "
          "// r75 = 用量统计新增「每小时用量」[usage-hourly-1128]"
          "（需求=「每日用量下增加一个每小时用量」）。"
          "后端 billing-state.json 新增 hours 桶（键 `YYYY-MM-DD HH:00`，服务器本地时间，与每日同口径同单价，保留最近 48 小时），"
          "/v1/internal/stats 的 billing 增加 hours（vLLM / SGLang 两条分支都加，删日明细接口也回）。"
          "前端「每日明细」卡之后新增一张「每小时用量」卡：堆叠柱图（缓存命中/未命中/输出 + 右轴费用线，画最近 24 个**有记录**的小时，"
          "不补空桶——上线前的历史不回填，补 0 会画出一条假平线）+ 小时明细表（最近 48 个有记录小时，倒序，含合计行）。"
          "取数零新增接口（随 stats 的 billing 下发）、前端独立指纹防抖，不影响每日图表与卡片。 "
          "// r74 = 卡片内所有进度条统一到同一条水平线[kpi-bar-align-1128]")


def patch_file(path, pairs, tag, dry=True):
    with open(path, "r", encoding="utf-8") as f:
        txt = f.read()
    if MARK in txt:
        print("[skip] %s 已含 %s" % (os.path.basename(path), MARK))
        return 0
    for name, old, new in pairs:
        n = txt.count(old)
        if n != 1:
            print("[fail] %s 的「%s」命中 %d 次（应为 1）——未做任何修改" % (os.path.basename(path), name, n))
            return 2
    for name, old, new in pairs:
        txt = txt.replace(old, new, 1)
    if dry:
        print("[check] %s 预演通过（%d 处替换）" % (os.path.basename(path), len(pairs)))
        return 0
    bak = path + ".bak-hourly-1128"
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
        print("[bak] %s -> %s" % (os.path.basename(path), os.path.basename(bak)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    print("[done] %s 已写入（%d 处替换）" % (os.path.basename(path), len(pairs)))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    dry = bool(args.check)

    rc = patch_file(SERVER, [
        ("BILLING_MAX_HOURS 常量", S1_OLD, S1_NEW),
        ("billingHourKey/ensureBillingHour", S2_OLD, S2_NEW),
        ("buildBillingHours", S3_OLD, S3_NEW),
        ("loadBillingState 迁移（读旧文件）", S4_OLD, S4_NEW),
        ("loadBillingState 迁移（新建）", S5_OLD, S5_NEW),
        ("accumulateBilling 累加小时桶", S6_OLD, S6_NEW),
        ("stats · SGLang 分支下发 hours", S7_OLD, S7_NEW),
        ("stats · vLLM 分支下发 hours", S8_OLD, S8_NEW),
        ("billing/days/delete 回传 hours", S9_OLD, S9_NEW),
    ], "server", dry)
    if rc:
        return rc

    rc = patch_file(INDEX, [
        ("每小时用量卡 HTML", H1_OLD, H1_NEW),
        ("usageHoursSig 变量", H2_OLD, H2_NEW),
        ("renderUsageStats 触发小时重绘", H3_OLD, H3_NEW),
        ("renderUsageHours 函数", H4_OLD, H4_NEW),
        ("PAGE_VERSION r75", H5_OLD, H5_NEW),
    ], "index", dry)
    return rc


if __name__ == "__main__":
    sys.exit(main())
