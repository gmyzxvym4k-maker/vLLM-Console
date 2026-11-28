#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[gpu-bench-1128] 「卡算力」页：显示各类型算力 + 新增「算力测试」实测功能。

后端（server.js）
  · 新增 GET  /v1/internal/gpu-bench       状态与历史（最近 10 次）
  · 新增 POST /v1/internal/gpu-bench/run   触发一次实测（异步、并发保护、180s 超时）
  · 实现：把 ops/gpu-bench.py 通过 stdin 喂给 vLLM 容器里的 python3（docker exec -i，不落盘、不改引擎）
前端（compute.html）
  · 每卡新增「各类算力」表：FP32 / FP64 / TF32 / FP16 / BF16 / INT8 / INT4，
    双口径（芯片表档 / 观测加速档），按 GA100 架构倍率折算并注明非实测；
  · 新增「算力测试（实测）」卡：按钮触发 → 结果表（每卡 × 精度实测值 + 与芯片表比 %）+ 历史落盘。

幂等：已含 [gpu-bench-1128] 即跳过；--check 只预演。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, "server.js")
HTML = os.path.join(ROOT, "compute.html")
MARK = "[gpu-bench-1128]"

# ============================ server.js ============================

MODULE_ANCHOR = """// ==== [strata-remote-monitor] BEGIN module ===="""
MODULE_NEW = """// ==== [gpu-bench-1128] 卡算力实测（「卡算力」页的「算力测试」按钮）====
// 把 ops/gpu-bench.py 通过 stdin 喂给 vLLM 容器里的 python3 执行（docker exec -i），
// 容器内 torch 实跑 FP32/TF32/FP16/BF16/INT8 matmul 与显存带宽，约 5~10 秒。
// 不落容器磁盘、不改引擎；测试期间 GPU 被占用几秒（推理会短暂变慢），由用户主动触发。
// 并发保护：同一时间只允许一次；结果落 gpu-bench-results.json（最近 10 次，重启不丢）。
const GPU_BENCH_SCRIPT = path.join(__dirname, 'ops', 'gpu-bench.py');
const GPU_BENCH_RESULTS = path.join(__dirname, 'gpu-bench-results.json');
const GPU_BENCH_CONTAINER = 'dsv41-tep4';
const GPU_BENCH_TIMEOUT_MS = 180000;
let __gpuBench = { running: false, startedAt: null, finishedAt: null, error: null, last: null };

function gpuBenchHistory() {
  try {
    const a = JSON.parse(fs.readFileSync(GPU_BENCH_RESULTS, 'utf8'));
    return Array.isArray(a) ? a : [];
  } catch (_) { return []; }
}
function gpuBenchSaveResult(rec) {
  try {
    const arr = gpuBenchHistory();
    arr.unshift(rec);
    while (arr.length > 10) arr.pop();
    fs.writeFileSync(GPU_BENCH_RESULTS, JSON.stringify(arr, null, 2));
  } catch (_) {}
}
function gpuBenchStatus() {
  const hist = gpuBenchHistory();
  return {
    ok: true,
    running: __gpuBench.running,
    startedAt: __gpuBench.startedAt,
    finishedAt: __gpuBench.finishedAt,
    error: __gpuBench.error,
    last: __gpuBench.last || hist[0] || null,
    history: hist.slice(0, 10),
    container: GPU_BENCH_CONTAINER,
  };
}
function gpuBenchStart() {
  if (__gpuBench.running) return { ok: false, msg: '已有测试在跑，请等它结束' };
  let script;
  try { script = fs.readFileSync(GPU_BENCH_SCRIPT, 'utf8'); }
  catch (e) { return { ok: false, msg: '测试脚本缺失：' + GPU_BENCH_SCRIPT }; }
  __gpuBench = { running: true, startedAt: Date.now(), finishedAt: null, error: null, last: __gpuBench.last };
  let child;
  try {
    child = spawn('docker', ['exec', '-i', GPU_BENCH_CONTAINER, 'python3', '-'], { stdio: ['pipe', 'pipe', 'pipe'] });
  } catch (e) {
    __gpuBench.running = false;
    __gpuBench.error = '启动 docker exec 失败：' + e.message;
    return { ok: false, msg: __gpuBench.error };
  }
  let out = '', err = '';
  const timer = setTimeout(() => {
    try { child.kill('SIGKILL'); } catch (_) {}
    __gpuBench.running = false;
    __gpuBench.finishedAt = Date.now();
    __gpuBench.error = '测试超时（' + (GPU_BENCH_TIMEOUT_MS / 1000) + 's）';
  }, GPU_BENCH_TIMEOUT_MS);
  child.stdout.on('data', (d) => { out += d; if (out.length > 4e6) out = out.slice(-2e6); });
  child.stderr.on('data', (d) => { err += d; if (err.length > 1e5) err = err.slice(-5e4); });
  child.on('error', (e) => {
    clearTimeout(timer);
    __gpuBench.running = false;
    __gpuBench.finishedAt = Date.now();
    __gpuBench.error = '无法执行 docker：' + e.message;
  });
  child.on('close', (code) => {
    clearTimeout(timer);
    __gpuBench.running = false;
    __gpuBench.finishedAt = Date.now();
    try {
      const line = out.split('\\n').map((s) => s.trim()).filter((s) => s.startsWith('{')).pop();
      if (!line) throw new Error('没有 JSON 输出');
      const j = JSON.parse(line);
      if (j.error) { __gpuBench.error = j.error; return; }
      j.runAt = Date.now();
      j.container = GPU_BENCH_CONTAINER;
      gpuBenchSaveResult(j);
      __gpuBench.last = j;
      __gpuBench.error = null;
    } catch (e) {
      __gpuBench.error = '解析测试结果失败：' + e.message + (err ? ' / ' + err.trim().split('\\n').slice(-2).join(' | ') : '');
    }
  });
  try {
    child.stdin.write(script);
    child.stdin.end();
  } catch (e) {
    __gpuBench.running = false;
    __gpuBench.error = '写入脚本失败：' + e.message;
    return { ok: false, msg: __gpuBench.error };
  }
  return { ok: true, msg: '已开始测试（约 5~10 秒；期间推理会短暂变慢）' };
}

// ==== [strata-remote-monitor] BEGIN module ===="""

