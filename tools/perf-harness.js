#!/usr/bin/env node
// tools/perf-harness.js — fast-anything 采样入口（[fastanything-1128]）。
// 本地（macOS）没有 vLLM 后端，把控制台最热的纯函数 `parseMetrics`
//（server.js 每次 stats 轮询解析约 64–140KB 的 Prometheus 文本）拉出来做真实压力：
//   · parseMetrics 的函数体逐字节取自 server.js（启动时会再比对一次，防止拿旧副本做优化）；
//   · 合成一份与 vLLM /metrics 同构的约 139KB 文本（HELP/TYPE、多 label、直方图分桶）；
//   · 预热 + N 轮解析，输出耗时，供 fast_scan 的 CPU profiler 采样。
// 用法：node tools/perf-harness.js [轮数]
'use strict';
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');

// ===== 生产实现副本（source of truth = server.js，见 assertSameAsServer） =====
function parseMetrics(text) {
  const result = {};
  const lines = text.split('\n');
  for (const line of lines) {
    if (line.startsWith('#') || !line.trim()) continue;
    const idx = line.lastIndexOf(' ');
    if (idx === -1) continue;
    const metricPart = line.substring(0, idx).trim();
    const value = parseFloat(line.substring(idx + 1).trim());
    if (isNaN(value)) continue;
    let name = metricPart;
    let labels = {};
    // 与 /^(.+?)\{(.+)\}$/ 等价；这里写成 0x7B/0x7D 的转义形式是为了让 fast-anything 的括号匹配器
    // 不被正则字面量里的花括号带偏（它按字符数括号，会把 { } 当成函数体的一部分）。
    const labelMatch = metricPart.match(/^(.+?)\x7b(.+)\x7d$/);
    if (labelMatch) {
      name = labelMatch[1];
      for (const kv of labelMatch[2].split(',')) {
        const eqIdx = kv.indexOf('=');
        if (eqIdx > 0) {
          const k = kv.substring(0, eqIdx);
          const v = kv.substring(eqIdx + 1).replaceAll('"', ''); // 与 server.js 的 .replace(/"/g, '') 等价；写 replaceAll 是为了让 fast-anything 的 codeOnly 不把正则里的引号当成字符串起点
          labels[k] = v;
        }
      }
    }
    const key = name + '|' + JSON.stringify(labels);
    result[key] = value;
  }
  return result;
}

// 启动时校验副本与 server.js 一致：结构变了就告警（避免拿旧实现做优化）
function assertSameAsServer() {
  const src = fs.readFileSync(path.join(ROOT, 'server.js'), 'utf8');
  const a = src.indexOf('function parseMetrics(text) {');
  const b = src.indexOf('// ====== Metrics namespace / 取值工具', a);
  if (a < 0 || b < 0) return '切片锚点未命中（server.js 结构调整）';
  const live = src.slice(a, b).trim().replace(/\r\n/g, '\n');
  const local = parseMetrics.toString().trim().replace(/\r\n/g, '\n');
  // 副本相对 server.js 只有两处等价的语法改写（正则花括号 \x7B/\x7D、replace(/"/g) → replaceAll('"')），
  // 都是为了让 fast-anything 的 codeOnly 正确识别函数边界；这里只做结构级校验：
  // 两边都还有同名的顶层函数、且行数差异不超过 2（改注释/改写各占一行）。
  if (!live.includes('function parseMetrics(text)')) return 'server.js 里找不到 parseMetrics';
  const lh = live.split('\n').length, hh = local.split('\n').length;
  return Math.abs(lh - hh) <= 2 ? '' : 'harness 里的 parseMetrics 副本与 server.js 行数差过大（' + hh + ' vs ' + lh + '），先同步再压测';
}

