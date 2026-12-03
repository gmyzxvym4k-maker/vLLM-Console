// tests/poweroff-ui.test.cjs — 导航栏「⏻ 关机」按钮（[manual-poweroff 1203]）前端行为仿真。
//
// 为什么单独测：关机不可逆，前端两个分支的行为必须钉死——
//   ① 后端受理 → 必须立刻显示全屏「正在关机」，且不再对断连弹任何错误；
//   ② 后端明确拒绝（400/401/429/网络不通）→ 必须如实回显原因并解锁按钮，允许重试。
// 代码直接从 index.html 切片，避免测试与生产实现各写一份（本项目历次教训）。
//
// 运行：node tests/poweroff-ui.test.cjs
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const ROOT = path.resolve(__dirname, '..');
const HTML = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');

// ---- 切出 [manual-poweroff 1203] 模块（从标记到 dash-prefs 模块之前）----
const START = "// ====== [manual-poweroff 1203] 导航栏「⏻ 关机」按钮 ======";
const END = "// ====== [dash-prefs 1113] 仪表盘区块显示 / 隐藏配置 ======";
const i0 = HTML.indexOf(START);
const i1 = HTML.indexOf(END);
assert(i0 > 0 && i1 > i0, 'index.html 中找不到 manual-poweroff 代码块');
const CODE = HTML.slice(i0, i1);
assert(CODE.indexOf('function openPowerOffDialog') > 0, '代码块缺 openPowerOffDialog');
assert(CODE.indexOf('async function doPowerOff') > 0, '代码块缺 doPowerOff');

// ---- 迷你 DOM：够跑本模块的 createElement / innerHTML 注册 id / getElementById ----
function makeDoc() {
  const byId = new Map();
  function mkEl(tag) {
    const el = {
      tagName: String(tag || 'div').toUpperCase(), id: '', children: [], style: {}, disabled: false,
      _text: '', _html: '', _on: {},
      classList: {
        _s: new Set(),
        add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); },
      },
      appendChild(c) { this.children.push(c); if (c && c.id) byId.set(c.id, c); return c; },
      removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
      remove() { if (this.id) byId.delete(this.id); },
      addEventListener(ev, fn) { this._on[ev] = fn; },
      removeEventListener() {},
      querySelector(sel) {
        if (sel && sel[0] === '#') return byId.get(sel.slice(1)) || null;
        return null;
      },
      querySelectorAll() { return []; },
      setAttribute() {}, getAttribute() { return null; }, removeAttribute() {},
    };
    Object.defineProperty(el, 'textContent', { get() { return this._text; }, set(v) { this._text = String(v); } });
    Object.defineProperty(el, 'innerHTML', {
      get() { return this._html; },
      set(v) {
        this._html = String(v);
        // 把模板里出现的 id="xxx" 注册成元素桩（真实 DOM 在 innerHTML 解析后即可 querySelector）
        const re = /id="([^"]+)"/g;
        let m;
        while ((m = re.exec(this._html))) {
          if (!byId.has(m[1])) { const e = mkEl('span'); e.id = m[1]; byId.set(m[1], e); }
        }
      },
    });
    return el;
  }
  const body = {
    children: [],
    appendChild(c) { this.children.push(c); if (c && c.id) byId.set(c.id, c); return c; },
    removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
  };
  return {
    doc: {
      body,
      getElementById(id) { return byId.get(id) || null; },
      createElement(tag) { return mkEl(tag); },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      addEventListener() {},
    },
    byId,
  };
}

function runWith(fetchImpl) {
  const { doc, byId } = makeDoc();
  // 页面里已有的导航按钮（showPowerOffScreen 会给它加 is-busy）
  const nav = doc.createElement('div'); nav.id = 'navPoweroff';
  byId.set('navPoweroff', nav);
  const calls = [];
  const ctx = vm.createContext({
    document: doc,
    fetch: async (url, opts) => { calls.push({ url, opts }); return fetchImpl(url, opts); },
    console: { log: () => {}, warn: () => {}, error: () => {} },
    setTimeout, clearTimeout, Date, Math, JSON, Promise, String, Number, Object, Array,
  });
  vm.runInContext(CODE, ctx, { filename: 'index.html#manual-poweroff' });
  return { ctx, doc, byId, calls, nav };
}

const results = [];
function test(name, fn) {
  try { fn(); results.push({ name, ok: true }); }
  catch (e) { results.push({ name, ok: false, err: e }); }
}