ROUTE_ANCHOR = """  // === Strata 远端监控 API（克隆 .38:8080 Web UI Monitor 页，见 [strata-remote-monitor] 模块）==="""
ROUTE_NEW = """  // === 卡算力实测 API（[gpu-bench-1128]）===
  if (pathname === '/v1/internal/gpu-bench' && req.method === 'GET') {
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
    return res.end(JSON.stringify(gpuBenchStatus()));
  }
  if (pathname === '/v1/internal/gpu-bench/run' && req.method === 'POST') {
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
    return res.end(JSON.stringify(gpuBenchStart()));
  }

  // === Strata 远端监控 API（克隆 .38:8080 Web UI Monitor 页，见 [strata-remote-monitor] 模块）==="""

# ============================ compute.html ============================

CSS_ANCHOR = """.topbar button{background:var(--ac);color:#fff;border:0;border-radius:8px;padding:5px 14px;font-size:13px;cursor:pointer}
</style>"""
CSS_NEW = """.topbar button{background:var(--ac);color:#fff;border:0;border-radius:8px;padding:5px 14px;font-size:13px;cursor:pointer}
/* ===== [gpu-bench-1128] 算力测试卡 + 每卡全类型算力表 ===== */
.benchcard{background:var(--panel);border:1px solid var(--bd);border-radius:14px;box-shadow:var(--sh);padding:14px 16px;margin-bottom:12px}
.benchhead{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.benchhead b{font-size:14px}
.benchsub{font-size:12px;color:var(--tx3);margin-top:4px;line-height:1.6}
.benchcard button{margin-left:auto;background:var(--ac);color:#fff;border:0;border-radius:8px;padding:6px 16px;font-size:13px;cursor:pointer}
.benchcard button:disabled{opacity:.5;cursor:not-allowed}
.benchtable{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:10px}
.benchtable th{color:var(--tx3);font-weight:600;text-align:right;padding:8px 6px;border-bottom:1px solid var(--bd);white-space:nowrap}
.benchtable th:first-child,.benchtable td:first-child{text-align:left}
.benchtable td{padding:7px 6px;border-bottom:1px solid var(--panel2);text-align:right;font-variant-numeric:tabular-nums}
.benchtable .dim{color:var(--tx3);font-size:11px}
/* 每卡「各类算力」表：左右两列，右列两个值（芯片档 / 观测档） */
.powertable{margin-top:6px;border-top:1px solid var(--panel2);padding-top:6px}
.pt-row{display:flex;justify-content:space-between;font-size:12px;color:var(--tx3);padding:2px 0}
.pt-row b{display:inline;color:var(--tx);font-variant-numeric:tabular-nums}
.pt-row b small{color:var(--tx3);font-weight:400}
</style>"""

