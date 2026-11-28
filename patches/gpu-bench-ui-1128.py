#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[gpu-bench-ui-1128] 「卡算力」页 UI 优化（纯前端，改 compute.html）。

问题（截图实锤）：
  · 每卡「各类算力」是 7 行 flex 两端对齐（label 左、值右），中间大片空白，读数要横跨整张卡；
  · 7 种类型混在一起，CUDA Core 与 Tensor Core 没有分组；
  · 算力测试表没有整机合计、表头不带单位，数字列宽不齐。

改法：
  1) 「各类算力」改三列网格表（类型 / 芯片表档 / 观测加速档），右列数字对齐，加 CUDA / Tensor 分组小标题；
  2) 算力测试表：表头带单位、数值纯数字（更齐）、加「整机合计」行 + 隔行底色；
  3) KPI 增加「上次实测合计 FP32（N 卡）」，让理论 101.5 TF 与实测合计一眼可比。

幂等：已含 [gpu-bench-ui-1128] 即跳过；--check 只预演。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HTML = os.path.join(ROOT, "compute.html")
MARK = "[gpu-bench-ui-1128]"

CSS_OLD = """.powertable{margin-top:6px;border-top:1px solid var(--panel2);padding-top:6px}
.pt-row{display:flex;justify-content:space-between;font-size:12px;color:var(--tx3);padding:2px 0}
.pt-row b{display:inline;color:var(--tx);font-variant-numeric:tabular-nums}
.pt-row b small{color:var(--tx3);font-weight:400}"""
CSS_NEW = """/* [gpu-bench-ui-1128] 各类算力：三列网格表（类型 / 芯片表档 / 观测加速档），CUDA / Tensor 分组 */
.pt{margin-top:6px;border-top:1px solid var(--panel2);padding-top:6px}
.pt-h,.pt-r{display:grid;grid-template-columns:minmax(90px,1fr) 104px 104px;gap:6px;align-items:baseline}
.pt-h{color:var(--tx3);font-size:11px;padding-bottom:4px;border-bottom:1px solid var(--panel2)}
.pt-h span:not(:first-child),.pt-r b{text-align:right}
.pt-g{color:var(--tx3);font-size:10px;letter-spacing:1.2px;margin:8px 0 2px;text-transform:uppercase}
.pt-r{padding:1.5px 0}
.pt-r span{color:var(--tx2);font-size:12px}
.pt-r b{color:var(--tx);font-weight:700;font-variant-numeric:tabular-nums;font-size:12.5px}
.pt-r b.dim{color:var(--tx3);font-weight:400}
/* 算力测试表：隔行底色 + 合计行加粗 */
.benchtable tbody tr:nth-child(even){background:rgba(128,128,128,.045)}
.benchtable tfoot td{padding:8px 6px;border-top:2px solid var(--bd);font-weight:700}
.benchtable thead th small{font-weight:400;color:var(--tx3)}"""

TEMPLATE_OLD = """        + '<div class="m" style="grid-column:1/-1">各类算力（芯片表档 / 观测加速档）'
        + '<div class="powertable">'
        + '<div class="pt-row"><span>FP32 CUDA</span><b data-k="a-fp32">--</b></div>'
        + '<div class="pt-row"><span>FP64</span><b data-k="a-fp64">--</b></div>'
        + '<div class="pt-row"><span>TF32 Tensor</span><b data-k="a-tf32">--</b></div>'
        + '<div class="pt-row"><span>FP16 Tensor</span><b data-k="a-fp16">--</b></div>'
        + '<div class="pt-row"><span>BF16 Tensor</span><b data-k="a-bf16">--</b></div>'
        + '<div class="pt-row"><span>INT8 Tensor</span><b data-k="a-int8">--</b></div>'
        + '<div class="pt-row"><span>INT4 Tensor</span><b data-k="a-int4">--</b></div>'
        + '</div></div>'"""
TEMPLATE_NEW = """        + '<div class="m" style="grid-column:1/-1">各类算力 <span class="dim">（架构折算，实测见「算力测试」）</span>'
        + '<div class="pt">'
        + '<div class="pt-h"><span>类型</span><span>芯片表档</span><span>观测加速档</span></div>'
        + '<div class="pt-g">CUDA Core</div>'
        + '<div class="pt-r"><span>FP32</span><b data-k="a-fp32">--</b><b class="dim" data-k="a-fp32o">--</b></div>'
        + '<div class="pt-r"><span>FP64</span><b data-k="a-fp64">--</b><b class="dim" data-k="a-fp64o">--</b></div>'
        + '<div class="pt-g">Tensor Core</div>'
        + '<div class="pt-r"><span>TF32</span><b data-k="a-tf32">--</b><b class="dim" data-k="a-tf32o">--</b></div>'
        + '<div class="pt-r"><span>FP16</span><b data-k="a-fp16">--</b><b class="dim" data-k="a-fp16o">--</b></div>'
        + '<div class="pt-r"><span>BF16</span><b data-k="a-bf16">--</b><b class="dim" data-k="a-bf16o">--</b></div>'
        + '<div class="pt-r"><span>INT8</span><b data-k="a-int8">--</b><b class="dim" data-k="a-int8o">--</b></div>'
        + '<div class="pt-r"><span>INT4</span><b data-k="a-int4">--</b><b class="dim" data-k="a-int4o">--</b></div>'
        + '</div></div>'"""

