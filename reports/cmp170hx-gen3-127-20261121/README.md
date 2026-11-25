# CMP 170HX Gen3 驱动安装（192.168.1.127，2026-11-21）

任务：给 192.168.1.127 的 4×CMP 170HX 装上 Gen3 驱动，并**固化**（此前是手动跑一次、重启就回 Gen2/Gen1）。

结论分两段，必须分开看：

| 目标 | 结果 |
| --- | --- |
| 驱动装上、四卡可用、开机自动生效（固化） | ✅ **完成**：615.71.09，4×65536 MiB，重启后自动加载 `cmp_pcie_gen=3` + capforce |
| PCIe 链路跑到 Gen3（8.0 GT/s） | ❌ **未达成**，且**不是驱动问题**：这四张卡的 PCIe 速率门熔丝没烧，硬件只允许 Gen1（证据见第五节） |

---

## 一、接手时的现场

| 项目 | 状态 |
| --- | --- |
| 主机 | `ll-desktop`，Ubuntu 20.04，内核 `5.15.0-139-generic`，X99（Broadwell-EP） |
| 显卡 | 4× `10de:20c2`（CMP 170HX 8GB SKU）@ `07:00.0 / 0a:00.0 / 0e:00.0 / 0f:00.0`，**挂在 Broadcom PEX 交换机后面** |
| `nvidia-smi` | `couldn't communicate with the NVIDIA driver`（模块目录是空的） |
| 用户态 | 615.71.09 已装（11:36 换的），固件 `/lib/firmware/nvidia/615.71.09/` 齐全 |
| `/etc/modprobe.d` | `cmp-gen3.conf` 只剩 `.bak`，没有生效的配置 |
| 11-20 遗留 | 官方 cmpunlocker 装过一版，64 GiB + ECC + Gen2 曾工作过（见 `reports/cmp170hx-driver-20261120/`） |

## 二、踩到的四个坑（都已修掉）

### 1. 空模块目录 = 驱动根本没装

上一轮构建卡在 `geometry rewrite failed (cfg1=0 lmr=0 fb=0)`：这套 bring-up 分支把显存几何改成了**运行期按 device-id 选值**的硬编码常量，`build.sh` 里那套 `cfg1Value = 0x...` 正则自然匹配不到。

### 2. 采样包是 80 GiB 几何，本机只到 64 GiB

kit 出自 112 那台单卡（熔丝放开到 80 GiB / 124 SM）。本机四张卡熔丝只放开 16/24 FBPA = **64 GiB**（`tools/cmp170hx/README.md` 实测），写 80 GiB 几何 GSP 起不来。

处置：新增 `gen3post/apply_geom64.py`，把 8gb 分支拉回官方认证的 64 GiB 组合：

```
CFG1=0x02779000  LMR=0x0000020B  fb_bytes=0x0000001000000000 (64 GiB)
```

### 3. `bar1-resize-unlock.patch` 与这四张卡不兼容 —— 本机崩溃的真凶

现象：

```
nvidia 0000:0e:00.0: BAR 1: error updating (0xe800000c != 0x00000000)
nvidia 0000:07:00.0: BAR 1: error updating (0xf800000c != 0x00000000)
[nvidia-drm] Failed to allocate NvKmsKapiDevice (GPU 0x0e00 / 0x0700 / 0x0a00)
```

之后无论 GSP boot 还是用户态打开设备都会走到
`Booter failed with non-zero error code: 0x29`，再往后就是整机 page fault
（`alloc_empty_file → path_openat`，编译负载下必现）。

处置：从 `PATCH_ORDER` 和 `common/constants.yaml` 里摘掉 `bar1-resize-unlock.patch`。
本机 BAR0 本来就有 16 MB（`0x9a0148` 这类寄存器在窗口内），不需要重设 BAR1。

### 4. `/etc/fstab` 里有一条死盘，开机会掉 maintenance

`/media/ll/data2` 用的 `UUID=f325b947-…` 在机器上已不存在（那块盘现在是 `nvme0n1`，label `data2t`，挂在 `/media/ll/data`），systemd 等设备超时 → `Dependency failed for Local File Systems` → 进维护模式。

处置：注释掉该行，备份 `/etc/fstab.bak-20261121-gen3`。

## 三、最终配置（已固化）

