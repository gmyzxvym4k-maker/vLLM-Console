#!/usr/bin/env python3
"""gen3post/apply_geom64.py - 把 8GB SKU 分支的显存几何从 80 GiB 拉回 64 GiB。

背景：bring-up 0002 补丁把显存几何改成**运行期按 device-id 选择**的硬编码常量
（kernel_gsp.c 里 `cfg1Value = ...; lmrValue = ...;` 与 `targetFbBytes = (devId==8GB) ? ...ULL`），
8gb SKU 被固化到 80 GiB（fb_bytes=0x1400000000 / lmr=0x28B）。

192.168.1.127 的四张卡熔丝只放开 16/24 FBPA（=64 GiB，见 tools/cmp170hx/README.md 实测），
写 80 GiB 几何只会让 GSP 起不来或显存口径对不上；官方 cmpunlocker-0.5 在本机认证的
64 GiB 组合是 CFG1=0x02779000 / LMR=0x0000020B / fb=0x1000000000。本脚本就做这一件事。

由 build.sh 在 apply_capforce 之后调用；幂等（已改过则跳过）。
"""
import re
import sys

P = sys.argv[1]
s = open(P, encoding="utf-8", errors="surrogateescape").read()

LMR_64 = "0x0000020B"
FB_64 = "0x0000001000000000"

if "CMP 170HX geometry: 64 GiB" in s:
    print("apply_geom64: already applied, skipping")
    sys.exit(0)

if "SEC2_POSTBL_TIMING_CMP_170HX_8GB_PCI_DEVICE_ID" not in s:
    print("apply_geom64: not a runtime-geometry source, leaving untouched")
    sys.exit(0)

# 1) lmrValue：第一处赋值就是 8GB 分支（源码里 8GB 分支在前）
s, n1 = re.subn(r"(lmrValue\s*=\s*)0x[0-9A-Fa-f]+(U;)", r"\g<1>" + LMR_64 + r"\g<2>", s, count=1)

# 2) targetFbBytes：把 8GB 三元分支的 ? 常量换掉（第一处三元）
s, n2 = re.subn(r"(\?\s*)0x[0-9A-Fa-f]+(ULL)", r"\g<1>" + FB_64 + r"\g<2>", s, count=1)

if n1 != 1 or n2 != 1:
    print(f"apply_geom64: anchor mismatch (lmr={n1} fb={n2})")
    sys.exit(1)

# 打一个可检索的标记，供幂等判断与 dmesg 之外的构建日志确认
s = s.replace(
    "            NvU32 devId = pGpu->idInfo.PCIDeviceID >> 16;\n            NvU32 cfg1Value;",
    "            /* CMP 170HX geometry: 64 GiB (16/24 FBPA fuses; see apply_geom64.py) */\n"
    "            NvU32 devId = pGpu->idInfo.PCIDeviceID >> 16;\n            NvU32 cfg1Value;",
    1,
)

open(P, "w", encoding="utf-8", errors="surrogateescape").write(s)
print(f"apply_geom64: 8gb SKU geometry -> 64 GiB (lmr={LMR_64}U fb={FB_64}ULL)")
sys.exit(0)
