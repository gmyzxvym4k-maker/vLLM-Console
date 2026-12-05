// [qwen4-sglang-1205] Qwen4/SGLang docker 日志合成指标 与 /metrics 404 负缓存 验证：
// 从 server.js 切片真实代码进 vm（与 usage-hourly.test.cjs 同手法）：
//   区段 A = parseMetrics .. buildSglangStats（指标取值工具 + sglang 统计构建器）
//   区段 B = [qwen4-sglang-1205] 合成模块（sglangDockerSynth / sglDockerIngest）
//   区段 C = fetchMetricsCached（404 负缓存）
// mock：listSglangInstances / dockerCidForPid / child_process.execFile（喂真实形态日志样本）。
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const ROOT = path.resolve(__dirname, '..');
const SRC = fs.readFileSync(path.join(ROOT, 'server.js'), 'utf8');

function slice(a, b) {
  const i = SRC.indexOf(a);
  const j = SRC.indexOf(b, i + 1);
  assert(i > 0 && j > i, `切片锚点未命中: ${a.slice(0, 40)} / ${b.slice(0, 40)}`);
  return SRC.slice(i, j);
}

// ---- 真实形态日志样本（2026-12-05 qwen4-sglang 实测行，时间戳按 now 动态生成保新鲜度）----
function fmt(ms) { return new Date(ms).toISOString(); }
function buildLogText(now, opts) {
  opts = opts || {};
  const L = [];
  L.push(`${fmt(now - 600000)} [x] server_args={'model_path': '/data/models/Qwen4-35B-A3B-FP8', 'page_size': 64, 'context_length': 1048576, 'enable_metrics': False, 'tp_size': 1}`);
  L.push(`${fmt(now - 500000)} [ PID113] KV Cache is allocated. dtype: torch.bfloat16, #tokens: 1084544, K size: 10.34 GB, V size: 10.34 GB`);
  L.push(`${fmt(now - 499000)} [ PID113] KV Cache is allocated. dtype: torch.bfloat16, #tokens: 1084544, K size: 2.59 GB, V size: 2.59 GB`);
  L.push(`${fmt(now - 400000)} [ PID113] max_total_num_tokens=1084544, chunked_prefill_size=16384, max_prefill_tokens=16384, max_running_requests=4, context_len=1048576, available_gpu_mem=5.15 GB`);
  L.push(`${fmt(now - 300000)} [ PID113] Prefill batch, #new-seq: 1, #new-token: 92, #cached-token: 0, full token usage: 0.00, mamba usage: 0.03, #running-req: 0, #queue-req: 0, #pending-token: 0, cuda graph: False, input throughput (token/s): 1.86`);
  L.push(`${fmt(now - 299000)} [ PID113] Prefill batch, #new-seq: 1, #full-token: 512, #new-token: 108, #cached-token: 404, full token usage: 0.00, mamba usage: 0.03, #running-req: 1, #queue-req: 0, #pending-token: 0, cuda graph: False, input throughput (token/s): 4.70`);
  L.push(`${fmt(now - 298000)} [x] INFO:     192.168.1.36:63053 - "POST /v1/chat/completions HTTP/1.1" 200 OK`);
  L.push(`${fmt(now - 297000)} [x] INFO:     127.0.0.1:40090 - "GET /metrics HTTP/1.1" 404 Not Found`);
  if (!opts.noDecode) {
    L.push(`${fmt(now - (opts.decodeAgeMs != null ? opts.decodeAgeMs : 2000))} [ PID113] Decode batch, #running-req: 1, #full token: 174528, full token usage: 0.16, mamba num: 4, mamba usage: 0.02, accept len: 2.35, accept rate: 0.19, cuda graph: True, gen throughput (token/s): 209.34, #queue-req: 0`);
  }
  return L.join('\n') + '\n';
}

