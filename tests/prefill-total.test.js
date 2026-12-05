// tests/prefill-total.test.js — [prefill-total-row 1117] 并发预填充「总量」口径回归。
// 现象（用户报）：并发请求卡里「预填充中」各行显示的 token 总数都一样，且随上一批
// 请求完成而变；进度条要么刚进来就 100%（短请求），要么永远走不到头（长请求）。
// 根因：vLLM 路径的总量取的是「上一批 prefill 的平均值」（rt.lastPrefillUncached /
// avgUncachedTokens），SGLang 路径在并发时按全局命中率摊算，二者都不是这一条请求
// 自己的 prompt；prompt 估不出（completions/responses 接口）时总量还会是 0。
//
// 手法沿用本项目惯例：把 computeConcurrencyDetails / buildSglangActiveRequests 从
// server.js 里整段切出来，在 vm 里喂合成 metrics + 合成 live 流跑真函数（比静态读
// 代码能证伪自己的判断）。运行时：node tests/prefill-total.test.js
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const acorn = require(process.env.ACORN_PATH || '/Applications/DeepSeek Harness.app/Contents/Resources/app/dsh/node_modules/acorn');

const ROOT = path.resolve(__dirname, '..');
const SRC = fs.readFileSync(path.join(ROOT, 'server.js'), 'utf8');
const ast = acorn.parse(SRC, { ecmaVersion: 'latest', locations: true });

// 全部顶层函数声明整段切出（函数体里互相调用，切一半会缺名字）；另取几个关键 const。
const funcs = [], consts = new Map();
for (const n of ast.body) {
  if (n.type === 'FunctionDeclaration' && n.id) funcs.push(SRC.slice(n.start, n.end));
  else if (n.type === 'VariableDeclaration') for (const d of n.declarations) {
    if (d.id.type !== 'Identifier' || !d.init) continue;
    consts.set(d.id.name, d.kind === 'const'
      ? `const ${d.id.name} = ${SRC.slice(d.init.start, d.init.end)};`
      : SRC.slice(n.start, n.end) + ';');
  }
}
const wantConsts = ['LIVE_STREAM_PATH', 'LS_STALE_DONE_S', 'LS_SID_KEEP', 'LS_WIN_KEEP', 'LS_SAMPLE_GAP',
  'LIVE_DONE_KEEP_MS', 'GQ_MAX_QUEUED', 'config',
  '__taskForward', '__taskCrid', '__clientReqRid', '__livePrefill', '__ridTaskId', '__ridPortMap',
  '__sglLogState', '__sglTraceState', '__metrics404']; // [qwen4-sglang-1205] 新增全局 const（404 负缓存），切片函数引用它

const g = {
  __reqTrackers: new Map(), __liveStreams: { seq: 1, map: new Map() }, __taskCrid: new Map(),
  __clientReqRid: new Map(), __taskForward: new Map(), __portGpuSeen: new Map(),
  __reqOutSamplers: new Map(), __liveStream: { sids: new Map(), byPort: new Map(), lastStatAt: 0 },
};
const ctx = vm.createContext(Object.assign({
  console: { log() {}, warn() {}, error() {} }, JSON, Math, Date, parseInt, parseFloat, isNaN,
  String, Number, Array, Object, Set, Map, setTimeout, clearTimeout, setInterval, clearInterval,
  Buffer, require, process, __dirname: ROOT, global: g,
  fs, path: require('path'), http: require('http'), https: require('https'), zlib: require('zlib'),
  // 这些是函数里引用的外部件，测试里给最小实现（不能让它们真的去连引擎）
  sampleReqOutGauges: () => {},
  taskForwardClaim2: () => null,
  readLiveStream: () => ({ fresh: false }),
  v3StreamFor: () => ({ fresh: false, active: [], doneIds: new Set() }),
  ridFind: () => null,
  ridMatches: () => false,
  config: { vllmHost: '127.0.0.1', vllmPort: 8000 },
  PD_MODEL_PORTS: {},
}));
vm.runInContext(
  funcs.join('\n\n') + '\n' + wantConsts.filter(k => consts.has(k)).map(k => consts.get(k)).join('\n')
  + '\n;globalThis.__box = {computeConcurrencyDetails, buildSglangActiveRequests, parseMetrics};',
  ctx);
const B = ctx.__box;

