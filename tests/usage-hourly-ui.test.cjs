// tests/usage-hourly-ui.test.cjs — [usage-hourly-1128] 前端「每小时用量」渲染验证。
// 手法同 tests/pages.test.js：vm + tests/dom-mock.js 加载 index.html 的内联脚本，
// 但不跑整页轮询，直接调 renderUsageStats() 喂 billings 数据，验「图 + 表」两件事：
//   ① 有 hours → 表格出现小时行、图表真的画了柱子（fillRect）；
//   ② 无 hours → 表格出现占位、图表出现「暂无」提示（首次进入也不留空白）；
//   ③ 指纹为 null 的初值保证「空数据也会渲染一次」（'' 初值会让空数据永不渲染）。
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');
const { makeEnv, drain } = require('./dom-mock.js');

const ROOT = path.resolve(__dirname, '..');
const FILE = path.join(ROOT, 'index.html');

let pass = 0, fail = 0;
function ok(name, fn) { try { fn(); pass++; console.log('  ✓ ' + name); } catch (e) { fail++; console.log('  ✗ ' + name + ' :: ' + e.message); } }

function loadPage() {
  const src = fs.readFileSync(FILE, 'utf8');
  const scripts = [];
  const re = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi;
  let m;
  while ((m = re.exec(src))) {
    if (/\bsrc\s*=/.test(m[1] || '')) continue;
    const line = src.slice(0, m.index).split('\n').length;
    scripts.push({ line, code: '\n'.repeat(line) + m[2] });
  }
  const env = makeEnv();
  env.setFetch(async () => ({ ok: true, status: 200, json: async () => ({}), text: async () => '{}' }));
  const ctx = vm.createContext(env.win);
  const errs = [];
  for (const s of scripts) {
    try { vm.runInContext(s.code, ctx, { filename: 'index.html:' + s.line }); }
    catch (e) { errs.push('@' + s.line + ' ' + (e && e.message)); }
  }
  return { env, w: env.win, errs };
}

function installCanvasRec(w) {
  const rec = { fillRect: 0, fillText: [], arcs: 0 };
  const canvas = w.document.getElementById('usageHourChart');
  canvas.getContext = () => ({
    clearRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, closePath() {},
    fillRect() { rec.fillRect++; },
    fillText(t) { rec.fillText.push(String(t)); },
    arc() { rec.arcs++; },
    measureText() { return { width: 10 }; },
    set fillStyle(v) {}, get fillStyle() { return '#000'; },
    set strokeStyle(v) {}, get strokeStyle() { return '#000'; },
    set lineWidth(v) {}, get lineWidth() { return 1; },
    set font(v) {}, get font() { return '10px sans-serif'; },
    set textAlign(v) {}, get textAlign() { return 'left'; },
  });
  return rec;
}

function bucket(cached, uncached, output, prices) {
  const p = prices || { cached_input: 100, uncached_input: 200, output: 300 };
  const c = {
    cached_input: cached / 1e6 * p.cached_input,
    uncached_input: uncached / 1e6 * p.uncached_input,
    output: output / 1e6 * p.output,
  };
  return { tokens: { cached_input: cached, uncached_input: uncached, output: output },
           cost: { cached_input: c.cached_input, uncached_input: c.uncached_input, output: c.output,
                   total: c.cached_input + c.uncached_input + c.output } };
}