// ---- vm 沙箱 ----
let NOW = Date.now();
const dockerCalls = [];
let dockerText = '';
let dockerTextErr = ''; // [qwen4-sglang-1205 修正回归] docker logs 双流：容器 stderr=调度器日志、stdout=访问日志
function makeSandbox() {
  const sandbox = {
    console, Date, Map, Set, JSON, Math, Number, String, Object, Array, RegExp, Error, Promise,
    parseFloat, parseInt, isNaN, Buffer, setTimeout, clearTimeout,
    require: (name) => {
      if (name === 'child_process') return { execFile: (file, args, opts, cb) => { dockerCalls.push(args); const t = dockerText, te = dockerTextErr; setTimeout(() => cb(null, t, te), 0); return { kill() {} }; } };
      throw new Error('unexpected require: ' + name);
    },
    listSglangInstances: () => [{ port: 8080, pid: 1427799, gpu: 0, modelPath: '/data/models/Qwen4-35B-A3B-FP8', servedName: 'Qwen4-35b-a3b' }],
    dockerCidForPid: (pid) => (pid === 1427799 ? 'abc123def456' : null),
    // getTicker stub（区段 T 的 sglDockerTickerFeed 依赖；语义与 server.js 真实现一致。
    // 用闭包引用 sandbox，不用 this——vm 里裸调 this 不可靠）
    __tickers: new Map(),
    getTicker: null, // makeSandbox 里装闭包版
    // 区段 A 的 buildSglangStats 依赖（主链里是每轮新建 hist 恒 undefined 的两个函数）
    buildSglangPrefillSpeed3s: () => undefined,
    buildEnergyInfo: undefined,
    __metricsCache: new Map(),
    http: {
      get: (url, opts, cb) => {
        httpGets.push(url);
        const req = { on: () => req, setTimeout: () => req, destroy: () => {} };
        if (cb) setTimeout(() => cb({ statusCode: httpStatus, destroy() {}, on: () => {} }), 0);
        return req;
      },
    },
  };
  sandbox.getTicker = (port) => { // [qwen4-sglang-1205] 闭包版 stub（见上）
    let tk = sandbox.__tickers.get(port);
    if (!tk) {
      tk = { lastTotal: null, lastPromptTotal: null, lastTime: null, busy: false,
        lastSecond: { tokens: 0, speed: 0, promptTokens: 0, promptSpeed: 0, uncachedTokens: 0, uncachedPPS: 0, running: 0, at: 0 } };
      sandbox.__tickers.set(port, tk);
    }
    return tk;
  };
  vm.createContext(sandbox);
  sandbox.global = sandbox; // 切片代码若引用 global.* 不至于 ReferenceError
  const codeA = slice('function parseMetrics(text) {', '// ====== [qwen4-sglang-1205]');
  const codeB = slice('// ====== [qwen4-sglang-1205] SGLang docker 日志合成指标', '// ====== SGLang 日志 prefill 命中');
  const codeC = slice('function fetchMetricsCached(url, ttlMs, timeoutMs) {', 'function fetchInstanceConcurrency(inst) {');
  // 区段 T：404 负缓存 helper + pdSeriesBucketPush + sglDockerTickerFeed（samplePortMetrics 之前那段）
  const codeT = slice('// [qwen4-sglang-1205] /metrics 404 负缓存', "// 采样指定端口的 /metrics 并更新对应 ticker");
  vm.runInContext(codeT + '\n' + codeA + '\n' + codeB + '\n' + codeC + `
    globalThis.__api = {
      parseMetrics, metricsNamespace, gaugeValue, gaugeValuePp, counterTotal, counterByLabel,
      buildSglangStats, sglangDockerSynth, sglDockerIngest, sglDockerState,
      sglangDockerPrefillLines, fetchMetricsCached, __sglDockerLog,
      sglDockerTickerFeed, pdSeriesBucketPush, metrics404Blocked, metrics404Mark,
    };
  `, sandbox);
  return sandbox;
}
let httpGets = [];
let httpStatus = 404;

