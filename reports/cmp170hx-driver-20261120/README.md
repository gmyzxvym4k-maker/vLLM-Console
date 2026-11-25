# CMP 170HX 驱动重装与恢复（192.168.1.127，2026-11-20）

任务：按官方仓库 <https://github.com/amoghmunikote/cmpunlocker> 给目标机显卡重新打上驱动。
结论：**已恢复，64 GiB 显存 + PCIe Gen2 + ECC 全部生效，CUDA 可分配显存**。

## 一、接手时的现场

| 项目 | 状态 |
| --- | --- |
| 主机 | `ll-desktop`（Ubuntu 20.04.6，内核 5.15.0-139-generic，HUANANZHI X99-T8） |
| 显卡 | 1× `10de:20c2`（CMP 170HX 8GB SKU）@ `0000:03:00.0`，链路 x8 |
| `nvidia-smi` | `couldn't communicate with the NVIDIA driver` |
| 已装驱动 | 用户态 + 固件 610.43.03 齐全（`/usr/lib/.../libnvidia-ml.so.610.43.03`、`/lib/firmware/nvidia/610.43.03/`、`/usr/src/nvidia-610.43.03`） |
| 内核模块 | `/lib/modules/.../updates/cmpunlocker/*.ko` 存在但**未加载** |

### 根因（两条，互相叠加）

1. **模块被硬屏蔽**：`/etc/modprobe.d/aa-blacklist-nvidia.conf`（今天 11:50 写入）含
   `blacklist nvidia` 与 `install nvidia /bin/false`，开机 udev 加载必然失败。
2. **魔改版模块开机即内核 oops**：11:28 / 11:44 两次开机 `kern.log` 都有两条
   `BUG: unable to handle page fault` → `nv_start_device+0x57d`（PID `systemd-udevd`，
   调用链 `nv_open_device ← nvkms_open_gpu ← AllocateDevice [nvidia_modeset]`）：

   ```
   mov 0x3c0(%rbx),%rdi ; nvl->pci_dev
   mov $0x90000,%esi    ; ioremap 尺寸 = 576 KiB
   call ioremap
   mov 0x820250(%rcx),%eax   ; ← 在 576 KiB 窗口外读 0x00820250（≈8.13 MiB 偏移）
   ```

   代码来自 `nv.c` 的 `nv_cmp170hx_retrain_gen2()`。上游
   `driver/patches/pcie-gen2-probe-retrain.patch` 同函数只读 `0x8c2c0 / 0x8c040 / 0x8872c`
   （均 < `0x90000`）**安全**；崩溃的是
   `/home/ll/cmp170hx-crack/CMPGlitch/cmpunlocker-v0.5-oc-80g-gen3` 这条 **80 GB 实验支线**
   （11:24 安装的那一版 45 MB `nvidia.ko`），它在 retrain 里多读了一个 `0x00820250`
   的 OPT/fuse 寄存器，越界 → 页错误 → 设备启动失败。

   附带发现：该支线的 `sec2-postbl-plm-ss-cfg.patch` 等改动使驱动在 GSP 引导阶段
   （`fb_length=0x1000000000`、late PMA extension、名称覆盖）其实都成功了，
   只有 retrain 这一步越界，随后 `nvidia-smi` 就再也拿不到设备。
   另：11:46 那次 `install.sh` 卡在 `Step 2/7: Detecting CMP 170HX GPU(s)` 没走完。

## 二、处置步骤

```bash
# 1) 上游全新克隆（HEAD 2c7e2ec "Add 615.71.10"，driver/VERSION 含 610.43.03）
git clone https://github.com/amoghmunikote/cmpunlocker /root/cmpunlocker-official
# 2) 官方安装（不改一行代码；blacklist 仍在，安装期不会误加载旧崩溃模块）
cd /root/cmpunlocker-official && sudo ./install.sh
#    → 1 GPU(s) 1× 8gb，geometry 64GB（CFG1=0x02779000 LMR=0x0000020B），
#      patches applied / modules built / depmod / initramfs rebuilt 全 OK
# 3) 撤掉屏蔽
sudo rm -f /etc/modprobe.d/aa-blacklist-nvidia.conf
# 4) 重启
sudo systemctl reboot
```

安装日志：目标机 `/root/cmpunlocker-official/logs/install_20261120_120205.log`
（`modprobe failed` 警告是 blacklist 造成的预期行为）。

> 未做「冷启动」：仓库建议 `shutdown -h` 后手动上电，远程做不到；实测**热重启**已让
> 64 GB geometry 生效，`verify.sh` 判定 unlocked。

## 三、验证结果（12:07）

