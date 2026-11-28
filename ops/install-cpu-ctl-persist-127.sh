#!/usr/bin/env bash
# ops/install-cpu-ctl-persist-127.sh — 在 127（ll-desktop）上安装 CPU 开机持久化
#
# 作用：
#   1) 安装 /usr/local/bin/cpu-ctl（含 persist-* 子命令）
#   2) 安装 /etc/systemd/system/cpu-ctl-persist.service（开机 oneshot，执行 cpu-ctl persist-apply）
#   3) 确保 offline-ecores.service 处于 disabled（默认开机全线程）
#   4) 保存当前运行时配置为开机快照（persist-save）并 enable 服务
#
# 前置：本脚本与 cpu-ctl、cpu-ctl-persist.service 已 scp 到 /tmp：
#   scp cpu-ctl ll@192.168.1.127:/tmp/cpu-ctl
#   scp systemd/cpu-ctl-persist.service ll@192.168.1.127:/tmp/cpu-ctl-persist.service
#   scp ops/install-cpu-ctl-persist-127.sh ll@192.168.1.127:/tmp/
#   ssh ll@192.168.1.127 'bash /tmp/install-cpu-ctl-persist-127.sh'
#
# 提权：ll 的 sudo 需要密码，本项目惯例是 `echo 3124 | sudo -S -p ""`（可用 PW 环境变量覆盖）。
# 撤销：
#   sudo systemctl disable --now cpu-ctl-persist.service
#   sudo rm -f /etc/systemd/system/cpu-ctl-persist.service /etc/cpu-ctl/persist.json
#   sudo systemctl daemon-reload
set -uo pipefail

PW=${PW:-3124}
CTL_SRC=${CTL_SRC:-/tmp/cpu-ctl}
UNIT_SRC=${UNIT_SRC:-/tmp/cpu-ctl-persist.service}

say() { printf '\033[36m==> %s\033[0m\n' "$*"; }
ok()  { printf '  \033[32m✓\033[0m %s\n' "$*"; }
bad() { printf '  \033[31m✗\033[0m %s\n' "$*"; }

SUDO() { echo "$PW" | sudo -S -p "" "$@"; }

say "检查前置文件"
for f in "$CTL_SRC" "$UNIT_SRC"; do
  if [[ -f $f ]]; then ok "$f"; else bad "缺少 $f（先 scp 到 /tmp）"; exit 1; fi
done

say "安装 cpu-ctl 到 /usr/local/bin"
SUDO install -o root -g root -m 0755 "$CTL_SRC" /usr/local/bin/cpu-ctl && ok "已安装 $(/usr/local/bin/cpu-ctl help 2>/dev/null | head -1)" || { bad "安装失败"; exit 1; }
bash -n /usr/local/bin/cpu-ctl && ok "bash 语法检查通过"

say "安装 systemd 单元"
SUDO install -o root -g root -m 0644 "$UNIT_SRC" /etc/systemd/system/cpu-ctl-persist.service && ok "cpu-ctl-persist.service"

say "关闭旧的「开机下线核心」服务（默认全线程）"
SUDO systemctl disable offline-ecores.service >/dev/null 2>&1 && ok "offline-ecores.service 已 disabled" || ok "offline-ecores.service 本来就不是开机自启"

say "重新加载 systemd 并启用开机服务"
SUDO systemctl daemon-reload && ok "daemon-reload"
SUDO systemctl enable cpu-ctl-persist.service 2>&1 | tail -2

say "保存当前 CPU 配置为开机快照"
SUDO /usr/local/bin/cpu-ctl persist-save

say "立即跑一次 apply 验证（幂等：把当前配置再应用一遍）"
SUDO /usr/local/bin/cpu-ctl persist-apply

say "结果"
SUDO /usr/local/bin/cpu-ctl persist-status
echo
SUDO systemctl status cpu-ctl-persist.service --no-pager -l 2>/dev/null | head -12
echo
say "在线核：$(cat /sys/devices/system/cpu/online) · nproc=$(nproc) · offline-ecores=$(systemctl is-enabled offline-ecores.service 2>/dev/null || echo n/a)"
ok "完成。重启后由 cpu-ctl-persist.service 自动恢复快照；改配置后记得再点一次「保存当前配置并启用」"
