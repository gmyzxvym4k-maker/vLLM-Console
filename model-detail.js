'use strict';
// ============================================================================
// [model-detail-1110] 仪表盘「模型信息」详细信息数据源
// ----------------------------------------------------------------------------
// 背景：仪表盘原来只靠 /v1/models + stats.instances 显示 模型名/端口/路径/上下文，
// 而 2026-11-10 起生产模型改成 DeepSeek-V4.1-Flash（docker 容器 dsv41-flash）后：
//   ① 容器内引擎带 API_KEY 鉴权（.env 的 API_KEY=…），控制台 http.get('/v1/models')
//      不带 Authorization → 上游 401 → data=[] → 模型信息卡整块只剩实例兜底；
//   ② 引擎 cmdline 里的模型路径是容器内路径 /models/…，宿主机不可读 → config.json
//      读不到，层数/隐藏维度/专家数/量化方式等详细字段无从取得；
//   ③ /v1/models 返回的 max_model_len 也没进仪表盘。
// 本模块只读、不改引擎状态：
//   · 从 /proc 实例表取 pid/端口/cmdline；
//   · 容器实例按 /proc/<pid>/cgroup 的容器 id → docker inspect 取 mounts/env/image；
//   · 容器内模型路径按 mounts 映射回宿主路径后读 config.json / quantization_config.json
//      / model.safetensors.index.json / generation_config.json；
//   · API Key 自动发现（cmdline --api-key > 进程环境 > docker Config.Env > 显式文件），
//     **绝不下发到浏览器**，只在服务端用于探测 /v1/models 与 /version。
// 口径铁律（沿用本项目 09-22「宁返 null 不返缺省值」）：
//   · 任何字段取不到一律 null，前端显示 --，绝不以 0 / 猜值冒充；
//   · 子进程一律自建定时器放弃等待（10-07 铁律），绝不阻塞事件循环；
//   · 结果 5s 缓存；失败也缓存短时负结果防每拍重打 docker daemon。
// ============================================================================

const fs = require('fs');
const path = require('path');
const http = require('http');
const { execFile } = require('child_process');

const DETAIL_TTL_MS = 5000;
const KEY_TTL_MS = 60000;
const DOCKER_TTL_MS = 60000;
const VERSION_TTL_MS = 60000;
const CFG_TTL_MS = 30000;

const _detailCache = { at: 0, body: null, builtAt: null };
const _apiKeys = new Map();      // port -> { key, at, src }
const _dockerInfo = new Map();   // cid -> { at, mounts, image, startedAt, env }
const _versions = new Map();     // port -> { at, version, src }

let _ctx = null;                 // { config, listVllmInstances, parseServerParams, dockerCidForPid, probeModelRevision }

// ---------------------------------------------------------------------------
// 基础工具
// ---------------------------------------------------------------------------
function init(ctx) {
  _ctx = ctx || null;
  // 启动即预热 API Key（异步，不阻塞请求；失败静默，下一次探测再试）
  try { ensureApiKeys(); } catch (e) {}
}

// 自建定时器结算的子进程调用：D 状态下 SIGKILL/close 都可能永不回，必须由定时器
// 直接 resolve(null)，调用方拿到 null 当作"数据缺失"（10-07 铁律）。
function runCmd(file, args, ms) {
  return new Promise((resolve) => {
    let settled = false;
    let child = null;
    const finish = (v) => { if (settled) return; settled = true; try { clearTimeout(timer); } catch (e) {} resolve(v); };
    const timer = setTimeout(() => { finish(null); try { if (child) child.kill('SIGKILL'); } catch (e) {} }, ms || 3000);
    try {
      child = execFile(file, args, { timeout: (ms || 3000) + 500, maxBuffer: 8 * 1024 * 1024, encoding: 'utf8' }, (err, stdout) => {
        finish(err ? null : String(stdout || ''));
      });
      child.on('error', () => finish(null));
    } catch (e) { finish(null); }
  });
}

