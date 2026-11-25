# Wiziechen/cmp170hx-glm53-dflash2-pp-fix 借鉴评估（192.168.1.127，2026-11-22）

评估对象：[`Wiziechen/cmp170hx-glm53-dflash2-pp-fix`](https://github.com/Wiziechen/cmp170hx-glm53-dflash2-pp-fix)
（GLM-5.3-Flash · Morrowmake 配方 1.8.0 · **PP4** · DFlash2 投机接受率归零的根因 + 8 文件 bind-mount 修复 + 前后对照验证）。
本机对象：127 上的 `dsv41-flash`（DeepSeek-V4.1-Flash，Morrowmake dsv41 配方 v1.0.2 镜像，EXL3 mix3bpw hybrid）。

**一句话结论：该仓库的 bug 在 127 上不会触发（127 是 TP4/PP1，不是 PP4，且用仓库自己的最小复现实测健康），但 127 的引擎确实是"修复前"的代码形态；
真正值得抄的不是补丁，而是它的判读口径、验收电池和"投产另一笔账"的纪律。另有 3 个与仓库无关、但比仓库更值钱的本机发现（见第六节）。**

---

## 一、仓库讲的是什么（压缩到 6 行）

| 项 | 内容 |
| --- | --- |
| 症状 | PP4 下 DFlash2 投机，**≥2 个带 tools/结构化输出的请求同时 decode** → 每个位置的草稿接受率**恰好为 0**（含位置 0），持续数分钟；输出仍正确（回落到目标模型采样），吞吐掉到"无投机"地板 |
| 根因 | 上游 vLLM #63219：PP 下草稿只按**最新一个 micro-batch** 取，另一个 micro-batch 里的结构化请求拿到 `-1` 占位，`#54442` 的 fail-closed 掩码把它的草稿全判无效 |
| 修法 | 把 `ElRoberto538/vllm-cmp170hx@b735323c`（分支 `fix-pp4-draft-collapse`）的 8 个文件 `:ro` bind-mount 进容器 `/opt/vllm-src`；不重建镜像、不动权重、可逆 |
| 实证 | 2 并发结构化：位置 0 **0.000 → 0.701**、平均接受长度 **1.00 → 3.11**、聚合 decode **59.8 → 104.2 tok/s**；活体 4 并发纯 decode **218.2 tok/s** |
| 为什么不能升上游 v0.34.0 | 修复虽已在 v0.34.0，但 sm_80 被三重门禁拦死（sparse-MLA 后端全要 SM90+、DSA indexer 硬依赖 DeepGEMM、checkpoint 的 `index_topk` 硬连接） |
| 残余风险 | 上游 RFC #59117（hybrid GDN + DFlash 草稿缓存在前缀复用下的记账）仍开着 → **长文 + 高前缀命中 + 投机，接受率仍可能退化** |

---

## 二、127 现状核对（本次实测，2026-11-22 15:0x）

只读核对，未改任何配置、未重启容器（`dsv41-flash` Up 2 小时，MainPID 未变）。

| 项 | 实测值 | 来源 |
| --- | --- | --- |
| 并行布局 | **TP4 / PP1**（`--tensor-parallel-size 4 --pipeline-parallel-size 1`） | `/proc/1/cmdline` |
| 引擎 | `0.32.1rc1.dev515+ge05403fdc`，源码在 `/opt/assembly/engine/vllm` | 容器内 `vllm.__version__` |
| **#63219 修复符号** | `_draft_tokens_by_req` **命中 0**（全树 `grep -rl` 也是 0） | `v1/worker/gpu/spec_decode/utils.py` |
| 病灶代码形态 | 单槽 `self.draft_tokens_np`；`utils.py:88` 仍是 `[[-1] * num_draft_tokens for _ in req_ids]`；`rejection_sampler.py:442` 仍 `masked_fill(invalid_drafts, -1)` | 同上 |
| 8 文件落点 | 8 个文件在本机树里**都同名存在**，但根是 `/opt/assembly/engine/vllm`（不是仓库写的 `/opt/vllm-src`），且内容属于**另一个 pin** | 容器内逐文件 `-f` |
| PP 开关 | `VLLM_PP_SPREAD_DECODES` / `PACKED_HOP` / `DRAFT_TAIL_STAGE` **全树命中 0** | `grep -rn v1/` |
| 配方 LAYOUT | `serve.sh` 的 `case "$layout" in` **只有 `tp4)` 一个分支**（`${LAYOUT:?...}` 必填） | `/opt/recipe/serve.sh:10,24` |
| 投机配置 | `dspark`，`num_speculative_tokens 7`，`adaptive_k.by_load [7,5,5,5,5,5,5,5,1,2,3,4,5]`，`draft_by_load true`，`enable_adaptive_verification false` | cmdline |
| 并发/批次 | `MAX_SEQS=4`、`MAX_BATCHED=4096`、`max_model_len=1048576`（argv 前部 262144 被 EXTRA_ARGS 尾部的 1048576 覆盖，argparse 后者赢） | cmdline + `/v1/models` |
| KV 池 | **4,945,442 tokens**（16.36 GiB/卡，1M 单请求 4.72×） | 启动日志 |
| 链路/功耗 | `[p2p] enabled=1`（内容校验通过）；每卡 210 W 上限，实测 64–76 W | 日志 + `nvidia-smi` |
| 前缀缓存命中 | **98.2%** | 运行日志 |
| 位置接受率（单流，深度 7） | 好的窗口 `0.971, 0.902, 0.821, 0.723, 0.601, 0.503, 0.387` → 平均 **5.91**；最好位置 0 到 **0.979**。内容差时 0.75–0.82／平均 3.4–3.7（整带 3.4–5.9，随内容浮动） | 72h 日志深窗 |
| 位置接受率（多并发，深度 5） | 典型 `0.755, 0.517, 0.205, 0.060, 0.021` → 平均 **2.5–3.0**，聚合草稿接受率 49–60% | 72h 日志 |
| **崩塌窗口** | 72h / 38,705 行日志 / **712 个投机窗口**，`Per-position acceptance rate: 0.000` 命中 **0** | `docker logs --since 72h` |

判读：**病灶在、扳机不在**。PP1 只有一个 micro-batch，"最新 micro-batch 之外拿 `-1`"这条路径走不到；
位置 0 常态 0.71–0.82、单流 0.90–0.98，与 GLM 侧"崩塌时位置 0 恰为 0"的特征相反。所以现在**不需要打补丁**。

> 注意 `running 4 并发`窗口里位置 5/6 读 0.000 **不是退化**，是 `by_load` 在 ≥2 请求时把验证深度压到 5 的设计；
> 判据是"位置之和 + 1 = 平均接受长度"必须自洽（例：0.755+0.517+0.205+0.060+0.021+1 = 2.558 ✓）。

---

## 三、能借鉴的（按可落地程度分三档）

### A. 今天就能落（与 PP 无关，纯口径/纪律）

**A1 · 接受率要按"负载分桶 + 逐位置"看，不要只看聚合值。**
仓库最锋利的一句是"位置 0 恰为 0 才是崩塌的判别式"，以及"深度之外的位置读 0 是设计不是坏"。
本机 72h 数据已经把两种工况分得很清楚：单流深度 7（位置 0 0.90–0.98、尾部仍有 0.39）vs 4 并发深度 5（位置 0 0.68–0.82、位置 4 只有 0.014）。
控制台的基准页现在算的是 `accepted/drafted` 聚合值（`server.js` 里 `spec_decode_num_accepted_tokens_total / draft_tokens_total`），
**这个数值在并发升高时必然下降**，因为 by_load 把深度砍了 —— 拿它做"投机健康度"会系统性误判。建议在 `/v1/internal` 侧新增三个派生指标：
- `spec_pos0_rate`：位置 0 接受率（健康 0.7–0.9）；
- `spec_mean_accept`：平均接受长度（单流 3.4–5.9，4 并发 2.2–3.0）；
- `spec_depth_active`：当前生效验证深度（按 running 数查 `by_load`），用于把"设计性 0"从"退化"里摘出来。

**A2 · 崩塌告警（现在不会响，换布局/换引擎后会救命）。**
判据照抄仓库：`drafted > 0` 且位置 0 连续 ≥2 个 10 s 窗口为 0，且 `running ≥ 2` → 报警。
落地位置：控制台已有 spec_decode 指标的增量采集，加一条窗口级判定即可；不需要改引擎。

**A3 · 验收电池（已改写成本机可跑的探针）。**
把仓库的"锚先行 + 单变量 + 正确性优先"流程落成脚本：[`tools/dsv41-acceptance-probe.py`](../../tools/dsv41-acceptance-probe.py)。
最小集：单流（深度 7）／结构化×2／tool×2／plain×2 对照／槽复用（结构化↔plain 交替三轮）。
判据：位置 0 ≥ 0.4、平均 ≥ 2.0、位置自洽、JSON/工具参数合法。
**用途不是修 bug，而是每次改 `DSPARK`/`MAX_SEQS`/镜像后有个不回退的锚。**

```bash
# 在 127 上（低峰窗口，会真实打流量；API Key 从 recipe 的 .env 读，不写死）
scp tools/dsv41-acceptance-probe.py ll@192.168.1.127:/tmp/
ssh ll@192.168.1.127 'python3 /tmp/dsv41-acceptance-probe.py --phase struct'
ssh ll@192.168.1.127 'python3 /tmp/dsv41-acceptance-probe.py --phase all'
```

输出即判据：每阶段打印"窗口数 / running 峰值 / 生效深度 / 位置 0 区间 / 平均接受长度 / 自洽核验"，
最后给 PASS/FAIL 汇总；退出码 1 表示有项未过（可挂进定时巡检）。

**A4 · "投产是另一笔账"：投机必须和无投机对照。**
仓库 P5 明写"补丁后仍要和无投机运行点比净回报，赢才上"。本机有直接理由做这个对照：
`flashnext-scheme-170hx-local.json` 记着 Qwen Flash-Next 在本机 **MTP6 反而比关投机慢**（32–40 vs ~50 tok/s）。
DSV4.1 的多并发均值只有 2.5、位置 4 只剩 0.014，完全可能同样的账算不过来 —— 见实验 E2。

### B. 条件适用（只有将来切 PP4 才会用到）

**B1 · 现在根本切不了 PP4（TP4 是唯一合法档）。** 三条硬证据：
① `start.sh:174-175` 写死 `LAYOUT="${LAYOUT:-tp4}"; [ "$LAYOUT" = tp4 ] || die "LAYOUT must be tp4, not '$LAYOUT'"`；
② `serve.sh` 的 `case "$layout" in` 只有 `tp4)` 分支；
③ `EXTRA_ARGS_CONTROLLED` 把 `tensor-parallel-size / pipeline-parallel-size / data-parallel-size` 全列为"release 固定参数"，
   用 `EXTRA_ARGS` 硬塞并行布局会被拒。另：引擎树里没有任何 `VLLM_PP_SPREAD_DECODES` 一类 PP 开关。
换句话说 127 这版 dsv41 配方/引擎**没有 PP 通路**，仓库的 bug 连触发条件都不存在。

**B2 · 若 Morrowmake 把 GLM 侧的 PP4 移植到 dsv41 配方，本仓库就是前置必读 + 必带补丁。**
届时流程照抄：先在未打补丁的基线**立锚**（结构化×2 必须复现位置 0 归零），不崩就停（触发不同，别盲打）；
再单变量加挂载；再跑 A3 电池；最后按 A4 决策。

**B3 · 但 8 文件不能原样 bind-mount。** 本机树根是 `/opt/assembly/engine/vllm`，8 个文件同名齐全，
内容却是 `0.32.1rc1.dev515` 这个 pin 的代码（仓库补丁对应 GLM 1.8.0 的 `819146023f`）。要么按本机树重做 diff，
要么等配方作者出正式版 —— 直接挂会拿别人的文件覆盖本机代码，比不打更危险。

### C. 不适用（明确别做）

| 别做 | 原因 |
| --- | --- |
| 现在给 127 打这 8 个挂载 | 病灶在但扳机不在；且文件内容对不上本机 pin，纯风险无收益 |
| 照仓库"升上游 v0.34.0" | sm_80 三重门禁（sparse-MLA 后端要 SM90+／DSA indexer 硬依赖 DeepGEMM／checkpoint 硬连 indexer），本机同样只能走 Morrowmake 的 sm_80 fork |
| 抄 GLM 的 PP 专属旋钮 | `block-size 4608`、`FAIR_CHUNK/FAIR_PARTIAL`、`SPLIT_DRAFT_EVENT`、`FOLD_DRAFT_FC` 全是 PP4 形态下的东西，TP4 无意义 |
| 抄 230 W 功耗档 | 本机是 210 W 上限且实测 64–76 W（idle 附近），功耗不是当前瓶颈 |

---

## 四、三个建议实验（单变量、带判据、低峰做）

### E1 · 按负载收窄验证深度（最可能直接涨吞吐）
现状：≥2 请求时验证深度 5，但位置 3/4 的接受率只有 **0.06 / 0.014** —— 每步为这两个位置付的验证行几乎全是浪费。
提议：`by_load` 把 load≥3 的 5 改成 3（`[7,5,5,3,3,...]`），或打开 `enable_adaptive_verification`。
收益估算（用本机实测位置率）：深度 5 每步 2.54 token / 5 验证行 = **1.97 行/token**；深度 3 是 2.47 token / 3 行 = **1.21 行/token**，
即**单位 token 的验证算力降约 38%**（实际涨多少取决于 decode 是权重流带宽瓶颈还是行数瓶颈 —— 必须实测）。
判据：4 路并发纯 decode 聚合 tok/s **+8% 以上**、位置 0 不低于 0.70、结构化/tool 输出仍合法。失败回滚：`DSPARK=7` 原档。

### E2 · DSPARK=0 对照（"投产另一笔账"）
方法：页面上把 DSpark 设 0（`--speculative-config None`）重建，重跑同一组 4 并发固定 prompt。
判据：若关投机聚合 ≥ 开投机，则按负载动态分层用（单流开、并发关），或直接关。
依据：仓库 P5 口径 + 本机 Qwen Flash-Next 的前车之鉴（MTP6 比关投机慢）。

### E3 · MAX_SEQS 4 → 8（当前最痛的其实是排队，不是投机）
KV 预算：8 × p99 prompt(324K) × 13.5 KiB ≈ **35 GiB**，池 65 GiB（4.95M token）→ 有余量。
11-21 那次把 6→16 的依据（[`reports/dsv41-retune-127-20261121/README.md`](../dsv41-retune-127-20261121/README.md)）
是"排队 p90 24 s、最长 280 s"，现在 `.env` 又回到 4，排队 pain 会原样回来。
判据：p90 排队显著下降、decode 聚合不降、无抢占日志。
硬约束：`cudagraph_capture_sizes` 封顶 48 行 —— 8 × 深度 5 = 40 行（在图内）；若同时开深度 7 则 56 行落到非图路径，
所以 **E1 与 E3 一起做才安全**（先 E1 收深度，再 E3 加并发）。

---

## 五、与既有记录的校正（都是本次实测出来的）

1. **容器 argv 里 `--max-model-len` 出现两次**：`262144`（serve.sh 默认）在前、`1048576`（EXTRA_ARGS）在后，
   argparse 后者赢 → 实跑 1M。别只 grep 第一个命中就下结论。
2. **`MAX_SEQS` 现在是 4，不是 11-21 报告里的 16**（`.env` mtime 2026-11-22 12:51；默认快照也是 4）。
   3.5bpw 那次 A/B 之后没有再上调，排队指标需要重新采。
3. **引擎源码根不是 `/opt/vllm-src`**（那是仓库写的 GLM 容器路径），本机是 `/opt/assembly/engine/vllm`；
   写挂载/改源码时按本机路径。
4. 11-22 04:58–05:12 有一批 `CUDACachingAllocator ... OOM`（device 1/2），属于上一轮 boot（不是现在这个容器），
   与本次评估无关，留档备查。

---

## 六、用仓库自己的最小复现在本机实测（2026-11-22 15:2x，真打了流量）

把仓库 P2 的三个最小复现改写成本机探针（见 A3）后现场跑了一遍，**每个阶段都取 docker logs 的指标窗做判据**：

| 阶段 | 请求形态 | 窗口 | running 峰值 | 位置 0 | 平均接受长度 | 输出合法性 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| single | 1 × 900 词散文 | 7 | 4（混入业务流量） | 0.630–0.783 | 2.39–2.81 | — | PASS（并发污染，仅参考） |
| **struct** | **2 并发 `response_format=json_object`、30 项数组** | 4 | 4 | **0.749–0.879** | **2.61–4.06** | `json_ok=True, items=30` ×2 | **PASS** |
| **tool** | **2 并发 tool_calls** | 3 | 4 | **0.771–0.840** | **2.61–3.36** | `finish=tool_calls`、参数合法 ×2 | **PASS** |
| plain | 2 并发散文（对照） | 3 | 4 | 0.701–0.793 | 2.17–2.98 | — | PASS |

这就是 GLM 侧"位置 0 恒为 0.000、平均接受长度 1.00"的那个场景，本机读数 **0.75–0.88 / 2.6–4.1**，
与 72h 被动观测一致 → **TP4/PP1 对这个 bug 免疫**，实测而非推断。
（注意每轮 running 都到 4：探针 2 路 + 业务 2 路，`MAX_SEQS=4` 正好打满；这也说明 127 常态就是满载运行。）

---

## 七、优先级建议（如果只做一件）

**先做 A2 + E1。** A2 是零风险的观测补齐（把"设计性 0"和"崩塌 0"分开，以后任何布局/镜像改动都有判据）；
E1 是唯一一个用现有数据就能算清收益、且判据明确的性能实验。
E3 的收益可能比 E1 更大，但它需要低峰窗口和一次重建，做完 E1 再上。
仓库那 8 个文件：**不落到本机、也不挂**——真要用时按 RUNBOOK 的 MD5 表内容寻址取（不受分支漂移影响），
等 dsv41 配方真出 PP4 分支那天再说。

*2026-11-22 评估 · 只读核对，未改配置、未重启容器*