let pass = 0, fail = 0;
const failures = [];
function t(name, fn) {
  try {
    const r = fn();
    if (r === true || r === undefined) pass++;
    else { fail++; failures.push(name + '：' + r); }
  } catch (e) { fail++; failures.push(name + '：抛错 ' + e.message); }
}

// 合成 metrics：2 个 running；历史直方图均值 avgUncachedTokens = 12000/10 × 1.0 = 1200，
// 最近一批 prefill 均值 rt.lastPrefillUncached = 1000/10 = 100 —— 这俩正是旧口径的
// 「批次平均值」，并发时必须不再被当成每行总量。
const METRICS = [
  'vllm:num_requests_running{model_name="m"} 2',
  'vllm:num_requests_waiting{model_name="m"} 0',
  'vllm:num_requests_total{model_name="m"} 2',
  'vllm:request_generation_tokens_count{model_name="m"} 10',
  'vllm:request_generation_tokens_sum{model_name="m"} 1000',
  'vllm:request_decode_time_seconds_count{model_name="m"} 10',
  'vllm:request_decode_time_seconds_sum{model_name="m"} 10',
  'vllm:request_prefill_time_seconds_count{model_name="m"} 10',
  'vllm:request_prefill_time_seconds_sum{model_name="m"} 2',
  'vllm:request_prompt_tokens_count{model_name="m"} 10',
  'vllm:request_prompt_tokens_sum{model_name="m"} 12000',
  'vllm:prompt_tokens_by_source_total{model_name="m",source="local_compute"} 10000',
  'vllm:prompt_tokens_by_source_total{model_name="m",source="local_cache_hit"} 0',
  'vllm:request_prefill_kv_computed_tokens_count{model_name="m"} 10',
  'vllm:request_prefill_kv_computed_tokens_sum{model_name="m"} 1000',
  'vllm:kv_cache_usage_perc{model_name="m"} 0.1', '',
].join('\n');
const m = B.parseMetrics(METRICS);
const NOW = Date.now();
const ticker = { lastSecond: { tokens: 0, uncachedPPS: 800, running: 2, at: NOW } };

function row(id, o) {
  return Object.assign({ id, ip: '10.0.0.1', startedAt: NOW - 5000, tokens: 0, taskId: null, crid: null }, o || {});
}
function liveEntry(id, crid, promptTokens, o) {
  return Object.assign({
    id, clientReqId: crid, promptTokens, tokens: 0, text: '', done: false, startedAt: NOW - 6000, tk: [],
  }, o || {});
}
// 跑 n 拍 computeConcurrencyDetails（同一 tracker，第二拍起 done 会继续累计）
function runVllm(rows, n, prefill) {
  g.__reqTrackers.set('8000', { seq: 0, lastTotal: rows.length, live: rows, conns: new Set() });
  let out = null;
  for (let i = 0; i < (n || 1); i++) {
    out = B.computeConcurrencyDetails(m, 1000, 1000, 500, rows.length, {}, prefill || null, 8000, ticker);
  }
  return out || {};
}
const byId = (out, id) => ((out.active_requests || []).find(r => r.id === id) || null);