(async function main() {
  // ① 弹窗：二次确认必须包含目标机与不可逆提示
  await (async () => {
    const { ctx, doc } = runWith(async () => ({ ok: true, json: async () => ({ ok: true }) }));
    await ctx.openPowerOffDialog();
    const ov = doc.getElementById('powerOffOverlay');
    assert(ov, '没有创建 #powerOffOverlay');
    assert(ov.innerHTML.indexOf('确认关闭计算机') >= 0, '弹窗缺确认标题');
    assert(ov.innerHTML.indexOf('192.168.1.127') >= 0, '弹窗缺目标机 IP');
    assert(ov.innerHTML.indexOf('sudo shutdown -h now') >= 0, '弹窗缺将执行的命令');
    assert(ov.innerHTML.indexOf('不可撤销') >= 0, '弹窗缺不可逆提示');
    assert(doc.getElementById('powerOffConfirm'), '弹窗缺确认按钮');
    assert(doc.getElementById('powerOffCancel'), '弹窗缺取消按钮');
  })().then(() => results.push({ name: '弹窗：目标机/命令/不可逆提示齐全', ok: true }),
          (e) => results.push({ name: '弹窗：目标机/命令/不可逆提示齐全', ok: false, err: e }));

  // ② 受理成功：POST 载荷正确 + 全屏执行态 + 不残留错误
  await (async () => {
    const { ctx, doc, calls, nav } = runWith(async () => ({
      ok: true, status: 200, json: async () => ({ ok: true, accepted: true, delay_ms: 1500, msg: '关机指令已受理，1.5 秒后执行（先 sync 落盘）' }),
    }));
    await ctx.openPowerOffDialog();
    await ctx.doPowerOff();
    assert.strictEqual(calls.length, 1, '应只发一次请求');
    assert(calls[0].url.indexOf('/v1/internal/system-power/cmd') >= 0, 'URL 不对');
    const body = JSON.parse(calls[0].opts.body);
    assert.strictEqual(body.action, 'shutdown');
    assert.strictEqual(body.confirm, 'SHUTDOWN');
    assert.strictEqual(calls[0].opts.method, 'POST');
    assert(doc.getElementById('powerOffScreen'), '受理成功后没有显示全屏执行态');
    assert(doc.getElementById('powerOffScreen').innerHTML.indexOf('正在关闭') >= 0, '全屏执行态缺提示文案');
    assert(!doc.getElementById('powerOffOverlay'), '受理成功后确认弹窗应关闭');
    assert(nav.classList.contains('is-busy'), '导航关机按钮应进入 is-busy 自锁态');
  })().then(() => results.push({ name: '受理成功：载荷正确 + 全屏执行态 + 按钮自锁', ok: true }),
          (e) => results.push({ name: '受理成功：载荷正确 + 全屏执行态 + 按钮自锁', ok: false, err: e }));

  // ③ 后端拒绝（400）：如实回显、解锁按钮、不显示执行态
  await (async () => {
    const { ctx, doc } = runWith(async () => ({
      ok: false, status: 400, json: async () => ({ ok: false, msg: "缺少确认串 confirm='SHUTDOWN'（防误触发）" }),
    }));
    await ctx.openPowerOffDialog();
    await ctx.doPowerOff();
    assert(!doc.getElementById('powerOffScreen'), '被拒绝时不应显示「正在关机」');
    const msg = doc.getElementById('powerOffMsg');
    assert(msg && msg.textContent.indexOf('关机指令未下发') >= 0, '被拒绝时没有回显失败信息');
    assert(msg.textContent.indexOf('缺少确认串') >= 0, '回显没有透传后端原因');
    const btn = doc.getElementById('powerOffConfirm');
    assert(btn && btn.disabled === false, '被拒绝后按钮应解锁，允许重试');
    assert(btn.textContent === '确认关机', '被拒绝后按钮文案应恢复');
  })().then(() => results.push({ name: '后端拒绝：回显原因 + 解锁按钮 + 无执行态', ok: true }),
          (e) => results.push({ name: '后端拒绝：回显原因 + 解锁按钮 + 无执行态', ok: false, err: e }));

  // ④ 网络不通（fetch reject）：同样走失败分支，不能假装已关机
  await (async () => {
    const { ctx, doc } = runWith(async () => { throw new Error('ECONNREFUSED'); });
    await ctx.openPowerOffDialog();
    await ctx.doPowerOff();
    assert(!doc.getElementById('powerOffScreen'), '网络失败时不应显示「正在关机」');
    const msg = doc.getElementById('powerOffMsg');
    assert(msg && msg.textContent.indexOf('网络请求失败') >= 0, '网络失败没有如实回显');
    assert(doc.getElementById('powerOffConfirm').disabled === false, '网络失败后按钮应解锁');
  })().then(() => results.push({ name: '网络不通：如实回显 + 解锁按钮', ok: true }),
          (e) => results.push({ name: '网络不通：如实回显 + 解锁按钮', ok: false, err: e }));

  // ⑤ 429 冷却：回显后端文案
  await (async () => {
    const { ctx, doc } = runWith(async () => ({
      ok: false, status: 429, json: async () => ({ ok: false, msg: '关机指令刚刚已受理（冷却 4s），不会重复下发' }),
    }));
    await ctx.openPowerOffDialog();
    await ctx.doPowerOff();
    const msg = doc.getElementById('powerOffMsg');
    assert(msg && msg.textContent.indexOf('冷却') >= 0, '429 没有透传冷却原因');
    assert(doc.getElementById('powerOffConfirm').disabled === false, '429 后按钮应解锁');
  })().then(() => results.push({ name: '429 冷却：透传原因 + 解锁按钮', ok: true }),
          (e) => results.push({ name: '429 冷却：透传原因 + 解锁按钮', ok: false, err: e }));

  // ---- 汇总 ----
  let fail = 0;
  for (const r of results) {
    if (r.ok) console.log('  ✔ ' + r.name);
    else { fail++; console.log('  ✘ ' + r.name + '\n      ' + String((r.err && (r.err.stack || r.err.message)) || r.err).split('\n').slice(0, 4).join('\n      ')); }
  }
  console.log('\n' + (results.length - fail) + '/' + results.length + ' 通过');
  process.exit(fail ? 1 : 0);
})();
