#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[kpi-bar-align-1128] 仪表盘 KPI 卡：全卡进度条统一到同一条水平线。

用户需求：「仪表盘的进度条可否统一到统一水平线上，这样协调点？」
现状（截图实锤）：第一区「显存 / 内存」的条紧跟大数字（y≈205），
第二区「GPU 利用率 · CPU」的条却在「数字 + 两行副标」之后（y≈241），错开 ~22px。

做法（纯布局，零取数改动）：
  1) 第二区改 2×2 网格四行结构：数字并排 → 条并排（各占半列）→ 副标并排，
     行高/行距与第一区逐项对齐（数字 17px/1.15、条上方 4px、副标上方 2px）；
  2) 第三区「显卡功耗 · 温度」没有条，用 8px 占位（4px 间距 + 4px 条高）
     把它的副标压到同一条基线；
  3) 所有 id 原位保留，renderCpuCard / refreshDashboard 写入逻辑零改动。

幂等：重复执行不会重复插入；--check 只预演不写盘。
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TARGET = os.path.join(ROOT, "index.html")
BAK = TARGET + ".bak-kpibar-1128"

MARK = "[kpi-bar-align-1128]"

CSS_ANCHOR = "        .kpi-sec .kpi-sub { font-size: 12px; }\n"
CSS_NEW = CSS_ANCHOR + """        /* ===== [kpi-bar-align-1128] 全卡进度条统一到同一条水平线 =====
           问题（用户截图实锤）：第一区「显存 / 内存」的条紧跟大数字（y≈205），
           第二区「GPU 利用率 · CPU」的条却在「数字 + 两行副标」之后（y≈241）——两条水平线错开 ~22px，
           整张卡看着不齐。做法：把第二区改成与第一区同构的四行网格
           ① label ② 大数字 ③ 进度条 ④ 副标，
           两条条由上下摞改为并排（各占半列、与上方 GPU / CPU 两个数字左右对齐），
           行高/行距与第一区逐项对齐（数字行 17px/1.15、条上方 4px、副标上方 2px）。
           第三区「显卡功耗 · 温度」没有条，用同样的 8px 竖向占位把副标压到同一条基线，
           否则它的副标会比别的区高出一行条的高度（12px），整卡还是看着不齐。
           纯布局改动：所有 id 一个没动（gpuUtil / cpuUtil / gpuUtilBar / cpuUtilBar / cpuUtilSub 原位保留），
           renderCpuCard / refreshDashboard 的写入逻辑与取数轮询零改动。 */
        .kpi-util-grid {
            display: grid;
            grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
            column-gap: 10px;
            align-items: stretch;
        }
        /* 条与副标的上下间距跟第一区（.kpi-subsec 里的 .progress.mt-2 + .kpi-sub）逐像素对齐：
           条上方 4px（= #tab-dashboard .mt-2 的紧凑值）、副标上方 2px（= .kpi-sub 缺省）。
           副标 nowrap + 省略号：CPU 那条是「31 核 · 整机平均」，半列宽下必须单行，
           折行会把整区撑高、重新破坏条的水平线（全文挂在 title 里）。 */
        .kpi-util-grid > .progress { margin-top: 4px; }
        .kpi-util-grid > .kpi-sub {
            margin-top: 2px; min-width: 0;
            white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
        }
        /* 第三区没有条：8px 占位（4px 间距 + 4px 条高）让副标落到与其它区同一条基线。 */
        .kpi-tri-vals .kpi-sub { margin-top: 10px; }
"""

HTML_OLD = """                    <div class="kpi-sec" id="dashKpiUtil" title="GPU 利用率（nvidia-smi）+ 处理器 CPU 整机利用率（/proc/stat 采样，全部核心平均）">
                        <div class="kpi-label">GPU 利用率 · CPU</div>
                        <div style="display:flex;gap:14px;align-items:baseline">
                            <div>
                                <div class="kpi-value" id="gpuUtil" style="color:var(--green)">--</div>
                                <div class="kpi-sub">GPU</div>
                            </div>
                            <div>
                                <div class="kpi-value" id="cpuUtil" style="color:var(--blue)">--</div>
                                <div class="kpi-sub" id="cpuUtilSub">CPU</div>
                            </div>
                        </div>
                        <div id="utilBars" style="display:flex;flex-direction:column;gap:4px;margin-top:6px">
                            <div class="progress" style="height:4px"><div class="progress-bar" id="gpuUtilBar" style="width:0%;background:var(--green)"></div></div>
                            <div class="progress" style="height:4px"><div class="progress-bar" id="cpuUtilBar" style="width:0%;background:var(--blue)"></div></div>
                        </div>
                    </div>
"""

