// tests/poweroff-api.test.cjs — 手动关机后端接口（[manual-poweroff 1203]）行为仿真。
//
// 关机不可逆，接口契约必须钉死：
//   · 缺确认串 / action 非法 → 400，绝不执行；
//   · 合法请求 → 先回 200 回执（否则关机杀掉进程、前端拿不到响应），1.5s 后才执行
//     gpu-ctl poweroff（sync + shutdown -h now）；
//   · 5s 冷却窗口内重复请求 → 429，不会重复下发；
//   · 任何情况下都只调用固定路径 gpu-ctl 的 poweroff 子命令，不接受外部参数。
// 代码从 server.js 切片执行，与生产实现同一份源码。
//
// 运行：node tests/poweroff-api.test.cjs
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const ROOT = path.resolve(__dirname, '..');
const SRC = fs.readFileSync(path.join(ROOT, 'server.js'), 'utf8');

const START = '// ====== [manual-poweroff 1203] 控制台导航栏「⏻ 关机」按钮（手动立即关机）======';
const END = '// ====== [gpu-hotshield 1009] GPU 高温自动关机守护 ======';
const i0 = SRC.indexOf(START);
const i1 = SRC.indexOf(END);
if (i0 < 0 || i1 <= i0) {
  console.error('本地 server.js 尚未打 [manual-poweroff 1203] 补丁（先跑 patches/manual-poweroff-1203.py）');
  process.exit(2);
}
const CODE = SRC.slice(i0, i1);

function makeHarness() {
  const calls = [];      // gpuCtlRun 调用
  const timers = [];     // 延迟回调
  let bodyState = {};
  const ctx = vm.createContext({
    require: (m) => (m === 'os' ? { hostname: () => 'll-desktop' } : require(m)),
    console: { log() {}, warn() {}, error() {} },
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeout() {},
    Date, Math, JSON, Promise, String, Number, Object, Array,
    // 依赖注入：请求体读取与 gpu-ctl 执行都换成可观测桩
    cpuCtlReadBody: async () => bodyState,
    gpuCtlRun: async (args, timeout) => { calls.push({ args, timeout }); return { ok: true, output: '已下发关机（sync 完成，shutdown -h now）' }; },
  });
  vm.runInContext(CODE, ctx, { filename: 'server.js#manual-poweroff' });
  return {
    ctx, calls, timers,
    setBody: (b) => { bodyState = b; },
    setGpuCtlResult: (r) => { ctx.gpuCtlRun = async (args, timeout) => { calls.push({ args, timeout }); return r; }; },
    runTimer: async () => { const t = timers.shift(); if (t) await t.fn(); },
  };
}

function mkRes() {
  const res = {
    status: 0, body: '',
    writeHead(code) { this.status = code; },
    end(b) { this.body = String(b == null ? '' : b); },
    json() { try { return JSON.parse(this.body); } catch (e) { return null; } },
  };
  return res;
}
function mkReq(method) {
  return { method, socket: { remoteAddress: '192.168.1.36' }, on() {} };
}
function url(p) { return { pathname: p }; }

const results = [];
async function test(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (e) { results.push({ name, ok: false, err: e }); }
}

(async function main() {
  await test('GET 状态：只读，不执行命令', async () => {
    const h = makeHarness();
    const res = mkRes();
    await h.ctx.sysPowerHandle(mkReq('GET'), res, url('/v1/internal/system-power'));
    assert.strictEqual(res.status, 200);
    const j = res.json();
    assert.strictEqual(j.ok, true);
    assert.strictEqual(j.host, 'll-desktop');
    assert.strictEqual(j.confirm_required, 'SHUTDOWN');
    assert.strictEqual(h.calls.length, 0, 'GET 不应执行 gpu-ctl');
  });

  await test('缺确认串 → 400，永不执行', async () => {
    const h = makeHarness();
    h.setBody({ action: 'shutdown' });
    const res = mkRes();
    await h.ctx.sysPowerHandle(mkReq('POST'), res, url('/v1/internal/system-power/cmd'));
    assert.strictEqual(res.status, 400);
    assert(res.json().msg.indexOf('confirm') >= 0, '应提示缺确认串');
    assert.strictEqual(h.calls.length, 0);
    assert.strictEqual(h.timers.length, 0, '拒绝的请求不应排任何执行定时器');
  });

  await test('action 非法 → 400', async () => {
    const h = makeHarness();
    h.setBody({ action: 'reboot', confirm: 'SHUTDOWN' });
    const res = mkRes();
    await h.ctx.sysPowerHandle(mkReq('POST'), res, url('/v1/internal/system-power/cmd'));
    assert.strictEqual(res.status, 400);
    assert.strictEqual(h.calls.length, 0);
  });

  await test('合法请求 → 先 200 回执，1.5s 后才执行 poweroff', async () => {
    const h = makeHarness();
    h.setBody({ action: 'shutdown', confirm: 'SHUTDOWN' });
    const res = mkRes();
    await h.ctx.sysPowerHandle(mkReq('POST'), res, url('/v1/internal/system-power/cmd'));
    assert.strictEqual(res.status, 200);
    const j = res.json();
    assert.strictEqual(j.ok, true);
    assert.strictEqual(j.accepted, true);
    assert.strictEqual(j.delay_ms, 1500);
    assert.strictEqual(h.calls.length, 0, '回执时不应同步执行（关机前必须先把 HTTP 响应发出去）');
    assert.strictEqual(h.timers.length, 1, '应排一个延迟执行定时器');
    assert.strictEqual(h.timers[0].ms, 1500);
    await h.runTimer();
    assert.strictEqual(h.calls.length, 1, '延迟到点后应执行一次');
    // 注意：args 来自 vm realm，跨 realm 的数组原型不同，deepStrictEqual 会误报，逐项比较。
    assert.strictEqual(h.calls[0].args.length, 1, '只允许单个固定子命令');
    assert.strictEqual(h.calls[0].args[0], 'poweroff', '只允许固定子命令 poweroff');
    assert.strictEqual(h.calls[0].timeout, 15000);
  });

  await test('5s 冷却内重复请求 → 429 且不排队', async () => {
    const h = makeHarness();
    h.setBody({ action: 'shutdown', confirm: 'SHUTDOWN' });
    const r1 = mkRes();
    await h.ctx.sysPowerHandle(mkReq('POST'), r1, url('/v1/internal/system-power/cmd'));
    assert.strictEqual(r1.status, 200);
    const r2 = mkRes();
    await h.ctx.sysPowerHandle(mkReq('POST'), r2, url('/v1/internal/system-power/cmd'));
    assert.strictEqual(r2.status, 429);
    assert(r2.json().msg.indexOf('冷却') >= 0, '应说明冷却中');
    assert.strictEqual(h.timers.length, 1, '重复请求不应再排定时器');
  });

  await test('未知路由 → 404', async () => {
    const h = makeHarness();
    const res = mkRes();
    await h.ctx.sysPowerHandle(mkReq('POST'), res, url('/v1/internal/system-power/other'));
    assert.strictEqual(res.status, 404);
  });

  let fail = 0;
  for (const r of results) {
    if (r.ok) console.log('  ✔ ' + r.name);
    else {
      fail++;
      console.log('  ✘ ' + r.name + '\n      ' + String((r.err && (r.err.stack || r.err.message)) || r.err).split('\n').slice(0, 4).join('\n      '));
    }
  }
  console.log('\n' + (results.length - fail) + '/' + results.length + ' 通过');
  process.exit(fail ? 1 : 0);
})();