async function main() {
  const { w, errs } = loadPage();
  await drain();
  console.log('== 加载 ==');
  ok('页面脚本无加载期异常', () => assert.deepStrictEqual(errs, []));
  ok('renderUsageStats / renderUsageHours 已定义', () => {
    assert.strictEqual(typeof w.renderUsageStats, 'function');
    assert.strictEqual(typeof w.renderUsageHours, 'function');
  });

  console.log('== 1) 有数据：图 + 表都出内容 ==');
  const rec = installCanvasRec(w);
  const billing = {
    enabled: true, configured: true, currency: 'CNY', unit: '元',
    price_per_1m: { cached_input: 100, uncached_input: 200, output: 300 },
    history: { tokens: { cached_input: 3000000, uncached_input: 1000000, output: 2000000 }, cost: { total: 1 } },
    current: { tokens: { cached_input: 3000000, uncached_input: 1000000, output: 2000000 }, cost: { total: 1 } },
    days: { '2026-11-28': bucket(3000000, 1000000, 2000000) },
    hours: {
      '2026-11-28 08:00': bucket(1000000, 500000, 800000),
      '2026-11-28 09:00': bucket(2000000, 500000, 1200000),
    },
  };
  w.renderUsageStats(billing);
  // [usage-daypick-1128] 每小时用量跟随每日明细的选中日；dom-mock 虚拟时钟是 2023 年，
  // 显式选中 fixture 里的 2026-11-28 再断言
  w.selectUsageDay('2026-11-28');
  const tableHtml = w.document.getElementById('usageHoursTable').innerHTML;
  ok('明细表出现两条小时行', () => {
    assert.ok(tableHtml.includes('2026-11-28 08:00'), '缺 08:00 行');
    assert.ok(tableHtml.includes('2026-11-28 09:00'), '缺 09:00 行');
    assert.ok(tableHtml.includes('合计（2 小时）'), '缺合计行');
  });
  ok('图表画了柱子（fillRect ≥ 2）与坐标刻度', () => {
    assert.ok(rec.fillRect >= 2, 'fillRect=' + rec.fillRect);
    assert.ok(rec.fillText.length > 4, 'fillText=' + rec.fillText.length);
  });
  ok('hint 写明选中日期与「24 小时中 N 小时有记录」', () => {
    const hint = w.document.getElementById('usageHourHint').textContent;
    assert.ok(hint.includes('2026-11-28'), hint);
    assert.ok(hint.includes('24 小时中 2 小时有记录'), hint);
  });
  ok('每日明细行可点选且选中行高亮', () => {
    const daysHtml = w.document.getElementById('usageDaysTable').innerHTML;
    assert.ok(daysHtml.includes('data-day="2026-11-28"'), '缺 data-day');
    assert.ok(daysHtml.includes('is-selected'), '缺选中高亮');
    assert.ok(daysHtml.includes("selectUsageDay('2026-11-28')"), '缺点击 handler');
  });

  console.log('== 2) 选中无小时数据的日期：如实占位 ==');
  const rec2 = installCanvasRec(w);
  w.selectUsageDay('2026-11-27');
  ok('明细表提示该日没有小时级记录', () => {
    const h = w.document.getElementById('usageHoursTable').innerHTML;
    assert.ok(h.includes('2026-11-27 没有小时级记录'), h.slice(0, 120));
  });
  ok('图表画「没有小时级记录」', () => {
    assert.ok(rec2.fillText.some((t) => t.indexOf('没有小时级记录') >= 0), JSON.stringify(rec2.fillText));
  });

  console.log('== 3) 切回有数据的日期：内容随选中日切换 ==');
  const rec3 = installCanvasRec(w);
  w.selectUsageDay('2026-11-28');
  ok('切回 11-28 后表格恢复该日的小时行', () => {
    const h = w.document.getElementById('usageHoursTable').innerHTML;
    assert.ok(h.includes('2026-11-28 08:00') || h.includes('2026-11-28 09:00'), h.slice(0, 160));
  });

  console.log('== 4) 同日期同数据重复喂不抖动（指纹去重） ==');
  const emptyBilling = {
    enabled: true, configured: true, currency: 'CNY', unit: '元',
    price_per_1m: {}, history: { tokens: {}, cost: {} }, current: { tokens: {}, cost: {} },
    days: {}, hours: {},
  };
  w.renderUsageStats(emptyBilling); // 先让页面进入「该日无记录」的稳定状态
  const rec4 = installCanvasRec(w);
  w.renderUsageStats(emptyBilling); // 同一份数据再喂一次：指纹未变，不应重绘
  ok('相同数据第二次不再重绘（fillText 不增长）', () => {
    assert.strictEqual(rec4.fillText.length, 0);
  });

  console.log('\n结果：通过 ' + pass + '，失败 ' + fail);
  process.exit(fail ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(1); });