HTML_NEW = """                    <!-- [kpi-bar-align-1128] 与左侧「显存 / 内存」同构的四行：label / 大数字 / 进度条 / 副标。
                         原来是「数字 → 两行副标 → 两条上下摞的条」，条比显存条低约 22px（截图实锤）。
                         现改 2×2 网格：数字并排、条并排（各占半宽、与上方数字左右对齐）、副标并排，
                         四条基线与第一区逐行重合 —— 全卡所有进度条落在同一条水平线上。
                         id 全部原位保留（utilBars 容器 / gpuUtil / cpuUtil / gpuUtilBar / cpuUtilBar / cpuUtilSub），
                         renderCpuCard 与 refreshDashboard 的写入逻辑零改动。 -->
                    <div class="kpi-sec" id="dashKpiUtil" title="GPU 利用率（nvidia-smi）+ 处理器 CPU 整机利用率（/proc/stat 采样，全部核心平均）">
                        <div class="kpi-label">GPU 利用率 · CPU</div>
                        <div class="kpi-util-grid" id="utilBars">
                            <div class="kpi-value" id="gpuUtil" style="color:var(--green)">--</div>
                            <div class="kpi-value" id="cpuUtil" style="color:var(--blue)">--</div>
                            <div class="progress"><div class="progress-bar" id="gpuUtilBar" style="width:0%;background:var(--green)"></div></div>
                            <div class="progress"><div class="progress-bar" id="cpuUtilBar" style="width:0%;background:var(--blue)"></div></div>
                            <div class="kpi-sub">GPU</div>
                            <div class="kpi-sub" id="cpuUtilSub" title="CPU 利用率口径：/proc/stat 采样、全部核心平均">CPU</div>
                        </div>
                    </div>
"""

VER_OLD = "const PAGE_VERSION = '20261122-r73'; // r73 = 内存两行位置对调[mem-swap-1122]"
VER_NEW = (
    "const PAGE_VERSION = '20261128-r74'; "
    "// r74 = 卡片内所有进度条统一到同一条水平线[kpi-bar-align-1128]"
    "（需求=「仪表盘的进度条可否统一到统一水平线上，这样协调点」）。"
    "问题：第一区「显存/内存」的条紧跟大数字（y≈205），第二区「GPU 利用率·CPU」的条却在「数字 + 两行副标」之后（y≈241），差约 22px。"
    "改法：第二区改 2×2 网格四行结构（数字并排 → 条并排各占半列、与上方数字左右对齐 → 副标并排），"
    "行高/行距与第一区逐项对齐（数字 17px/1.15、条上方 4px、副标上方 2px）；"
    "第三区「显卡功耗·温度」没有条，用 8px 占位（4px 间距 + 4px 条高）把它的副标也压到同一条基线。"
    "所有 id 原位保留（utilBars 容器仍在、gpuUtil/cpuUtil/gpuUtilBar/cpuUtilBar/cpuUtilSub 不动），"
    "renderCpuCard 与 refreshDashboard 的写入逻辑、取数/轮询零改动；窄屏（<1024px 堆叠、1024–1199px 2×2）结构不变。"
    " // r73 = 内存两行位置对调[mem-swap-1122]"
)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只预演，不写盘")
    args = ap.parse_args()

    with open(TARGET, "r", encoding="utf-8") as f:
        html = f.read()

    if MARK in html:
        print("[skip] 文件里已存在 %s，无需重复应用" % MARK)
        return 0

    for name, old in (("CSS 锚点", CSS_ANCHOR), ("HTML 块", HTML_OLD), ("版本戳", VER_OLD)):
        n = html.count(old)
        if n != 1:
            print("[fail] %s 命中 %d 次（应为 1 次）——文件结构与脚本假设不符，未做任何修改" % (name, n))
            return 2

    new_html = html.replace(CSS_ANCHOR, CSS_NEW, 1)
    new_html = new_html.replace(HTML_OLD, HTML_NEW, 1)
    new_html = new_html.replace(VER_OLD, VER_NEW, 1)

    # 自检：关键 id 一个都不能丢
    for _id in ("gpuUtil", "cpuUtil", "gpuUtilBar", "cpuUtilBar", "cpuUtilSub", "utilBars"):
        if html.count('id="%s"' % _id) != new_html.count('id="%s"' % _id):
            print("[fail] id=%s 数量发生变化，未做任何修改" % _id)
            return 3

    print("[ok] 三处替换均命中：CSS +%.0f 字节、HTML 区段改写、版本戳 r73→r74" % (len(CSS_NEW) - len(CSS_ANCHOR)))
    if args.check:
        print("[check] 预演完成，未写盘")
        return 0

    if not os.path.exists(BAK):
        shutil.copy2(TARGET, BAK)
        print("[bak] 已备份 -> %s" % os.path.basename(BAK))
    else:
        print("[bak] 备份已存在，保留原备份 -> %s" % os.path.basename(BAK))

    with open(TARGET, "w", encoding="utf-8") as f:
        f.write(new_html)
    print("[done] 已写入 %s（%d -> %d 字节）" % (TARGET, len(html.encode("utf-8")), len(new_html.encode("utf-8"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