let pass = 0, fail = 0;
function ok(name, fn) { try { fn(); pass++; console.log('  ✓ ' + name); } catch (e) { fail++; console.log('  ✗ ' + name + ' :: ' + e.message); } }
async function aok(name, fn) { try { await fn(); pass++; console.log('  ✓ ' + name); } catch (e) { fail++; console.log('  ✗ ' + name + ' :: ' + e.message); } }

(async () => {
  console.log('== 1) 种子解析：真实形态日志 → 伪指标 map ==');
  const sb = makeSandbox();
  const api = sb.__api;
  NOW = Date.now();
  dockerText = buildLogText(NOW);
  let r = await api.sglangDockerSynth(8080);
  ok('返回 map+meta，命名空间判为 sglang', () => {
    assert(r && r.map && r.meta, 'synth 返回空');
    assert.strictEqual(api.metricsNamespace(r.map), 'sglang');
    assert.strictEqual(r.meta.containerId, 'abc123def456');
  });
  ok('KV 静态族：max_total_num_tokens/page_size/ kvGb 逐段累加', () => {
    assert.strictEqual(r.map['sglang:max_total_num_tokens|{}'], 1084544);
    assert.strictEqual(r.map['sglang:page_size|{}'], 64);
    assert.ok(Math.abs(r.map['sglang:kv_cache_memory_usage_gb|{}'] - 25.86) < 0.01, 'kvGb=' + r.map['sglang:kv_cache_memory_usage_gb|{}']);
  });
  ok('计数器族：input=未命中实算、device_hit=radix 命中、prompt=总输入（新旧两种行形态都吃）', () => {
    // 92+0 与 108+404（旧形态行 #full-token 可选组）
    assert.strictEqual(r.map['sglang:prefill_effective_tokens_total|{"mode":"input"}'], 92 + 108);
    assert.strictEqual(r.map['sglang:prefill_effective_tokens_total|{"mode":"device_hit"}'], 0 + 404);
    assert.strictEqual(r.map['sglang:prompt_tokens_total|{}'], 92 + 0 + 108 + 404);
  });
  ok('完成请求数只数 POST 200（GET /metrics 404 行不计）', () => {
    assert.strictEqual(r.map['sglang:num_requests_total|{}'], 1);
  });
  ok('实时族：decode 新鲜 → gen_throughput/running/queue/accept/KV 占用', () => {
    assert.strictEqual(r.map['sglang:gen_throughput|{}'], 209.34);
    assert.strictEqual(r.map['sglang:num_running_reqs|{}'], 1);
    assert.strictEqual(r.map['sglang:num_queue_reqs|{}'], 0);
    assert.strictEqual(r.map['sglang:spec_accept_rate|{}'], 0.19);
    assert.strictEqual(r.map['sglang:kv_used_tokens|{}'], 174528);
    assert.strictEqual(r.map['sglang:token_usage|{}'], 0.16);
    assert.strictEqual(r.meta.specAcceptLen, 2.35);
  });
  ok('缺口如实声明（generation_tokens_total/直方图/权重显存）', () => {
    assert(r.meta.gaps.length >= 3);
    assert.strictEqual(r.map['sglang:generation_tokens_total|{}'], undefined);
  });

  console.log('== 2) buildSglangStats 吃合成 map → 仪表盘字段 ==');
  ok('tg TPS/running/KV/命中率/MTP 全部落位', () => {
    const sg = api.buildSglangStats(r.map, null);
    assert.strictEqual(sg.bench_tg_tps, 209.3);
    assert.strictEqual(sg.running, 1);
    assert.strictEqual(sg.queued, 0);
    assert.strictEqual(sg.kv_cache.max_tokens, 1084544);
    assert.strictEqual(sg.kv_cache.used_tokens, 174528);
    assert.ok(sg.kv_cache.usage_pct > 0.16 && sg.kv_cache.usage_pct < 0.17, 'usage_pct=' + sg.kv_cache.usage_pct);
    assert.strictEqual(sg.total_input_tokens, 604);
    assert.strictEqual(sg.cached_input_tokens, 404);
    assert.strictEqual(sg.uncached_input_tokens, 200);
    assert.strictEqual(sg.cache_hit_rate, '66.9');
    assert.strictEqual(sg.mtp_hit_rate, 19);
    assert.strictEqual(sg.total_output_tokens, 0); // 诚实缺口：日志无完成 token 数
  });

  console.log('== 3) 去重与增量 ==');
  await aok('同一文本重复 ingest 不双计（--since 重叠窗+指纹环）', async () => {
    const st = api.sglDockerState(8080);
    const before = JSON.stringify(st.prefill);
    const kvBefore = st.kv.kvGb;
    api.sglDockerIngest(st, dockerText, Date.now());
    assert.strictEqual(JSON.stringify(st.prefill), before, 'prefill 计数器被重复累加');
    assert.ok(Math.abs(st.kv.kvGb - kvBefore) < 1e-9, 'kvGb 双计: ' + st.kv.kvGb + ' vs ' + kvBefore);
    assert.ok(Math.abs(st.kv.kvGb - 25.86) < 0.01, 'kvGb 初值错: ' + st.kv.kvGb);
  });
  await aok('增量行累加计数器、刷新 gauge', async () => {
    const st = api.sglDockerState(8080);
    const t = Date.now();
    const inc = [
      `${fmt(t)} [ PID113] Prefill batch, #new-seq: 1, #new-token: 500, #cached-token: 1000, full token usage: 0.2, mamba usage: 0.0, #running-req: 1, #queue-req: 0, #pending-token: 0, cuda graph: False, input throughput (token/s): 9.9`,
      `${fmt(t + 10)} [ PID113] Decode batch, #running-req: 2, #full token: 200000, full token usage: 0.19, mamba num: 4, mamba usage: 0.02, accept len: 3.1, accept rate: 0.25, cuda graph: True, gen throughput (token/s): 300.5, #queue-req: 1`,
      `${fmt(t + 20)} [x] INFO:     10.0.0.9:1234 - "POST /v1/chat/completions HTTP/1.1" 200 OK`,
    ].join('\n') + '\n';
    api.sglDockerIngest(st, inc, t + 20);
    assert.strictEqual(st.prefill.input, 200 + 500);
    assert.strictEqual(st.prefill.deviceHit, 404 + 1000);
    assert.strictEqual(st.prefill.promptTotal, 604 + 1500);
    assert.strictEqual(st.prefill.completed, 2);
    assert.strictEqual(st.decode.genTps, 300.5);
    assert.strictEqual(st.batch.running, 2);
    assert.strictEqual(st.batch.queue, 1);
  });
  await aok('第二轮轮询带 --since（增量而非全量）', async () => {
    dockerCalls.length = 0;
    dockerText = '';
    // 等节流窗（1.5s）过去再触发
    await new Promise(res => setTimeout(res, 1600));
    const r2 = await api.sglangDockerSynth(8080);
    assert(dockerCalls.length >= 1, '没有发起 docker logs');
    const args = dockerCalls[dockerCalls.length - 1];
    assert(args.includes('--since'), '增量轮询缺 --since: ' + JSON.stringify(args));
    assert(r2 && r2.map, '第二轮 synth 失败');
  });

  console.log('== 4) 新鲜度窗 ==');
  await aok('decode 行陈旧（>20s）→ 实时族撤下、KV 状态族保持（<10min）', async () => {
    const sb2 = makeSandbox();
    const api2 = sb2.__api;
    const t = Date.now();
    dockerText = buildLogText(t, { decodeAgeMs: 60000 });
    const r3 = await api2.sglangDockerSynth(8080);
    assert.strictEqual(r3.map['sglang:gen_throughput|{}'], undefined, '陈旧吞吐未撤下');
    assert.strictEqual(r3.map['sglang:num_running_reqs|{}'], undefined, '陈旧 running 未撤下');
    assert.strictEqual(r3.map['sglang:kv_used_tokens|{}'], 174528, 'KV 占用应保持（60s<10min）');
    assert.strictEqual(r3.map['sglang:prompt_tokens_total|{}'], 604, '累计计数器不受新鲜度影响');
  });
  await aok('完全无 decode 行（纯空闲种子）→ 只出静态族与计数器', async () => {
    const sb3 = makeSandbox();
    const api3 = sb3.__api;
    dockerText = buildLogText(Date.now(), { noDecode: true });
    const r4 = await api3.sglangDockerSynth(8080);
    assert.strictEqual(r4.map['sglang:gen_throughput|{}'], undefined);
    assert.strictEqual(r4.map['sglang:num_running_reqs|{}'], undefined);
    assert.strictEqual(r4.map['sglang:max_total_num_tokens|{}'], 1084544);
  });

  console.log('== 5) 逐请求追踪环（readSglangPrefillLines/sglangTraceRecords 的回落源）==');
  await aok('双流分流回归：Decode/Prefill 在 stderr、访问日志在 stdout，两流都要收', async () => {
    const sb5 = makeSandbox();
    const api5 = sb5.__api;
    const t = Date.now();
    dockerText = `${fmt(t + 20000)} [x] INFO: 10.1.1.1:9 - "POST /v1/chat/completions HTTP/1.1" 200 OK\n`; // stdout 流
    dockerTextErr = `${fmt(t + 10000)} [ PID9] Prefill batch, #new-seq: 1, #new-token: 77, #cached-token: 33, full token usage: 0.01, mamba usage: 0.0, #running-req: 0, #queue-req: 0, #pending-token: 0, cuda graph: False, input throughput (token/s): 5.5\n`
      + `${fmt(t + 12000)} [ PID9] Decode batch, #running-req: 1, #full token: 110, full token usage: 0.01, mamba num: 4, mamba usage: 0.0, accept len: 2.0, accept rate: 0.3, cuda graph: True, gen throughput (token/s): 88.8, #queue-req: 0\n`; // stderr 流
    const r5 = await api5.sglangDockerSynth(8080);
    assert.strictEqual(r5.map['sglang:prompt_tokens_total|{}'], 110, 'stderr 的 Prefill 行没被收');
    assert.strictEqual(r5.map['sglang:prefill_effective_tokens_total|{"mode":"device_hit"}'], 33);
    assert.strictEqual(r5.map['sglang:gen_throughput|{}'], 88.8, 'stderr 的 Decode 行没被收');
    assert.strictEqual(r5.map['sglang:num_requests_total|{}'], 1, 'stdout 的访问日志没被收');
    dockerText = ''; dockerTextErr = '';
  });
  ok('Prefill 行成环、字段齐全、上限 600', () => {
    const lines = api.sglangDockerPrefillLines(8080);
    assert(Array.isArray(lines) && lines.length >= 3, '环空: ' + (lines && lines.length));
    const last = lines[lines.length - 1];
    assert.strictEqual(last.newToken, 500);
    assert.strictEqual(last.cached, 1000);
    assert.strictEqual(last.pending, 0);
    assert(Number.isFinite(last.tMs));
  });

  console.log('== 6) fetchMetricsCached 404 负缓存 ==');
  await aok('404 → resolve null；30s 内不再发请求；成功响应清 notFound', async () => {
    const sb4 = makeSandbox();
    const api4 = sb4.__api;
    httpGets = []; httpStatus = 404;
    const v1 = await api4.fetchMetricsCached('http://127.0.0.1:8080/metrics', 400, 1000);
    assert.strictEqual(v1, null, '404 应 resolve null，实际 ' + JSON.stringify(v1));
    assert.strictEqual(httpGets.length, 1);
    const v2 = await api4.fetchMetricsCached('http://127.0.0.1:8080/metrics', 400, 1000);
    assert.strictEqual(v2, null);
    assert.strictEqual(httpGets.length, 1, '负缓存期内不应再发请求（实测发了 ' + httpGets.length + ' 次）');
    // 30s 后过期 → 重发；这次 200
    httpStatus = 200;
    dockerText = ''; // 未用
    const e = sb4.__metricsCache.get('http://127.0.0.1:8080/metrics');
    e.at = Date.now() - 31000; // 手动过期负缓存
    httpGets = [];
    // mock 200 响应体
    sb4.http.get = (url, opts, cb) => {
      httpGets.push(url);
      const req = { on: () => req, setTimeout: () => req, destroy: () => {} };
      if (cb) setTimeout(() => {
        const res = { statusCode: 200, destroy() {}, on: (ev, fn) => { if (ev === 'data') fn('sglang:x 1\n'); else if (ev === 'end') fn(); } };
        cb(res);
      }, 0);
      return req;
    };
    const v3 = await api4.fetchMetricsCached('http://127.0.0.1:8080/metrics', 400, 1000);
    assert.strictEqual(v3, 'sglang:x 1\n');
    assert.strictEqual(httpGets.length, 1, '过期后应重发');
  });

  console.log('== 7) 404 退避期 ticker 喂数（合成 gauge/counter → lastSecond/PD 桶）==');
  await aok('sglDockerTickerFeed 两拍（>500ms）→ speed/tokens/prefill 差分/PD 桶全对', async () => {
    const sb6 = makeSandbox();
    const api6 = sb6.__api;
    const m6 = {
      'sglang:gen_throughput|{}': 200,
      'sglang:num_running_reqs|{}': 1,
      'sglang:prompt_tokens_total|{}': 1000,
      'sglang:prefill_effective_tokens_total|{"mode":"input"}': 300,
    };
    api6.sglDockerTickerFeed(8080, m6); // 首拍定基线（lastSecond 全 0 + 建空桶）
    await new Promise(r => setTimeout(r, 650));
    const m7 = Object.assign({}, m6, {
      'sglang:prompt_tokens_total|{}': 1600,
      'sglang:prefill_effective_tokens_total|{"mode":"input"}': 450,
    });
    api6.sglDockerTickerFeed(8080, m7);
    const tk = sb6.__tickers.get(8080);
    assert.strictEqual(tk.lastSecond.speed, 200, 'speed 应=gauge: ' + tk.lastSecond.speed);
    assert(tk.lastSecond.tokens > 0 && tk.lastSecond.tokens <= 141, 'tokens≈genTps×dt 超界: ' + tk.lastSecond.tokens);
    assert.strictEqual(tk.lastSecond.promptTokens, 600, 'prompt 差分错');
    assert.strictEqual(tk.lastSecond.uncachedTokens, 150, 'uncached 差分错');
    assert.strictEqual(tk.lastSecond.running, 1);
    const pts = sb6.__pdSeries.points;
    assert(pts.length >= 1, 'PD 桶未建');
    const last = pts[pts.length - 1];
    assert(last.gen > 0 && last.prefill === 150, 'PD 桶值错: ' + JSON.stringify(last));
  });
  await aok('sglangDockerSynth 每拍写 __sglSynthLast 缓存（ticker 喂数源）', async () => {
    const sb7 = makeSandbox();
    dockerText = buildLogText(Date.now()); dockerTextErr = '';
    await sb7.__api.sglangDockerSynth(8080);
    const sy = sb7.__sglSynthLast && sb7.__sglSynthLast.get(8080);
    assert(sy && sy.map && Date.now() - sy.at < 2000, '__sglSynthLast 未写或过期');
  });

  console.log(`\n结果: ${pass} 通过 / ${fail} 失败`);
  process.exit(fail ? 1 : 0);
})();