RENDER_OLD = """      // [gpu-bench-1128] 各类算力：芯片表档 / 观测加速档（观测档 = 本会话实测到的最高 SM 频率）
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
RENDER_NEW = """      // [gpu-bench-ui-1128] 各类算力：三列网格（类型 / 芯片表档 / 观测加速档），单位随值
      var tf = function (v) { return v == null ? '--' : fmt(v, 1) + ' TF'; };
      var tops = function (v) { return v == null ? '--' : fmt(v, 1) + ' TOPS'; };
      set('a-fp32', tf(c.fp32Chip)); set('a-fp32o', tf(c.fp32Obs));
      set('a-fp64', tf(c.fp64)); set('a-fp64o', tf(c.fp64Obs));
      set('a-tf32', tf(c.tf32)); set('a-tf32o', tf(c.tf32Obs));
      set('a-fp16', tf(c.fp16)); set('a-fp16o', tf(c.fp16Obs));
      set('a-bf16', tf(c.bf16)); set('a-bf16o', tf(c.bf16Obs));
      set('a-int8', tops(c.int8)); set('a-int8o', tops(c.int8Obs));
      set('a-int4', tops(c.int4)); set('a-int4o', tops(c.int4Obs));"""

# 算力测试表：表头带单位 + 合计行
BENCH_TABLE_OLD = """    box.innerHTML = '<table class="benchtable"><thead><tr><th>GPU</th><th>矩阵</th><th>FP32</th><th>TF32</th><th>FP16</th><th>BF16</th><th>INT8</th><th>显存带宽</th></tr></thead><tbody>' + rows + '</tbody></table>';"""
BENCH_TABLE_NEW = """    // [gpu-bench-ui-1128] 表头带单位、数值纯数字、加整机合计行（4 卡求和）
    var sum = { fp32: 0, tf32: 0, fp16: 0, bf16: 0, int8: 0, bw: 0, n: 0 };
    cards.forEach(function (c) {
      var r = c.results || {};
      ['fp32', 'tf32', 'fp16', 'bf16'].forEach(function (k) {
        if (r[k] && r[k].tflops != null) { sum[k] += r[k].tflops; sum.n++; }
      });
      if (r.int8 && r.int8.tops != null) sum.int8 += r.int8.tops;
      if (r.mem_bw && r.mem_bw.gbps != null) sum.bw += r.mem_bw.gbps;
    });
    var sumRow = '<tr><td>整机合计</td><td class="dim">' + cards.length + ' 卡</td>'
      + '<td>' + fmt(sum.fp32, 1) + '</td><td>' + fmt(sum.tf32, 1) + '</td>'
      + '<td>' + fmt(sum.fp16, 1) + '</td><td>' + fmt(sum.bf16, 1) + '</td>'
      + '<td>' + fmt(sum.int8, 1) + '</td><td>' + fmt(sum.bw, 0) + '</td></tr>';
    box.innerHTML = '<table class="benchtable"><thead><tr><th>GPU</th><th>矩阵</th>'
      + '<th>FP32 <small>TF</small></th><th>TF32 <small>TF</small></th><th>FP16 <small>TF</small></th>'
      + '<th>BF16 <small>TF</small></th><th>INT8 <small>TOPS</small></th><th>显存带宽 <small>GB/s</small></th>'
      + '</tr></thead><tbody>' + rows + '</tbody><tfoot>' + sumRow + '</tfoot></table>';"""

# 行内数值去掉单位（表头已有）
BENCH_CELL_OLD = """        return fmt(v, 1) + ' ' + unit + pct(v, th[key]);"""
BENCH_CELL_NEW = """        return fmt(v, 1) + pct(v, th[key]);"""

# KPI：增加「上次实测合计 FP32」
KPI_OLD = """      { v: String(gpus.length), k: 'GPU 数量' }"""
KPI_NEW = """      { v: String(gpus.length), k: 'GPU 数量' },
      { v: benchSum ? fmt(benchSum.fp32, 1) + ' TF' : '--', k: '上次实测合计 FP32（' + (benchSum ? benchSum.n : 0) + ' 卡）' }"""

KPI_FN_OLD = """    document.getElementById('kpis').innerHTML = k.map(function (x) {
      return '<div class="kpi"><div class="v">' + esc(x.v) + '</div><div class="k">' + esc(x.k) + '</div></div>';
    }).join('');"""
KPI_FN_NEW = """    document.getElementById('kpis').innerHTML = k.map(function (x) {
      return '<div class="kpi"><div class="v">' + esc(x.v) + '</div><div class="k">' + esc(x.k) + '</div></div>';
    }).join('');
  }
  // [gpu-bench-ui-1128] 上次实测各精度合计（给 KPI 用；没有测试结果时返回 null）
  function benchTotals() {
    var l = (lastBench && lastBench.last) || null;
    if (!l || !(l.cards || []).length) return null;
    var s = { fp32: 0, fp16: 0, int8: 0, bw: 0, n: 0 };
    l.cards.forEach(function (c) {
      var r = c.results || {};
      if (r.fp32 && r.fp32.tflops != null) { s.fp32 += r.fp32.tflops; s.n++; }
      if (r.fp16 && r.fp16.tflops != null) s.fp16 += r.fp16.tflops;
      if (r.int8 && r.int8.tops != null) s.int8 += r.int8.tops;
      if (r.mem_bw && r.mem_bw.gbps != null) s.bw += r.mem_bw.gbps;
    });
    return s.n ? s : null;"""

KPI_USE_OLD = """    var k = [
      { v: any ? fmt(sumChip, 1) + ' TF' : '--', k: '整机理论峰值 FP32（Σ·芯片表档）' },"""
KPI_USE_NEW = """    var benchSum = benchTotals();
    var k = [
      { v: any ? fmt(sumChip, 1) + ' TF' : '--', k: '整机理论峰值 FP32（Σ·芯片表档）' },"""

STATE_OLD = """  var lastGpu = null, lastCtl = null, gpuErr = null, ctlErr = null;"""
STATE_NEW = """  var lastGpu = null, lastCtl = null, lastBench = null, gpuErr = null, ctlErr = null;"""

TICK_OLD = """    fetchJson('/v1/internal/gpu-bench?_=' + Date.now(), 8000).then(function (d) {
      safeRun(function () { renderBench(d); }, 'renderBench');"""
TICK_NEW = """    fetchJson('/v1/internal/gpu-bench?_=' + Date.now(), 8000).then(function (d) {
      if (d) { lastBench = d; safeRun(function () { if (lastGpu) renderKpis(); }, 'kpis-bench'); }
      safeRun(function () { renderBench(d); }, 'renderBench');"""

PAIRS = [
    ("CSS 三列算力表", CSS_OLD, CSS_NEW),
    ("卡片算力表模板", TEMPLATE_OLD, TEMPLATE_NEW),
    ("渲染拆两列", RENDER_OLD, RENDER_NEW),
    ("测试表头/合计", BENCH_TABLE_OLD, BENCH_TABLE_NEW),
    ("测试单元格去单位", BENCH_CELL_OLD, BENCH_CELL_NEW),
    ("KPI 加实测合计项", KPI_OLD, KPI_NEW),
    ("KPI 函数加 benchTotals", KPI_FN_OLD, KPI_FN_NEW),
    ("KPI 计算前取 benchSum", KPI_USE_OLD, KPI_USE_NEW),
    ("lastBench 状态", STATE_OLD, STATE_NEW),
    ("tickBench 刷新 KPI", TICK_OLD, TICK_NEW),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    with open(HTML, "r", encoding="utf-8") as f:
        txt = f.read()
    if MARK in txt:
        print("[skip] 已含 %s" % MARK)
        return 0
    for name, old, new in PAIRS:
        n = txt.count(old)
        if n != 1:
            print("[fail] 「%s」命中 %d 次（应为 1）——未做任何修改" % (name, n))
            return 2
    for name, old, new in PAIRS:
        txt = txt.replace(old, new, 1)
    print("[ok] compute.html %d 处替换" % len(PAIRS))
    if args.check:
        print("[check] 预演完成，未写盘")
        return 0
    bak = HTML + ".bak-gpubenchui-1128"
    if not os.path.exists(bak):
        shutil.copy2(HTML, bak)
        print("[bak] compute.html -> %s" % os.path.basename(bak))
    with open(HTML, "w", encoding="utf-8") as f:
        f.write(txt)
    print("[done] compute.html 已写入")
    return 0


if __name__ == "__main__":
    sys.exit(main())