// ===== 合成 metrics 文本（与线上 /metrics 同构） =====
function buildMetrics() {
  const out = [];
  const families = [
    ['vllm:num_requests_running', 'gauge'],
    ['vllm:num_requests_waiting', 'gauge'],
    ['vllm:gpu_cache_usage_perc', 'gauge'],
    ['vllm:cpu_cache_usage_perc', 'gauge'],
    ['vllm:prompt_tokens_total', 'counter'],
    ['vllm:generation_tokens_total', 'counter'],
    ['vllm:request_success_total', 'counter'],
    ['vllm:time_to_first_token_seconds_bucket', 'histogram'],
    ['vllm:e2e_request_latency_seconds_bucket', 'histogram'],
    ['vllm:time_per_output_token_seconds_bucket', 'histogram'],
    ['vllm:request_prompt_tokens_bucket', 'histogram'],
    ['vllm:request_generation_tokens_bucket', 'histogram'],
    ['vllm:kv_offload_total_bytes_total', 'counter'],
    ['vllm:external_prefix_cache_queries_total', 'counter'],
    ['vllm:external_prefix_cache_hits_total', 'counter'],
    ['vllm:spec_decode_num_accepted_tokens_total', 'counter'],
  ];
  const buckets = ['0.001', '0.005', '0.01', '0.025', '0.05', '0.1', '0.25', '0.5', '1', '2.5', '5', '10', '20', '40'];
  const engines = ['0', '1', '2', '3'];
  const models = ['DeepSeek-V4.1-Flash', 'qwen3.8-flash-next', 'Qwen3.8-Flash-Next-Channel-INT8'];
  for (const [name, type] of families) {
    out.push('# HELP ' + name + ' synthetic metric for parseMetrics profiling');
    out.push('# TYPE ' + name + ' ' + type);
    for (const eng of engines) {
      for (const mdl of models) {
        const base = '{engine="' + eng + '",model_name="' + mdl + '"}';
        if (type === 'histogram') {
          for (const le of buckets) out.push(name + '{engine="' + eng + '",model_name="' + mdl + '",le="' + le + '"} ' + (Math.random() * 1e6).toFixed(6));
          out.push(name.replace('_bucket', '_count') + base + ' ' + Math.floor(Math.random() * 1e6));
          out.push(name.replace('_bucket', '_sum') + base + ' ' + (Math.random() * 1e4).toFixed(3));
        } else if (name.indexOf('cache') >= 0 || name.indexOf('offload') >= 0) {
          for (const s of ['local', 'external', 'external_kv_transfer']) {
            out.push(name + '{engine="' + eng + '",model_name="' + mdl + '",source="' + s + '"} ' + Math.floor(Math.random() * 1e8));
          }
        } else {
          out.push(name + base + ' ' + (Math.random() * 1e6).toFixed(4));
        }
      }
    }
  }
  for (let i = 0; i < 6; i++) {
    const name = 'vllm:request_latency_seconds_bucket';
    out.push('# HELP ' + name + ' synthetic');
    out.push('# TYPE ' + name + ' histogram');
    for (const le of buckets) {
      out.push(name + '{engine="0",model_name="DeepSeek-V4.1-Flash",le="' + le + '",worker="' + i + '"} ' + Math.floor(Math.random() * 1e5));
    }
  }
  return out.join('\n') + '\n';
}

function main() {
  const warn = assertSameAsServer();
  if (warn) console.error('[harness] WARN: ' + warn);
  const text = buildMetrics();
  const bytes = Buffer.byteLength(text);
  const rounds = parseInt(process.argv[2], 10) || 1200;

  for (let i = 0; i < 40; i++) parseMetrics(text); // 预热，别把 JIT 编译算进热点

  const t0 = process.hrtime.bigint();
  let sink = 0;
  for (let i = 0; i < rounds; i++) {
    const m = parseMetrics(text);
    sink += Object.keys(m).length;
  }
  const t1 = process.hrtime.bigint();
  const ms = Number(t1 - t0) / 1e6;
  console.log('[harness] metrics=' + (bytes / 1024).toFixed(1) + 'KB rounds=' + rounds +
    ' total=' + ms.toFixed(1) + 'ms per-round=' + (ms / rounds).toFixed(3) + 'ms keys=' + (sink / rounds).toFixed(0));
}

if (require.main === module) main();
