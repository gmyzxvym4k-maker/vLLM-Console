#!/bin/bash
# ============================================================================
# CMP 170HX Gen3 驱动重建（192.168.1.127，4× 8GB-SKU @ 07/0a/0e/0f）
#   基线：kit 里的官方 cmpunlocker-0.5（f15628b）→ 5 个 bring-up 补丁
#        → gen3post/apply_capforce.py（根因修复）→ 615.71.09 内核源码
#   差异点（相对 kit 的 112 单卡参考机）：
#     8gb/mixed profile 的几何改回 64 GiB（本机熔丝 16/24 FBPA，跑不到 80 GiB）：
#       unlocked_mib 65536 / lmr 0x0000020B / fb_bytes 0x1000000000 / label 64GB
#   用法：sudo env CMPUNLOCKER_DRIVER_VERSION=615.71.09 CMPUNLOCKER_CARD_PROFILE=8gb \
#              bash /home/ll/170hx-gen3-kit/build-gen3.sh
# ============================================================================
set -euo pipefail

KIT=/home/ll/170hx-gen3-kit
WS=/home/ll/170hx-gen3
CU=$WS/cu05
BRINGUP=$WS/cmp170hx-gen4-bringup-20261118
VER=${CMPUNLOCKER_DRIVER_VERSION:-615.71.09}
PROFILE=${CMPUNLOCKER_CARD_PROFILE:-8gb}

log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

mkdir -p "$WS"
cd "$WS"

# ---------------------------------------------------------------- 1) 补丁包
if [[ ! -d "$BRINGUP" ]]; then
    tar xzf "$KIT/files/cmp170hx-gen4-bringup-20261118.tar.gz" -C "$WS"
fi
ls -1 "$BRINGUP"/driver/patches/*.patch | sed 's/^/    /'

# ---------------------------------------------------------------- 2) 基线树
rm -rf "$WS/cu05src" "$CU"
unzip -q "$KIT/files/cmpunlocker-0.5.zip" -d "$WS/cu05src"
cp -r "$WS/cu05src/cmpunlocker-0.5" "$CU"
cd "$CU"
git init -q
git config user.email "link@local"
git config user.name "link"
git add -A
git commit -qm "cmpunlocker-0.5 official"

# ---------------------------------------------------------------- 3) git am
git am --keep-cr "$BRINGUP"/driver/patches/*.patch
log "patches: $(git log --oneline | head -6 | tr '\n' '|')"

# --------------------------------------------- 3a) 允许指定目标内核（旧内核下也能编 139）
python3 - "$CU/driver/build.sh" <<'PY2'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
old = 'KVER="$(uname -r)"'
new = 'KVER="${CMPUNLOCKER_KVER:-$(uname -r)}"'
if new in s:
    print("build.sh: KVER 已支持覆盖")
elif old in s:
    open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
    print("build.sh: KVER 改为 \${CMPUNLOCKER_KVER:-$(uname -r)}")
else:
    raise SystemExit("build.sh: KVER 行未找到")
PY2

# ------------------------------------------------------- 4) bar1-resize 摘掉
# 192.168.1.127 实测：bar1-resize-unlock.patch 让内核在 probe 时打印
#   nvidia 0000:07:00.0: BAR 1: error updating (0xf800000c != 0x00000000)
# 之后 dmesg 里 PLM/FBPA 读取全变 0xffffffff、Booter 失败 0x29，GSP 起不来。
# 本机 BAR0 已经够大（16MB，0x9a0148 在窗口内），不需要 bar1 重设；摘掉它。
python3 - "$CU/driver/build.sh" "$CU/common/constants.yaml" <<'PY'
import re, sys
bsh, consts = sys.argv[1], sys.argv[2]

s = open(bsh, encoding="utf-8").read()
s2 = re.sub(r"^\s*bar1-resize-unlock\.patch\s*\n", "", s, flags=re.M)
assert s2 != s or "bar1-resize-unlock.patch" not in s, "bar1 补丁行未找到"
open(bsh, "w", encoding="utf-8").write(s2)
print("build.sh: bar1-resize-unlock.patch 已从 PATCH_ORDER 摘除")

c = open(consts, encoding="utf-8").read()
c2 = re.sub(r"\n  bar1_resize:\n    patch: bar1-resize-unlock\.patch\n    registers: \{\}\n", "\n", c)
assert c2 != c, "constants.yaml 里 bar1_resize 块未找到"
open(consts, "w", encoding="utf-8").write(c2)
print("constants.yaml: bar1_resize 解锁项已移除")
PY

# ------------------------------------------------------- 5) 几何改回 64 GiB
python3 - "$CU/common/constants.yaml" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
a = ('    unlocked_mib: 81920\n    cfg1: "0x02779000"\n    lmr: "0x0000028B"\n'
     '    fb_bytes: "0x0000001400000000"\n')
b = ('    unlocked_mib: 65536\n    cfg1: "0x02779000"\n    lmr: "0x0000020B"\n'
     '    fb_bytes: "0x0000001000000000"\n')
n = s.count(a)
assert n == 2, f"expected 2 profile blocks with 80GB geometry, found {n}"
s = s.replace(a, b).replace('label: "80GB"', 'label: "64GB"')
open(p, "w", encoding="utf-8").write(s)
print("constants: 8gb/mixed -> 64 GiB geometry (cfg1=0x02779000 lmr=0x0000020B fb=0x1000000000)")
PY

# --------------------------------------------------- 5) 注入器挂接（capforce + 64GiB 几何）
cp "$KIT/files/apply_capforce.py" driver/gen3post/apply_capforce.py
cp "$KIT/files/apply_geom64.py"  driver/gen3post/apply_geom64.py
chmod +x driver/gen3post/apply_capforce.py driver/gen3post/apply_geom64.py
python3 - "$CU/driver/build.sh" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
anchor = ('python3 "${SCRIPT_DIR}/gen3post/apply_nvlink.py" \\\n'
          '        "${SRC_DIR}/src/nvidia/src/kernel/gpu/nvlink/kernel_nvlinkstate.c" || die "nvlink patch failed"')
call = ('\n    python3 "${SCRIPT_DIR}/gen3post/apply_capforce.py" \\\n'
        '        "${SRC_DIR}/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c" || die "capforce patch failed"')
geo = ('\n    python3 "${SCRIPT_DIR}/gen3post/apply_geom64.py" \\\n'
       '        "${SRC_DIR}/src/nvidia/src/kernel/gpu/gsp/kernel_gsp.c" || die "geometry 64GiB patch failed"')
assert anchor in s, "apply_nvlink anchor not found in build.sh"
assert "apply_capforce" not in s and "apply_geom64" not in s, "tree is not pristine"
open(p, "w", encoding="utf-8").write(s.replace(anchor, anchor + call + geo, 1))
print("build.sh: capforce + geom64 hooks inserted")
PY
grep -n "apply_capforce\|apply_geom64" driver/build.sh

# --------------------------------------------------------- 6) 预置内核源码
mkdir -p driver/.build
cp -f "$KIT/open-gpu-kernel-modules-615.71.09.tar.gz" driver/.build/
ls -la driver/.build/

# ------------------------------------------------------------------ 7) 编译
log "build start: VER=$VER PROFILE=$PROFILE KVER=$(uname -r)"
env CMPUNLOCKER_DRIVER_VERSION="$VER" CMPUNLOCKER_CARD_PROFILE="$PROFILE" NO_COLOR=1 \
    bash driver/build.sh
log "build done"
