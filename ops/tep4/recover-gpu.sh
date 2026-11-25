#!/usr/bin/env bash
# Recover a GPU that failed GSP boot (NVML missing) without a cold boot.
# Usage: recover-gpu.sh 0000:0e:00.0
set -uo pipefail
BDF=${1:?usage: recover-gpu.sh <BDF e.g. 0000:0e:00.0>}
[ -e "/sys/bus/pci/devices/$BDF" ] || { echo "no such device: $BDF" >&2; exit 2; }
echo 1 > "/sys/bus/pci/devices/$BDF/remove"
sleep 1
echo 1 > /sys/bus/pci/rescan
for i in $(seq 1 30); do
  sleep 2
  n=$(nvidia-smi -L 2>/dev/null | wc -l)
  echo "gpus=$n"
  [ "$n" -ge 4 ] && exit 0
done
exit 1