function num(v) {
  if (v === null || v === undefined || v === '') return null;
  const n = typeof v === 'number' ? v : parseInt(v, 10);
  return Number.isFinite(n) ? n : null;
}
function numF(v) {
  if (v === null || v === undefined || v === '') return null;
  const n = typeof v === 'number' ? v : parseFloat(v);
  return Number.isFinite(n) ? n : null;
}
function firstNum() {
  for (let i = 0; i < arguments.length; i++) {
    const n = num(arguments[i]);
    if (n !== null) return n;
  }
  return null;
}
function firstVal() {
  for (let i = 0; i < arguments.length; i++) if (arguments[i] !== null && arguments[i] !== undefined && arguments[i] !== '') return arguments[i];
  return null;
}
function cleanText(v) {
  if (v === null || v === undefined) return null;
  return String(v).trim() || null;
}

function readJsonFile(file, capBytes) {
  try {
    const st = fs.statSync(file);
    if (!st.isFile()) return null;
    if (capBytes && st.size > capBytes) return null;
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (e) { return null; }
}

// mtime 感知的 JSON 小缓存（config.json 不会每拍变，但引擎换模型目录要能立刻跟上）
const _cfgCache = new Map(); // file -> { at, mtimeMs, data }
function readJsonCached(file, capBytes) {
  let st;
  try { st = fs.statSync(file); } catch (e) { return null; }
  const now = Date.now();
  const hit = _cfgCache.get(file);
  if (hit && hit.mtimeMs === st.mtimeMs && now - hit.at < CFG_TTL_MS) return hit.data;
  const data = readJsonFile(file, capBytes || 8 * 1024 * 1024);
  _cfgCache.set(file, { at: now, mtimeMs: st.mtimeMs, data });
  return data;
}

// ---------------------------------------------------------------------------
// API Key 自动发现（仅服务端使用，绝不下发前端）
// 优先级：cmdline --api-key > 进程 environ > docker Config.Env > /home/ll/deploy/engine-api-keys.json
// ---------------------------------------------------------------------------
function envKeyFromArray(arr) {
  if (!Array.isArray(arr)) return null;
  for (let i = 0; i < arr.length; i++) {
    const m = /^(?:API_KEY|VLLM_API_KEY|OPENAI_API_KEY|AUTH_TOKEN)=(.+)$/.exec(String(arr[i] || ''));
    if (m && m[1]) return m[1];
  }
  return null;
}

function keyFromCmdline(argv) {
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--api-key') {
      const v = argv[i + 1];
      if (v && !String(v).startsWith('--')) return String(v);
    }
    const m = /^--api-key=(.+)$/.exec(String(argv[i] || ''));
    if (m && m[1]) return m[1];
  }
  return null;
}

function keyFromProcessEnv(pid) {
  try {
    const env = fs.readFileSync('/proc/' + pid + '/environ', 'utf8').split('\0');
    return envKeyFromArray(env);
  } catch (e) { return null; }
}

function keyFromDeployFile(port) {
  try {
    const j = readJsonCached('/home/ll/deploy/engine-api-keys.json', 256 * 1024);
    if (!j) return null;
    if (j[String(port)]) return String(j[String(port)]);
    if (j.keys && j.keys[String(port)]) return String(j.keys[String(port)]);
  } catch (e) {}
  return null;
}

async function dockerInfoFor(cid) {
  if (!cid) return null;
  const now = Date.now();
  const hit = _dockerInfo.get(cid);
  if (hit && now - hit.at < DOCKER_TTL_MS) return hit;
  const out = await runCmd('docker', ['inspect', '--format', '{{json .}}', cid], 2500);
  let info = { at: now, mounts: [], image: null, startedAt: null, env: null };
  if (out) {
    try {
      const j = JSON.parse(out);
      info.mounts = Array.isArray(j.Mounts) ? j.Mounts.filter(m => m && m.Source && m.Destination) : [];
      info.image = (j.Config && j.Config.Image) || null;
      info.startedAt = (j.State && j.State.StartedAt) || null;
      info.env = (j.Config && j.Config.Env) || null;
      info.cid = cid;
    } catch (e) {}
  }
  _dockerInfo.set(cid, info);
  return info;
}