`/etc/modprobe.d/99-cmp-gen3.conf`：

```
options nvidia cmp_pcie_gen=3 NVreg_RegistryDwords="RmForceEnableGen2=1;RMPcieLinkSpeed=0xF;CmpGen3=1;CmpGen3Cap=1" NVreg_GpuInitOnProbe=0
```

- 已 `update-initramfs -u -k 5.15.0-139-generic`，`lsinitramfs` 里能看到 `etc/modprobe.d/99-cmp-gen3.conf`
- 模块：`/lib/modules/5.15.0-139-generic/updates/cmpunlocker/nvidia.ko`（615.71.09）
- 自启：`cmp-gpu-rescue` / `nvidia-cdi-refresh` / `170tune-bootcheck` 已恢复；
  `cmpunlocker-passthrough` 保持 disabled（它会 arm VFIO/reset_method，与 CUDA 服务冲突）
- GRUB 改为显示菜单 5 秒（`/etc/default/grub.bak-20261121` 可回滚），方便再出问题时选内核

**重启验证（13:33 那次）**：

```
$ nvidia-smi --query-gpu=index,name,memory.total,pci.bus_id,driver_version --format=csv,noheader
0, NVIDIA CMP 170HX, 65536 MiB, 00000000:07:00.0, 615.71.09
1, NVIDIA CMP 170HX, 65536 MiB, 00000000:0A:00.0, 615.71.09
2, NVIDIA CMP 170HX, 65536 MiB, 00000000:0E:00.0, 615.71.09
3, NVIDIA CMP 170HX, 65536 MiB, 00000000:0F:00.0, 615.71.09

$ dmesg | grep -c "capforce linkCap"        # 四张卡各一行
4
```

capforce 生效行（这是根因修复被验证的关键证据）：

```
NVRM: GPU0 _kgspEncodeSystemInfo: SEC2_DEBUG: CMP Gen3 capforce linkCap 0x00456104 -> 0x00456103 (MaxSpeed=3)
```

## 四、为什么链路还是 Gen1（Gen3 失败）

驱动侧的 Gen3 序列**确实执行了**，但链路坚持回落：

```
CMP Gen3: bring-up start LC0=0x80084c00 CYA=0x068731b3 PL=0x00210036
CMP Gen3: XP programmed LC0=0x80404c00 CYA=0x060711b2 PL=0x00240036
CMP Gen3: retrain did not reach target (LNKSTA=0x1101 ret=0)      ← 0x1101 = Gen1 x16
```

改成 `cmp_pcie_gen=2` 单独试 Gen2 台阶，同样失败：

```
CMP Gen2: PCIe retrain completed without Gen2 link (status=0x1101, ret=0)
CMP Gen2: retrain did not reach target (LNKSTA=0x1101 ret=0)
```

直接对两端写 `Link Control 2` 的 Target Link Speed 再 retrain（`setpci -s 06:10.0/07:00.0 CAP_EXP+30.w=0x0002/0x0003`）也不动。

## 五、根因证据：这四张卡的 PCIe 速率门没烧

GSP boot 前打印的 XP3G 状态（GPU0）：

```
PCIe pre CAP=0x00456104 CAP2=0x0180001e LC2=0x00000001 PL=0x00040036 STAT=0x11010000
         VSEC dev=0x00001801 hier=0x00001001 OPT=00000000/00000000/00200000
         XP3G st0=0x00000001 ovr0=0x00000000 val0=0x00000000
              st3=0x00200000 ovr3=0x00000000 val3=0x00000000 speed=1
```

对照手册的取值（`CMP170HX-Gen3解锁复现手册.md` 坑 #6、步骤 0）：

| XP3G_VAL3 | 含义 | 本机 |
| --- | --- | --- |
| `0x00200000` | **Gen1 档** | ← 本机就是这一档 |
| `0x00300000` | Gen2 台阶 | 112 那台 |
| `0x00400000` | 请求 Gen3（会降回 Gen1，别用） | — |

而且**软件覆盖通道是关的**：驱动为了写这些 override，走 PLM（特权级掩码）路径，本机 148 次写入全部被拒：

```
SEC2_DEBUG: PLM[8] OPT_PLM(0x8200fc) attempt=0 status=0xffff reg=0xffffffff
SEC2_DEBUG: PCIe xp3g booter XP3G_PLM(0x8e1b0)=0xffffffff attempt=0 status=0xff ...
```

