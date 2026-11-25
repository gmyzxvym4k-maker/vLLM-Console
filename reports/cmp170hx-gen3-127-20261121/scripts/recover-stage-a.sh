#!/bin/bash
# ============================================================================
# 阶段 A：在「旧内核 / 无 nvidia」状态下把 139 内核的坏模块挪走、initramfs 重做、
#         并把开机就抢 GPU 的服务停掉。让系统能干净启动，再进入阶段 B（重编译）。
#
# 背景：2026-11-21 装在 5.15.0-139 的 nvidia.ko 带 bar1-resize-unlock 补丁，
#       在这台 4×170HX 机器上 probe 阶段报
#         nvidia 0000:0e:00.0: BAR 1: error updating (0xe800000c != 0x00000000)
#       随后 nvidia-drm Failed to allocate NvKmsKapiDevice，整机在启动/编译期 page fault 卡死。
#       故先让 139 完全不带这个模块，编译期不碰 GPU，再装新模块。
#
# 用法：sudo bash /home/ll/170hx-gen3-kit/recover-stage-a.sh
# ============================================================================
set -u
K139=5.15.0-139-generic
MODDIR=/lib/modules/$K139/updates/cmpunlocker
BACKUP=/home/ll/driver-backup-20261121/module-bar1-broken
LOG=/home/ll/170hx-gen3-kit/recover-stage-a.log

exec > >(tee -a "$LOG") 2>&1
echo "=== $(date -Is) stage A start ==="
echo "running kernel: $(uname -r)"

# 1) 挪走 139 的模块（保留备份，可回滚）
if [[ -d $MODDIR ]]; then
    mkdir -p "$BACKUP"
    mv "$MODDIR" "$BACKUP/cmpunlocker.$(date +%Y%m%d_%H%M%S)"
    echo "[1] 139 模块已移出 → $BACKUP"
else
    echo "[1] 139 模块目录不存在，跳过"
fi
depmod -a "$K139" && echo "[1b] depmod $K139 ok"

# 2) 重做 139 initramfs（把里面的 nvidia 副本一起去掉）
if update-initramfs -u -k "$K139" 2>&1 | tail -3; then
    echo "[2] initramfs $K139 重建完成"
    lsinitramfs /boot/initrd.img-$K139 2>/dev/null | grep -c "updates/cmpunlocker" | sed 's/^/[2b] initramfs 内 cmp 模块条目数: /'
fi

# 3) 停掉开机就 open GPU 的单元（禁用符号链接；D 状态进程需要重启才清）
for u in nvidia-cdi-refresh.service 170tune-bootcheck.service cmpunlocker-passthrough.service; do
    rm -f /etc/systemd/system/multi-user.target.wants/$u /etc/systemd/system/*.wants/$u 2>/dev/null
    echo "[3] $u 已取消自启"
done
# cmp-gpu-rescue 会 modprobe nvidia，阶段 A 期间也要关
rm -f /etc/systemd/system/multi-user.target.wants/cmp-gpu-rescue.service 2>/dev/null
echo "[3] cmp-gpu-rescue.service 已取消自启（验证通过后恢复）"

# 4) GRUB 菜单留 5 秒，方便下次还能选内核
if ! grep -q "^GRUB_TIMEOUT=5" /etc/default/grub; then
    cp -a /etc/default/grub /etc/default/grub.bak-20261121
    sed -i 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=5/; s/^GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=menu/' /etc/default/grub
    sed -i 's/^#\?GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=menu/' /etc/default/grub
    grep -q "^GRUB_TIMEOUT_STYLE" /etc/default/grub || echo 'GRUB_TIMEOUT_STYLE=menu' >> /etc/default/grub
    update-grub 2>&1 | tail -2
    echo "[4] GRUB 改为显示菜单 5 秒"
fi

# 5) 硬件体检：内存/机器检查异常
echo "[5] EDAC/MCE 记录（近 200 条里出现的错误）:"
(dmesg 2>/dev/null; journalctl -k -b -1 -o cat 2>/dev/null) | grep -iE "EDAC|Machine Check|mce:|Hardware Error" | tail -10 || echo "    无"
echo "[5b] 内存:"; free -g | head -2

# 6) 当前状态快照
echo "[6] 139 模块目录: $(ls $MODDIR 2>/dev/null | head -3 | tr '\n' ' ')"
echo "[6] modprobe 探测: $(modprobe -n -v nvidia 2>&1 | head -1)"
echo "[6] GPU: $(lspci -d 10de: | tr '\n' ' ')"
echo "=== $(date -Is) stage A done ==="
echo
echo "下一步：重启进入 5.15.0-139（默认项），系统将不带任何 nvidia 驱动启动。"