async function ensureKeyFor(port, pid) {
  if (port === null || port === undefined) return;
  const key = String(port);
  const now = Date.now();
  const hit = _apiKeys.get(key);
  if (hit && now - hit.at < KEY_TTL_MS && hit.key) return hit.key;
  // 负结果也缓存短一些（10s），避免每拍反复 docker inspect
  if (hit && now - hit.at < 10000 && !hit.key) return null;

  let found = null, src = null;
  try {
    if (pid) {
      const argvOut = await runCmd('cat', ['/proc/' + pid + '/cmdline'], 800);
      if (argvOut) {
        const argv = argvOut.split('\0').filter(Boolean);
        found = keyFromCmdline(argv); if (found) src = 'cmdline';
      }
      if (!found) { found = keyFromProcessEnv(pid); if (found) src = 'proc-env'; }
      if (!found) {
        const cid = _ctx && _ctx.dockerCidForPid ? _ctx.dockerCidForPid(pid) : null;
        if (cid) {
          const di = await dockerInfoFor(cid);
          if (di && di.env) { found = envKeyFromArray(di.env); if (found) src = 'docker-env'; }
        }
      }
    }
    if (!found) { found = keyFromDeployFile(port); if (found) src = 'deploy-file'; }
  } catch (e) {}
  _apiKeys.set(key, { key: found || null, at: now, src: src });
  return found || null;
}

function ensureApiKeys() {
  if (!_ctx || !_ctx.listVllmInstances) return;
  let list = [];
  try { list = _ctx.listVllmInstances() || []; } catch (e) {}
  for (const it of list) { try { ensureKeyFor(it.port, it.pid).catch(function () {}); } catch (e) {} }
}

// 给 server.js 的 /v1/models 探测用：同步取已知 key（发现是异步预热，未命中返回空对象）
function engineHeaders(port) {
  const hit = _apiKeys.get(String(port));
  if (!hit || !hit.key) {
    // 顺带触发一次异步发现，下一次请求就带上鉴权
    try {
      const list = (_ctx && _ctx.listVllmInstances) ? _ctx.listVllmInstances() : [];
      const it = list.find(x => String(x.port) === String(port));
      if (it) ensureKeyFor(it.port, it.pid).catch(function () {});
    } catch (e) {}
    return {};
  }
  return { Authorization: 'Bearer ' + hit.key };
}

// ---------------------------------------------------------------------------
// 容器内路径 → 宿主路径（mounts 最长前缀匹配）
// ---------------------------------------------------------------------------
function mapContainerPath(mounts, p) {
  const raw = cleanText(p);
  if (!raw) return null;
  if (!Array.isArray(mounts) || !mounts.length) return null;
  let best = null;
  for (const m of mounts) {
    const dst = String(m.Destination || '').replace(/\/+$/, '');
    if (!dst) continue;
    if (raw === dst || raw.indexOf(dst + '/') === 0) {
      if (!best || dst.length > best.dst.length) best = { dst: dst, src: String(m.Source || '').replace(/\/+$/, '') };
    }
  }
  if (!best) return null;
  return best.src + raw.slice(best.dst.length);
}

// ---------------------------------------------------------------------------
// 引擎 HTTP 探测（/version 与 /v1/models 的 max_model_len）
// ---------------------------------------------------------------------------
function httpJson(port, pathname, headers, ms) {
  return new Promise((resolve) => {
    let settled = false;
    let req = null;
    const finish = (v) => { if (settled) return; settled = true; try { clearTimeout(timer); } catch (e) {} resolve(v); };
    const timer = setTimeout(() => { finish(null); try { if (req) req.destroy(); } catch (e) {} }, ms || 2500);
    try {
      req = http.get({ host: (_ctx && _ctx.config && _ctx.config.vllmHost) || '127.0.0.1', port: port, path: pathname, headers: headers || {}, timeout: (ms || 2500) }, (res) => {
        let data = '';
        res.on('data', (c) => { data += c; });
        res.on('error', () => finish(null));
        res.on('end', () => {
          if (res.statusCode !== 200) return finish(null);
          try { finish(JSON.parse(data)); } catch (e) { finish(null); }
        });
      });
      req.on('error', () => finish(null));
    } catch (e) { finish(null); }
  });
}