// ============ 1. 代理流量并发：各行总量 = 各自 prompt ============
t('并发预填充：两条代理请求各行总量按各自 prompt（4000 / 60000），不再是批次平均值', () => {
  g.__liveStreams.map.clear();
  g.__liveStreams.map.set('LIVE-1', liveEntry('LIVE-1', 'dsh-a', 4000));
  g.__liveStreams.map.set('LIVE-2', liveEntry('LIVE-2', 'dsh-b', 60000));
  g.__taskCrid.clear();
  const out = runVllm([row('REQ-1', { taskId: 'T1', crid: 'dsh-a' }), row('REQ-2', { taskId: 'T2', crid: 'dsh-b' })], 1);
  const a = byId(out, 'REQ-1'), b = byId(out, 'REQ-2');
  if (!a || !b) return '行缺失 ' + JSON.stringify((out.active_requests || []).map(r => r.id));
  if (a.prefill_total_uncached !== 4000) return '短请求总量 ' + a.prefill_total_uncached + '，应为 4000（旧口径会得 100/1200）';
  if (b.prefill_total_uncached !== 60000) return '长请求总量 ' + b.prefill_total_uncached + '，应为 60000';
  if (a.prefill_total_src !== 'row' || b.prefill_total_src !== 'row') return '总量口径应标 row，实得 ' + a.prefill_total_src + '/' + b.prefill_total_src;
  if (a.prefill_prompt_tokens !== 4000 || b.prefill_prompt_tokens !== 60000) return 'prompt_tokens 诊断字段错';
  return true;
});
t('并发预填充：短请求不得在 1s 内就显示 100%（总量低估的直接后果）', () => {
  g.__liveStreams.map.clear();
  g.__liveStreams.map.set('LIVE-1', liveEntry('LIVE-1', 'dsh-a', 4000));
  g.__liveStreams.map.set('LIVE-2', liveEntry('LIVE-2', 'dsh-b', 60000));
  const out = runVllm([row('REQ-1', { crid: 'dsh-a' }), row('REQ-2', { crid: 'dsh-b' })], 2);
  const a = byId(out, 'REQ-1'), b = byId(out, 'REQ-2');
  const pctA = a.prefill_done_uncached / a.prefill_total_uncached, pctB = b.prefill_done_uncached / b.prefill_total_uncached;
  if (pctA >= 1 || pctB >= 1) return '预填充 1s 内不得到 100%（实得 ' + Math.round(pctA * 100) + '%/' + Math.round(pctB * 100) + '%）';
  // 分摊守恒：两条并发行已算量之和 ≈ 引擎实测未缓存吞吐 × 已跑时长（800 tok/s × 0.5s × 2 拍）
  const sum = a.prefill_done_uncached + b.prefill_done_uncached;
  if (sum > 900) return '已算量之和 ' + sum + ' 明显越过引擎实测（守恒分摊被破坏）';
  return true;
});

// ============ 2. 直连流量（无 tee 数据）：聚合兜底 + 冻结首见值 ============
t('直连流量（无每请求 prompt）：回落聚合平均值并冻结，分母不随批次刷新跳动', () => {
  g.__liveStreams.map.clear();
  const out1 = runVllm([row('REQ-9'), row('REQ-10')], 1);
  const a1 = byId(out1, 'REQ-9');
  if (a1.prefill_total_src !== 'agg') return '口径应标 agg，实得 ' + a1.prefill_total_src;
  if (a1.prefill_total_uncached !== 1200) return '无每请求数据时应回落聚合平均值 1200，实得 ' + a1.prefill_total_uncached;
  const out2 = runVllm([row('REQ-9'), row('REQ-10')], 3);
  const a2 = byId(out2, 'REQ-9');
  if (a2.prefill_total_uncached !== a1.prefill_total_uncached) return '分母在多拍之间跳变：' + a1.prefill_total_uncached + ' → ' + a2.prefill_total_uncached;
  return true;
});

// ============ 3. 引擎每请求真值：总量 = prompt_total − cached ============
t('引擎每请求真值（ppRec）：总量 = prompt_total − cached，标 exact', () => {
  const rows = [row('REQ-5', { ppRid: 'r1' })];
  const prefill = { sid: 's1', byRid: new Map([['r1', { prompt_total: 20000, cached: 5000, computed: 8000, arrival: NOW / 1000 - 5, t: 0 }]]) };
  g.__reqTrackers.set('8000', { seq: 0, lastTotal: 1, live: rows, conns: new Set() });
  const out = B.computeConcurrencyDetails(m, 1000, 1000, 500, 1, {}, prefill, 8000, ticker);
  const r = byId(out, 'REQ-5');
  if (!r || r.prefill_total_src !== 'eng' || !r.prefill_exact) return '应走引擎真值口径，实得 ' + JSON.stringify(r && { src: r.prefill_total_src, exact: r.prefill_exact });
  if (r.prefill_total_uncached !== 15000) return '总量应 15000（20000−5000），实得 ' + r.prefill_total_uncached;
  if (r.prefill_done_uncached !== 3000) return '已算 8000−5000 = 3000，实得 ' + r.prefill_done_uncached;
  return true;
});

