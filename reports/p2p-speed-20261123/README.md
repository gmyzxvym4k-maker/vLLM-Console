# 4×CMP 170HX P2P 状态核查与带宽实测（192.168.1.127，2026-11-23）

任务：确认四卡 P2P 模式是否打开，并测真实跨卡带宽。

## 一、结论

| 项目 | 结果 |
| --- | --- |
| P2P 模式 | **已开启**（驱动层 caps 强开 + trap31 PLM 抬开 + 引擎自检 12 对全过） |
| 6 对跨卡带宽 | **13.35–13.40 GB/s，全部数据校验 PASS**（Gen3 x16 线速，无主机中转） |
| PCIe 链路 | 四卡全部 **Gen3 x16**（`LnkCap 0x00457103` / `LnkSta 0x1103`） |
| 显存 | 81920 MiB/卡，引擎空载时 free 约 80.7 GiB/卡 |

## 二、能力层证据（测速前抓取）

```
$ nvidia-smi topo -p2p r   # w 同
        GPU0    GPU1    GPU2    GPU3
 GPU0   X       OK      OK      OK
 GPU1   OK      X       OK      OK
 GPU2   OK      OK      X       OK
 GPU3   OK      OK      OK      X
```

驱动强开痕迹（`dmesg`，每卡两轮 = probe + Gen3 reset 后 rebind）：

```
NVRM: GPU0 _gpuInitPcieP2PCapability: CMPUNLOCK: PCIe P2P caps forced to OK (devid 0x20c2)
NVRM: GPU0 _kgspBootGspRm: SEC2_DEBUG: P2P TRAP31 PLM 0xffffff8f -> 0xffffffff (st=0x0)
... GPU1/2/3 各一行
```

引擎启动自检（`logs/serve.log`，11-22 10:55 那次冷启）：

```
[p2p] P2P enabled: content check passed; 10.008s; pairs=12 sizes=9 max_bytes=33554432;
      transports_s={"ipc": 4.76, "memcpy": 0.50, "read": 0.45, "write": 0.49, ...}
entry.sh: [p2p] enabled=1
```

对应的 allreduce 判决行（说明 P2P 真的被引擎用上，不是只有 caps 好看）：

```
VLLM_CUSTOM_ALLREDUCE_PCIE_P2P=1 and every pair of devices [0, 1, 2, 3] reports working PCIe
peer-to-peer, so this group counts as fully connected for the custom all-reduce
Using ['CUSTOM', 'PYNCCL'] all-reduce backends ... for group 'tp:0'
```

## 三、通路层实测（停引擎后，四卡空载）

探针：`ops/gpu-p2p-speed-127.py`（libcuda ctypes，无需 toolkit；`cuMemcpyPeer` + 数据回读校验 + 20 次平均）。

```
=== 能力层 cuDeviceCanAccessPeer ===
  GPU0->GPU1/2/3、GPU1->GPU2/3、GPU2->GPU3 : 全部 rc=0 can=1

=== 通路层（256 MiB / 20 iters）===
  GPU0 -> GPU1  单次 13.35 GB/s | 平均 13.40 GB/s | 数据校验 PASS
  GPU0 -> GPU2  单次 13.36 GB/s | 平均 13.39 GB/s | 数据校验 PASS
  GPU0 -> GPU3  单次 13.36 GB/s | 平均 13.39 GB/s | 数据校验 PASS
  GPU1 -> GPU2  单次 13.38 GB/s | 平均 13.40 GB/s | 数据校验 PASS
  GPU1 -> GPU3  单次 13.37 GB/s | 平均 13.39 GB/s | 数据校验 PASS
  GPU2 -> GPU3  单次 13.39 GB/s | 平均 13.40 GB/s | 数据校验 PASS

=== 对照：GPU0 H2D/D2H（pinned 64 MiB）===
  H2D 11.93 GB/s / D2H 13.16 GB/s
```

判读：

- 13.4 GB/s ≈ Gen3 x16 的 P2P 实用线速（16 GT/s 编码后 15.75 GB/s，扣协议开销）。
- 若走主机内存中转，实测会是 D2H→H2D 串联的一半量级（约 6–7 GB/s），本机远高于此。
- 数据校验逐字节 PASS，排除「`cuMemcpyPeer` 返回成功但数据坏」的 trap31 未 arm 场景（技能坑 #15）。
- 与同型号平台的既有实测（13.35 GB/s）一致。

## 四、为什么必须停引擎才能测

四卡被引擎按 `gpu_memory_utilization=0.95` 占满（每卡只剩 21–227 MiB），新建 CUDA 上下文直接 `rc=2`（OOM），
任何独立带宽探针都起不来：

```
GPU0 cuCtxCreate rc=2
GPU1 cuCtxCreate rc=2
GPU2 cuCtxCreate rc=2
GPU3 cuCtxCreate rc=2
```

所以本次由用户确认后停容器测速，测完立即 `./start.sh start` 恢复。

## 五、测完恢复（已执行）

```
./start.sh stop                      # 20:11 左右停，显存立即回到 80.7 GiB/卡
python3 /tmp/gpu-p2p-speed.py ...    # 约 40s 测完
./start.sh start                     # 20:12 拉起
dsv41 · healthy after 367s           # 20:19 前后 /health 200
[boot-check] PASS: OK; drafts=124 proposed=736 accepted=647
[p2p] P2P enabled: content check passed; cached this boot; ...
```

停机窗口约 7–8 分钟（用户已确认）。恢复后：`/health=200`、`/v1/models` 正常、四卡 Gen3 x16、
`topo -p2p` 仍全 `OK`、引擎 `[p2p] enabled=1`。

> 注：重启后这一行是 `cached this boot`，即复用**同一宿主启动周期内**（11-22 10:55 那次全量 12 对校验）
> 的结果，不是重新跑数据校验；本次人工探针刚刚又实测了 6 对数据通路，全部 PASS，两者结论一致。

## 六、复跑方法

```bash
# 只在引擎停止、显存空闲时可用
scp ops/gpu-p2p-speed-127.py ll@192.168.1.127:/tmp/gpu-p2p-speed.py
ssh ll@192.168.1.127 'python3 -B /tmp/gpu-p2p-speed.py --mb-big 256 --mb-small 256 --iters 20'
```

在线（引擎运行中）只能看能力层：`nvidia-smi topo -p2p r` / `w` 与 `logs/serve.log` 的 `[p2p]` 行。