async function engineVersionFor(port, headers, rt) {
  const k = String(port);
  const now = Date.now();
  const hit = _versions.get(k);
  if (hit && now - hit.at < VERSION_TTL_MS) return hit;
  // [qwen4-sglang-1205] SGLang 无 /version 端点、/metrics 未启用时同样 404 → 不做无谓探测，
  // 如实返回 null + 口径说明（editable 安装版本号恒 0.0.0.dev0 无意义，构建号见镜像/部署记录）。
  if (rt === 'sglang') {
    const sgOut = { at: now, version: null, src: 'sglang: 无 /version 端点（版本见容器镜像/构建记录）' };
    _versions.set(k, sgOut);
    return sgOut;
  }
  let version = null, src = null;
  const j = await httpJson(port, '/version', headers, 2000);
  if (j && j.version) { version = String(j.version); src = '/version'; }
  if (!version) {
    // 旧版 vLLM 无 /version，退回 vllm:info 指标的 version 标签（本机 0.31 起无该指标则仍 null）
    const r = await new Promise((resolve) => {
      let settled = false; let req = null;
      const finish = (v) => { if (settled) return; settled = true; try { clearTimeout(timer); } catch (e) {} resolve(v); };
      const timer = setTimeout(() => { finish(null); try { if (req) req.destroy(); } catch (e) {} }, 2500);
      try {
        req = http.get({ host: (_ctx && _ctx.config && _ctx.config.vllmHost) || '127.0.0.1', port: port, path: '/metrics', headers: headers || {}, timeout: 2500 }, (res) => {
          let data = '';
          res.on('data', (c) => { data += c; });
          res.on('error', () => finish(null));
          res.on('end', () => {
            if (res.statusCode !== 200) return finish(null);
            const m = /^vllm:info\{([^}]*)\}/m.exec(data);
            if (!m) return finish(null);
            const kv = /(\w+)="([^"]*)"/g;
            let mm;
            while ((mm = kv.exec(m[1]))) if (mm[1] === 'version') return finish(mm[2]);
            finish(null);
          });
        });
        req.on('error', () => finish(null));
      } catch (e) { finish(null); }
    });
    if (r) { version = r; src = 'vllm:info'; }
  }
  const out = { at: now, version: version, src: src };
  _versions.set(k, out);
  return out;
}

// ---------------------------------------------------------------------------
// 模型来源探测：/v1/models（带鉴权）拿 max_model_len / root
// ---------------------------------------------------------------------------
async function engineModelRecord(port, headers) {
  const j = await httpJson(port, '/v1/models', headers, 2500);
  if (!j || !Array.isArray(j.data) || !j.data.length) return null;
  const m = j.data[0] || {};
  return {
    id: cleanText(m.id),
    root: cleanText(m.root),
    maxModelLen: num(m.max_model_len),
    created: num(m.created),
    ownedBy: cleanText(m.owned_by),
  };
}

// ---------------------------------------------------------------------------
// 进程启动时刻（宿主 /proc）：boot time + starttime(clock ticks)
// ---------------------------------------------------------------------------
function processStartedAt(pid) {
  try {
    const stat = fs.readFileSync('/proc/' + pid + '/stat', 'utf8');
    // comm 里可能带空格/括号：从最后一个 ')' 之后切
    const tail = stat.slice(stat.lastIndexOf(')') + 2).split(' ');
    const startTicks = parseInt(tail[19], 10);   // field 22（第 20 个之后的字段）
    if (!Number.isFinite(startTicks)) return null;
    const sys = fs.readFileSync('/proc/stat', 'utf8');
    const bt = /^btime\s+(\d+)/m.exec(sys);
    if (!bt) return null;
    const bootSec = parseInt(bt[1], 10);
    const hz = 100; // Linux 用户态默认 USER_HZ=100；vLLM 服务无特殊 setitimer
    return Math.round((bootSec + startTicks / hz) * 1000);
  } catch (e) { return null; }
}