CARD_ANCHOR = """<div class="topbar"><button onclick="reloadNow()">刷新</button><span class="meta" id="meta"></span></div>
<div class="cards" id="cards"></div>"""
CARD_NEW = """<div class="topbar"><button onclick="reloadNow()">刷新</button><span class="meta" id="meta"></span></div>

<!-- [gpu-bench-1128] 算力测试：容器内实跑 matmul（用户主动触发，测试期间推理会短暂变慢） -->
<div class="benchcard">
  <div class="benchhead">
    <b>算力测试（实测）</b>
    <span class="meta" id="benchMeta" style="margin-left:10px;margin-right:auto">尚未测试</span>
    <button id="benchBtn" onclick="runBench()">开始测试</button>
  </div>
  <div class="benchsub">在 vLLM 容器内跑 FP32 / TF32 / FP16 / BF16 / INT8 matmul 与显存带宽（4 卡依次，约 5~10 秒）。测试期间 GPU 被占用几秒，推理会短暂变慢；结果落盘，重启不丢。括号内为相对「芯片表档」的达成率。</div>
  <div id="benchResult"></div>
</div>

<div class="cards" id="cards"></div>"""

TEMPLATE_ANCHOR = """        + '<div class="m">Tensor 参考<b data-k="tensor">--</b><span class="dim">TF32 / FP16 / INT8（芯片表档）</span></div>'"""
TEMPLATE_NEW = """        + '<div class="m" style="grid-column:1/-1">各类算力（芯片表档 / 观测加速档）'
        + '<div class="powertable">'
        + '<div class="pt-row"><span>FP32 CUDA</span><b data-k="a-fp32">--</b></div>'
        + '<div class="pt-row"><span>FP64</span><b data-k="a-fp64">--</b></div>'
        + '<div class="pt-row"><span>TF32 Tensor</span><b data-k="a-tf32">--</b></div>'
        + '<div class="pt-row"><span>FP16 Tensor</span><b data-k="a-fp16">--</b></div>'
        + '<div class="pt-row"><span>BF16 Tensor</span><b data-k="a-bf16">--</b></div>'
        + '<div class="pt-row"><span>INT8 Tensor</span><b data-k="a-int8">--</b></div>'
        + '<div class="pt-row"><span>INT4 Tensor</span><b data-k="a-int4">--</b></div>'
        + '</div></div>'"""

CALC_ANCHOR = """    if (tm && o.fp32Chip != null) { o.tf32 = o.fp32Chip * tm.tf32; o.fp16 = o.fp32Chip * tm.fp16; o.int8 = o.fp32Chip * tm.int8; }"""
CALC_NEW = """    if (tm && o.fp32Chip != null) {
      // GA100 倍率：TF32=8×、FP16/BF16=16×、INT8=32×、INT4=64×、FP64=0.5×（均为架构折算，非实测）
      o.tf32 = o.fp32Chip * tm.tf32; o.fp16 = o.fp32Chip * tm.fp16; o.int8 = o.fp32Chip * tm.int8;
      o.bf16 = o.fp16; o.int4 = o.int8 * 2; o.fp64 = o.fp32Chip * 0.5;
    }
    if (tm && o.fp32Obs != null) {
      o.tf32Obs = o.fp32Obs * tm.tf32; o.fp16Obs = o.fp32Obs * tm.fp16; o.int8Obs = o.fp32Obs * tm.int8;
      o.bf16Obs = o.fp16Obs; o.int4Obs = o.int8Obs * 2; o.fp64Obs = o.fp32Obs * 0.5;
    }"""

RENDER_ANCHOR = """      set('tensor', (c.tf32 != null) ? fmt(c.tf32, 0) + ' / ' + fmt(c.fp16, 0) + ' / ' + fmt(c.int8, 0) : '--');"""
RENDER_NEW = """      // [gpu-bench-1128] 各类算力：芯片表档 / 观测加速档（观测档 = 本会话实测到的最高 SM 频率）
      var pr = function (chip, obs, unit) {
        return (chip == null ? '--' : fmt(chip, 1) + ' ' + unit)
          + ' <small>/ ' + (obs == null ? '--' : fmt(obs, 1) + ' ' + unit) + '</small>';
      };
      set('a-fp32', pr(c.fp32Chip, c.fp32Obs, 'TF'));
      set('a-fp64', pr(c.fp64, c.fp64Obs, 'TF'));
      set('a-tf32', pr(c.tf32, c.tf32Obs, 'TF'));
      set('a-fp16', pr(c.fp16, c.fp16Obs, 'TF'));
      set('a-bf16', pr(c.bf16, c.bf16Obs, 'TF'));
      set('a-int8', pr(c.int8, c.int8Obs, 'TOPS'));
      set('a-int4', pr(c.int4, c.int4Obs, 'TOPS'));"""

