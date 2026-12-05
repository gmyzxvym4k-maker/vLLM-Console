#!/usr/bin/env node
// [cip-docker-1125] 调用方 IP · 容器引擎日志采集 单测
// 手法：把 server.js 里 client-ips 采集段（cipNormalizeIp .. cipGeoEnqueue）切片进 vm，
//       mock spawn/fs 喂真实形状的 docker logs 输出——测的是生产代码本体，不是复刻实现。
// 跑法：node tests/cip-docker.test.cjs
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const { EventEmitter } = require('events');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'server.js'), 'utf8');
const A = SRC.indexOf('function cipNormalizeIp');
const B = SRC.indexOf('function cipGeoEnqueue');
if (A < 0 || B < 0) { console.error('切片锚点未命中（server.js 结构变了？）'); process.exit(1); }
// const → var：vm 顶层 const 不挂到 context，测试需要从外部读写 cipDocker 游标/标记
const CODE = SRC.slice(A, B).replace('const cipDocker = {', 'var cipDocker = {');

let fakeLines = [];
let dockerCalls = [];

function mkCtx() {
  const ctx = {
    console, Date, Math, JSON, Map, Set, Array, Object, String, Number, isFinite, setTimeout, clearTimeout,
    path, __dirname: require('fs').mkdtempSync('/tmp/cip-test-'), Buffer, process, // [qwen4-sglang-1205] 顺手修既有破损：12-01 网关补丁在切片区内引入 path.join(__dirname,...)，沙箱缺这两个全局；__dirname 指临时目录防测试写仓库
    spawn: (file, args) => {
      dockerCalls.push([file, ...args]);
      const since = Date.parse(args[args.indexOf('--since') + 1]);
      const out = fakeLines.filter((l) => Date.parse(l.split(' ')[0]) >= since).join('\n') + '\n';
      const p = new EventEmitter();
      p.stdout = new EventEmitter();
      p.stderr = new EventEmitter();
      setTimeout(() => { if (out.trim()) p.stderr.emit('data', out); p.emit('close', 0); }, 1);
      return p;
    },
    cipMap: new Map(),
    cipTail: { file: null, ino: 0, offset: 0, residue: '', seeded: false, src: null, srcAt: 0 },
    cipLastSrc: null, cipProxyPending: 0, cipDirty: false,
    cipGeo: {}, cipGeoQueue: new Set(), cipGeoBusy: false, cipGeoNextAt: 0, cipGeoDirty: false,
    cipCfg: { activeWindowSec: 60, retentionDays: 30, maxIps: 800, geoEnabled: true },
    cipLoadCfg: () => {},
    getVllmLogSource: () => ({ docker: 'abc', tty: false, pid: 1, port: 8000, file: 'docker:abc' }),
    fs: { statSync: () => ({ size: 100, ino: 1 }), openSync() { throw new Error('no'); } },
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return ctx;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (ms) => new Date(ms).toISOString();
const line = (ts, ip, method, p, status) => `${iso(ts)} INFO:     ${ip}:12345 - "${method} ${p} HTTP/1.1" ${status} OK`;
let fails = 0;
const ok = (c, m) => { if (!c) { fails++; console.log('FAIL ' + m); } else console.log('ok   ' + m); };
const sinceOf = (call) => Date.parse(call[call.indexOf('--since') + 1]);
const reset = () => { dockerCalls = []; };

(async () => {
  const now = Date.now();

  // ── 1. 全新安装：回填 30 分钟真实窗口（窗口外不计，不是「陈年日志冒充」）
  fakeLines = [
    line(now - 45 * 60000, '10.9.9.9', 'POST', '/v1/chat/completions', 200),
    line(now - 20 * 60000, '113.250.141.236', 'POST', '/v1/chat/completions', 200),
    line(now - 2 * 60000, '192.168.1.36', 'POST', '/v1/chat/completions', 200),
    line(now - 10000, '127.0.0.1', 'GET', '/metrics', 200),
  ];
  let ctx = mkCtx(); reset();
  ctx.cipTick(); await sleep(40);
  ok(ctx.cipMap.get('192.168.1.36')?.model === 1, '全新安装：回填内网调用方');
  ok(ctx.cipMap.get('113.250.141.236')?.model === 1, '全新安装：回填公网调用方');
  ok(!ctx.cipMap.get('10.9.9.9'), '全新安装：30 分钟窗口外的行不计');
  ok(ctx.cipMap.get('127.0.0.1')?.probe === 1, '探活行归 probe（不混进调用数）');
  ok(Math.abs(sinceOf(dockerCalls[0]) - (now - 30 * 60000)) < 3000, '全新安装：since = now − 30min');
  ok(Math.abs(ctx.cipMap.get('192.168.1.36').lastSeen - (now - 2 * 60000)) < 3000,
    'lastSeen 取行内真实时间戳（容器 UTC 的 RFC3339，不是轮询观测时刻）');

  // ── 2. 同批行再来一次（--since 回看重叠）→ 指纹去重
  ctx.cipTick(); await sleep(40);
  ok(ctx.cipMap.get('192.168.1.36').model === 1, '增量拍重复行不双计');

  // ── 3. 新请求进展 + 代理回环对账
  fakeLines.push(line(Date.now(), '192.168.1.36', 'POST', '/v1/chat/completions', 200));
  ctx.cipProxyPending = 1;
  fakeLines.push(line(Date.now() + 1000, '127.0.0.1', 'POST', '/v1/chat/completions', 200));
  ctx.cipTick(); await sleep(40);
  ok(ctx.cipMap.get('192.168.1.36').model === 2, '新请求正常累加');
  ok(ctx.cipProxyPending === 0, '代理 pending 被引擎回环行消耗');
  ok((ctx.cipMap.get('127.0.0.1').model | 0) === 0, '代理转发的回环生成行不双计');

  // ── 4. 控制台重启：持久化游标续读，绝不重复回填（11-25 实锤的虚增 bug）
  const resume = ctx.cipDocker.since;
  const ctx2 = mkCtx();
  ctx2.cipMap.set('113.250.141.236', {
    ip: '113.250.141.236', model: 17, probe: 0, other: 0, firstSeen: now - 600000,
    lastSeen: now - 30000, anchor: now - 30000, viaProxy: false, paths: {}, statuses: {},
  });
  ctx2.cipTail.seeded = true;
  ctx2.cipDocker.since = resume;
  ctx2.cipDocker.cid = 'abc';
  fakeLines = [
    line(now - 20 * 60000, '113.250.141.236', 'POST', '/v1/chat/completions', 200), // 重启前已计
    line(resume - 1, '113.250.141.236', 'POST', '/v1/chat/completions', 200),        // 边界行
    line(resume + 500, '113.250.141.236', 'POST', '/v1/chat/completions', 200),      // 重启后新行
  ];
  reset();
  ctx2.cipTick(); await sleep(40);
  ok(ctx2.cipMap.get('113.250.141.236').model === 18, '重启续读：旧行不重计（17 → 18）');
  ok(Math.abs(sinceOf(dockerCalls[0]) - resume) < 5, '重启续读：since = 持久化游标');

  // ── 5. 容器重建（cid 变）：游标作废，按新容器日志回填
  const ctx3 = mkCtx();
  ctx3.cipMap.set('1.1.1.1', { ip: '1.1.1.1', model: 5, probe: 0, other: 0, firstSeen: now, lastSeen: now, anchor: now, viaProxy: false, paths: {}, statuses: {} });
  ctx3.cipDocker.since = resume;
  ctx3.cipDocker.cid = 'OLD';
  ctx3.getVllmLogSource = () => ({ docker: 'NEW', tty: false, pid: 1, port: 8000, file: 'docker:NEW' });
  fakeLines = [line(now - 5 * 60000, '8.8.8.8', 'POST', '/v1/chat/completions', 200)];
  reset();
  ctx3.cipTick(); await sleep(40);
  ok(ctx3.cipMap.get('8.8.8.8')?.model === 1, '容器重建：回填新容器日志');
  ok(dockerCalls[0].includes('NEW'), '容器重建：切到新 cid');
  ok(Math.abs(sinceOf(dockerCalls[0]) - (now - 30 * 60000)) < 3000, '容器重建：游标作废，重新按 30 分钟回填');

  console.log(fails ? `\n${fails} 项失败` : '\n全部通过');
  process.exit(fails ? 1 : 0);
})();