// ---------------------------------------------------------------------------
// config.json → 详细字段（纯函数，供单元测试直接调用）
// ---------------------------------------------------------------------------
function extractModelDetail(cfg, qcfg) {
  const c = (cfg && typeof cfg === 'object') ? cfg : {};
  const tc = (c.text_config && typeof c.text_config === 'object') ? c.text_config
    : (c.llm_config && typeof c.llm_config === 'object') ? c.llm_config
      : (c.language_config && typeof c.language_config === 'object') ? c.language_config
        : c;
  const vc = (c.vision_config && typeof c.vision_config === 'object') ? c.vision_config : null;
  // 两处量化声明并存时合并：config.json.quantization_config 给 module_quantization 规则，
  // 模型目录的 quantization_config.json 给 avg_bits/head_bits/mtp_bits 等实测位宽
  // （DeepSeek-V4.1 hybrid-exl3-fp8 实况：规则在 config.json、平均位宽 2.9 在独立文件）。
  const q = Object.assign({}, (qcfg && typeof qcfg === 'object') ? qcfg : {}, (c.quantization_config && typeof c.quantization_config === 'object') ? c.quantization_config : (c.compression_config && typeof c.compression_config === 'object') ? c.compression_config : {});
  const qFinal = Object.keys(q).length ? q : ((c.quantization_config || c.compression_config || qcfg) || null);

  const out = {};
  out.architectures = Array.isArray(c.architectures) ? c.architectures.slice() : null;
  out.modelType = cleanText(firstVal(tc.model_type, c.model_type));
  out.dtype = cleanText(firstVal(c.dtype, tc.dtype));
  out.vocabSize = firstNum(tc.vocab_size, c.vocab_size);
  out.hiddenSize = firstNum(tc.hidden_size, c.hidden_size);
  out.layers = firstNum(tc.num_hidden_layers, c.num_hidden_layers);
  out.attentionHeads = firstNum(tc.num_attention_heads, c.num_attention_heads);
  out.kvHeads = firstNum(tc.num_key_value_heads, tc.num_kv_heads, c.num_key_value_heads);
  out.headDim = firstNum(tc.head_dim);
  if (!out.headDim && out.hiddenSize && out.attentionHeads) out.headDim = Math.round(out.hiddenSize / out.attentionHeads);
  out.maxPosition = firstNum(tc.max_position_embeddings, c.max_position_embeddings);
  out.moe = null;
  const routed = firstNum(tc.n_routed_experts, tc.num_experts, c.n_routed_experts, c.num_experts);
  const shared = firstNum(tc.n_shared_experts, c.n_shared_experts);
  const perTok = firstNum(tc.num_experts_per_tok, tc.num_experts_per_token, c.num_experts_per_tok);
  const moeInter = firstNum(tc.moe_intermediate_size);
  if (routed || shared || perTok || moeInter) {
    out.moe = {
      routedExperts: routed,
      sharedExperts: shared,
      expertsPerTok: perTok,
      intermediateSize: moeInter,
      scoringFunc: cleanText(tc.scoring_func),
      topkMethod: cleanText(tc.topk_method),
      routedScaling: numF(tc.routed_scaling_factor),
    };
  }
  const rs = (tc.rope_scaling && typeof tc.rope_scaling === 'object') ? tc.rope_scaling
    : (tc.rope_parameters && typeof tc.rope_parameters === 'object') ? tc.rope_parameters : null;
  out.rope = rs ? {
    type: cleanText(firstVal(rs.rope_type, rs.type)),
    factor: numF(rs.factor),
    originalMaxLen: firstNum(rs.original_max_position_embeddings, rs.original_max_position_embeddings),
  } : null;

  out.quantization = null;
  if (qFinal && typeof qFinal === 'object') {
    const rules = (qFinal.module_quantization && Array.isArray(qFinal.module_quantization.rules)) ? qFinal.module_quantization.rules : [];
    const methods = {};
    for (const r of rules) if (r && r.method) methods[String(r.method)] = (methods[String(r.method)] || 0) + 1;
    out.quantization = {
      method: cleanText(firstVal(qFinal.quant_method, qFinal.quantization_method)),
      // EXL3 导出器把实测位宽放在 exl3_export（DeepSeek-V4.1 hybrid-exl3-fp8 实况），
      // 其它栈可能直接放顶层 —— 两处都认，取不到就 null，绝不拿目录名的 "2.9bpw" 充数。
      avgBits: numF(firstVal(qFinal.avg_bits, qFinal.exl3_export && qFinal.exl3_export.avg_bits)),
      headBits: numF(firstVal(qFinal.head_bits, qFinal.exl3_export && qFinal.exl3_export.head_bits)),
      mtpBits: numF(firstVal(qFinal.mtp_bits, qFinal.exl3_export && qFinal.exl3_export.mtp_bits)),
      rulesCount: rules.length,
      methods: methods,
      nested: (qFinal.non_routed_quantization && typeof qFinal.non_routed_quantization === 'object') ? {
        method: cleanText(qFinal.non_routed_quantization.quant_method),
        activationScheme: cleanText(qFinal.non_routed_quantization.activation_scheme),
        weightBlockSize: Array.isArray(qFinal.non_routed_quantization.weight_block_size) ? qFinal.non_routed_quantization.weight_block_size.slice() : null,
        expertDtype: cleanText(qFinal.non_routed_quantization.expert_dtype),
      } : (qFinal.quantization_config && typeof qFinal.quantization_config === 'object') ? {
        method: cleanText(qFinal.quantization_config.quant_method),
        bits: numF(qFinal.quantization_config.bits),
      } : null,
    };
  }

  out.vision = null;
  if (vc) {
    out.vision = {
      layers: firstNum(vc.num_hidden_layers),
      hiddenSize: firstNum(vc.hidden_size),
      heads: firstNum(vc.num_attention_heads),
      intermediateSize: firstNum(vc.intermediate_size),
      patchSize: firstNum(vc.patch_size),
      downsampleRatio: numF(vc.downsample_ratio),
      modelType: cleanText(vc.model_type),
    };
  }

  out.engram = null;
  const enLayerIds = Array.isArray(tc.engram_layer_ids) ? tc.engram_layer_ids.slice() : null;
  const enNumEmb = Array.isArray(tc.engram_num_embeddings) ? tc.engram_num_embeddings.slice() : null;
  if (enLayerIds || enNumEmb || tc.engram_max_ngram_size || tc.engram_vocab_size) {
    out.engram = {
      layerIds: enLayerIds,
      numEmbeddings: enNumEmb,
      embeddingsTotal: enNumEmb ? enNumEmb.reduce((a, b) => a + (parseInt(b, 10) || 0), 0) : null,
      maxNgramSize: firstNum(tc.engram_max_ngram_size),
      vocabSize: firstNum(tc.engram_vocab_size),
      nHeads: firstNum(tc.engram_n_heads),
    };
  }
  out.slidingWindow = firstNum(tc.sliding_window);
  out.attentionBias = (typeof tc.attention_bias === 'boolean') ? tc.attention_bias : null;
  out.tieWordEmbeddings = (typeof tc.tie_word_embeddings === 'boolean') ? tc.tie_word_embeddings : null;
  out.ropeTheta = numF(tc.rope_theta);
  return out;
}

