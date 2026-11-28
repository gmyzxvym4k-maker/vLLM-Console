// [usage-hourly-1128] 每小时用量后端逻辑验证：
// 从 server.js 切片 billing 相关函数（BILLING_STATE_PATH .. buildModelLabelFromMetrics 之前），
// 在 vm 里用假时钟跑「跨小时累加 / 费用口径 / 48 小时裁剪 / 旧状态迁移 / 输出结构」。
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const ROOT = path.resolve(__dirname, '..');
const DIR = fs.mkdtempSync('/tmp/billing-hourly-');

function makeCtx(nowMs) {
  const SRC = fs.readFileSync(path.join(ROOT, 'server.js'), 'utf8');
  const a = SRC.indexOf("const BILLING_STATE_PATH = path.join(__dirname, 'billing-state.json');");
  const b = SRC.indexOf('function buildModelLabelFromMetrics');
  assert(a > 0 && b > a, '切片锚点未命中');
  const code = SRC.slice(a, b) + `
    globalThis.__api = { accumulateBilling, buildBillingHours, buildBillingDays, loadBillingState, billingHourKey, BILLING_MAX_HOURS, BILLING_MAX_DAYS };
  `;
  class FakeDate extends Date {
    constructor(...args) { if (args.length === 0) super(nowMs()); else super(...args); }
    static now() { return nowMs(); }
  }
  const sandbox = {
    fs, path, __dirname: DIR, console, Date: FakeDate,
    loadBillingConfig: () => ({ models: { m: { pricing: {
      cached_input_price_per_1m: 100, uncached_input_price_per_1m: 200, output_price_per_1m: 300,
    } } } }),
    matchBillingModel: () => 'm',
    getCurrentVllmModel: () => 'test-model',
  };
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox);
  return sandbox.__api;
}

const statePath = path.join(DIR, 'billing-state.json');
try { fs.unlinkSync(statePath); } catch (e) {}

let NOW = new Date('2026-11-28T09:10:00+08:00').getTime();
const api = makeCtx(() => NOW);
let pass = 0, fail = 0;
function ok(name, fn) { try { fn(); pass++; console.log('  ✓ ' + name); } catch (e) { fail++; console.log('  ✗ ' + name + ' :: ' + e.message); } }

console.log('== 1) 首次调用只定基线，不产生桶 ==');
api.accumulateBilling({ cached: 1000000, uncached: 500000, gen: 200000 });
ok('首次累计不写 day/hour 桶（防把历史总量误记成这一小时）', () => {
  const st = api.loadBillingState();
  assert.deepStrictEqual(Object.keys(st.days), []);
  assert.deepStrictEqual(Object.keys(st.hours), []);
});

console.log('== 2) 第二笔增量按当前小时入桶 ==');
NOW = new Date('2026-11-28T09:40:00+08:00').getTime();
api.accumulateBilling({ cached: 2000000, uncached: 1000000, gen: 400000 });
const st1 = api.loadBillingState();
ok('小时键 = 2026-11-28 09:00', () => assert.deepStrictEqual(Object.keys(st1.hours), ['2026-11-28 09:00']));
ok('tokens 与增量一致', () => {
  const h = st1.hours['2026-11-28 09:00'];
  assert.strictEqual(h.tokens.cached_input, 1000000);
  assert.strictEqual(h.tokens.uncached_input, 500000);
  assert.strictEqual(h.tokens.output, 200000);
});
ok('费用 = 增量/1e6 × 单价（100 + 100 + 60 = 260）', () => {
  const h = st1.hours['2026-11-28 09:00'];
  const total = h.cost.cached_input + h.cost.uncached_input + h.cost.output;
  assert.ok(Math.abs(total - 260) < 1e-9, 'total=' + total);
});
ok('小时与当日桶同一笔增量（相互对得上）', () => {
  const d = st1.days['2026-11-28'];
  assert.strictEqual(d.tokens.cached_input, 1000000);
  assert.strictEqual(d.tokens.output, 200000);
});