这与 `tools/cmp170hx/README.md` 里那条结论一致：**`OPT_SECURE_GSP_DEBUG_DIS=1`、`EN_SW_OVERRIDE=0`，软件覆盖通道是关的**。

所以：capforce 只能改"上报给 GSP-RM 的能力值"，改不了 PHY 实际允许的速率；PHY 一侧被熔丝锁在 Gen1，寄存器写不进、retrain 也只能回 Gen1。

> 补充：112 那台能到 Gen3，是因为它的手册步骤 0 明确要求「PCIe 三道门 FF（blocks 39/47/49）已烧，`disable_gen3/pcie_boot_gen23/pcie_boot_gen3` 全 0」。本机这四张卡这三道门没烧。
>
> 另外本机四张卡是 x16 且**挂在 Broadcom PEX 交换机后面**（`00:02.0` root port Gen3 x16 → `03:00.0` 上行 Gen3 x16 → `04/05/0c/0d` Gen4 x16 → 最后一级 `06:10.0 ↔ GPU` Gen1 x16），链路速率取两端最小值，卡这端被锁 Gen1 就整体 Gen1。

## 六、要继续上 Gen2/Gen3 只有一条路：烧熔丝

即手册的「步骤 0」——把三组 PCIe 门熔丝烧成 FF。这是 **OTP、不可逆、砖卡风险**，且 11-20 已有一次熔丝烧写记录（`/home/ll/burn_final.log`，BDF `01:00.0`，row 300–315）。

如果要做，建议顺序：
1. 先只拿**一张卡**做（拔掉其余三张或只对单 BDF 操作）
2. `tools/fuse_rw.py check --stage goldilocks` → `dump` 全量备份 → `sense` 确认可写
3. 烧完必须**物理断电冷启**，再回读验证 `XP3G st3` 是否变 `0x00300000`
4. 单卡验证到 Gen2 后，再考虑 Gen3（手册建议 `cmp_pcie_gen=3` 一步一阶）

**在熔丝门打开之前，任何驱动侧改动都不可能让这台机器跑到 Gen2/Gen3** —— 今天把 Gen2/Gen3 两条路都试尽了。

## 七、脚本与复跑

`scripts/` 下四个文件（目标机同名文件在 `/home/ll/170hx-gen3-kit/`）：

| 文件 | 作用 |
| --- | --- |
| `build-gen3.sh` | 一键重建：官方 0.5 基线 → 5 个 bring-up 补丁 → 摘 bar1 → 64 GiB 几何 → capforce → 编译安装 + initramfs；支持 `CMPUNLOCKER_KVER=` 指定目标内核 |
| `apply_geom64.py` | gen3post 注入器：8gb 分支几何拉回 64 GiB |
| `apply_capforce.py` | gen3post 注入器：capforce（手册附录 A 原样） |
| `recover-stage-a.sh` | 急救：把坏模块挪出 `/lib/modules`、重做 initramfs、停掉碰 GPU 的服务、GRUB 留 5 秒菜单 |
| `flr-gpus.sh` | 单设备 FLR 复位（`reset_method=flr`），用于把半初始化卡拉回干净态 |

复跑：

```bash
ssh ll@192.168.1.127
sudo env CMPUNLOCKER_KVER=5.15.0-139-generic \
     CMPUNLOCKER_DRIVER_VERSION=615.71.09 \
     CMPUNLOCKER_CARD_PROFILE=8gb \
     bash /home/ll/170hx-gen3-kit/build-gen3.sh
```

## 八、遗留

1. **Gen3/Gen2 需要烧熔丝**，见第六节；不烧就保持 Gen1 x16（约 0.8 GB/s 量级）
2. `cmpunlocker-passthrough.service` 目前 disabled —— 若要用 VFIO 直通再开
3. `data2` 盘（UUID `f325b947-…`）确实不在机器上，换盘后按新 UUID 恢复 fstab 条目
4. ECC 在当前 64 GiB 几何下随构建补丁启用（`ecc-fbpa-static.patch`），要核对可跑 `nvidia-smi -q -d ECC`
5. 11-20 记录里的 `x8 Gen2` 是另一套卡位（直连 root port、`01:00.0`），与现在这套交换机拓扑不可直接比较