// ---------------------------------------------------------------------------
// 单项装配
// ---------------------------------------------------------------------------
async function describeInstance(it) {
  const port = it.port;
  const pid = it.pid;
  const problems = [];
  const headers = engineHeaders(port);

  // 容器信息（非容器 = null；失败不致命）
  let cid = null, di = null;
  try { cid = _ctx && _ctx.dockerCidForPid ? _ctx.dockerCidForPid(pid) : null; } catch (e) {}
  if (cid) {
    try { di = await dockerInfoFor(cid); } catch (e) { problems.push('docker inspect 失败'); }
  }

  // cmdline → 参数（复用 server.js 的解析器，口径与「运行参数」卡一致）
  let argv = [];
  try {
    const raw = fs.readFileSync('/proc/' + pid + '/cmdline', 'utf8');
    argv = raw.split('\0').filter(Boolean);
    // [tpfix-1202] cmdline 等号形式（--tensor-parallel-size=4）拆成空格形式，
    // 否则 parseServerParams 只认空格形式，TP/PP 显示回落默认值（1/null）。
    argv = argv.flatMap(a => { if (a.length > 2 && a.startsWith('--') && a.includes('=')) { const i = a.indexOf('='); return [a.slice(0, i), a.slice(i + 1)]; } return [a]; });
  } catch (e) { problems.push('cmdline 不可读'); }
  // [qwen4-sglang-1205] 运行时判定：SGLang 容器化实例 cmdline 含 sglang.launch_server。
  // 此前写死 'vllm'——Qwen4/SGLang 的模型卡 runtime、参数解析（--tp-size/--context-length
  // 等 sglang 形态）与版本探测全部走错 vLLM 路径。
  let rt = 'vllm';
  try { if (argv.some(a => a.includes('sglang.launch_server'))) rt = 'sglang'; } catch (e) {}
  let params = null;
  try { params = (_ctx && _ctx.parseServerParams) ? _ctx.parseServerParams(argv, rt, port) : null; } catch (e) { problems.push('参数解析失败'); }

  // 模型路径：container → host
  let rawPath = it.modelPath || null;
  if (!rawPath && rt === 'sglang') {
    // SGLang 真实模型路径在 cmdline --model-path（/v1/models 的 root 字段是 served 名非路径）；
    // 容器内 /data/... 由下方 mapContainerPath 按 docker mounts 映射回宿主。
    const j = argv.indexOf('--model-path');
    if (j >= 0 && argv[j + 1]) rawPath = argv[j + 1];
    else { const k = argv.indexOf('--model'); if (k >= 0 && argv[k + 1]) rawPath = argv[k + 1]; }
  }
  let hostPath = null;
  if (rawPath) {
    if (rawPath.charAt(0) === '/') {
      try { if (fs.existsSync(rawPath)) hostPath = rawPath; } catch (e) {}
      if (!hostPath && di && di.mounts && di.mounts.length) hostPath = mapContainerPath(di.mounts, rawPath);
      if (!hostPath) problems.push('容器内模型路径无宿主映射');
    }
  }

  // config / 量化 / generation
  const cfg = hostPath ? readJsonCached(path.join(hostPath, 'config.json'), 2 * 1024 * 1024) : null;
  const qcfg = hostPath ? readJsonCached(path.join(hostPath, 'quantization_config.json'), 512 * 1024) : null;
  const gcfg = hostPath ? readJsonCached(path.join(hostPath, 'generation_config.json'), 512 * 1024) : null;
  const det = cfg ? extractModelDetail(cfg, qcfg) : null;

  // 体积/分片（复用 server.js probeModelRevision，2min 缓存）
  let rev = null;
  if (hostPath && _ctx && _ctx.probeModelRevision) {
    try { rev = _ctx.probeModelRevision(hostPath); } catch (e) {}
  }

  // 引擎实际生效的模型记录（带鉴权；401 → 触发 key 重新发现）
  const rec = await engineModelRecord(port, headers);
  if (!rec && !Object.keys(headers).length) { try { await ensureKeyFor(port, pid); } catch (e) {} }
  const version = await engineVersionFor(port, headers, rt); // [qwen4-sglang-1205]
  // [qwen4-sglang-1205] SGLang 未显式 --pp-size 时 pp 缺省 1（真默认值，非编造）
  let ppSize = params ? num(params.pipeline_parallel_size) : null;
  if (ppSize == null && rt === 'sglang') ppSize = 1;

  const startedAt = processStartedAt(pid);
  let containerStartedAt = null;
  if (di && di.startedAt) { const t = Date.parse(di.startedAt); if (Number.isFinite(t)) containerStartedAt = t; }

  const item = {
    port: port,
    pid: pid || null,
    servedName: cleanText(it.servedName) || (rec && rec.id) || null,
    runtime: rt, // [qwen4-sglang-1205] 原写死 'vllm'
    running: true,
    engineVersion: version ? version.version : null,
    engineVersionSrc: version ? version.src : null,
    container: cid ? {
      id: cid,
      image: di ? di.image : null,
      startedAt: containerStartedAt,
    } : null,
    gpus: Array.isArray(it.gpus) ? it.gpus.slice() : null,
    tensorParallelSize: params ? num(params.tensor_parallel_size) : null,
    pipelineParallelSize: ppSize, // [qwen4-sglang-1205]
    worldSize: num(it.worldSize),
    modelPath: hostPath,
    modelPathRaw: rawPath,
    modelPathMapped: !!(hostPath && rawPath && hostPath !== rawPath),
    modelFile: rev ? { bytes: rev.bytes, shards: rev.shards } : null,
    cfgPresent: !!cfg,
    cfgPath: cfg ? path.join(hostPath, 'config.json') : null,
    ctxLen: params && params.max_model_len != null ? num(params.max_model_len) : (rec ? rec.maxModelLen : null),
    ctxLenSrc: params && params.max_model_len != null ? 'cmdline' : (rec ? '/v1/models' : null),
    engineRecord: rec,
    detail: det,
    generation: {
      temperature: params ? numF(params.temperature) : null,
      topP: params ? numF(params.top_p) : null,
      topK: params ? num(params.top_k) : null,
      minP: params ? numF(params.min_p) : null,
      repetitionPenalty: params ? numF(params.repetition_penalty) : null,
      modelDefaultTemperature: gcfg ? numF(gcfg.temperature) : null,
      modelDefaultTopP: gcfg ? numF(gcfg.top_p) : null,
    },
    startedAt: startedAt,
    containerStartedAt: containerStartedAt,
    problems: problems,
  };
  return item;
}