| 项目 | 结果 |
| --- | --- |
| `nvidia-smi` | `NVIDIA CMP 170HX`，KMD/UMD 610.43.03，CUDA UMD 13.3 |
| 显存 | **65536 MiB**（`fb_length=0x1000000000`，late PMA extension `status=0x0`） |
| 计算单元 | NVML `numGpuCores = 4736` → **74 SM**（fuse 分档上限，与 11-12 台账一致） |
| PCIe | `gen.current = 2`、`gen.max = 2`，`LnkSta 5.0 GT/s x8`（`verify.sh`: GEN2 OK） |
| BAR1 | `0x381000000000–0x381fffffffff` = **64 GiB**（BDF 扩容生效）；BAR0 16 MiB |
| ECC | `ecc.mode.current = Enabled`，未纠错计数 0 |
| SM 最高频 / 温度 / 功耗 | 1695 MHz / 22 ℃ / 32 W（250 W 上限，空载） |
| CUDA 冒烟 | `cuInit→cuMemAlloc(8 GiB)→cuMemFree` 通过，总 64911 MiB、分配后余 56413 MiB |
| 内核日志 | **0 次** `nv_start_device` 异常、无 NVIDIA Xid；`SEC2_DEBUG` 解锁日志齐全 |
| `verify.sh` | `All 1 unlockable GPU(s) report unlocked memory` / `GEN2 OK` |

## 四、后续注意

1. **内核升级后必须重跑** `sudo /root/cmpunlocker-official/install.sh`，
   否则 `updates/cmpunlocker/` 里的模块与 `uname -r` 不匹配，GPU 直接不可见
   （与 `docs/PITFALLS.md` §15 同源）。
2. **80 GB 实验支线要复跑，先修那一处越界**：把
   `nv_cmp170hx_retrain_gen2()` 的 `ioremap(pci_resource_start(gpu,0), 0x90000)`
   改成 `pci_resource_len(gpu, 0)`（或任何 ≥ 最大访问偏移的尺寸，`0x00820250` 需 ≈8.1 MiB）；
   否则每次开机都是同一处 oops。指向 `/opt/cmpunlocker`（定制树）或
   `/home/ll/cmp170hx-crack/**` 的 `install.sh` 都会把定制模块盖掉官方版。
3. **PCIe 训练参数现在有两份配置**：官方写入的 `/etc/modprobe.d/cmp-pcie-gen2.conf`
   （`RmForceEnableGen2=1;RMPcieLinkSpeed=0x1`）与 gen3 实验遗留的
   `/etc/modprobe.d/cmp-gen3.conf`（`RMPcieLinkSpeed=0x5;CmpGen3=1`）。
   按 modprobe.d 文件名顺序官方那份在后、当前生效（实测 Gen2 正常），
   但两份 `NVreg_RegistryDwords` 同时存在是隐患——做 gen3 实验时请显式只留一份。
4. gen2 现在有两条腿同时在跑：官方 `gen2.service`（sysinit 后）+ 旧的本机抢窗方案
   `/etc/udev/rules.d/98-cmp-gen2-early.rules`（模块加载瞬间触发 hammer）。
   本机实测两条都报 `already Gen2`，无副作用，未动。
5. `dsv41-pna-redirect.service` 仍 failed（依赖的引擎容器没起，与显卡无关）；
   GPU 已可用，起引擎即可。

## 五、追加：12:09 冷启动丢卡与自愈（12:12—12:16）

12:09 有人执行关机（按仓库建议做冷启动），12:12 上电 —— **这次 BIOS/PCI 扫描完全没枚举到显卡**：
`lspci -d 10de:` 返回 0 个设备，所以根本轮不到驱动加载，`nvidia-smi` 与
控制台 `/v1/internal/gpu` 都只能报错（控制台随后进入 2 分钟熔断冷却，
`GPU_Q_COOLDOWN_MS`，冷却结束自动恢复，不必重启 node）。

这与驱动无关（12:05 那次热重启 x8 Gen2 一切正常）。恢复动作：

```bash
sudo sh -c 'echo 1 > /sys/bus/pci/rescan'          # 卡重新出现：03:00.0 10de:20c2
sudo modprobe nvidia nvidia-uvm nvidia-modeset nvidia-drm
```

恢复后：`65536 MiB`、`gen_current=2`、`sm_count=74`、`cuda_cores=4736`、ECC Enabled、
CUDA `cuMemAlloc(8 GiB)` 通过；控制台熔断到期后 `/v1/internal/gpu` 正常返回完整字段
（`width_current=4`）。

### 已加的自愈（幂等）

- 脚本 `/usr/local/sbin/cmp-gpu-rescue`：最多 5 次 `pci rescan`（每次间隔 2 s）→
  设备在则 `modprobe nvidia / nvidia-uvm / nvidia-modeset / nvidia-drm`，日志 `/var/log/cmp-gpu-rescue.log`。
- 单元 `/etc/systemd/system/cmp-gpu-rescue.service`（oneshot，`After=systemd-udev-settle.service`，
  `Before=cmpunlocker-passthrough.service`，`WantedBy=multi-user.target`），已 `enable --now`。

### 硬件信号（需现场处理）

| 时点 | 枚举 | 链路 |
| --- | --- | --- |
| 12:05 热重启 | 正常 | **5.0 GT/s x8** |
| 12:12 冷上电 | **未枚举** | — |
| 12:15 rescan 后 | 正常 | **5.0 GT/s x4** |

上游根口 `00:03.0` 与 GPU 自身 `LnkCap` 都是 **x16**，实际只训到 x4 —— 这是物理层现象
（插槽/转接板/金手指或供电），不是驱动能修的；建议断电后重插卡与转接板、检查辅助供电，
或换到直连 CPU 的 x16 槽再冷启动复测。宽度 x4 → x8 的链路重训（`setpci` 触发根口
Retrain Link）可以试，但有一定概率把设备训掉，需 rescan/冷启动兜底。