// ============ 4. decode 行：预填充总量/进度冻结 ============
t('进入 decode 后预填充总量与进度冻结在终值（不归 0、不满溢）', () => {
  g.__liveStreams.map.clear();
  g.__liveStreams.map.set('LIVE-7', liveEntry('LIVE-7', 'dsh-c', 30000, { tokens: 12, text: 'hi', startedAt: NOW - 9000 }));
  const rows = [row('REQ-7', { crid: 'dsh-c', tokens: 12, decodeStart: NOW - 2000 })];
  g.__reqTrackers.set('8000', { seq: 0, lastTotal: 1, live: rows, conns: new Set() });
  const out = B.computeConcurrencyDetails(m, 1000, 1000, 500, 1, {}, null, 8000, { lastSecond: { tokens: 12, uncachedPPS: 0, running: 1 } });
  const r = byId(out, 'REQ-7');
  if (!r || r.phase !== 'decode') return '应为 decode 行';
  if (r.prefill_total_uncached !== 30000) return 'decode 行总量应保持 30000（该请求自己的 prompt），实得 ' + r.prefill_total_uncached;
  if (r.prefill_done_uncached !== 30000) return 'decode 行进度应冻结为满（30000），实得 ' + r.prefill_done_uncached;
  return true;
});

// ============ 5. SGLang 路径：同样的每请求口径 ============
function runSg(entries, stats, steps) {
  const sg = Object.assign({ cache_hit_rate: '0.0', running: entries.length, queued: 0, bench_pp_tps: 0 }, stats || {});
  let rows = [];
  for (let i = 0; i < (steps || 1); i++) rows = B.buildSglangActiveRequests(sg, { map: entries }, 42, 900, 3000 + i * 500, () => undefined);
  return rows;
}
t('SGLang 并发：各行总量按各自 prompt（4000 / 60000），短请求不提前 100%', () => {
  const entries = new Map();
  entries.set('LIVE-1', liveEntry('LIVE-1', null, 4000, { model: 'm', elapsed: 6 }));
  entries.set('LIVE-2', liveEntry('LIVE-2', null, 60000, { model: 'm', elapsed: 6 }));
  const rows = runSg(entries, null, 2);
  const a = rows.find(r => r.id === '1'), b = rows.find(r => r.id === '2');
  if (!a || !b) return '行缺失';
  if (a.prefill_total_uncached !== 4000 || b.prefill_total_uncached !== 60000) return '总量应 4000/60000，实得 ' + a.prefill_total_uncached + '/' + b.prefill_total_uncached;
  if (a.prefill_done_uncached / a.prefill_total_uncached >= 1) return '短请求预填充中不得到 100%';
  if (a.prefill_prompt_tokens !== 4000 || b.prefill_prompt_tokens !== 60000) return 'prompt 诊断字段错';
  return true;
});
t('SGLang 命中真值优先：#cached-token 为 0 的新请求不得被全局命中率错减', () => {
  const entries = new Map();
  entries.set('LIVE-1', liveEntry('LIVE-1', null, 10000, { model: 'm', elapsed: 3 }));
  const rows = runSg(entries, { cache_hit_rate: '50.0', running: 1 }, 1, null);
  // getCached 返回 undefined → 回落全部命中率 50% → 5000
  if (rows[0].prefill_total_uncached !== 5000) return '无日真值时应按全局命中率近似 5000，实得 ' + rows[0].prefill_total_uncached;
  const rows2 = B.buildSglangActiveRequests({ cache_hit_rate: '50.0', running: 1, queued: 0, bench_pp_tps: 0 },
    { map: entries }, 42, 900, 3000, () => 0);
  if (rows2[0].prefill_total_uncached !== 10000) return '日志真值 cached=0 时总量应 = prompt 10000，实得 ' + rows2[0].prefill_total_uncached;
  return true;
});
t('SGLang decode 行：总量/进度冻结在终值', () => {
  const entries = new Map();
  entries.set('LIVE-3', liveEntry('LIVE-3', null, 30000, { model: 'm', tokens: 40, text: 'hello', firstTokAt: NOW - 500, elapsed: 12 }));
  const rows = runSg(entries, null, 1);
  if (rows[0].phase !== 'decode') return '应为 decode';
  if (rows[0].prefill_total_uncached !== 30000 || rows[0].prefill_done_uncached !== 30000) return 'decode 行应冻结 30000/30000，实得 ' + rows[0].prefill_done_uncached + '/' + rows[0].prefill_total_uncached;
  return true;
});

// ============ 报告 ============
console.log(`并发预填充总量回归：通过 ${pass} / 失败 ${fail}`);
failures.forEach((f) => console.log('  ✗ ' + f));
process.exit(fail ? 1 : 0);