// ---------------------------------------------------------------------------
// 对外入口
// ---------------------------------------------------------------------------
async function buildAll() {
  if (!_ctx || !_ctx.listVllmInstances) return { ts: Date.now(), instances: [], error: '上下文未初始化' };
  let list = [];
  try { list = _ctx.listVllmInstances() || []; } catch (e) { return { ts: Date.now(), instances: [], error: '实例扫描失败：' + String((e && e.message) || e) }; }
  // 保险：容器/root 实例在 listVllmInstances 漏掉时，用主端口兜底补一条
  if (!list.length && _ctx.config && _ctx.config.vllmPort) {
    try {
      const pid = _ctx.findVllmPidByPort ? _ctx.findVllmPidByPort(_ctx.config.vllmPort) : null;
      if (pid) list = [{ port: _ctx.config.vllmPort, pid: pid, gpu: 0, gpus: [0], worldSize: 1, modelPath: null, servedName: null }];
    } catch (e) {}
  }
  const instances = [];
  const errors = [];
  for (const it of list) {
    try {
      const d = await describeInstance(it);
      instances.push(d);
    } catch (e) {
      errors.push('端口 ' + it.port + '：' + String((e && e.message) || e));
      instances.push({ port: it.port, pid: it.pid || null, running: true, error: String((e && e.message) || e) });
    }
  }
  return { ts: Date.now(), instances: instances, errors: errors };
}

async function handle(req, res) {
  try {
    const now = Date.now();
    if (_detailCache.body && now - _detailCache.at < DETAIL_TTL_MS) {
      res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      return res.end(_detailCache.body);
    }
    // 每次请求顺带预热缺失的 key（异步，不等待；不阻塞本拍响应）
    try { ensureApiKeys(); } catch (e) {}
    const payload = await buildAll();
    payload.cached = false;
    const body = JSON.stringify(payload);
    _detailCache.at = now; _detailCache.body = body; _detailCache.builtAt = payload.ts;
    res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    res.end(body);
  } catch (e) {
    try {
      res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify({ ts: Date.now(), instances: [], error: String((e && e.message) || e) }));
    } catch (e2) {}
  }
}

module.exports = {
  init: init,
  handle: handle,
  engineHeaders: engineHeaders,
  // 纯函数导出，供 tests/unit.test.js
  extractModelDetail: extractModelDetail,
  mapContainerPath: mapContainerPath,
  num: num,
  numF: numF,
  _internal: { _apiKeys: _apiKeys, _dockerInfo: _dockerInfo, _detailCache: _detailCache, runCmd: runCmd },
};