INIT_ANCHOR = """  window.reloadNow = function () { tickGpu(); tickCtl(); };
  tickGpu(); tickCtl();"""
INIT_NEW = """  window.reloadNow = function () { tickGpu(); tickCtl(); tickBench(); };

  // ===== [gpu-bench-1128] 算力测试：触发 + 轮询 + 结果表 =====
  var benchTimer = null;
  function tickBench() {
    fetchJson('/v1/internal/gpu-bench?_=' + Date.now(), 8000).then(function (d) {
      safeRun(function () { renderBench(d); }, 'renderBench');
    }, function () {}).catch(function () {}).finally(function () {
      clearTimeout(benchTimer);
      benchTimer = setTimeout(tickBench, 3000);
    });
  }
  function renderBench(d) {
    var meta = document.getElementById('benchMeta');
    var btn = document.getElementById('benchBtn');
    var box = document.getElementById('benchResult');
    if (!meta || !box) return;
    if (btn) btn.disabled = !!(d && d.running);
    if (d && d.running) meta.textContent = '测试中…（GPU 被占用几秒，推理会短暂变慢）';
    else if (d && d.error) meta.textContent = '上次失败：' + d.error;
    else if (d && d.last) meta.textContent = '上次 ' + (d.last.ts || '') + ' · ' + ((d.last.cards || []).length) + ' 卡 · 矩阵 ' + (d.last.matrix || '?');
    else meta.textContent = '尚未测试';
    var last = (d && d.last) || null;
    var cards = (last && last.cards) || [];
    if (!cards.length) {
      box.innerHTML = '<div class="benchsub" style="margin-top:8px">点「开始测试」在容器内实跑 matmul（FP32/TF32/FP16/BF16/INT8 + 显存带宽），约 5~10 秒。</div>';
      return;
    }
    var theory = function (idx) {
      var g = (lastGpu && (lastGpu.gpus || [])).filter(function (x) { return x.index === idx; })[0];
      return g ? calc(g) : null;
    };
    var pct = function (v, t) { return (v != null && t) ? ' <span class="dim">(' + fmt(v / t * 100, 0) + '%)</span>' : ''; };
    var rows = cards.map(function (c) {
      var r = c.results || {};
      var th = theory(c.index) || {};
      var cell = function (k, unit, key) {
        var x = r[k];
        if (!x || x.error) return '--';
        var v = (x.tflops != null) ? x.tflops : x.tops;
        return fmt(v, 1) + ' ' + unit + pct(v, th[key]);
      };
      return '<tr><td>GPU ' + c.index + '</td><td class="dim">' + (c.matrix || last.matrix || '--') + '</td>'
        + '<td>' + cell('fp32', 'TF', 'fp32Chip') + '</td>'
        + '<td>' + cell('tf32', 'TF', 'tf32') + '</td>'
        + '<td>' + cell('fp16', 'TF', 'fp16') + '</td>'
        + '<td>' + cell('bf16', 'TF', 'bf16') + '</td>'
        + '<td>' + cell('int8', 'TOPS', 'int8') + '</td>'
        + '<td>' + (r.mem_bw && r.mem_bw.gbps ? fmt(r.mem_bw.gbps, 0) + ' GB/s' : '--') + '</td></tr>';
    }).join('');
    box.innerHTML = '<table class="benchtable"><thead><tr><th>GPU</th><th>矩阵</th><th>FP32</th><th>TF32</th><th>FP16</th><th>BF16</th><th>INT8</th><th>显存带宽</th></tr></thead><tbody>' + rows + '</tbody></table>';
  }
  window.runBench = function () {
    var btn = document.getElementById('benchBtn');
    var meta = document.getElementById('benchMeta');
    if (btn) btn.disabled = true;
    if (meta) meta.textContent = '启动中…';
    var hdr = { 'Content-Type': 'application/json' };
    try { var tk = localStorage.getItem('consoleToken'); if (tk) hdr['X-Console-Token'] = tk; } catch (e) {}
    fetch('/v1/internal/gpu-bench/run', { method: 'POST', headers: hdr, body: '{}' })
      .then(function (r) { return r.json().then(function (j) { return { status: r.status, d: j }; }); })
      .then(function (x) {
        if (x.status === 401) { alert('需要控制台管理口令：请先在管理台主页录入口令'); if (btn) btn.disabled = false; return; }
        if (meta) meta.textContent = (x.d && x.d.msg) || '已开始';
        tickBench();
      }, function (e) { if (meta) meta.textContent = '启动失败：' + e; if (btn) btn.disabled = false; });
  };

  tickGpu(); tickCtl(); tickBench();"""

