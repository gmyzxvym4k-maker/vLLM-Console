#!/bin/bash
# ============================================================================
# CMP 170HX 单设备复位（FLR）：把处于半初始化/卡死状态的 GPU 拉回干净态，
# 避免只能靠物理断电冷启。192.168.1.127 的 reset_method = "flr bus"。
#
#   对每张卡：nvidia unbind → echo 1 > .../reset（走 FLR）→ 重新 bind
#   前提：不要有任何进程已 open /dev/nvidiaN（否则 unbind 会阻塞）
#   用法：sudo bash flr-gpus.sh [--check]   （--check 只看状态，不复位）
# ============================================================================
set -u

BDFS="0000:07:00.0 0000:0a:00.0 0000:0e:00.0 0000:0f:00.0"
DRV=/sys/bus/pci/drivers/nvidia
MODE="${1:-reset}"

for bdf in $BDFS; do
    d=/sys/bus/pci/devices/$bdf
    [[ -d $d ]] || { echo "$bdf: 不在总线上，跳过"; continue; }
    cur=$(basename "$(readlink -f "$d/driver" 2>/dev/null)" 2>/dev/null)
    printf '%-14s drv=%-10s id=%s:%s reset_method=%s\n' \
        "$bdf" "${cur:-none}" "$(cat "$d/vendor" 2>/dev/null)" \
        "$(cat "$d/device" 2>/dev/null)" "$(cat "$d/reset_method" 2>/dev/null)"
done

[[ "$MODE" == "--check" ]] && exit 0

echo "=== 检查是否有进程持有 /dev/nvidia* ==="
holders=$(ls -l /proc/*/fd 2>/dev/null | grep -c '/dev/nvidia')
if (( holders > 0 )); then
    echo "有 $holders 个 fd 持有设备（D 状态进程需重启才能清），先退出"
    exit 1
fi

for bdf in $BDFS; do
    d=/sys/bus/pci/devices/$bdf
    [[ -d $d ]] || continue
    cur=$(basename "$(readlink -f "$d/driver" 2>/dev/null)" 2>/dev/null)

    if [[ "$cur" == "nvidia" ]]; then
        echo "$bdf: unbind nvidia"
        echo "$bdf" > "$DRV/unbind" || { echo "  unbind 失败"; continue; }
    fi

    echo "$bdf: FLR reset"
    if echo 1 > "$d/reset" 2>/dev/null; then
        echo "  reset ok"
    else
        echo "  reset 失败（可能不支持 FLR）"
    fi
    sleep 1

    if [[ -d $DRV ]]; then
        echo "$bdf: bind nvidia"
        echo "$bdf" > "$DRV/bind" || echo "  bind 失败"
    fi
done

echo "=== 复位后状态 ==="
for bdf in $BDFS; do
    d=/sys/bus/pci/devices/$bdf
    printf '%-14s drv=%s link=%s\n' "$bdf" \
        "$(basename "$(readlink -f "$d/driver" 2>/dev/null)" 2>/dev/null)" \
        "$(cat "$d/current_link_speed" 2>/dev/null)"
done