console.log('== 3) 跨小时分成两个桶 ==');
NOW = new Date('2026-11-28T10:05:00+08:00').getTime();
api.accumulateBilling({ cached: 2500000, uncached: 1000000, gen: 500000 });
const st2 = api.loadBillingState();
ok('两个小时桶且按时间序', () => assert.deepStrictEqual(Object.keys(st2.hours).sort(), ['2026-11-28 09:00', '2026-11-28 10:00']));
ok('10 点桶只含第二笔增量（500k / 0 / 100k）', () => {
  const h = st2.hours['2026-11-28 10:00'];
  assert.strictEqual(h.tokens.cached_input, 500000);
  assert.strictEqual(h.tokens.uncached_input, 0);
  assert.strictEqual(h.tokens.output, 100000);
});

console.log('== 4) buildBillingHours 输出结构（附加 total） ==');
const out = api.buildBillingHours(st2);
ok('每个桶都有 tokens/cost/total', () => {
  for (const k of Object.keys(out)) {
    assert.ok(out[k].tokens && out[k].cost, k);
    assert.strictEqual(typeof out[k].cost.total, 'number');
    const sum = out[k].cost.cached_input + out[k].cost.uncached_input + out[k].cost.output;
    assert.ok(Math.abs(out[k].cost.total - sum) < 1e-9);
  }
});

console.log('== 5) 保留窗口（[usage-daypick-1128] 起 720 小时=30 天） ==');
// 造 BILLING_MAX_HOURS+80 个旧小时桶，然后触发一次带增量的累加 → 应裁到保留窗口
// （[usage-daypick-1128] 起窗口是 720 小时=30 天，测试按 api.BILLING_MAX_HOURS 动态造数）
const st3 = api.loadBillingState();
const _mkHour = (i) => {
  const d = new Date(2026, 0, 1 + Math.floor(i / 24), i % 24, 0, 0);
  const p2 = (n) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate()) + ' ' + p2(d.getHours()) + ':00';
};
const _extra = api.BILLING_MAX_HOURS + 80;
for (let i = 0; i < _extra; i++) {
  st3.hours[_mkHour(i)] = { cost: { cached_input: 1, uncached_input: 0, output: 0 }, tokens: { cached_input: 1, uncached_input: 0, output: 0 } };
}
NOW = new Date('2026-11-28T10:30:00+08:00').getTime();
api.accumulateBilling({ cached: 2600000, uncached: 1000000, gen: 510000 });
const st4 = api.loadBillingState();
ok('保留最近 ' + api.BILLING_MAX_HOURS + ' 个桶', () => assert.strictEqual(Object.keys(st4.hours).length, api.BILLING_MAX_HOURS));
ok('被裁掉的是最老的桶', () => assert.ok(!st4.hours[_mkHour(0)]));

console.log('== 6) 旧状态文件迁移（无 hours 字段） ==');
fs.writeFileSync(statePath, JSON.stringify({ current: { cost: {}, tokens: {} }, history: { cost: {}, tokens: {} }, lastRaw: {}, days: { '2026-11-01': { cost: { cached_input: 1, uncached_input: 0, output: 0 }, tokens: { cached_input: 100, uncached_input: 0, output: 0 } } } }, null, 2));
const api2 = makeCtx(() => new Date('2026-11-28T11:00:00+08:00').getTime());
const st5 = api2.loadBillingState();
ok('加载旧文件后自动补 hours = {}', () => {
  assert.ok(st5.hours && typeof st5.hours === 'object');
  assert.deepStrictEqual(Object.keys(st5.hours), []);
});
ok('旧 days 数据原样保留', () => assert.ok(st5.days['2026-11-01'].tokens.cached_input === 100));
api2.accumulateBilling({ cached: 0, uncached: 0, gen: 0 });
api2.accumulateBilling({ cached: 10, uncached: 0, gen: 0 });
const st6 = api2.loadBillingState();
ok('迁移后能正常写小时桶', () => assert.deepStrictEqual(Object.keys(st6.hours), ['2026-11-28 11:00']));

console.log('\n结果：通过 ' + pass + '，失败 ' + fail);
fs.rmSync(DIR, { recursive: true, force: true });
process.exit(fail ? 1 : 0);