FOOT_ANCHOR = """  ④ 功耗墙：限频原因位来自 clocks_event_reasons.active（0x4=SW Power Cap、0x8=HW Slowdown、0x2=Applications Clocks 锁）。抬功耗上限主要利好 prefill（算力受限段），decode 几乎不变。"""
FOOT_NEW = """  ④ 功耗墙：限频原因位来自 clocks_event_reasons.active（0x4=SW Power Cap、0x8=HW Slowdown、0x2=Applications Clocks 锁）。抬功耗上限主要利好 prefill（算力受限段），decode 几乎不变。<br>
  ⑤ <b>各类算力表</b>是架构倍率折算（GA100：TF32=8×、FP16/BF16=16×、INT8=32×、INT4=64×、FP64=0.5× FP32），不是实测；<b>实测值以「算力测试」为准</b>（容器内 torch matmul，FP32 用 CUDA Core、其余走 Tensor Core）。实测受显存剩余量影响会自动降矩阵（表里有标注），小矩阵数值偏低属正常；INT8 走 torch._int_mm，若偏低是该路径未完全走满 IMMA 而非芯片上限。"""

SUB_ANCHOR = """<div class="sub">理论峰值 = CUDA 核数 × 2 FLOP/clk × SM 频率；实时估算 = 峰值 × 频率达成率 × GPU 利用率（上限口径，见页脚警示）。数据源：/v1/internal/gpu（1s）+ gpu-ctl 降频原因（3s），本页不改后端、无需重启控制台。</div>"""
SUB_NEW = """<div class="sub">理论峰值 = CUDA 核数 × 2 FLOP/clk × SM 频率；实时估算 = 峰值 × 频率达成率 × GPU 利用率（上限口径，见页脚警示）。「各类算力」为架构倍率折算，实测值见「算力测试」。数据源：/v1/internal/gpu（1s）+ gpu-ctl 降频原因（3s）+ gpu-bench（点测试时）。</div>"""


def patch(path, pairs, dry):
    with open(path, "r", encoding="utf-8") as f:
        txt = f.read()
    if MARK in txt:
        print("[skip] %s 已含 %s" % (os.path.basename(path), MARK))
        return 0
    for name, old, new in pairs:
        n = txt.count(old)
        if n != 1:
            print("[fail] %s「%s」命中 %d 次（应为 1）——未做任何修改" % (os.path.basename(path), name, n))
            return 2
    for name, old, new in pairs:
        txt = txt.replace(old, new, 1)
    print("[ok] %s %d 处替换" % (os.path.basename(path), len(pairs)))
    if dry:
        return 0
    bak = path + ".bak-gpubench-1128"
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    rc = patch(SERVER, [
        ("gpu-bench 模块", MODULE_ANCHOR, MODULE_NEW),
        ("gpu-bench 路由", ROUTE_ANCHOR, ROUTE_NEW),
    ], args.check)
    if rc:
        return rc
    rc = patch(HTML, [
        ("CSS", CSS_ANCHOR, CSS_NEW),
        ("测试卡 HTML", CARD_ANCHOR, CARD_NEW),
        ("每卡算力表模板", TEMPLATE_ANCHOR, TEMPLATE_NEW),
        ("calc 扩展", CALC_ANCHOR, CALC_NEW),
        ("渲染扩展", RENDER_ANCHOR, RENDER_NEW),
        ("初始化 + 测试逻辑", INIT_ANCHOR, INIT_NEW),
        ("页脚口径", FOOT_ANCHOR, FOOT_NEW),
        ("顶部说明", SUB_ANCHOR, SUB_NEW),
    ], args.check)
    if rc:
        return rc
    print("[%s] 全部完成" % ("check" if args.check else "done"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
