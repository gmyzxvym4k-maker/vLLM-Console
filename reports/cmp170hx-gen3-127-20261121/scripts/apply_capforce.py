#!/usr/bin/env python3
"""gen3post/apply_capforce.py - inject the CmpGen3Cap force block into kernel_gsp.c.
Called from build.sh right after the other gen3post rewriters (same pattern)."""
import sys

P = sys.argv[1]
s = open(P, encoding="utf-8", errors="surrogateescape").read()

if "CMP Gen3 cap-force" in s:
    print("apply_capforce: already present, skipping")
    sys.exit(0)

anchor = "            PCIE_LINK_CAP, pKernelBif->pcieConfigReg.linkCap);"
if anchor not in s:
    print("apply_capforce: anchor not found")
    sys.exit(1)

BLOCK = (
    "\n"
    "        /* CMP Gen3 cap-force (CmpGen3Cap=1): raise the Max Link Speed nibble\n"
    "         * (bits 3:0) of the linkCap shipped to GSP-RM to 3 (Gen3 8 GT/s).\n"
    "         * CAPABILITY-ONLY: no link training, no PHY touch, cold-boot safe. */\n"
    "        {\n"
    "            NvU32 cmpGen3Cap = 0;\n"
    "            (void)osReadRegistryDword(pGpu, \"CmpGen3Cap\", &cmpGen3Cap);\n"
    "            if (cmpGen3Cap == 1 &&\n"
    "                ((pGpu->idInfo.PCIDeviceID >> 16) == 0x20C2 ||\n"
    "                 (pGpu->idInfo.PCIDeviceID >> 16) == 0x2082))\n"
    "            {\n"
    "                NvU32 lcDbg = pKernelBif->pcieConfigReg.linkCap;\n"
    "                pKernelBif->pcieConfigReg.linkCap = (lcDbg & ~0xFU) | 3U;\n"
    "                NV_PRINTF(LEVEL_ERROR,\n"
    "                          \"SEC2_DEBUG: CMP Gen3 capforce linkCap 0x%08x -> 0x%08x (MaxSpeed=3)\\n\",\n"
    "                          lcDbg, pKernelBif->pcieConfigReg.linkCap);\n"
    "            }\n"
    "        }\n"
)

s = s.replace(anchor, anchor + BLOCK, 1)
open(P, "w", encoding="utf-8", errors="surrogateescape").write(s)
print("apply_capforce: injected CmpGen3Cap block")
sys.exit(0)
