# 更新日志

## v1.2.0 — 2026-11-25

自 [v1.1.0](#v110--2026-10-16) 以来的第三次正式发布：**45 次提交、141 个文件、+49,769 / −331 行**。页面版本戳 `20261122-r73`，与生产环境（受管机 8889 控制台）逐字节一致。

### 本版亮点

- **仪表盘传感器 KPI 重排（r63–r73）**：四张独立 KPI 卡收成一张「传感器汇总」卡并搬回仪表盘首屏（「GPU 概览」标签取消），卡内四分区——显存 | 内存左右两列、利用率·CPU、功耗·核心/显存温度、逐卡明细竖排；显存温度升为大字并按显存自己的 85/95 阈值着色（不套核心 70/85）；「显示设置」注册表扩到 23 项，存量 localStorage 配置零迁移。
- **曲线可观测性（r60 / r61）**：GPU 温度 / 功耗曲线叠 token 生成吞吐橙线——复用 PD 逐秒桶，零新增采样；**0 是真实值、缺桶才断线**，顺带修掉「同一秒重复计数」；预填充→输出走势卡新增 3/10/30/60 分钟窗口（`?win=` 服务端裁剪，500ms 轮询响应量降一个数量级）+ GPU 总功耗绿线（第三条独立右轴）。
- **并发预填充总量按请求算（r62）**：总量 = 本请求 prompt − 命中估算，prompt 由代理 tee 捕获、`/tokenize` 只在估算 ≤16k 时调用（长 prompt 上的 tokenize 会占住引擎 CPU，拿进度条精度换吞吐不划算）；命中扣减改用「近 1h 逐请求命中率中位数」；已算量以「首次观察到处于 prefill」为锚。新增 `tests/prefill-total.test.js`（8 用例 + 变异自测）。
- **容器引擎可观测性（11-10 / 11-11）**：仪表盘「模型详情」卡（引擎版本、容器镜像启动时刻、GPU/TP×PP、模型文件分片、`config.json` 架构与 exl3 量化位宽；容器内 `/models/...` 按 docker mounts 映射回宿主读取，`/v1/models` 探测统一带服务端密钥）；崩溃记录识别**容器重建**为 `CONTAINER_REBUILD`（`docker ps` CreatedAt ±10min 判据）并从 `docker logs --timestamps`（RFC3339，容器时区 UTC）定位根因，不再把重建误报成崩溃。
- **dsv41-config 权重变体与默认启动项（11-11 ~ 11-22）**：权重变体启停/切换、默认启动快照（运行中 cmdline 或 `.env` 两种来源）、「启动模型时自动套用默认配置」（fail-closed，start.sh 前写回 `.env`），快照落 `recipe/logs/default-start.env`（600）。
- **复现材料成体系入库**：DeepSeek-V4.1-Flash 四卡 CMP170HX 全链（部署手册 / 验收报告 / 250W 对照与可移植性评估 / `ops/tep4/` 启停与基准脚本 / `docs/data/` 原始基准 jsonl，报告数字可复现）；CMP170HX 解锁·Gen3·SM 系列、DFlash2-PP 修复、PP4 与 hybrid、2.9/3.5/mix3 bpw A/B 等 8 组实测报告；27B-W8A8 启停脚本与噪声扫描工具。
- **仓库卫生**：`reports/` 里一处外泄的上游 `sk-` API key 已打码；`.gitignore` 排除 CodeGraph 本地索引与两个与本控制台无关的演示作品；本次发布后 `origin/main` 与工作区一致。

### 明细（按日期）

---

### 2026-12-03 [manual-poweroff-1203] 导航栏新增「⏻ 关机」按钮（向 .127 下发 sudo shutdown -h now）
- 需求：「红框位置增加一个向 127 发送 sudo shutdown now 的关机按钮」（截图红框＝导航栏最右、⚙ 设置左侧的空档）。
- **前端**（`index.html`，页面版本 `20261203-r79`）：导航栏新增 `⏻ 关机`（红色，独立 class `nav-poweroff`，不进 `.nav-tab` 集合——`switchTab` 只认 `.nav-tab[data-tab]`；`margin-left:auto` 从齿轮移到本按钮，「关机 + 设置」整组贴右，空白留在标签与关机之间＝截图红框位置）。点击弹二次确认（目标机 192.168.1.127／将执行 `sudo shutdown -h now`／先 sync 落盘 ≤8s／「此操作不可撤销」）；受理后全屏「正在关闭…」并把按钮置 `is-busy` 自锁。失败分支（400/401/429/网络不通）如实回显并解锁按钮，绝不把断连误报成失败。
- **后端**（`server.js` 新增 `[manual-poweroff 1203]` 模块 + 路由）：`GET /v1/internal/system-power`（只读：hostname/确认串/冷却/last 执行结果）、`POST /v1/internal/system-power/cmd {action:'shutdown', confirm:'SHUTDOWN'}`。**先回 HTTP 回执、1.5s 后才执行**——shutdown 会立刻杀掉控制台进程，同步等待会让前端只看到网络错误、分不清「已受理」与「失败」；5s 冷却内重复请求 429；只 execFile 固定路径 `/usr/local/bin/gpu-ctl` 的 `poweroff` 子命令（无外部参数、无注入面）；POST 走既有的 `/v1/internal/` 口令拦截（与其他控制面同规）。
- **关机脚本**（`gpu-ctl` 新增 `poweroff [--dry-run]`）：`sync &` + 8s 上限等待 → `shutdown -h now`（`/sbin/shutdown` → systemctl 兼容层；缺失时回落 `systemctl poweroff`）；写 `/run/manual-poweroff.reason`，与高温保护的 `/run/gpu-hotshield-halt.reason` 区分。走既有 sudoers `NOPASSWD: /usr/local/bin/gpu-ctl *` 白名单，零 sudoers 改动；`--dry-run` 为部署后安全验证入口。
- **验证**：`node --check server.js`（本地+线上副本）、index.html 全量内联脚本 `node --check` 0 错；`tests/poweroff-api.test.cjs` 6/6（GET 只读／缺确认串 400 且不排定时器／action 非法 400／合法请求先回执后执行且只调 `poweroff`／5s 冷却 429／未知路由 404）、`tests/poweroff-ui.test.cjs` 5/5（弹窗文案齐全／受理成功显示执行态并自锁／400 回显解锁／网络失败回显／429 透传）。线上实测：`GET /v1/internal/system-power` → `{ok:true,host:"ll-desktop",confirm_required:"SHUTDOWN",pending:false}`；缺确认串与错确认串均 400；`gpu-ctl poweroff --dry-run` 经 ssh 与 `execFile` 两条链实测提权正常；页面含 `navPoweroff` / `⏻ 关机` / 版本 `20261203-r79`；引擎容器 `dsv41-tep4` 未受影响（重启 dsh-console 前后仍 Up 15 hours）。
- **安全边界（须知）**：`console-auth.json` 仍是 disabled 状态、8889 监听 `0.0.0.0`，因此**局域网内任何能打开控制台的人都能点这个按钮关机**（确认串 `SHUTDOWN` 在页面源码里可读，只防误调用、不防恶意）。要收紧就把 `console-auth.json.disabled-0926` 改回 `console-auth.json`（5 秒热生效、无需重启），届时所有 POST 需带口令。
- **部署（已上线 .127）**：`server.js` `a8751348…`（线上基线 `27ae1c75…` + 本补丁）、`index.html` `e7e132a8…`、`/usr/local/bin/gpu-ctl` `66a5cb6e…`；备份 `server.js.bak-poweroff-1203-20261203-224701`、`index.html.bak-poweroff-1203-20261203-224701`、`/usr/local/bin/gpu-ctl.bak-poweroff-1203-20261203-224654`；重启 dsh-console（引擎容器独立，不受影响）。
- **改动件**：`patches/manual-poweroff-1203.py`、`tests/poweroff-api.test.cjs`、`tests/poweroff-ui.test.cjs`。

---

### 2026-11-28 [gpu-bench-ui-1128] 卡算力页 UI 优化：算力表三列对齐、测试表加合计、KPI 补实测合计
- 需求：「优化UI显示」（承接上一版卡算力页的各类型算力与算力测试）。
- **「各类算力」表重做**：原本 7 行 flex 两端对齐（label 左、值右、中间大片空白），改成**三列网格表**——「类型 / 芯片表档 / 观测加速档」，数字列右对齐、等宽；加 **CUDA Core / Tensor Core** 分组小标题；标题补「架构折算，实测见算力测试」。
- **算力测试表整理**：表头带单位（`FP32 TF` / `INT8 TOPS` / `显存带宽 GB/s`），单元格只留数字 + 达成率小字（不再每格重复单位）；新增 **整机合计行**（4 卡求和，加粗 + 上边框），隔行底色提升横向对齐。
- **KPI 增加第 6 张**「上次实测合计 FP32（N 卡）」——与「整机理论峰值 101.5 TF」并排，理论/实测一眼可比；`tickBench` 拿到结果后顺带刷新 KPI。
- **验证**：compute.html 内联脚本 `node --check` 0 错；线上实测：KPI 6 张（101.5 TF 理论 / 81.85 TF 实时 / 64.5 TF 实测合计）、测试表头带单位、合计行 64.5 / 422.1 / 855.2 / 812.7 / 227.4 / 6618、每卡算力表三列（FP32 26.9/23.3 TF … INT4 1721.8/1493.2 TOPS）全部渲染。
- **部署（已上线 .127）**：`static/compute.html` `1a32fc42…`（静态页每请求读盘，无需重启控制台），备份 `static/compute.html.bak-gpubenchui-1128`。
- **改动件**：`patches/gpu-bench-ui-1128.py`。

### 2026-11-28 [gpu-bench-1128] 卡算力页：各类型算力表 + 算力测试（实测）
- 需求：「卡算力 中需要显示卡的各个类型的算力，同时增加一个算力测试功能」。
- **各类型算力表**（compute.html，每卡一张）：FP32 CUDA / FP64 / TF32 Tensor / FP16 Tensor / BF16 Tensor / INT8 Tensor / INT4 Tensor，**双口径并列**——「芯片表档」（按 sm_clock_max 折算）与「观测加速档」（本会话实测到的最高 SM 频率），倍率按架构读取（GA100：TF32=8×、FP16/BF16=16×、INT8=32×、INT4=64×、FP64=0.5× FP32），并在页脚注明「折算值非实测、实测以算力测试为准」。
- **算力测试（实测）**：页面顶部新增卡片 + 「开始测试」按钮。后端把 `ops/gpu-bench.py` 通过 stdin 喂给 vLLM 容器里的 `python3`（`docker exec -i dsv41-tep4 python3 -`）执行——不落容器磁盘、不改引擎；容器内 torch 实跑 **FP32 / TF32 / FP16 / BF16 / INT8 matmul（4096²，warmup 2 + 5 次取中位）与显存带宽（copy）**，4 卡依次约 5~10 秒。结果表每卡 × 各精度实测值 + 与「芯片表档」的达成率 %，落盘 `gpu-bench-results.json`（最近 10 次，重启不丢）。
- **接口**：新增 `GET /v1/internal/gpu-bench`（状态/上次结果/历史）与 `POST /v1/internal/gpu-bench/run`（异步、并发保护、180s 超时、失败如实透传）；POST 走既有 `/v1/internal/` 口令拦截。
- **显存自适应**（本机 vLLM 已占满 80/82GB）：按每卡剩余显存自动选矩阵（≥420MB→4096，≥200MB→2048，否则 1024）与带宽 buffer（≥900MB→256MB、≥420MB→128MB、否则 64MB）；矩阵大小写进结果表，避免拿不可比的数字对比。
- **实测基线（2026-11-28，4×CMP 170HX，矩阵 4096）**：FP32 **15.1~17.1 TF**（芯片表档 23.4~26.9 TF 的 57~70%）、TF32 **104.5~106.4 TF**（~49~54%）、FP16 **204~224 TF**（~52~58%）、BF16 **199~206 TF**（~53%）、INT8 **52.9~60.3 TOPS**（torch._int_mm 路径，达成率 5~9%，页脚已注明是该路径未走满 IMMA 而非芯片上限）、显存带宽 **1588~1703 GB/s**。
- **验证**：`node --check server.js`、compute.html 内联脚本语法 0 错；线上 `POST /run` → 12s 后 `GET` 拿到 4 卡完整结果（矩阵统一 4096）；页面实测「算力测试」表 4 行 8 列、每卡「各类算力」表 7 行双口径全部渲染。
- **部署（已上线 .127）**：`server.js` `944a5d2d…`、`static/compute.html` `b410f1bd…`、`ops/gpu-bench.py`；备份 `server.js.bak-gpubench-1128`、`static/compute.html.bak-gpubench-1128`；重启 dsh-console（MainPID 1035547），引擎容器 `dsv41-tep4` 不受影响。
- **改动件**：`patches/gpu-bench-1128.py`、`ops/gpu-bench.py`。

### 2026-11-28 [cpu-persist-1128] CPU 控制页新增「开机持久化」；127 默认开机全线程（22C/44T）
- 需求：「127 默认开机就全线程 cpu 运行，帮我设置」+「在 cpu 控制标签页增加一个配置项，开机重启配置不变」。
- **现状核查**（127）：Intel Xeon E5-2696 v4，22 物理核 × 2 线程 = **44 逻辑核**，当前 `online=0-43` 全在线；历史遗留的 `offline-ecores.service` 已是 **disabled**，无 `rc.local`/crontab 等其他下线机制——「开机全线程」本身已成立，本次把它变成**有快照保障的默认**。
- **cpu-ctl 扩展**（新增 `[cpu-persist-1128]` 段）：`persist-save` / `persist-apply` / `persist-clear` / `persist-status`；
  - 快照 `/etc/cpu-ctl/persist.json`：在线核集合、调速器、逐核频率上下限、睿频开关（两通道 no_turbo / boost 自动识别）；
  - `persist-apply` 顺序：先把目标核全部上线、再下线多余核，然后 governor → 频率（先抬上限再设下限，避免「下限 > 当前上限」被内核拒绝）→ 睿频；
  - `status --json` 增加 `persist` 块（enabled / savedAt / service / onlineCount / governor / minKhz / maxKhz / turbo），控制台零额外接口即可渲染。
- **systemd**：`systemd/cpu-ctl-persist.service`（oneshot、`ConditionPathExists=/etc/cpu-ctl/persist.json`、`After=multi-user.target`、`Conflicts=offline-ecores.service`、`TimeoutStartSec=120`）；安装脚本 `ops/install-cpu-ctl-persist-127.sh`（幂等：装 cpu-ctl → 装单元 → disable offline-ecores → daemon-reload/enable → persist-save → persist-apply 自检）。
- **前端**（cpu.html）：调速器卡之后新增「开机持久化（重启后保持当前 CPU 配置）」卡——状态 / 保存内容 / 保存时间 + 「保存当前配置并启用」「立即应用」「关闭持久化」三个按钮；顶部说明改为「运行时软控制 sysfs；开机持久化可把当前配置保存为重启后自动恢复」。**server.js**：`/v1/internal/cpuctl/cmd` 白名单增加 `persist_save`（60s）/ `persist_apply`（120s）/ `persist_clear`（60s），转发 cpu-ctl 对应子命令（无任意命令注入）。
- **已保存快照**：44 核在线 · ondemand · 1.20~3.70 GHz · 睿频 on（2026-11-28 11:31:48）；`cpu-ctl-persist.service` 已 enabled 并 `start` 验证（active (exited)，journal 输出「已应用开机配置：44 个核在线 · governor=ondemand · 睿频=on」）。
- **验证**：`bash -n cpu-ctl`、server.js `node --check`、cpu.html 内联脚本 2 个语法 0 错；线上 `GET /v1/internal/cpuctl` 返回 `persist{enabled:true,service:"enabled",onlineCount:44,...}`；`POST .../cmd {"action":"persist_apply"}` 返回「已应用开机配置：44 个核在线 · governor=ondemand · 睿频=on」；页面实测卡片显示「已启用 · systemd 开机自启 / 44 核在线 · ondemand · 1.20 ~ 3.70 GHz · 睿频 on」。
- **部署（已上线 .127）**：cpu-ctl → `/usr/local/bin/cpu-ctl`（root:root 0755）；server.js `7b5b28cc…`、cpu.html `fb37120e…`，备份 `*.bak-cpupersist-1128`；重启 dsh-console（MainPID 780048），引擎容器 `dsv41-tep4` 不受影响。撤销：`systemctl disable --now cpu-ctl-persist.service` + 删单元与 `/etc/cpu-ctl/persist.json` + daemon-reload。
- **改动件**：`patches/cpu-persist-1128.py`（cpu-ctl）、`patches/cpu-persist-ui-1128.py`（server.js + cpu.html）、`systemd/cpu-ctl-persist.service`、`ops/install-cpu-ctl-persist-127.sh`。

### 2026-11-28 [usage-daypick-1128] 每日明细可选日期，下方「每小时用量」跟随所选日期（页面 r78）
- 需求：「每日明细选中每日，下面每小时用量就显示选中的日期的」。
- **前端交互**：每日明细整行可点（`cursor:pointer`、选中行淡紫背景 + 左侧 3px 色条、`title="点击查看 YYYY-MM-DD 的每小时用量"`），默认选中今天；`selectUsageDay(day)` 切换后强制重绘。每日/每小时两处重绘签名都掺入选中日期，选中变化立即反映，不依赖下一次数据轮询。
- **每小时卡按日期过滤**：图表固定画该日 **00:00–23:00 共 24 根柱**（无记录的小时按 0，语义=该小时确实没有用量，不是缺数据），x 轴每 3 小时一个 `HH:00` 标签；明细表只列**有记录**的小时（倒序、合计行保留）；标题显示「YYYY-MM-DD · 24 小时中 N 小时有记录 · 合计 X tokens」。该日整日无小时桶时如实显示「YYYY-MM-DD 没有小时级记录」。
- **后端窗口扩大**：`BILLING_MAX_HOURS` 48 → **720（30 天）**——否则每日明细里能选到的历史日期都没有小时数据；720 桶 ≈ 100KB，billing-state.json 体积可接受（现状 ~21KB）。已有小时桶不受影响，新上限从本版起生效。
- **验证**：`tests/usage-hourly-ui.test.cjs` **10/10**（新增：选中无数据日期→空态、切回有数据日期→恢复、每日行含 `data-day`/`is-selected`/点击 handler）；`tests/usage-hourly.test.cjs` **13/13**（保留窗口用例改为按 `BILLING_MAX_HOURS` 动态造 800 个桶）；`pages.test.js` 场景失败 **0**、`unit.test.js` **101/101**。线上实测：默认选中 2026-11-28（今天）、小时表显示 10:00/11:00 两行；`selectUsageDay('2026-11-27')` → 选中行切换、小时表显示「2026-11-27 没有小时级记录」；切回 11-28 数据恢复。
- **部署（已上线 .127，含一次控制台重启）**：server.js `25957506…`、index.html `c15874f0…`，备份 `{server.js,index.html}.bak-daypick-1128`；重启 dsh-console（新 MainPID 746643），引擎容器 `dsv41-tep4` 未受影响（Up 4h）。
- **改动件**：`patches/usage-daypick-1128.py`（幂等、`--check`、自动备份）。

### 2026-11-28 [usage-scrollfix-1128] 修复每日明细「滚动条拉不动」+ 滚动条可见化（页面 r77）
- 反馈：「每日明细 滚动条 无法下拉？」
- **根因**（headless Chrome 实测，不是 CSS 不滚）：滚动区本身可滚（`clientHeight 430 / scrollHeight 2170`，`scrollTop` 可写），但「今天」那一行每 500ms 都在增长 → 表格签名每拍都变 → `renderUsageDaysTable` 每次轮询都 `innerHTML` 重建 → **滚动位置被打回 0**（实测：设 `scrollTop=200`，下一拍读回 0；滚轮滚 120 同样被吃掉）。叠加 macOS 的 overlay 滚动条默认隐藏 + 8px 浅灰 thumb，用户看到的就是「拉不动 / 一拉就弹回顶部」。
- **修法**：① 签名里掺「当前分钟」——今天 / 本小时的行最多每分钟触发一次重建（数值仍更新，粒度到分钟）；② 重建前后保存/恢复 `scrollTop`（两者叠加，即使恰逢分钟边界重建也不跳回顶部）；③ `overflow-y: scroll` 始终显示、滚动条加宽到 10px、thumb 加深（`rgba(128,128,128,.45)`）+ 浅色 track；④ 每日汇总文案加「表内滚动」。
- **验证**：本地代理 + headless Chrome：设 `scrollTop=300` 等 4s 仍为 300；滚轮 150 到 450、再等 4s 仍 450；`offsetWidth-clientWidth = 11px`（滚动条可见）；今天行数值正常显示。`usage-hourly-ui` 8/8、`pages.test.js` 场景失败 0、`unit.test.js` 101/101。
- **部署（已上线 .127，无需重启）**：sha256 `63bdf5c5…`、备份 `index.html.bak-scrollfix-1128`、页面戳 r77。
- **改动件**：`patches/usage-scrollfix-1128.py`（幂等、`--check`）。

### 2026-11-28 [fastanything-1128] 用 fast-anything 做热点评估与 Rust 移植验证（结论：不启用）
- 需求：「同时用 fast-anything 优化」。
- **做法**：新增 `tools/perf-harness.js`，从 `server.js` 切片最热的纯函数 `parseMetrics`，合成 139KB 与 vLLM `/metrics` 同构的文本做真实压力。**扫描结果：`parseMetrics` share 91.0%、worth_porting=true**（其余候选都带 I/O 或随机性 blocker）。
- **移植与验证**：fast_port 记录 500 条真实调用；Rust 实现逐条对齐 JS 语义（trim 空白集合、parseFloat 前缀规则、`/^(.+?)\{(.+)\}$/` 的贪婪规则、`JSON.stringify` 的键序与转义）；`fast_verify` **708/708 通过**（500 真实 + 208 派生 + 8 边界），0 失败。
- **性能结论**：micro 基准 JS 1.64 ms/次 vs Rust 1.83 ms/次 = **0.90×（更慢）**；试过 napi Object 直接返回（0.86×）、serde_json 返回（0.90×）。**不启用**——瓶颈在跨语言边界（138KB 入参 + 1296 键对象返回），不在解析本身；该函数不是合适的 Rust 化对象。
- **踩坑（工具侧，值得记）**：fast-anything 的 `codeOnly` 不认正则字面量，函数体里的 `/^(.+?)\{(.+)\}$/` 与 `/"/g` 会让它的括号匹配器把 `{ }` / `"` 当成代码结构 → 函数体解析失败、hotspots 恒为空。解法：harness 副本里把这两处改写成语义等价形式（`\x7B`/`\x7D`、`replaceAll('"', '')`），并做结构级一致性校验。这与项目路径是否含中文无关。
- **产物**：`docs/fastanything-1128/`（README 记录完整流程与结论、`parseMetrics/` Rust 实现与 TASK、fast-anything 报告）、`tools/perf-harness.js`。`recordings.jsonl`（160MB）未入库。
- **后续方向**：缩小跨边界载荷（Rust 里直接做聚合）、或从采样缓存/子进程合并下手；控制台 CPU 的主要消耗本就不在这个解析函数上。

### 2026-11-28 [usage-ui-1128] 用量统计页界面/显示优化：长表收进滚动区、表头吸顶、汇总前置（页面 r76）
- 需求：「优化界面和显示」。
- **实测现状**（1600px 视口，r75）：每日明细把 68 天全量铺开，卡高 **2229px**、整页 **3541px**，刚加的「每小时用量」被推到 y≈3018；计费单价卡与「每日 Tokens 走势」同高 363px 但内容只有 4 行 + 图例，中部大片空白；只有 1 小时数据时 hint 写成「近 1 个有记录的小时 · 11-28 10:00 → 11-28 10:00」（首尾重复）。
- **改法**：① 长表格统一收进 `.usage-scroll` 固定高度滚动区（每日 430px = 表头 + 12 整行、每小时 300px），`thead th` sticky 吸顶（背景用 `--bg-card` + inset 阴影，否则滚过的行会从表头底下透出来）；② 每日明细标题右侧新增汇总位「共 N 天 · 合计 X tokens · ¥Y」，不用拉到滚动区底部看合计行；③ 计费单价卡改 flex 列、图例 `margin-top:auto` 贴底；④ 表格行 hover 高亮（`rgba(128,128,128,.10)`，深浅色主题通用）；⑤ 每小时 hint 单小时只写一次时间。
- **效果**：整页 **3541 → 1825px**、每日明细卡 **2229 → 513px**，两张明细表与汇总都落在一屏内；取数、轮询、指纹去重零改动。
- **验证**：本地代理 + headless Chrome 对比 r75/r76（页面高度、卡片高度、`scrollHeight/clientHeight`、sticky 计算样式、hint 文案逐项核对）；`tests/usage-hourly-ui.test.cjs` **8/8**、`tests/pages.test.js index.html` 场景失败 **0**、`tests/unit.test.js` **101/101**。过程中发现本地代理把 `static/tailwind-build.css` 的 Content-Type 写死成 JSON，导致 `.hidden` 失效、所有标签页同时展开（截图误判的风险点），已改为透传上游 Content-Type 后复测。
- **部署（已上线 .127，无需重启）**：`scp` → 两端 sha256 一致（`8938dc96…`）→ 备份 `index.html.bak-usageui-1128`（r75）→ 替换（864,169 字节）→ 线上实测 r76：pageH 1825、每日卡 513、滚动区 430/2170、sticky、汇总「共 68 天 · 合计 601.69 亿 tokens · ¥ 9485.51」。
- **改动件**：`patches/usage-ui-1128.py`（幂等、`--check` 预演、自动备份）。

### 2026-11-28 [usage-hourly-1128] 用量统计新增「每小时用量」：每小时 Tokens 走势 + 小时明细（页面 r75）
- 需求：「用量统计 标签每日用量下增加一个每小时用量」。
- **后端（server.js）**：`billing-state.json` 新增 `hours` 桶，键 = `YYYY-MM-DD HH:00`（服务器本地时间），与每日同口径（cached / uncached / output tokens + 按入账时点单价算出的费用），同一笔增量在写 day 桶时顺带写 hour 桶；只保留最近 **48** 个小时（`BILLING_MAX_HOURS`）。`/v1/internal/stats` 的 `billing` 增加 `hours` 字段（vLLM / SGLang 两条分支都加），`/v1/internal/billing/days/delete` 也一并回传；`loadBillingState` 对旧状态文件自动补 `hours = {}`（旧 days/history 原样保留，无需迁移脚本）。
- **前端（index.html）**：「每日明细」卡之后新增「每小时用量」卡——堆叠柱图（缓存命中 / 未命中 / 输出 + 右轴费用线）+ 小时明细表（最近 48 个有记录的小时，倒序，含合计行、当前小时标「本小时」）。取数**零新增接口**（随 stats 的 billing 下发，500ms 轮询不增加请求数），独立指纹 `usageHoursSig` 防抖（只有数据变化才重绘）。
- **两个口径决定**：① 图表只画「有记录的小时」（最多 24 个），**不补空桶**——本功能上线前的历史不回填，补 0 会画出一条「有 24 小时但大部分是 0」的假平线；② 小时按**服务器**本地时间归桶（与每日同一口径），浏览器时区不同时以服务端为准。初次进入（无 hours）显示占位文案，`usageHoursSig` 初值必须为 `null` 否则空数据永远不渲染（已踩：`''` 初值与空数据签名相等）。
- **验证**：新增 `tests/usage-hourly.test.cjs`（13 项，切片真实 server.js 进 vm + 假时钟：首次调用只定基线不写桶 / 增量入桶 / 跨小时分桶 / 费用口径 / 48 小时裁剪 / 旧状态迁移）；新增 `tests/usage-hourly-ui.test.cjs`（8 项：有数据出图出表、无数据出占位、相同数据不重复重绘）；`tests/pages.test.js index.html` 场景失败 **0**、`tests/unit.test.js` **101/101**（需 `ACORN_PATH` 指向本机可用 acorn 8.19）。
- **部署（已上线 .127，含一次控制台重启）**：`scp /tmp` → 两端 sha256 一致（server.js `30134ac7…`、index.html `c66cfd5c…`）→ 备份 `{server.js,index.html}.bak-hourly-1128` → `node --check` → `systemctl --user restart dsh-console`（新 MainPID 565233）。引擎是独立容器 `dsv41-tep4`（Up，不受影响）。上线实测：`/v1/internal/stats` 的 `billing.hours` 已出现当前小时桶（10:00：cached 3,577,216 / uncached 12,187 / out 22,076），`billing-state.json` 已持久化 `hours`；页面 r75 的「每小时用量」卡显示「近 1 个有记录的小时 · 11-28 10:00」、图一根堆叠柱、表一行 + 合计。
- **已知边界**：本功能上线前的历史没有小时粒度（不回填）；小时桶随 stats 轮询累加，控制台停机期间的数据会在重启后第一拍按 lastRaw 增量补进**当前**小时（停机跨越小时边界时，这段增量会落在重启时刻所在小时）。
- **改动件**：`patches/usage-hourly-1128.py`（幂等、`--check` 预演、自动备份）、`tests/usage-hourly.test.cjs`、`tests/usage-hourly-ui.test.cjs`。

### 2026-11-28 [kpi-bar-align-1128] 仪表盘 KPI 卡：全卡进度条统一到同一条水平线（页面 r74）
- 需求：「仪表盘的进度条可否统一到统一水平线上，这样协调点？」
- **问题（截图实锤）**：第一区「显存 / 内存」的条紧跟大数字（y≈205），第二区「GPU 利用率 · CPU」的条却在「数字 + 两行副标」之后（y≈241），错开约 22px；第三区「显卡功耗 · 温度」的副标又比别的区高出一行条的高度——四区各写各的，卡片看着散。
- **改法（纯布局，零取数改动）**：第二区由「数字 → 两行副标 → 两条上下摞的满宽条」改成与第一区同构的四行 2×2 网格：① label ② 两个大数字并排 ③ 两条进度条并排（各占半列、与上方数字左右对齐）④ 两个副标并排；行高/行距逐项对齐（数字 17px/1.15、条上方 4px、副标上方 2px）。第三区没有条，用 8px 占位（4px 间距 + 4px 条高）把「Watts 合计 / °C 核心最高 / °C 显存最高」压到同一条基线。改后四条条长度相同、同高同线，四区等高。
- **零侵入**：所有 id 原位保留（`utilBars` 容器、`gpuUtil` / `cpuUtil` / `gpuUtilBar` / `cpuUtilBar` / `cpuUtilSub`），`renderCpuCard`、`refreshDashboard` 的写入逻辑与取数/轮询一行没改；窄屏（<1024px 堆叠、1024–1199px 2×2）结构不变，副标 nowrap + 省略号防折行撑高。
- **验证**：headless Chrome 量 `getBoundingClientRect`——1600 / 1440 / 1366 / 1280 四个视口下四条进度条 top 全部 214.5（改前分别 214.5 / 214.5 / 235.5 / 243.5），六个副标 top 全部 220.5，四区等高 95px；线上 r74 实测条 top 218.5、副标 224.5、四区 95px。`node tests/pages.test.js index.html` 场景失败数 **0**。
- **部署（已上线 .127）**：`scp /tmp` → 两端 sha256 一致（`cf77caf2…`）→ 备份 `index.html.bak-kpibar-1128`（r73、845,438 字节）→ 替换（849,093 字节）→ `dsh-console` **不重启**（index.html 每请求读盘 + ETag，浏览器刷新即生效）。
- **改动件**：`patches/kpi-bar-align-1128.py`（幂等、`--check` 预演、自动备份 `index.html.bak-kpibar-1128`）。


### 2026-11-22 [mem-swap-1122] 内存两行位置对调：大字=已用/总量 GB、小字=百分比（页面 r73）
- 需求：「84% 与 210 / 251.6 GB 这两个位置对调」。
- **改法**：内存子块里两个值元素对调位置并换 class——`#memUtilSub`（GB 数）升成 `.kpi-value`（17px 粗体、蓝色），`#memUtil`（百分比）降成 `.kpi-sub`（12px 小字）；进度条仍在两者之间。改后与左边「GPU 显存」完全同构：`label / 容量大字 / 进度条 / 百分比小字`（显存 `316.7/320 GB` + `99% 已使用`，内存 `210 / 251.6 GB` + `84%`）。
- **id 跟内容走、不跟位置走**：`#memUtilSub` 仍写 GB 数、`#memUtil` 仍写百分比，`renderMemCard` 的取数/写入/轮询**一行没改**（只加注释说明这层对应关系，免得下次维护按位置改错元素）。
- 百分比小字保留原来的阈值着色（>85 红 / >60 橙 / 其余蓝，与进度条同色）；容量大字固定蓝色（同显存区）。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**（无测试依赖这两个元素的 class/位置，均按 id 取值）。
- **部署（已上线 .127）**：`scp /tmp` → 两端 sha256 一致（`0d5adf8…`）→ 备份 `index.html.bak-mem-swap-1122`（r72、843,248 字节）→ 替换（844,793 字节）→ `dsh-console` 不重启（MainPID 1637、start time 11-21 23:36:35 不变）。
- **上线验证**：`http://192.168.1.127:8889/` HTTP 200 / 844,793 字节、与本地 sha256 完全相同、页内 `PAGE_VERSION=20261122-r73`；真实浏览器实测「内存」区大字 `210 / 251.6 GB`（蓝）、小字 `84%`（橙，>60 档）、橙条居中，与左侧「GPU 显存」同版式。

### 2026-11-22 [pergpu-nolabel-1122] 逐卡区去掉分区标题「逐卡明细」（页面 r72）
- 需求：「逐卡明细 这几个字不要」。
- 改动一行 DOM：删掉第四分区里的 `<div class="kpi-label">逐卡明细</div>`，只留 `#gpuPerGpu` 四行数据。行首直接贴分区左沿，且与左侧三区的 `label` 同一条基线（实测 chip top 24 == label top 24，不再多一行标题把数据往下压）。
- 顺带变矮：该区内容从「标题 + 4 行」降到 4 行，卡内最高分区 113 → 95px，**整卡高度 115 → 97px**；其余三区内容、id、取数零改动。
- 「⚙ 显示设置」里的配置项名字仍是「逐卡明细」（key=`kpi.pergpu`，那是给用户认区块用的，不是页面上的文字），不需改。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**（本次只删一个 DOM 节点，不涉契约）。
- **部署（已上线 .127）**：scp `/tmp/index.html.pergpu-nolabel-1122` → 两端 sha256 一致（`7c0241b…`）→ 备份 `index.html.bak-pergpu-nolabel-1122`（r71、842,797 字节）→ 替换（843,248 字节）→ `dsh-console` 不重启（MainPID 1637、start time 11-21 23:36:35 不变）。上线验证：`http://192.168.1.127:8889/` HTTP 200 / 843,248 字节、与本地 sha256 完全相同、页内 `PAGE_VERSION=20261122-r72`；`grep 'kpi-label">逐卡明细'` 命中 0（只剩 GPU 显存 / 内存 / 利用率 / 功耗温度 四个 label）；真实浏览器实测四行 GPU0–3 首行紧贴 label 基线、卡高 97px。

### 2026-11-22 [kpi-vram-mem-1122] 显存+内存并成一区、逐卡明细搬进第四区（页面 r71）
- 需求（两句连做）：①「把内存和显存放一个卡片」（截图箭头：内存那块挪到显存旁边）；②「把 GPU0–GPU3 的数据放现在内存的位置，按图 2 那样排列」（每卡一行竖排）。
- **分区结构**（卡内四等分不变，只是内容换位）：
  - **第一区 = 显存 | 内存 左右两列**：`.kpi-sec-split` 由列向改横排、内层 `.kpi-subsec` 才是列向内容块（两块各自仍是 `label / 大数字 / 进度条 / 副标`），两列之间一条竖线 + 12px 留白。两块都是「容量 + 进度条 + 用量」，并排看最直接，且比上下堆叠矮：整卡高度 **130 → 115px**。
  - **第四区 = 逐卡明细**（原「内存」的位置）：原卡底那条横排 chip **取消**，`#gpuPerGpu` 搬进新分区 `#dashKpiPerGpu`（label「逐卡明细」），`.kpi-pergpu` 改列向 + `align-items:flex-start`，每卡一格内容宽、左对齐、竖排 4 行——就是图 2 的形态（`GPU0 99% · 79.3/80GB · 205W · 44°C / 显存 56°C`）。竖排后 chip 的「药丸」底色一并去掉（`.kpi-sec-pergpu .kpi-pergpu-chip` 背景透明、padding 1px 0）：四条浅灰胶囊不如纯文字列表干净，深色主题下也不会变成四条灰条。
  - 第二区（利用率·CPU）、第三区（功耗·温度）内容与 id 一个没改。
- **r70 那版作废**：上一轮把卡底明细条铺满整行（`flex:1 1 0` 等分），本轮按新需求直接把条取消、数据搬进分区，`flex` 相关规则随之删掉；这一版是本次需求的最终形态（r70 未上线、未部署）。
- **显示设置契约**（不迁移存量配置）：
  - `kpi.gpumem` / `kpi.mem` 两个 key 与 id 都**保留**，两块仍可各自隐藏；两列都隐时由 `dashPrefsApply` 把 `#dashKpiVramMem` 整分区收掉（否则留一条只有竖线的空格子）；`kpi-sec-first-hidden` 判据从「显存隐」松成「两列都隐」——只隐一列时另一列还在，隔线要留着；显存列单独隐藏时，内存列的左竖线用 `.kpi-subsec.dash-block-hidden + .kpi-subsec` 精确压掉。
  - 新增 `kpi.pergpu`（id `dashKpiPerGpu`）可单独隐藏逐卡区；注册表项 22 → **23**（弹窗与「隐藏 N」角标全由注册表派生，无需改）。
  - 「全隐才收」的判据同步改：外包行 `dashKpiRow` 与整卡 `dashKpiTriCard` 的收起条件从「四个 key 全隐」改成「卡内五块全隐」（含 `kpi.pergpu`）——否则只隐掉原来那四块就会把还在显示的逐卡明细一起藏掉。
  - 单卡机器：`perGpu.length <= 1` 时整区收起——renderer 同时藏 `#dashKpiPerGpu`（不只是藏内层列表，否则会留一个只有 label 的空分区）。
- **响应式中屏新增一档**：1024–1199px 四分区横排时每块只剩 ~260px，逐卡行是 `nowrap`（≈258–265px），会被挤出分区——这一档改 **2×2**（每块半行宽），第三块起去掉继承来的左竖线、改画上横线；≥1200px 仍四分区横排，<1024px 仍上下堆叠（原规则不动）。
- **实测**（Chromium headless，复用页面同款 CSS + 真实载荷 316.7/320GB · 四卡 99% · 825W · 47/59°C）：
  - 1400px：四区各 342–343px，卡 1372×**115**；逐卡行 244×17 ×4 行（左沿 x=1055 对齐分区）；1200px 四区各 295px、行宽 244 仍不溢出；**1199px 落 2×2**（每块 540px）；700px 上下堆叠、显存/内存仍两列；480px 正常。
  - 显示设置边界逐条验过：只隐显存 → 内存整列保留、无残线；两列全隐 → 分区收掉、剩余三区平分 460px/块、无贴边竖线；隐逐卡区 → 三区平分；全部隐藏 → KPI 行照旧收掉。
- **回归**：`node tests/pages.test.js index.html` **场景失败数 0**（新增 1 条场景：合并分区「只隐一列 / 两列全隐 / 逐卡区单独隐藏」三态，删掉对应实现必红）。`tests/unit.test.js` 仍因本机缺 `acorn`（require 的是另一个 checkout 的 pnpm 路径）跑不起来，属既有环境问题、与本次改动无关。
- 只动 `index.html`（CSS + KPI 卡 DOM + 一处 renderer + dashPrefsApply）与 `tests/pages.test.js`；取数 / 轮询 / tooltip / 移动页零改动。
- **上线验证**：`http://192.168.1.127:8889/` HTTP 200 / 842,797 字节，与本地 `index.html` sha256 完全相同；页内 `PAGE_VERSION=20261122-r71`。真实浏览器（headless Chromium 直连 .127）实测：显存 `316.7/320 GB`（红条）+ 内存 `84% · 210 / 251.6 GB`（橙条）**同一分区左右两列**、逐卡明细 `GPU0 99% · 79.3/80GB · 211W · 45°C / 显存 57°C` 等四行竖排在原「内存」位置，卡高 115px；5 个 `VLLM::Worker` + 1 个 APIServer 全程未变（未重启控制台）。
- **部署（已上线 .127）**：先取线上件比对，确认线上 == `git HEAD` 的 r69（两边 sha256 均为 `69c0401…`，**无分叉**，不会像 11-13 那次把别人已上线的改动覆盖掉）；`scp` 到 `/tmp/index.html.kpi-vram-mem-1122` → 两端 sha256 一致（`0ca3028…`）→ 备份 `index.html.bak-kpi-vram-mem-1122`（r69、836,457 字节）→ 替换（842,797 字节）→ `dsh-console` **不重启**（MainPID **1637**、start time 仍是 11-21 23:36:35；`index.html` 每请求读盘，前端刷新即生效）。

### 2026-11-21 [memtemp-big-1121] 显存温度升为大字：功耗·温度区变成「功耗 / 核心最高 / 显存最高」三个并排（页面 r69）
- 需求：显存温度放上面大字位置 —— 上一版只是把括号里的灰字放大，用户的真实诉求是让它和功耗、核心温度同级。
- **形态**：「显卡功耗 · 温度」区从两个大数字（`182` 功耗 / `29.0` 核心最高）改为**三个并排**：新增 `#gpuMemTemp` 大字显示跨卡最高显存温度（实测线上 `48`），副标 `°C 显存最高`。
- **语义与着色**（这一条是重点，显存温度不能用核心温度的档）：
  - 显存温度按**显存自己的阈值**红绿灯着色：`<85` 绿（正常）/ `≥85` 橙（警戒）/ `≥95` 红（危险）——与「硬件监视 → GPU 温度曲线」卡的显存警戒 85 / 危险 95 同一档，**刻意不套核心温度的 70/85**（CMP 卡显存先热，套核心档会长期误报）。
  - 核心温度固定紫色、功耗橙色，三者用颜色区分；用户一眼就能分出「核心 32 / 显存 48」是两回事。
  - 驱动不上报 `temperature.memory` 时大字显 `--`，tooltip 明说「不拿核心温度冒充」（09-22 口径）。
- **副标收口**：`#tempSub` 恢复成纯 `°C 核心最高`（上一版塞进去的「显存最高 45°C」移走了）；`#powerSub` 由「Watts（跨卡合计）」缩成 **`Watts 合计`**——三组副标并排时原来那个太长，在 267px 分区下会把三个数挤成两行；口径解释改挂 `#gpuPower` 的 title（「各卡 power.draw 相加，不含 CPU / 整机补偿值，与页头『总功耗』是两本账」）。
- 上一版 `[temp-sub-big-1121]` 的 `#tempSub` 13px 与 `.kpi-sub-strong` 高亮规则随之取消，`.kpi-sec .kpi-sub` 统一 12px。
- **实测**（Chromium + 真实载荷）：1400px 三值一行（行宽 287 / 分区内容宽 288）、卡片高 130px；1100px 行宽 242 / 内容宽 243 仍单行；<1024px 分区堆叠后整行撑满。阈值着色逐档验过：48 → 绿 `rgb(16,185,129)`、88 → 橙 `rgb(245,158,11)`、97 → 红 `rgb(239,68,68)`。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**。
- 发布：`scp` → 远端 sha256 比对 → 备份 `index.html.bak-memtemp-big-1121` → 替换 → `dsh-console` 不重启（前端刷新即生效）。

### 2026-11-21 [temp-sub-big-1121] 显卡功耗·温度区副标放大，「显存最高」那个数做成醒目数字（页面 r68）
- 需求：红框里「（最高卡 · 显存最高 45）」做大。
- **原状**：`#tempSub` 是 10px 灰字，括号里塞了「最高卡 · 显存最高 45」，既没有单位、又和前面的 `°C` 重复；显存温度在 CMP 卡上比核心更关键，却几乎看不见。
- **改法**：副标 **10 → 13px**；「显存最高」的数用 `<b class="kpi-sub-strong">` 渲染成 **14px 加粗紫色**（与上面 `29.0` 核心温度同色系，一眼区分「核心 29 / 显存 45」）；文案改为 `°C（最高卡）· 显存最高 45°C`，补上单位、去掉重复。
- **顺带**：同卡其余副标（`65% 已使用`、`GPU` / `CPU`、`Watts（跨卡合计）`、`208.6 / 251.6 GB`）一并 10 → **12px** —— 只放大温度那一行会让同一排「Watts（跨卡合计）」仍是 10px，一行两种字号看着像没对齐。
- **渲染**：`tempSub` 由 `textContent` 改为 `innerHTML`（多卡时带高亮数字），单卡机器仍走 `textContent` 的 `°C（实时）`；写入方仍按 id 取值，取数 / 轮询零改动。
- **实测**（Chromium + 真实载荷）：1400px 卡片高 127 → **130px**、温度副标 13px、高亮数字 14px（宽 18px）、副标整行宽 168px（分区 312px，不挤）；1100px 分区 267px 时副标 150px，仍单行不折。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**。
- 发布：`scp` → 远端 sha256 比对 → 备份 `index.html.bak-temp-sub-big-1121` → 替换 → `dsh-console` 不重启（前端刷新即生效）。

### 2026-11-21 [kpi-pergpu-1121] 逐卡明细合并成一条——每卡一格，利用率/显存/功耗/温度放一起（页面 r67）
- 需求：红框里那些逐卡徽章「放一堆」——同一张 GPU 的信息原先被拆在两个分区里各列一遍。
- **问题**：`GPU0` 在「GPU 显存」区出现一次（`GPU0 7% · 52.3/80GB`），又在「显卡功耗 · 温度」区出现一次（`GPU0 46W · 25°C / 显存 40°C`）。要看一张卡的完整状态得左右横跳，还占掉两处竖向空间。
- **做法**：卡片结构改成「上面四分区一行 + **卡底逐卡明细一条**」——`.kpi-tri` 改列向、新增 `.kpi-secs` 包住四个分区、卡底新增 `#gpuPerGpu`（横线分隔）。每卡一格把 **利用率 / 显存占用 / 功耗 / 核心温度 / 显存温度** 放在一起：`GPU0 7% · 52.3/80GB · 46W · 25°C / 显存 40°C`；四卡排一行，窄屏自动换行；每个 chip 带完整 tooltip。
- **渲染合并**：原来 `powerTempDetail`（功耗温度区）与 `gpuDetail`（显存区）两处各写一份的逐卡 HTML，合成**一个** renderer 写 `#gpuPerGpu`。写入方仍按 id 取值，取数、500ms/2s 轮询、看门狗零改动。
- **单卡机器**：`perGpu.length <= 1` 时整条 `display:none`——不拿单卡数值冒充「逐卡明细」（09-22 口径：没有的东西就不显示）。
- **附带效果**：四分区不再自带徽章，卡片高度 **163 → 127px**，仪表盘首屏更紧凑；四分区内容（label / 大数字 / 进度条）现在高度一致、无上下错位。
- **显示设置**：四个分区仍可逐块隐藏（隐藏后剩余分区自动平分整行，卡底明细条不受影响）；四区全隐时整张卡连同行容器一起收起；四个 key 未改、存量 `localStorage.dashHiddenBlocks` 不需迁移。
- **实测**（Chromium + 真实载荷，1400/1287/1023/700 四档）：卡 1248×127，四区各 311/312/312/312，卡底 4 个 chip 排一行；卡片下沿 294、Token 行 304；隐藏「利用率」区 → 卡 117px、其余三区平分、明细条仍 4 个 chip；隐藏四区 → 整卡收起、行容器收起；恢复默认全部复原。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**。
- 发布：`scp` → 远端 sha256 比对 → 备份 `index.html.bak-kpi-pergpu-1121` → 替换 → `dsh-console` 不重启（前端刷新即生效）。

### 2026-11-21 [kpi-back-to-dash-1121] 「传感器汇总」卡搬回仪表盘首屏、撤掉独立标签，并做布局优化（页面 r66）
- 需求：GPU 概览要放到仪表盘，布局得优化 —— 即上一版新建的「GPU 概览」标签作废，卡回到仪表盘首屏。
- **回到仪表盘**：删掉整个 `#tab-gpuoverview` 页面与导航里的「GPU 概览」标签，卡内四分区（显存 / 利用率·CPU / 功耗·温度 / 内存）原样搬回 `#tab-dashboard` 顶部——就是原先四张独立色带卡的位置。行容器 id 仍是 `dashKpiRow`、分区 id 与所有数值 id **一个没改**，`refreshDashboard` 等写入方按 id 取值，取数与 500ms/2s 轮询零改动；`switchTab` 无需任何改动（标签从 DOM 消失即从「⚙ 设置」列表消失）。
- **布局优化四处**：
  1. **显存区逐卡徽章改单列**（每卡一行）——功耗温度区本来就是每卡一行四行，两边行数与行高一致，两列正文与徽章自然对齐；原先显存区是 2×2、中间必然空一段。
  2. **徽章行钉在分区底部**（`margin-top:auto`）。这里踩到一个坑：`.kpi-sec` 原本是 block，**block 布局里 auto margin 恒为 0**，第一次改完全没生效；把 `.kpi-sec` 改成列向 flex 后才真正钉底。
  3. **内存区内容竖向居中**（只有四行、无逐卡徽章），避免上贴下空。
  4. **内边距收到 9px 12px**、卡片整体更紧凑；四区顶部 label / 大数字 / 进度条齐平。
- **显示设置**：四个 key 全部保留、存量 `localStorage.dashHiddenBlocks` 不需迁移；分组名由「GPU 概览 · KPI」改回「传感器汇总卡」；删掉上一版为标签页加的第二条兜底条 `gpuKpiAllHiddenBar`（仪表盘本就有 `dashAllHiddenBar`），四区全隐时整张卡仍会连同行容器一起收起。
- **窄屏**：<1024px 四分区上下堆叠（竖线换横线）。
- **实测**（Chromium + 真实载荷，1400 / 1287 / 1023 / 700 四档）：卡 1248×163，四区各 311/312/312/312；卡片下沿 330、Token 行 340——仪表盘首屏排布与原四卡版一致但更紧凑；<1024px 四区堆叠（161/92/91/82px）。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**（dash-prefs 6 条场景全绿）。
- 零后端改动；发布方式同前：`scp` → 远端 sha256 比对 → 备份 `index.html.bak-kpi-back-to-dash-1121` → 替换 → `dsh-console` 不重启（前端刷新即生效）。

### 2026-11-21 [gpu-kpi-single-1121] GPU 概览页再把「内存」并进同一张卡——传感器类 KPI 全放一堆（页面 r65）
- 需求：① 用户问「红框里的内容跑哪儿去了」（答：整体搬到了新增的「GPU 概览」标签，仪表盘该位置留注释）；② 传感器监控的内容可以放一堆 —— 于是把上次留下的**内存卡也并进同一张卡**，本页只剩一张卡。
- **形态**：一张 `kpi-card` 里四个等分分区 `显存 / GPU 利用率·CPU / 显卡功耗·温度 / 内存`，分区之间竖线分隔；卡内分区共用外框（各自不再带圆角/边框，内边距由 `.kpi-sec` 给）。
- **一个 id 都没改**：四个分区沿用原卡片 id（`dashKpiGpuMem` / `dashKpiUtil` / `dashKpiPowerTemp` / `dashKpiMem`），内部所有数值与徽章 id 全部保留——`refreshDashboard` 等写入方按 id 取值，取数、500ms/2s 轮询、看门狗、导出链路**零改动**；本页零新增接口零新增定时器。
- **布局**：KPI 行仍用 flex（合并卡 `flex:1 1 100%` 独占整行）。任一分区被「显示设置」隐藏后，其余分区自动平分整行——不会在栅格里留下同宽空槽。
- **显示设置（dash-prefs）**：四个 key 全部保留、`localStorage.dashHiddenBlocks` 无需迁移；**四区全隐时整张卡一并收掉**（`dashPrefsApply` 的收起条件从「三块」扩到四区，与 `kpiKeys` 同组）；只隐某一块时其余三块各 ~416px。页面副标题补一行「传感器汇总 · 一张卡四分区」，兜底条与页脚说明同步改成「四个分区」口径。
- **窄屏**：`<1024px` 四分区改上下堆叠（竖线换横线）；整行同时也是上下排（合并卡独占一行，不再有侧边内存卡被 `stretch` 拉出大片空白的问题）。
- **实测**（Chromium + 真实载荷）：1400px → 合并卡 1248×161，四区各 311/312/312/312；1023 / 900 / 700px → 四区堆叠（104/94/97/84px）；隐藏中间区 → 三区各 ~416 且只剩两条隔线；仅隐内存区 → 其余三区各 ~416；四区全隐 → 整卡收起、兜底条出现；恢复默认后全部复原。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**（dash-prefs 6 条场景全绿，含「KPI 全隐 → `dashKpiRow` 收起」「全部隐藏 → 兜底条与入口不自锁」）。
- 发布（已上线 .127）：`scp` 到 `/tmp` → 远端 sha256 比对 → 备份 `index.html.bak-gpu-kpi-single-1121` → 替换 → `dsh-console` **MainPID 1696 未变**（前端改动刷新即生效，按 docs/PATCHES.md 口径不重启）；线上实取 832KB 级别页面、`PAGE_VERSION=20261121-r65`，浏览器实测「GPU 概览」四区渲染正常（显存 `316.5/320 GB`、功耗 `183 W`、内存 `84%`）。

### 2026-11-21 [gpu-kpi-merge-1121] GPU 概览页三张 KPI 卡合并成一张卡（页面 r64）
- 需求：把显存 / GPU 利用率·CPU / 显卡功耗·温度 这三张红框卡做成**一张**卡（内存卡仍独立）。
- **做法**：三块内容原样搬进同一个 `.kpi-card`（`dashKpiTriCard`），成为卡内三等分的分区 `.kpi-sec`，分区之间一条竖分隔线；外层卡去掉内边距（否则分隔线会与外框内边距叠出双层留白），内边距改由分区给。内存卡保持独立卡片。
- **一个 id 都没改**：三个分区沿用原卡片 id（`dashKpiGpuMem` / `dashKpiUtil` / `dashKpiPowerTemp`），内部所有数值与徽章 id（`gpuMemory` / `gpuMemoryBar` / `gpuUtil` / `gpuPower` / `gpuTemperature` / `gpuDetail` / `powerTempDetail` / `memUtil` …）全部保留——`refreshDashboard` 等写入方按 id 取值，**取数、500ms/2s 轮询、看门狗、导出链路零改动**。
- **KPI 行由 tailwind 栅格改 flex**：合并卡 `flex:3`、内存卡 `flex:1`，宽度比例与合并前的「三张 : 一张」一致。改成 flex 是为了边界状态：栅格里隐藏一个格子必然留下同宽空槽，flex 下被隐藏的那张自动让位、剩下的吃满整行。
- **显示设置（dash-prefs）照旧逐块可控**：三个 key（`kpi.gpumem` / `kpi.util` / `kpi.powertemp`）全部保留，`localStorage.dashHiddenBlocks` 无需迁移；三块全隐时整张合并卡一并收掉（`dashPrefsApply` 里加了一条 `dashKpiTriCard` 收起逻辑，与 `dashKpiRow` 同一套边界处理）；只隐内存卡时合并卡吃满整行。分组名从「GPU 概览 · KPI 卡」改为「GPU 概览 · KPI」，描述里写明各块是合并卡的第几区。
- **两条边界铰到实测才发现的问题**：① 首块（显存区）被隐藏后，第二块的 `border-left` 就贴在卡片外框上，看起来像多画了一条竖线——由 `dashPrefsApply` 打的 `kpi-sec-first-hidden` 类精确压掉这一条，其余分区之间的隔线不受影响；② `<1024px` 时若仍左右并排，合并卡堆叠后很高、内存卡只有四行却被 `stretch` 拉到同高，右侧空一大片（截图实锤「像坏掉了」）——现窄屏整行也改上下排，内存卡落到合并卡下方、吃满宽度；卡内三块同时改上下堆叠（竖线换横线），否则每块只剩 ~180px、`GPU0 46W · 25°C / 显存 40°C` 这种徽章会被挤成多行把卡片撑高。
- **实测布局**（Chromium，真实载荷）：1400px 宽 → 合并卡 910×161（三区各 ~303），内存卡 329×161；1023 / 900 / 700px → 整行上下排、合并卡三区堆叠（104 / 94 / 97px），内存卡 85px 吃满宽度。隐藏中间区 → 两区各 ~453 且只剩一条隔线；仅隐内存卡 → 合并卡 1248px 吃满整行；三块全隐 → 合并卡收起；四张全隐 → 兜底条出现；恢复默认后全部复原。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**（dash-prefs 的 6 条场景全绿，含「KPI 全隐 → `dashKpiRow` 收起」「全部隐藏 → 兜底条与入口不自锁」，注册表 id 命中检查未报 `miss`）。
- 零后端改动、无需重启控制台：`index.html` 每请求读盘，刷新即生效（`PAGE_VERSION=20261121-r64`）。

### 2026-11-21 [gpu-overview-1121] 仪表盘顶部四张 KPI 卡独立成「GPU 概览」标签（页面 r63）
- 需求：把仪表盘顶部红框那四张 KPI 卡（GPU 显存 / GPU 利用率·CPU / 显卡功耗·温度 / 内存）做成一个标签。
- **做法（纯前端搬移，不动数据链）**：导航在「仪表盘」右侧新增标签「GPU 概览」（`data-tab="gpuoverview"`），四张卡连同逐卡徽章（GPU0/1/2/3 的 `7% · 52.3/80GB`、`47W · 26°C / 显存 41°C`）DOM **原样**迁进 `#tab-gpuoverview`，**元素 id 一个没改**。
- **为什么取数/轮询零改动**：所有写入方都是按 id 取值（`refreshDashboard`/`_doRefreshDashboard`、`renderEnergyCard`、`updateHdrFromGpu` …），而 `startDashboardTimers()` 无条件启动、不判当前激活标签——所以切到本页**不额外发任何请求**，数值是同一份（stats 500ms / gpu_info 2s），切回仪表盘也连续。本页零新增接口、零新增定时器、零后端改动。
- **进导航即生效**：`switchTab` 按 `data-tab` 找 pane、按 `data-tab` 打高亮，无需改逻辑；`⚙ 设置`（tab-prefs）弹窗按 `.nav-tab[data-tab]` 枚举，新标签自动出现在勾选列表里，可单独隐藏（隐藏只设导航项 `display:none`，pane 不动，取消勾选即原样恢复；仍有「至少保留一个」防自锁）。
- **与「显示设置」（dash-prefs）对齐**：四张卡的 key/id（`kpi.gpumem` / `kpi.util` / `kpi.powertemp` / `kpi.mem`）**全部保留**——存量的 `localStorage.dashHiddenBlocks` 继续生效、不做迁移；只把弹窗里的分组名从「KPI 卡」改成「GPU 概览 · KPI 卡」并补上描述里的归属标签。`#tab-gpuoverview` 页头就地再给一个「显示设置」入口，并新增 `gpuKpiAllHiddenBar` 兜底条（四张全隐时出现 + 「恢复显示」按钮，由 `dashPrefsApply` 置显隐）——本页于是和仪表盘同样是「两处入口，不会自锁」。
- **CSS**：`#tab-dashboard` 的紧凑化选择器（`.mb-6`/`.gap-4`/`.mt-2`）扩成 `#tab-dashboard, #tab-gpuoverview`，否则四张卡回到 tailwind 原始 margin/gap，观感与改造前不一致；`#tab-dashboard` 1280px 的「Token 卡占 3/4 列」比例保留（只是删掉已失效的「与『内存』卡逐列对齐」注释——`内存` 卡已不在本页）。
- **导航排版（本轮验证中实测发现并修掉的真缺陷）**：17 个标签在 1280px 内容宽里放不下，第一版只给 `.nav-tab` 加了 `flex:none`/`nowrap`，漏了齿轮 `.nav-prefs`——它被挤到 45px 宽后「⚙ 设置」竖排成三行（自然高 82.5px），flex 的 stretch 把整条导航从 69px 顶到 84px，连带**所有标签一起变高**（1287 / 1500 / 1920 三种视口都复现，截图为证）。修法三条：① `.nav-prefs` 同样 `flex:none` + `white-space:nowrap`，两侧都钉住不压缩；② 标签密度收紧到 `padding:12px 10px` / `font-size:13px`（实测宽度合计 1191.8 + 齿轮 = 1206.7，1280 内容宽余量 ~25px；保持 14px/20px 则合计 1438px、超 206px），导航现在 47px，比改动前的 69px 更矮——那 69px 本来就是旧版 15 个标签被挤压后两行文本撑出来的；③ `.nav-inner` 加 `overflow-x:auto`（滚动条隐藏，同 r58 页头胶囊手法）作为窄窗口兜底：<1280px 时宁可横向滚动，也不让标签折行把导航高度随窗口宽度跳变（旧版 1200px 视口导航就是 90px 的三行形态）。
- **仪表盘侧**：只留下一条指向注释（原位置不再渲染 KPI 行），其余区块与顺序不变；`dashKpiRow` 这个 id 沿用（dash-prefs 注册表与 `tests/pages.test.js` 都以此为契约，改名要同步改那两处，故不动）。
- 回归：`node tests/pages.test.js index.html` **场景失败数 0**（含 dash-prefs 全部 6 条场景：未配置全显示 / 单区块隐藏 / KPI 四张全隐→`dashKpiRow` 收掉 / Token+能耗同隐→整行收掉 / 全部隐藏→兜底条出现且入口不被藏 / 脏配置过滤），dash-prefs 的注册表 id 命中检查未报 `miss`（说明四张卡仍在 DOM 里、只是换了页签）。
- 零后端改动、无需重启控制台：`index.html` 每请求读盘，浏览器刷新即生效（`PAGE_VERSION=20261121-r63`）。

### 2026-11-17 [prefill-total-row-1117] 并发请求卡「预填充中」的 token 总数改成按各自请求算（进度条不再失准，页面 r62）
- 现象（用户报）：并发请求卡里每条「预填充中」行显示的 `已算 / 总数 tok 待算`，总数**都一样**且随上一批请求完成而变；进度条于是"不正常"——短请求一进来就 100%，长请求永远走不到头，谁也看不出这一行到底还要算多少。
- **根因**：vLLM 路径的总量取的是「上一批 prefill 的平均值」（`rt.lastPrefillUncached || avgUncachedTokens`），不是这一条请求自己的 prompt。并发时各请求 prompt 长短相差几十倍（实测线上 156k–312k token 混跑），同一个平均总量对每一行都是错的。SGLang 路径虽用 `e.promptTokens`，但 ① 字符估算系数一律 0.9 tok/字符（英文/代码 prompt 高估 ≈3.6×）；② 只认 `messages` 字段，`/v1/completions`（`prompt`）、`/v1/responses`（`input`）与 `tools` 定义一律估出 0 → 总量 0 → 前端连进度条带「tok 待算」都不显示；③ 并发时每请求日志 `#cached-token` 真值配不上组，回落"全局命中率 × prompt"，对 0 命中的新请求是错的。
- **口径统一到一个入口 `resolvePrefillTotalUncached()`（vLLM / SGLang 两条路径共用）**：总量 = 本请求 prompt − 命中估算。① 有本请求 prompt（代理 tee 在转发时捕获的 body）→ 用它，**绝不拿批次平均值冒充**；② 命中扣减优先本请求真值（引擎每请求记录 / 日志 `#cached-token`），无真值按「近 1h 逐请求命中率中位数」近似（前端标「估」）；③ 直连后端（不经 8889、没有 tee 条目）才回落聚合平均值，并**冻结首见值**（分母不再随批次完成跳动）；④ 有 prompt 时总量至少 1（全命中也不给 0，避免前端 0/0 整条进度条消失）。
- **命中系数为什么取中位数 `recentPerReqCacheRatio()`（三选一，都实测过 .127）**：① 引擎累计命中率（`prompt_tokens_by_source`）混着历史流量形态，且是"总量平均"，不是单请求预期；② 近 1h **token 加权**命中率同样被少数大 miss 拉偏——实测 97.5%，而典型请求（prompt 240k）真值 99.8%：拿 97.5% 摊 24 万 token 会凭空多出近 6000 token 假待算量，进度条爬一格就进 decode；③ 近 1h **逐请求命中率中位数**（本实现）= 实测 99.7%（p10 97.3% / p90 99.92%）→ 典型 240k prompt 待算 ≈ 700，与引擎实算量同量级。单条请求仍可能整段 miss（全新 prompt 真值 0 命中）：此时估算偏小，由 `growPrefillTotalWhilePrefilling()` 用实测已算量把分母顶上去自校正——**宁可低估（能自愈），绝不把"平均 miss"当每一条都得算**。读法与「0 命中占比」徽标同一手法：只 tail 1MB、20s 结果缓存、脏时钟记录剔除；无文件/不足 3 条记录 → undefined，回落引擎累计口径。
- **行 → 本请求 tee 条目**：新增 `liveIndexByCrid()`（每拍建一次）+ `liveEntryForRow()`，按 `boundLive → crid → taskId→__taskCrid→crid` 三级绑定取该行所属请求的 Live 条目（`promptTokens`）；直连流量返回 null，如实回落聚合口径，不编造。
- **prompt token 估算重做 `estimatePromptTokens()`**：吃进 `messages`（含多模态 parts 与 tool_calls arguments）/`prompt`/`input`/`system`/`tools` 五类字段；系数改为 CJK 0.7 / 其余 0.25（与 `estimatePieceTokens` 同源，英文≈4 字符/token）。
- **prompt token 真值补口 `refreshPromptTokens()`**：旧实现只打 SGLang 的 `/v1/messages/count_tokens`，vLLM 上该路径 404 → 永远停在字符估算。现按序尝试 ① `/v1/messages/count_tokens`（SGLang）② `/tokenize`（vLLM 官方口，`{"count": n}`，支持 messages 或 prompt），首个成功即止；串行而非并发双打（多打一次就是多 tokenize 一遍 prompt）。容器化引擎带鉴权时自动带 `Authorization`（复用 `modelDetailModule.engineHeaders`，与 `/v1/models` 探测同源）。
- **大 prompt 不烧引擎 CPU**：实测 `/tokenize` 延迟随长度线性（10k 字符 ≈30ms、65k ≈140ms、222k ≈430ms），线上 prompt 常年 15–30 万 token，每条多一次 0.5–1.3s 的 tokenize 会占住引擎 API server 的串行 CPU，6 并发就是数秒额外排队——拿进度条精度换吞吐不值得。故**只对估算 ≤16k token 的请求**取引擎真值（延迟 <100ms），大 prompt 用字符估算（前端标 `≈`），真值改由**回包 `usage.prompt_tokens` 补**（引擎自己算的，零额外成本；`teeSseStream`/`teeJsonStream` 在 `choices` 判空之前处理 usage 帧——usage 帧通常 `choices: []`，顺序错了会整帧丢弃）。
- **已算量计时锚**：预填充行首次被观察到处于 prefill 的时刻（`ppStartAt`/`_ppStartAt`）取代「自出生起算」的 `liveElapsed`/`elapsed`。旧实现按出生起算含排队几十秒，分摊速率 × 排队时长直接把已算量顶到总量 → 进度条一开就 100%（并发场景尤甚）。
- **自校正**：仍在预填充却 `done ≥ total` ⇒ 总量被低估，把分母抬到 `done / 95%`，进度条不会在预填充中途钉死 100% 干等；进入 decode 后仍由"冻结为终值"接管。引擎每请求真值行（`prefill_exact`）不抬。
- **诊断字段**（前端不消费，curl 排障）：`prefill_total_src`（`row` 本请求 prompt / `agg` 聚合兜底 / `eng` 引擎真值）、`prefill_prompt_tokens`（该行请求的 prompt token 数）。
- **前端（页面 r62）**：预填充行 meta 现在同时给两个数——`prompt 10,361 tok`（该请求自己的输入长度，可与 API 回包 `usage.prompt_tokens` 对上；字符估算时带 `≈`，别让人拿估算值去逐字对数）与 `32 / 34 tok 待算`（进度条分母）；decode 行同样带 `prompt N tok`。进度条与 meta 都挂 tooltip 写明口径（prompt × (1−近期中位命中率)、实测已算量如何分摊、未命中时会自动抬分母）。GPU 排队·处理卡里的预填充块（同一套 `prefill_total_uncached/done`）随之一起修正。
- 回归：`unit 101/0`（存量断言同步：`estimatePromptTokens` 多模态 parts 由 90 改为 25，系数变更如实改写）；`pages 0 失败`（新增场景：并发两条预填充请求 4000/60000 → 分母各自出现、批次平均值 1200 不得成为分母、进度条宽度 25% / 2%、`prompt 4,000 tok` / `prompt 60,000 tok` 可见、tooltip 标「本请求自身口径」；**变异自测**：把 meta 里的 prompt 段删掉 → 场景变红）；新增集成回归 `tests/prefill-total.test.js`（`node tests/prefill-total.test.js`）**8/0**——从 `server.js` 整段切出 `computeConcurrencyDetails` / `buildSglangActiveRequests` 在 vm 里喂合成 metrics + 合成 live 流跑真函数，覆盖：代理并发各行按自身 prompt（4000/60000）、1s 内不得到 100%、守恒分摊不越界、直连流量聚合兜底且多拍不跳、引擎真值 20000−5000=15000、decode 行 30000/30000 冻结、SGLang 同口径 + `#cached-token=0` 真值不得被全局命中率错减。**变异自测**：把 vLLM 总量改回 `rt.lastPrefillUncached || avgUncachedTokens` → 立刻 2 条变红（"短请求总量 1200，应为 4000"、"decode 行总量应 30000，实得 1200"），恢复后 8/0。
- **部署（已上线 .127）**：按 09-19 纪律走 `scp /tmp` → 远端 `node --check` → 备份 → 替换 → `systemctl --user restart dsh-console`。`server.js` 四次迭代（batch-average→累计命中率→中位命中率→usage 补真值 + 大 prompt 不 tokenize），备份 `server.js.bak-prefill-total-1117` / `.r1` / `.r2` / `.r3`、`index.html.bak-prefill-total-1117` / `.r2` / `.r3`，控制台 MainPID 4054843；`index.html` 每请求读盘（817,447 字节，`PAGE_VERSION=20261117-r62`），刷新即生效。**引擎 pid 3884968 / 5 个 Worker 全程未变**（`KillMode=process`）。
- **上线验证（真实引擎 + 真实代理链）**：① `/tokenize` 在这台引擎可用且免鉴权（`{"count": N}`）；② 并发三发（367 / 2551 / 9271 token）：三行总量分别为 **11 / 72 / 263**（各自 prompt × (1−中位命中率)，互不相同；旧口径三行同一个批次平均值），`prefill_prompt_tokens` 与引擎 tokenize 真值逐个相等（367 / 2551 / 9271）；③ 直连流量仍标 `agg` 并冻结；④ decode 行冻结为 `N / N` 不再归零；⑤ 近 1h 中位命中率实测 0.997（p10 0.973 / p90 0.9992），典型 240k prompt 的待算量 ≈ 700，与引擎 `prompt_tokens_by_source` 的未缓存增量同量级；⑥ 门控生效：小 prompt（1589 token）行走 `row`+`exact=true`（与回包 usage 逐字相同），大 prompt（39629 token）行走 `row`+`exact=false`（字符估算 ≈52802，不调 /tokenize），同一 prompt 再发一次后引擎回包 usage 把该行补成 `exact=true / 39629`；⑦ 两条内容不同的大 prompt 连发，第二行 prompt 为 27570（本请求估算），未串到第一条的 35193 —— 行↔请求归属未因新增 prompt 字段而错位。
- 回滚：`server.js.bak-prefill-total-1117`（首版）+ `index.html.bak-prefill-total-1117`（首版）；无配置文件、无落盘数据、无新增接口、无新增依赖（只多一次引擎 `/tokenize` 调用，tokenize 本身是毫秒级）。

### 2026-11-16 [pd-gpuw-1116] 预填充/输出走势图新增 3/10/30/60 分钟窗口 + GPU 总功耗曲线（页面 r61）
- 需求：仪表盘「预填充 → 输出 token 走势」① 增加 3 / 10 / 30 / 60 分钟显示长度；② 增加一条 GPU 总功耗曲线。
- **窗口切换**：`PD_WINS` 四个档位（与两张 GPU 曲线卡同一套按钮样式与交互），存 `localStorage.dsh_pd_win`，**缺省 3 分钟 = 改造前的行为**（存量使用者无感）；X 轴刻度步长随窗口 30s / 120s / 300s / 600s（固定 30s 的话 1 小时窗口会塞 120 个标签糊成一团）。
- **服务端裁剪（顺带的性能修复）**：`/v1/internal/pd-series` 新增 `?win=`（钳 30–7200s，窗口外多带 10s 让首点落在左沿）。此前每次把 2 小时 **7200 点整包**发给 500ms 轮询（约 180KB/次 ≈ 360KB/s，白耗浏览器与服务端）；选 3 分钟窗口后只发 180 点，**响应量降一个数量级**。
- **GPU 总功耗曲线**：后端新增 `gpuTotalPowerSeries()`——把 `__gpuPowerHistory`（与硬件监视页「GPU 功耗曲线」卡同源同拍）里**全部卡**同一秒的 `power.draw` 相加 = 该秒 GPU 总功耗；`wall_w` = 全卡 `power.limit` 合计（静态帧未就绪为 `null`，**不拿 300W×卡数 之类的估算冒充真墙**）。口径写死：**只算 GPU**，与能耗页「整机估算总功耗」是两本账，所以曲线叫「GPU 总功耗」而不是「整机功耗」。
- **缺卡不补**：某秒只有 n 张卡有值就只加这 n 张，并把 n 一并带回（曲线会塌一小截，宁可显小也不拿旧值补，09-22 铁律）；一秒一个有效值都没有就不落点。
- **三条曲线三条轴**：左轴预填充（蓝 tok/s）、右轴输出（橙 tok/s）、右轴第二列 GPU 总功耗（绿 `#10b981` W）。**刻意分两列**而不是挤在同一列——橙色读作 tok/s、绿色读作 W，单位混读比没有轴更糟。输出/功耗轴都用 **p95 稳健刻度**（窗口内一次突发尖峰不该把常态曲线压扁，超刻度值钳顶）。
- **功耗墙**：虚线 + 角标只在数据爬到墙 50% 以上才上图（与硬件监视页「GPU 功耗曲线」卡同一条哲学：怠载几十瓦的起伏不该被上千瓦的墙定档压平），平时墙值与「为何不上图」写进图例 tooltip。
- **诚实性**：三条线同走 EMA(α=0.3) 因果平滑、缺口 >3s **只重置基线**（沿用本卡既有约定：跨缺口直连，断线留白语义只属于 GPU 曲线卡，两处刻意不同）；`0` 照画（引擎/GPU 空载的真实值），缺口不落 0。
- 回归：unit 93/0（+6：全卡相加与 n / 缺卡显小 / 无有效值不落点 / 垃圾帧不炸 / 墙合计 850 / 无墙 null）；pages 场景失败数 0（+4：默认 3 分钟 + 绿线第三轴 W 刻度 + 墙线角标、切 10 分钟取数与刻度不糊、关掉绿线与绿轴消失且主力两线受影响=0、怠载墙线不上图）。**做了 3 组变异自测**：不画绿线 / 去掉墙 50% 门限 / 忽略窗口参数，各自让对应场景变红。
- 同一环境下 PITFALLS 记录一条测试坑：`toLocaleTimeString([], …)` 在 Node 桩里是 en-US，输出带 `AM/PM`，断言若按 `HH:MM:SS` 精确匹配会假失败；且仪表盘 500ms 轮询会重复重画，记录器是累加的，断言时间刻度必须**去重**后计数。
- 部署（已上线 .127）：先与线上 diff（无分叉，仅本次改动）→ scp `/tmp` → 远端 `node --check` → 备份 `server.js.bak-pd-gpuw-1116` / `index.html.bak-pd-gpuw-1116` → 替换 → `systemctl --user restart dsh-console`（MainPID 387554，**引擎 3868301 未变、5 个 Worker 都在**）。
- 上线验证：`PAGE_VERSION=20261116-r61`；`/v1/internal/pd-series?win=180` 返回 `{now_s, points, power, wall_w, win_s}`，4 张卡总功耗实测 ≈ **908 W**（`n:4`、`wall_w=1200` = 4×300W），`win=3600` 同样正常；**响应体 996 字节**（改造前 7200 点整包 ~180KB）；真实浏览器实测：默认 3 分钟 → 绿线与右轴第二列 W 刻度（0W/306W/612W/918W/1.2kW）同屏、墙线角标「全卡功耗墙 1200 W」在数据达墙 50% 以上时上图；点「10 分钟」→ 副标题与取数窗口同步、时间刻度变 120s 一格且不糊；取消「总功耗」→ 绿线/绿轴/绿图例一起消失、蓝橙两线不变，再勾回立即恢复。
- 回滚：`server.js.bak-pd-gpuw-1116` + `index.html.bak-pd-gpuw-1116`；无配置文件、无落盘数据。

### 2026-11-16 [gpu-tokcurve-1116] GPU 温度 / 功耗曲线新增「token 生成吞吐」叠加橙线（页面 r60）
- 需求：在「GPU 温度曲线」「GPU 功耗曲线」两张卡里加一条生成吞吐曲线——此前只能两张卡来回切、靠时间轴脑补「温度/功耗爬到哪儿时产出是多少」。
- **零新增采样**：数据源直接复用仪表盘 PD 动态图已在用的 `global.__pdSeries` 逐秒桶（ticker 每秒把各端口 `lastSecond.tokens` 累加进该秒桶，见 `samplePortMetrics` 尾部），后端随 `gpu-temp` / `gpu-power` 载荷下发成 `tokg` 子序列（`points[].v` = 该秒全部实例生成 token 数 ≈ tok/s；统计在**原始逐秒桶**上算、抽稀到 ≤300 点，与温度/功耗主序列同一套手法）。因此零新增 nvidia-smi、零新增引擎请求，且与 PD 图**同源同色**（`#fb923c`），不会出现「同一个吞吐两处数字打架」。
- **前端两卡共用一个 `drawGpuTokOverlay`**（不各写一份，免得口径漂移）：右轴独立缩放（0 起、**p95 稳健刻度**——窗口内一次突发尖峰不该把常态曲线压扁，超刻度值钳在顶端，与 PD 图双轴同一条理由）；橙线画在网格/阈值线之后、逐卡序列之前（它是背景参照，不盖主曲线，也顺带让「最后 N 组 stroke = 逐卡序列」的既有绘制断言口径不变）；开关存 `localStorage.dsh_gpu_temp_tok` / `dsh_gpu_pow_tok`（**缺省开**，需求就是加这条线）；图例给 现值/峰（含时刻）/均，卡内 meta 写明口径，卡片标题副行也标出橙线。
- **诚实性口径（09-22「宁返 null」铁律的镜像）**：`0` 是**真实测量值**（引擎在跑但这一秒没吐 token，如空转/排队中）→ 照画在 0 上；**缺桶才是缺口**（引擎没起 / ticker 没采到）→ 断线留白、不拿 0 顶替。两者绝不能混：把 0 当缺口会抹掉「确实卡住了」的证据，把缺口画成 0 会造出「吞吐归零」的假象。无任何采样时图例写「无采样（引擎未起 / ticker 未采到）」，不以 0 冒充。
- **同批修 ticker 侧一个「同一秒重复计数」缺陷**：PD 桶此前只要 `tk.lastSecond` 存在就累加；采样抖动让同一秒跑两轮时，第二轮因 `now - tk.lastTime < 500` 不换 `lastSecond`，却仍把**上一帧** tokens 再加一遍 → 该秒桶吞吐虚高一倍（PD 图与橙线一起虚高）。现按 `lastSecond.at` 新鲜度 ≤3s 才计入，陈旧帧跳过 = 该秒不建桶（曲线断线留白）。
- **回归**：unit 87/0（+10 新组 10b：窗口过滤/抽稀 ≤300、`0` 保留成点、缺桶不造点、统计在原始桶上（单桶 5000 尖峰不被抽稀抹平）、非数值/负数不冒充、空 `__pdSeries` 不报错、payload 口径字段、`gpuTempPayload.tokg` 与主序列互不干扰）；pages 场景失败数 0（+5：橙线右轴 tok/s + `#fb923c` 描线 + 逐卡序列不受影响 + 图例/meta、缺桶断线、全 0 照画、开关关闭不画不留白、功耗卡同款）。**做了 3 组变异自测**：把 0 当缺口丢掉 → 「全 0」场景变红；去掉时间缺口断线 → 「缺桶」场景变红；不调 `drawGpuTokOverlay` → 两个叠加场景变红，确认断言不是空转。
- **真实浏览器验证**（Chrome 157 headless + CDP，本机无 NVIDIA 卡 → 用页面级 fetch 桩喂真实形态合成载荷）：两张卡上橙线与右轴 tok/s（0/101/203/304/406）同屏、见「18~48 段有请求 → 温度/功耗抬升、吞吐随之起伏、结束后归 0」；取消勾选后橙线与右轴**双双消失**且温度/功耗主曲线逐像素不变、meta 同步去掉橙线说明；再勾回来立即恢复（开关存 localStorage，轮询不会冲掉）。
- **部署（已上线 .127）**：`server.js`（需重启 dsh-console）+ `index.html`（每请求读盘即生效）。按 09-19 部署纪律走 `scp /tmp` → 远端 `node --check` → 备份 `server.js.bak-tokcurve-1116` / `index.html.bak-tokcurve-1116` → 替换 → `systemctl --user restart dsh-console`。
- **部署前抓到「本地/线上分叉」**：先 `scp` 线上两件回来 diff，发现线上比本地多 `[model-detail-1110]`（`model-detail.js` + `engineHeaders`）、DSV4.1 配置标签、`dashMeta`/`activeRequestsList` 等改动——直接覆盖会把别人已上线的功能打掉（与 09-23 那次分叉同型）。故改为**以线上为基线打补丁**（`git diff` 生成的 hunk 用 `patch` 应用到线上副本，18 个 hunk 中 17 个直接成功，仅 `PAGE_VERSION` 因线上行尾是 `r59-dashprefs` 手工补），再对「线上+补丁」跑全套回归（unit 87/0、pages 0 失败）后才上传。部署后把线上两件回写进仓库并把 `model-detail.js` 一并入库（仓库与线上一致，避免下次重复踩分叉）。
- 上线验证：`PAGE_VERSION=20261116-r60`；`/v1/internal/gpu-temp?win=300` 与 `gpu-power` 均带 `tokg`（`src=pd-series.gen`、`sample_s=1`，实测峰值 590 tok/s，末 6 桶 203→262→268→590→261→311）；控制台重启后 **引擎 pid 3868301 未变**（`KillMode=process` 生效，`VLLM::Worker` 5 个进程仍在）；真实浏览器打开 `192.168.1.127:8889` → 硬件监视页四张卡（GPU0–3）温度/功耗曲线上均出现橙线与右轴 tok/s，勾选框默认已勾，取消勾选即刻消失。
- 回滚：纯新增前端叠加层 + `tokg` 载荷字段 + ticker 新鲜度判据；不需要清配置文件或落盘数据。

### 2026-11-16 [bench-auth-1116] 受管容器实例 :8000 的基准测试补 API Key

- 容器引擎的 `/v1/models` 与基准请求需要 `Authorization`，此前 bench 对受管实例裸发请求恒 401；改为统一走服务端密钥发现链（cmdline `--api-key` → `/proc/<pid>/environ` → `docker inspect`），密钥不出服务端。
- 验证：容器实例上单流/并发压测恢复正常出数，页面与 `bench-results/` 落盘一致。

---

### 2026-11-13 [dash-prefs-1113] 仪表盘新增「显示设置」配置项（哪些信息可显示 / 隐藏，页面 r59）
- 需求：仪表盘上再增加一个配置项，配置哪些信息可以显示、哪些隐藏。落在页头「⚙ 显示设置」，弹窗按 **4 组共 22 项**勾选：页头与操作（总功耗 / 数据截至）、KPI 卡（GPU 显存 / GPU 利用率·CPU / 显卡功耗·温度 / 内存，逐张可控）、主要区块（Token 吞吐 / 能耗·电费 / PD 走势图 / 费用统计 / 性能指标格 / GPU 排队·处理 / 并发请求+最近完成请求 / 系统详情）、指标格内单项（TTFT / TPOT / pp TPS / tg TPS / MTP 命中率 / KV Cache / 二级缓存·CPU / 已缓存 token）。
- **口径与 10-16 的 tab-prefs 一致，不另起一套机制**：单一注册表 `DASH_BLOCKS` + `DASH_METRIC_ITEMS` 是全量真值——配置项、id、分组、默认值只写这一处，弹窗渲染、应用、角标统计全部由它派生（增删区块只改注册表，不留散落 if 分支）。存 `localStorage.dashHiddenBlocks`（存「被隐藏的 key」），**仅本浏览器生效、零后端改动、零重启**，`index.html` 每请求读盘即生效。
- **默认行为零漂移**：未配置 = 全部显示，与改造前逐像素一致，存量使用者无感知；实测 22 项元素全部命中、`display` 均非 none。
- **隐藏只影响渲染层**（09-22 / 10-29 铁律：显示偏好不得反向影响数据链路）：只给容器加 `.dash-block-hidden { display:none !important }`，**不动内联样式、不删 DOM、不改取数 / 轮询 / 导出**，切回即原样恢复。加 `!important` 是必须的——KPI 卡与指标格自身带内联 `display:flex`，纯类选择器会被内联样式压过去（同 tailwind-build 的层叠顺序）。真实浏览器实测：隐藏 6 个区块后，15 个只读接口（energy / gpu / gpu-ecc / gpu-temp / gpu-power / hotswap / net / disk-trend …）**全部继续推进**，取数链零影响。
- **配置健壮性**：读配置时按注册表过滤未知 key（删掉或改名的旧配置自动失效，不会永久隐藏一个不存在的区块）；坏 JSON / 非数组一律降级为空数组；隐私模式下写 localStorage 抛错只降级为「不记忆」，绝不拖死页面。实测脏配置 `["ghost.key","block.billing",123]` → 过滤为 `["block.billing"]`，无关区块不被误伤。
- **边界状态补齐（隐藏 ≠ 留白）**：① KPI 四张全隐 → 外层栅格行 `dashKpiRow` 一并收掉，否则会留一条只有 gap 的空行；② Token 卡与能耗卡同时隐 → `dashTokenRow` 同隐，只隐其一则保留行（两张卡共用一行）；③ **全部隐藏时** `dashAllHiddenBar` 兜底条出现并给「恢复显示」按钮，页头入口常驻且带「设置 · 隐藏 N」角标——两处入口保证不自锁（与 tab-prefs 刻意不同：导航必须留一项否则无法操作，仪表盘允许全隐藏）。真实浏览器实测各配置组合下**零空壳 / 零空洞**，指标格只剩 1 项时该项自动铺满整行（1248px），不留半宽残条。
- 注册表同时导出 `window.__dashPrefsRegistry`（all / blocks / metrics / apply / read / write / isHidden / set / refresh / open），供排障与仿真断言直接读取（顶层 `const` 不挂 window）。
- **回归**：pages 40 场景，新增 8 条 dash-prefs 场景全绿（未配置全显示 / 单区块隐藏且轮询不受影响 / KPI 行收掉 / Token 行按需收掉 / 全部隐藏兜底条与恢复 / 脏配置过滤 / dashBlockSet 开关含非法 key 拒绝 / 注册表↔页面 id 一一对应且无重复）。**做了 5 组变异自测**：不加隐藏类、KPI 行不收、不过滤脏 key、兜底条不出、Token 行误收——各自让对应场景变红，确认断言不是空转。唯一红项 `GPU ECC 卡：接口 500 → 保留上一帧` 为**改动前既有失败**（已用原件回跑证明，不因本次引入）。
- 同批修 `tests/pages.test.js` 两处**假绿形态**：① `assert` 抛错此前会打断整轮测试且退出码仍为 0；② 单场景执行抛错同样静默终止（表现为「只跑了几条就没了，却显示全绿」）。现统一收进 `runtimeErrors` 显式变红——与 1103 那条 `esc()` 假绿同源，属测试基建缺陷。真实浏览器验证走 CDP（Node 22 自带 WebSocket，无需装 puppeteer）：弹窗 22 项 4 组、勾选切换、刷新后配置持久、恢复默认回原样、全部隐藏兜底条与恢复入口均实测通过。
- 回滚：`index.html.bak-dashprefs-1113`（纯前端新增，无配置文件与落盘数据需清理；`localStorage.dashHiddenBlocks` 可在弹窗点「恢复默认」清空）。

### 2026-11-10 ~ 11-11 容器引擎可观测性（[model-detail-1110] / [docker-crash-1111]）

- **模型详情卡**：新增只读 `GET /v1/internal/model-detail` + `model-detail.js`（5s 缓存）——引擎版本、容器 ID 与镜像启动时刻、GPU、TP×PP、模型文件字节分片、ctxLen 及其来源、`config.json` 的 architectures / text_config / MoE / RoPE / vision / engram，量化位宽取 `quantization_config.exl3_export.{avg_bits,head_bits,mtp_bits}`（不拿目录名 2.9bpw 充数）。容器内模型路径 `/models/...` 宿主不可读，按 `docker inspect mounts` 最长前缀映射回宿主再读；`/v1/models` 与 `/version` 需 `Authorization: Bearer`，裸发恒 401 会让卡片全空——密钥发现链为准，缺失一律 null 显示 `--`。
- **崩溃记录可定位**：容器重建（`./start.sh restart` = docker stop + docker run，CreatedAt 变化）被识别为中性事件 `CONTAINER_REBUILD` 而非崩溃；日志来源补 `docker logs --timestamps`（容器时区 UTC，行首 RFC3339 用 `Date.parse` 解析，旧实现按宿主机本地时区会差 8 小时导致根因恒 UNKNOWN）；`docker restart` 不改 CreatedAt，故崩溃后自动重启不误判。
- 验证：`tests/crash-docker.test.cjs` 9/9、`tests/crash-analyze.test.cjs` 4/4（含 UTC 时间戳用例与旧本地解析复现原 bug 的对照）。

---

### 2026-11-03 [qs-dflash-1103] 固化当前 vLLM 实跑参数为快启默认档 + 打通 DFlash 下发链（已上线 .127）
- 把 11-03 18:21:31 在跑的 18420 实例（pid 1114856，官方 vLLM 0.31 新栈）逐键固化为 flashnext 卡新默认档 `w4a16-pp2-1m-dflash7-b1680`：**W4A16-AutoRound 的 1M YaRN×4 副本 · TP1×PP2 · block-size 1680 · DFlash 外部草稿×7 · SimpleCPU 二级缓存 96GiB · PLE BF16 锁页 · 思考 xhigh · 采样落 inner 缺省（t1/p0.95/k20/minp0/pp0/rp1）**。
- **不覆盖历史**：四条旧档位（w8a8 PP3 1M/512K/750K、11-02 的 w4a16-pp2-1m-mtp4-bf16pin-gpu01）params 逐字段原样保留、全部留在下拉，只把 `standard` 默认标记从 11-02 档移到新档（旧档名尾标〔…·旧默认〕）；uncensored 卡零改动。校验＝逐档 diff 旧 params 全等 + 新组单测「固化历史不覆盖」锁住。
- **必修前提（`[spec-dflash-1103]`，server.js）**：`scriptModelLaunchPlan()` 的 dflash 分支此前与 DSpark 合并成一句"无草稿 ckpt，已按无投机启动"的警告，但**从不设 `env.FN_SPEC`** → inner 落到自己的缺省 `{"method":"mtp","num_speculative_tokens":4}`，弹窗/快启选 DFlash2 **静默变 MTP4 且警告文案与真值相反**——是 09-26「脚本化模型参数三跳」铁律的第三跳断点（前两跳已通，最后一跳没人接）。现按实跑键序真下发 `{"method":"dflash","model":<草稿>,"num_speculative_tokens":<N>}`（草稿优先级 预设 `specDraftModel` > 注册表 `sm.dflashDraftModel` > Flash-Next 内置草稿；步数钳 1~8 同前端口径），并给正面提示而非"未启用"。DSpark 分支保留警告但改为显式 `FN_SPEC=none`，让文案成为真值。MTP 分支次序与语义零改动（`mtp=1` 仍优先）。
- 注册表新增 `SCRIPT_MODELS['qwen3.8-flash-next-w4a16'].dflashDraftModel`（Flash-Next 专属草稿 `/media/ll/data/models/Qwen3.8-Flash-Next-DFlash2`，非 27b 那份）+ `scriptModelVariantResolve` 支持按 checkpoint 变体覆盖草稿；旧预设都不带 dflash 键 → 不进新分支，**既有档位行为不漂移**。
- 采样键刻意不写进预设：plan 判与 `base` 全同即不下发 `FN_GENCFG`，引擎落 inner 缺省——与实跑 `--override-generation-config` 逐字相同（写了反而多一条会随 base 漂移的下发）。`cudaDevs` 同理不带（实跑 launch.env 无该键，inner 按 PP×TP 缺省取 0,1）。
- **三重验收**（全部用线上件、在目标机上跑，防本机内存差异污染 `os.totalmem()` 护栏判断）：① 切 `scriptModelLaunchPlan` 跑新预设 params ↔ `vllm-0310/launch.env` → **21 键逐字一致**，3 处差异均等价（plan 多下 `FN_KVOFF=0` 同 inner 缺省、`FN_PLE_INT8_DIR` 同 inner 缺省；实跑多 `FN_PLE_MMAP=0` 由 `FN_PLE_INT8=0` 推得）；② plan.env 喂 inner `FN_DRY_RUN=1`（root，绕开 `FN_SIMPLE_OFFLOAD>0` 的非 root 预检）打 argv ↔ `/proc/<pid>/cmdline` → **58/58 token 全等**，且 inner「未消费参数体检」零告警（23 键全被消费）；③ 控制台 `GET /v1/internal/model-params` 显示层真值逐项吻合（block 1680 / pp 2 / `dflash=true` / speculative_config 与预设下发串逐字同 / xhigh / ple bf16-pinned）。
- 回归：unit 69/0（+11，新组「脚本模型快启参数下发」——dflash 下发含键序、specDraftModel 覆盖、步数钳 1/8、MTP 优先与旧行为、mtp+dflash 同选仍走 MTP、dspark 显式 none、无投机 none、线上 standard 档固化锚、旧档位未被影响、32GiB 低内存机 PLE 强制降级）；pages 全场景 0 失败。
- 同批把仓库缺失的 0310 启动三件套按线上入库（`vllm-0310/bin/flash-next-0310-inner.sh`、`start/stop-flash-next-0310.sh`，md5 与线上逐字节一致）+ `quickstart-presets.json` 以线上 11-02 版为基线收敛（仓库原落后 4KB）。
- 部署：`server.js`（需重启 `dsh-console`）+ `quickstart-presets.json`（每请求 fs 热读，scp 即生效）。上线后 `systemctl --user restart dsh-console` → **引擎 pid 1114856 未变**（引擎属 `fnx-18420-watchdog.service` cgroup，与控制台是兄弟，10-17/10-27 三条再证）；18420 `/v1/models` 200、8889 首页 200。
- ⚠️ 运维提醒：本档依赖新版 server.js 的 dflash 下发；若回滚 server.js 而留着新档，点它会静默落回 MTP4（回滚必须两件一起）。看门狗 `fnx-18420-watchdog.service` 当前 inactive，且其自愈路径历史上会剥档（10-11 条），崩溃自愈后需按本档手工或控制台重起。
- 回滚：`deploy/server.js.bak-dflash-1103-184715`（回滚须与下件同时）+ `deploy/quickstart-presets.json.bak-cur-1103-184715`。

### 2026-11-03 [gpu-temp 1103] GPU 温度曲线（显存 / 核心）（已上线 .127，页面 r53）
- 硬件监视页新增「GPU 温度曲线」卡：**主曲线=显存温度**（`temperature.memory`，逐卡一色粗实线 + 线尾打点），对照曲线=核心温度（同色细虚线，可开关），窗口 3/10/30/60 分钟。选显存作主值是因为 GDDR 热点比核心更早出损伤（与 10-09 高温关机守护取 `max(核心,显存)` 同源口径）。
- 后端 `[gpu-temp 1103]`：GPU 采样器 `sampleGpuStats` 同拍落一条逐秒温度历史（`global.__gpuTempHistory`，环形保留 3600 点=1 小时），**零新增 nvidia-smi**（复用 09-20 铁律放弃式熔断通道的既有采样）；新只读接口 `GET /v1/internal/gpu-temp?win=`（窗口钳 30–3600s，桶均值抽稀到 ≤300 点，1 小时窗口响应仍只 ~7KB）。
- **两条诚实性口径**：
  - 采样失败的那一拍**不落点**，前端按时间轴断线留白——绝不插值 / 沿用旧值 / 以 0 顶替（驱动熔断期最忌画出"温度恒定"的假象；与 09-22「宁返 null 也不返回缺省值被自愈层当真值」同一条铁律）。两种缺采形态各走一条断线路径：单卡列缺值（点在、值为 null）与整拍缺席（那几秒连点都没有→靠时间缺口判据）。
  - 驱动不返回显存温度时（读数 ∉ (0,150]）归 null → 图例显示"显存温度不可用（驱动未返回 temperature.memory）"，不画一条 0 ℃ 平线冒充。
- 统计（现值 / 均值 / 峰值+峰值时刻 / 谷值 / 有效点数）一律在**原始逐秒点**上算，不用抽稀后的桶——桶均值会抹掉真实尖峰，而统计的职责正是抓最坏值。
- 阈值分轨并画成参考线：显存警戒 85 / 危险 95，核心 70 / 85（09-29 定档：显存天然比核心高几度，套核心阈值空载就满屏橙）。纵轴按窗口实际值域取整且保证警戒线可见，**不从 0 起**——从 0 起会把 60→75 ℃ 的爬升压成一条直线，等于没画。刻度落在 5 的整档且等距（首版按 `(top-bottom)/4` 等分，线上截图实锤得到 25/44/63/81/100 这种读不出来的刻度，且强行把危险线 95 也框进轴内会让空载曲线挤在画布下沿一小条——现只有数据真逼近 95 才把 95 拉进图内）。
- 前端 2s 轮询（hidden 门控）；取数失败保留上一帧 + 黄字透传；GPU 采样停摆 >15s 明示"曲线尾段停在最后一次成功采样"；窗口选择存 `localStorage.dsh_gpu_temp_win`、核心线开关存 `dsh_gpu_temp_core`；命名全部带 `gpuTemp/StorageGpuTemp` 前缀（多会话并写单体 HTML，同名 function 声明会被后者静默覆盖）。
- **测试基础设施修复（顺带抓到的假失败）**：`tests/dom-mock.js` 的桩元素只认 `_html`，页面里的 `esc(t)`（`createElement → textContent=t → return innerHTML`）在仿真中一律返回空串，凡断言 esc 包过的内容都会假失败。现补齐真实 DOM 语义（写 textContent 后读 innerHTML 得转义文本）——这个缺陷同时会让"没转义就拼 HTML"一类问题在仿真里隐身。
- 回归：unit 59/0（+11：落点 / 同秒去重 / 非法值归 null / 垃圾输入不落点 / 环形截尾 / 窗口过滤 + 桶抽稀 ≤300 / 峰值不被抽稀抹平 / null 不参与均值 / 多卡数值序 / payload 口径字段 / 空历史不报错）；pages 全 12 场景（index.html）+ 其余页面 0 失败（新增 5 场景：真实载荷渲染、显存列全缺、采样中断 90s、接口 500 不停轮询、绘制语义）。**绘制语义场景做了变异自测**——关掉时间缺口断线 / 关掉 null 断线 / 不画阈值线 / 去掉线尾打点，四种改法各自让对应场景变红，确保断言不是空转；fixture `tests/fixtures/gpu-temp.json` = 线上真实抓取（时间戳归一到仿真钟点）。
- 上线验证：`.127` 部署后引擎 pid 10818 未变（引擎属 fnx-18420-watchdog cgroup，控制台重启不连坐）；线上实得 2 卡逐秒点，核心 33–43 ℃ / 显存 47–54 ℃（显存高约 13 ℃，与阈值分轨依据自洽）；`win` 异常入参（0 / 29 / 3601 / abc / 空）一律钳到合法值。
- 同批按「线上为基线」把 11-02 线上独有的 `cuda-devs-1102`（快启预设可固定卡序 `FN_CUDA_VISIBLE_DEVICES`）补入库（分叉清零）。
- 回滚：`deploy/{server.js,index.html}.bak-gputemp-1103-1438`（纯新增功能，无配置文件与落盘数据需清理）。

### 2026-10-29 [gpu-uptime-inforom 1029] 通电时间主值切换出厂真值口径（已上线 .127，页面 r52）
- **纠错**：首版（r50/r51）误判"硬件不提供出厂累计通电时间"。用户提示"之前能精确查到每张显卡通电时间"，翻查 08-21 历史会话转录（`~/.dsh/sessions/**/session.jsonl.zstd` 用 python zstandard 解压检索）实锤——出厂真值一直可读：`nvidia-smi --query-gpu=bbx.time_run`（= `-q` 的 `Inforom Time Data → Time Run`，NVML `nvmlDeviceGetBBXTimeData`），是存于显卡 INFOROM 的终身通电计数器，断电不丢、逐卡独立、驱动 610.43.03 实测支持。
- **漏检根因（教训）**：首版用 `grep -iE 'hours|uptime|lifetime|power.on'` 检索 nvidia-smi 输出，而该字段名是 **"Time Run"**（`bbx.time_run`），一个关键词都没命中，于是错误地下了"硬件不提供"的结论。查字段存在性必须多名字变体 + 通读 `-q` 全文 + 翻历史会话，不能只信一轮关键词检索。
- 逐卡主值改为 INFOROM 出厂真值（power_on_basis=inforom）；wtmp∪journal 系统开机区间口径降为"系统口径对账"列，并显示 **出厂真值 − 系统口径 = 该卡来本机之前的通电时间**（>1 天才显示）。驱动不支持 bbx.time_run 时主值自动回落系统口径并标黄"系统口径"，绝不以缺省值冒充。
- 本机三卡出厂通电实测：GPU0=143.2 天 / GPU1=165.2 天 / GPU2=125.0 天（均为二手矿卡，来本机之前已通电 91~132 天）；整机系统口径 33.7 天不变（主板无出厂计数器，仍用开机记录口径）。
- 后端 uptimeRefresh 增加第三数据源 `gpuQuery(['--query-gpu=index,uuid,bbx.time_run',...])`（走 09-20 铁律放弃式熔断通道），upParseTimeRun 解析（N/A/0/非法值一律缺省不入库，宁缺毋假）；全源失败才保留上一帧。
- 回归：unit 48/0（+2：upParseTimeRun 正常解析含带单位列、N/A/0/垃圾行不冒充）；pages 22 场景 0 失败（真实载荷场景断言升级为出厂真值徽标 + 系统口径对账"之前 N 天"）；fixture 重抓线上真实帧（含 time_run_sec/system_power_on_sec/power_on_basis）。
- 卡内脚注固化勘误说明。回滚：deploy/{server.js,index.html}.bak-gpuuptime-1029-1743。

### 2026-10-29 [gpu-uptime-live 1029] 通电时间精度修复（已上线 .127，页面 r51）
- 用户实锤"时间没对，日期没准确，需要精确的时间"，三处根因一次修完：
- ① **实时尾段**：区间表 10min 一采，当前开机区间 end 钉在采样时刻——整机累计通电两次采样间冻结（最长 10min 偏差、越看越旧），"本次开机"因 `now-e<90s` 判据在每次重采 90 秒后直接显示 --。后端区间帧加 live_tail 标记，uptimeStatus 读取时把尾段延到 now（纯函数 upLiveIv 便于单测），逐秒实时。
- ② **本次开机起点精确化**：wtmp/journal 的 boot 记录是启动过程中写入的（比真实内核启动晚数秒，与 `uptime -s` 对照即见偏差）——改用 /proc/uptime 反推内核启动时刻（procfs 读取微秒级，同步可接受；macOS 开发机无 /proc 如实回落），线上验证 current_boot_since=16:22:10.4 ≡ uptime -s 16:22:10。
- ③ **显示精度**：时间戳全部带年份到秒（YYYY-MM-DD HH:mm:ss 手工拼接不受 locale 影响）、时长到秒；摘要新增「可追溯窗口 − 累计停机 = 通电」对账核算（window_sec/downtime_sec 后端直出）；逐卡首见口径带完整时刻；表格 DOM 重建指纹降分钟粒度防逐秒抖 DOM。
- 精度上限如实写进卡内脚注：历史每次开机记录点晚于真实上电/早于断电约 0.5~2min（BIOS 自检与关机流程无日志），累计误差量级≈开机次数×1min，硬件不提供真实通断电时钟，无法秒级还原历史。
- 回归：unit 46/0（+3 upLiveIv 三态：延尾/起点提前/非 live 原样）；pages 22 场景 0 失败（真实载荷场景断言升级：年份秒级时间戳、累计停机对账、本次开机非 --、秒精度时长；fixture 重抓线上真实帧）；线上 35s 双采样增量=35s 实锤实时累计。
- 回滚：deploy/{server.js,index.html}.bak-gpuuptime-1029-1743（同 r50）。

### 2026-10-29 [gpu-uptime 1029] GPU 累计通电时间（已上线 .127，页面 r50）
- 硬件监视页新增「GPU 累计通电时间」卡：整机累计通电时长、追溯起点、开机次数、本次开机已通时长，逐卡（GPU0/1/2）按 UUID 列出累计通电（天/时分双口径）、首见口径与在场状态。
- **口径铁律**：NVIDIA CMP/消费级卡的驱动与 NVML **不提供"出厂至今累计通电时间"**（10-29 实测 `nvidia-smi -q` 全文与 `--help-query-gpu` 均无该字段；ECC aggregate 是唯一 lifetime 计数但无时间轴），卡内如实标注，绝不让估算值冒充出厂真值。
- 可追溯口径 = **wtmp ∪ journal 开机区间并集**：`last -x -F reboot`（干净配对 end=关机时刻，still running 延到 now）∪ `journalctl --list-boots`（当前 boot 延到 now），60s 容差合并去重叠；逐卡 = 区间 ∩ [UUID 首见, now]，首见持久化 gpu-uptime.json（模块首跑在场的卡按追溯起点计=coverage，此后新 UUID 按实测计=observed——换卡新卡从换卡时刻起算，旧卡保留历史标「已离场」）。
- 上线当日实锤修复**时钟漂移虚增**：该机 BIOS RTC 曾复位，NTP 同步前写入的 boot 记录带假时间戳（"Thu Jan 1 08:17:32 2026 - Sun Sep 20 16:20:12 2026 (262+08:02)" 一行虚增 262 天，整机通电从 33.7 天被抬成 294 天）——以 `wtmp begins` 行作下限钳制区间起点（钳出窗口与同期真实开机重叠，合并后几乎无误差）；并强制 `env LC_ALL=C` 跑 last/journalctl（systemd 服务环境带 LANG=zh_CN 时星期/月份名翻译会让解析器静默失效）。
- 后端 [gpu-uptime 1029] 模块：GET /v1/internal/gpu-uptime（只读，无 POST）；采集走放弃式 spawnCollect（countFail=false 不连坐 GPU 熔断，ll 直读零提权零 nvidia-smi），启动即刷 + 10min 重采 + 60s 在场跟踪（脏才写盘，tmp+rename 原子替换）；两源同时无数据保留上一帧（宁旧勿空，10-07 教训）；缺失一律 null 不以 0 冒充。
- 前端卡 30s 轮询（hidden 门控）+ 指纹防 DOM 重建；错误态黄字透传不静默。
- 回归：unit 45/0（新增 6 项：wtmp/journal 解析、容差合并、∩求和、两源并集不重复计、漂移钳制含 floor=0 回落）；pages 22 场景 0 失败（新增通电卡真实载荷渲染 + gpus=[] 空态 2 场景）；fixture gpu-uptime.json 为线上真实抓取。
- 线上验证：追溯起点 09-19 07:32（=wtmp begins）、整机通电 33.7 天（40.4 天窗口扣 ~6.8 天停机，与夜间关机/重启风暴实况吻合）、boots 218、本次开机 16:22 与 uptime -s 一致、三卡在场 coverage；重启 dsh-console 引擎 pid 不变（引擎属 fnx-18420-watchdog cgroup）。
- 回滚：deploy/{server.js,index.html}.bak-gpuuptime-1029-1743 + 删 deploy/gpu-uptime.json。

### 2026-10-27 [client-ips 1027] 调用方 IP 与归属地（已上线 .127，页面 r49）
- 新标签「调用方 IP」：显示谁在调用模型 API——IP、网络类型（内网/回环/公网）、归属地（国家/省市/运营商）、模型调用数、探活数、最近活跃时间、来源（直连引擎/经控制台代理），行展开看路径明细与状态码分布。
- 数据源两路合并：①引擎访问日志增量 tail（uvicorn 行，覆盖直连引擎端口的全部调用方；日志行无逐行时间戳，lastSeen=控制台观测时刻 ±3s；首次运行从日志尾 ≤4MB 回填计数标「历史」；日志文件跟随 getVllmLogSource argv/fd 判据链并缓存 30s，fallback/docker/tty 来源不解析防陈年日志冒充）②控制台 /v1 代理入口记真实客户端 IP（引擎侧只见 127.0.0.1；代理生成请求 pending 对账去重不双计）。
- 归属地：回环/私网/CGNAT/链路本地走本地规则不外查；公网 IPv4 走 ip-api.com 中文批量解析（≤50/批、7 天缓存、失败退避 10 分钟）；IPv6 公网如实标「免费库不解析」。
- 后端 [client-ips 1027] 模块：GET /v1/internal/client-ips、POST .../cmd {clear|save}（口令拦截同规）；配置 client-ips.json 热加载（activeWindowSec/retentionDays/maxIps/geoEnabled）；计数落盘 client-ips-state.json（重启不丢），归属地缓存 client-ips-geo.json；前端页 static/client-ips.html（iframe 懒加载口径同 crash/compute，自愈轮询）。
- 同窗上线 10-17 遗留的 kvoff-simple-metric 后端段（simple_kv_offload_* 指标族，前端 r46 已双态兼容）；并按「线上为基线」把 10-22 的 restore160/kvoff96-fix/heapoffload-guard 三处线上独有改动补入库（分叉清零）。
- 部署验证：重启 dsh-console 后引擎 pid 15012 未变（引擎属 fnx-18420-watchdog cgroup，控制台重启不连坐）；线上回填即抓到 192.168.1.36（6324 次模型调用·内网）与公网 IP 110.184.28.37（1 次 chat 调用→解析为 中国 四川 成都·Chinanet）。
- 上线当日实锤修复：`POST /v1/messages/count_tokens`（控制台为 SGLang 预填充进度自发引擎的辅助计数调用）原被 `/v1/messages` 前缀误归 model 类，会**劫持代理 pending 对账**（count_tokens 先落日志消耗掉 pending，真实 chat 回环行漏跳 → 127.0.0.1 虚增模型调用）；已单列归 other。回归=受控实验「一次代理请求：127 model 不涨、真实客户端 IP +1、pending 归零」。
- 回滚：deploy/{server.js,index.html}.bak-cip-1027-<ts> + 删 static/client-ips.html。

### 2026-10-25 [gpu-powerlog 1025] GPU 高功耗记录（已上线 .127，页面 r48）
- 硬件监视页新卡：任一张 GPU 功耗 ≥ 阈值（默认 300W 可配）即记越阈快照——各单卡功耗 / GPU 合计 / 当时整机估算总功耗（与能耗页同口径，采样未就绪记 -- 不冒充 0）/ 利用率 / 温度 / SM 频率。
- 判定复用 1s GPU 采样帧（零新增 nvidia-smi 压力，盲态 >15s 不判定）；同卡去抖 minIntervalSec（默认 5s）防洪泛；落盘 gpu-power-log.jsonl（重启不丢，环形 maxRecords 摊还截尾）；配置 gpu-powerlog.json mtime 热加载、缺省启用。
- API：GET /v1/internal/power-log（状态+最近 120 条），POST .../cmd {save|clear}（口令拦截同规）。
- 部署 = 线上基线 + 本模块（diff 审清：线上含 10-22 OOM 加固、本地 kvoff-simple-metric 段仍未上线未混提）；回滚 deploy/{server.js,index.html}.bak-powerlog-1025-<ts>。
- 线上实测：60W 降阈造测即出真实快照（GPU0 130W/GPU1 180W/GPU2 39W、GPU 合计 349.6W、整机 503.7W），复原 300W 后保留。

---

本文件记录对外发布的版本变更。版本号遵循语义化版本，标签形如 `v1.0.0`。

---

## v1.1.0 — 2026-10-16

自 [v1.0.0](#v100--2026-10-07) 以来的第二次正式发布：**46 次提交、71 个文件、+8168 / −685 行**。页面版本戳 `20261016-r45`，与生产环境（受管机 8889 控制台）逐字节一致。

### 本版亮点

- **三个新标签页**：「崩溃记录」（引擎每次崩溃的时间+根因+证据原文，独立守护进程 crash-watch.mjs 零重启接入）、「卡算力」（逐卡理论峰值 FP32 双口径 / 实时估算 TFLOPS / Tensor 参考 / 频率达成率 / 功耗墙限频原因 / 5 分钟曲线，零后端改动）、「⚙ 设置」（勾选要显示的标签，localStorage 仅本浏览器生效）。
- **并发请求显示推倒重建（conc-v2）**：固定槽位板 + rid 身份链，行数恒等于 max-num-seqs，根治「4 并发显示 14 行」「一行变多行」十年老形态；实时测速 v3.1 修复并发稀释（0.2 tok/s 假值）。
- **GPU 安全与运维**：nvidia-smi 统一放弃式查询通道 + 熔断（09-20 铁律的控制台落地，超时值按线上实测定档）；GPU 高温自动关机守护（迟滞/盲态不判定/全屏倒计时可取消）；GPU 功耗/频率调节（gpu-ctl 白名单提权 + pl 联动开机持久化 drop-in）。
- **引擎稳定性**：rt-patch #14 实锤修复「160G 二级缓存六崩」（官方 SimpleCPUOffloadConnector load 路径缺 compute-done 跨流屏障，上游 PR 未合并只能运行时补丁）；看门狗 tier-keep 保留档策略（连崩 ≥3 次才剥档）。
- **换装机适配**：EPYC 7F52 + H12D-8D + 3×CMP 170HX 64GB + 32GB 内存（cpu-ctl v3 跨平台 boost/no_turbo 双通道、k10temp 回落、封装温度与 CPU 缓存双口径修复、主端口自愈三层防御）。
- **Strata 监控**：电源控制卡（WOL 魔术包唤醒 / 远程关机 / 启动脚本，经 .127→.38 SSH 链）。
- **仪表盘停刷根治（r18）**：stats 350ms 结果缓存 + 并发卡独立心跳盖章 + PD 曲线 500ms/EMA/贝塞尔平滑。
- 修复开源发布混入的调试残留（每次刷新 700ms 后自动跳「硬件监视」标签）。

### 明细（按日期）

---

### 2026-10-16 卡算力标签 + 标签显示设置（页面戳 20261016-r44/r45）

- **「卡算力」标签**（`static/compute.html`，零重启零后端改动）：数据全复用只读接口 `GET /v1/internal/gpu`（静态规格+1s 采样合并帧）+ `GET /v1/internal/gpu-ctl`（clocks_event_reasons 限频位/显存频率）。逐卡展示理论峰值 FP32（**双口径**：芯片表档 @clocks.max.sm 系统性偏高 vs 观测加速档=会话实测频率顶）、实时估算算力（峰值×频率达成率×利用率，页脚固化「利用率≠数据通路占用」警示）、Tensor 参考（GA100 倍率 TF32 8×/FP16 16×/INT8 32×）、5 分钟算力曲线。轮询纪律按 09-23/09-25/10-03 铁律（自建超时/finally 续排/失败保帧/后台门控）。
- **「⚙ 设置」标签显隐**：导航最右齿轮弹窗勾选 13 个标签的显示，存 localStorage `consoleHiddenTabs` 仅本浏览器生效；隐藏=导航项 display:none（内容与已加载 iframe 不动），激活标签被隐藏自动切首个可见，至少保留一个防自锁；`switchTab` 高亮从 DOM 序号 map 改 `data-tab` 查找（新增标签免维护）。
- 快启 standard 档固化 512K 上下文[512k-reg-1016]：w8a8 新建 YaRN×2 配置副本注册。
- 验证：真实线上载荷渲染仿真、unit 39/39、pages 17 场景 0 失败（compute.html 新增 3 场景）。

---

### 2026-10-14 并发请求显示机制重构（固定槽位板 + rid 身份链）

- **并发请求卡改为固定槽位板**（用户方案）：行数恒等于引擎 `max-num-seqs`（每实例独立，`model-params` 真值 30s 缓存），每个 vLLM 请求按 rid 装配进槽位——先占先得、存续期槽号不变、结束（>1.5s 无数据）释放；空槽显示「槽位 N · 空闲」占位行。行数从结构上不可能再随后端行集抖动超发（此前实测 4 并发显示 14 行）。
- **输出速度直接嵌入槽行**（Strata 监控 Speed 卡版式）：每行双列大数字——Decode（本行实时 → 全程均值 → 上一显示值 → 分摊兜底，标签标明口径，与「GPU 排队·处理」卡同源）+ Prefill（未缓存 prompt ÷ 预填充耗时，同 Strata `(prompt−reused)/prompt_ms` 式）；行内实时曲线改用引擎真值 `tokens_generated` 逐拍 Δg/Δt 采样（500ms/点、窗 15s、贝塞尔平滑），rid 键跨行轮换连续不断线。
- **前端推倒重写为单一「请求注册表」模型**（conc-v2）：清空十轮叠加的行位固定/缺席保持/封顶/缓存补丁层；空闲态显示「上次请求 Decode/Prefill」实测（Strata 空闲口径）。
- **后端两处总根源修复**（需控制台重启，已做且引擎进程无恙）：① v3 激活时行↔rid 绑定稳定化（活跃 rid 行永不退绑、最近邻重绑仅限从未绑定行、容差 30s→10s、行数权威=注册行）——真实配对采样实锤此前绑定每拍错位；② 幽灵 rid 封死（引擎完成行携裸 rid、进度行携 -8hex 后缀 rid，后缀序列永等不到完成标记、滞留活跃集 30s 被放大成虚高行数；现完成行联动标记兄弟序列 + 活跃集 8s 新鲜度过滤）。
- 验证：conc-v2 仿真 V1~V12、真实 stats 逐帧回灌 0 重复行、8 路突发负载压测行数贴合物理上限、unit 39/39、pages 全场景回归 0 失败。线上回滚备份 `server.js.bak-ridstable-1014` / `server.js.bak-ghostdone-1014` / `index.html.bak-pre-concv2-1014`。

---

### 2026-10-11 二级缓存 160G 崩溃根因修复（rt-patch #14，引擎已带补丁运行）

「修复崩溃 bug」深挖闭环：六崩根因**不是** CPU 池越界（#13 握手 clamp 在位，4194→3355 生效），而是官方 vLLM 0.31 `SimpleCPUOffloadConnector` 的 **load 路径缺 compute-done 跨流屏障**——请求结束释放的 GPU 块立即复用给异步 CPU→GPU load 时，compute stream 上先前排队的 kernel（MTP 投机步）仍在读该块，DMA 写与计算读并发 → 索引/元数据行读出一半垃圾 → 后续 kernel 越界（Xid 13 illegal memory access，恒由最后一个 PP stage 报出）。上游同案实锤：issue #59768（Qwen3.8-Flash-Next 同栈同签名）、#47282，修复 PR #47324/#60078 **均未合并**——升级 release 无效，必须运行时补丁。

- **rt-patch #14**（`vllm-0310/patches-extra/dsh_simple_offload_rt.py`）：钩 `SimpleCPUOffloadWorker.start_load_kv`——提交 load 前在 compute stream record **专用** event（独立于 store 的 `_store_compute_done`，防两提交点互相 re-record 漂移），经 `launch_copy(wait_event=…)` 交给 DMA 后台线程（`stream.wait_event` 机制现成，与 store 路径对称）。开关 `DSH_SIMPLE_WAR_SYNC=0`。验证三连：生产 venv 真实类 `__dict__`+`inspect.getsourcefile` 归属断言 / 假 torch 语义仿真（wait_event 传入+record 时序）/ 引擎启动日志四 worker 全挂线 + clamp 4194→3355 复现。
- **量化佐证**：PP2 每块 16.27MiB vs PP0/1 13.02MiB（MTP draft KV 在末 stage）——池不一致方向差 25%，clamp 后仍崩 → 排除池越界路径，锁 WAR 竞态。
- **恢复 160G 生产定版**：launch.env `FN_SIMPLE_OFFLOAD=160` + quickstart standard 档回 `kvoff=simple/160`（关缓存档降为 A/B 对照）。watchdog 崩溃计数已清零，自愈首拉即带档。
- **crash-watch 防误报增强**：CLEAN_STOP 特征补 `Waiting for application shutdown / Shutting down / engine client stopped`（手工 stop 优雅停机的尾行曾被记成 PY_FATAL/ENGINE_DEAD 假崩溃）；CLEAN_STOP 判定任何来源一律不入库。
- **运维新坑（本次自触发实锤）**：①`start-flash-next-0310.sh` **裸调**（调用方 shell 无 FN_*）会把 launch.env **重写为空**（复读链清零，inner 落内置缺省）——手工带档启动必须先 `set -a; . launch.env; set +a`；②watchdog 安全模式剥档经 wrapper 落盘会把降级**持久化**（00:12 那次 160→无档就是这么来的）；③重启链上 `python /tmp/x.py` 的 sys.path[0]=/tmp，验证补丁文件务必先部署到 patches-extra 再跑。
- 上线时序：00:25 引擎带 #14+160G 重启就绪（init 26.7s，health 200，冒烟推理正常）；观察判据 = 崩溃记录页零新增 ILLEGAL_MEM + `kv_offload_ports` 有值。

---

### 2026-10-10 崩溃记录标签（页面戳 20261010-r22）

新功能：控制台新增「崩溃记录」标签，记录 **vLLM/SGLang 引擎每次崩溃的时间与根因**（含证据原文），并回填上线前的历史崩溃。

- **架构（零中断设计）**：不改 server.js、**不重启 dsh-console**（vLLM 在其 cgroup 内，重启连坐引擎）。新增独立守护进程 `crash-watch.mjs`（systemd --user `fnx-crash-watch.service`，ll 身份，Nice=10），把记录写成 `static/crash-records.json`（/static/ 路由每请求读盘），前端独立页 `static/crash.html` 走「iframe 懒加载」接入（口径同 bench/cpu 标签）。
- **检测四路**：① model-manager 实例快照连续两轮缺席 + `/proc/<pid>` 校验 = 进程消失；② 看门狗日志 `fnx-*-watchdog.log`「确认离线」行（18420 最权威的精确时间戳）；③ dmesg OOM Killer / NVRM Xid（±6min 窗口归因）；④ 同端口 pid 突变（重启太快 API 不断档的补漏）。**抑制误报**：server.log 启停事件增量解析——人工停止（script-model/quickstart/pd-stop/hotshield）600s 内、控制台重启连坐 300s 内的离线不记崩溃；API 不可达时保留快照不判缺席。
- **根因签名**（11 类，specific 优先）：CUDA OOM / 非法内存访问 / NCCL 超时 / 段错误 / 断言失败 / 磁盘满 / CUDA 驱动 / EngineDead / Worker 死亡 / Python 异常 / 终止信号；日志选取沿用 10-05 判据（祖先链 cmdline 的 .log token，root 进程 cmdline 全局可读）；时间戳自 vLLM 行内 `MM-DD HH:MM:SS` 解析、跨年回退。看门狗「拉起/安全模式」行给记录附「已自动恢复/已降级拉起」备注。
- **历史回填**（首跑一次）：全量扫 `fnx-*-watchdog.log` + `vllm*.log`（≤300MB 流式，SIGNAL_TERM 不建事件防吞真因）+ dmesg，同端口 ±3min 归并、根因按具体度择优、ts 取更早者（崩溃时刻先于离线确认时刻）。
- **前端**（crash.html）：KPI 四卡（总次数/近7天/最近一次/最高频根因）、端口/原因/来源筛选 + 全文搜索、证据原文折叠、徽章按根因上色；遵守 09-23/09-25/10-03 铁律（自建 AbortController 超时、失败保留上一帧不清屏、轮询链 safeRun、回前台补帧）。
- **验证**：本地用线上真实日志（watchdog 116KB + vllm 日志尾部样本）重放回填——10-10 18:35 那次真实崩溃正确归因 ILLEGAL_MEM(port=18420) 并与看门狗离线合并附拉起备注；渲染仿真 84 条无异常；上线前后内联 JS node --check 全过。
- 新增文件：`crash-watch.mjs`、`crash.html`（部署为 `static/crash.html`）、`systemd/fnx-crash-watch.service`。

---

### 2026-10-09 GPU 高温自动关机守护（页面戳 20261009-r21）

新功能：任一张 GPU 的核心/显存温度 ≥ 阈值并持续一段时间后，控制台**自动停止全部推理实例并关闭本机**（防散热失效烧卡）。

- **后端 `[gpu-hotshield 1009]` 模块**（server.js）：判定复用 GPU 采样器 `global.__gpuLive`（1s 异步通道，09-20 铁律，不新增 nvidia-smi 压力），口径 = 各卡 max(核心温度, 显存温度)。防误触发三重：迟滞（回落到 阈值−2°C 才清计时）、`holdSec` 持续达标才行动、`graceSec` 关机倒计时（降温/数据盲态>15s 自动取消，可手动取消）；`cooldownMin` 防「关机→开机→仍热→再关机」振荡。触发流程 = 先优雅停 vLLM/SGLang 实例（脚本化模型走各自 stop 脚本、其余走 stopVllm，整段限时 45s 超时直达关机）→ `gpu-ctl halt`。
- **API**：`GET /v1/internal/hotshield`（配置+实时状态+事件历史，1s 轮询）、`POST .../cmd` `{action:save|cancel}`（参数钳位 40~105°C / 5~3600s / 0~600s / 0~1440min）。配置 `gpu-hotshield.json` mtime 热加载、缺省 **enabled=false**；状态与最近 50 条事件落 `gpu-hotshield-state.json`。
- **提权链扩展**：`gpu-ctl` 新增 `halt` 子命令（root：写 /run 关机原因 → sync 限时 8s → systemctl poweroff；刻意不走 nvidia-smi 通道，驱动 D 状态时仍可执行），sudoers 白名单（固定路径全参数）天然覆盖，无需改装。
- **前端**（硬件监视页「GPU 高温自动关机守护」卡）：开关（带确认弹窗防误触）、四项参数编辑、状态瓦片（运行中/持续计时/倒计时/冷却中/正在关机五态）、触发历史列表；**倒计时全屏红色脉冲横幅在任何标签页顶部可见**（1s 刷秒数 + 取消按钮），并有跨标签 BroadcastChannel alert 兜底提醒。
- **验证**：node 逻辑仿真 12 场景（触发/迟滞/降温取消/盲态取消/冷却/grace=0 直达关机）+ 前端 mock 仿真 7 场景（横幅生命周期/事件历史 XSS 转义/空字段不崩）+ tests/unit 39 项、tests/pages 14 场景全过；线上冒烟 save/非法参数/cancel 三路径 + 页面版本戳 r21。
- 线上回滚：`/home/ll/deploy/{server.js,index.html}.bak-hotshield-1009-2143`、`/usr/local/bin/gpu-ctl.bak-hotshield-1009`。

---

### 2026-10-05 基准测试·预填充档位扩到 1M（bench 2.3.0）

「基准测试 → 预填充」原来只给 5 个档位（1K~64K）、服务端还把 >128K 的档位一刀切掉。现按受管实例的真实上下文（1M = YaRN×4）放开档位并加固长档测试。

- **档位 1K → 1M 共 11 档**（1K/2K/4K/8K/16K/32K/64K/128K/256K/512K/1M），另可**手输自定义档位**（256~1048576，加出来的档带 `×` 可删、自动按长度插位）；开测前给预计耗时提示（按 4700 tok/s 粗估，1M×3 轮 ≈ 12 分钟起步）。
- **服务端档位边界 256~1M**（`PF_MIN_TOKENS`/`PF_MAX_TOKENS`），并以配置快照里的**引擎真实 `max_model_len` 再收一道**：非法/超 1M 的档、超引擎上下文的档分别在事件流点名原因后跳过，不再静默丢档；一上来就把整轮打死的情况消除。
- **单档失败不再中断整轮**：某一档 400（超长、KV 池放不下、引擎重启）时记下 `rec.error` + 跳过该档剩余轮次，继续测后面的档；汇总表/详情页把失败档点名显示，`final.failed` 回传失败清单。
- **顶格档按引擎上限留 1.5% 分词余量收口**（`charCap`），避免"照着 1M 凑字符、实际分词超了一点点 → 白跑三百多秒"。
- **1M 档材料构造改写**：逐段拼接（3 万次）改为「8 段材料按 variant 轮转成 unit + 倍增复制」，2.8M 字符 1ms 完成（快 5 倍），首段仍随轮次/档位变化 ⇒ 前缀缓存依旧命不中。
- **显示口径**：`fmtK` 支持 M（1048576 不再显示成 1024K）；TTFT ≥10s 自动换成秒（`fmtTtft`，1M 档 223456ms → 223.5 s）。
- 补丁落点 `patches/patch-prefill-tiers-1005.py`（幂等、自动备份、`node --check` 把关）；验收＝假引擎端到端仿真 17 项（跳过/收口/容错/汇总语义）+ 前端 node mock 仿真 + 线上 1K/8K/128K 实测冒烟。

---

### 2026-10-05 换装机适配（页面戳 20261006-r14）

受管机（ll-desktop）换装：Intel E5-2696 v4/X99/双卡/64GB → **AMD EPYC 7F52 16C/32T + HUANANZHI H12D-8D + 3×CMP 170HX + 32GB**，内核回原生 5.15.0-139，控制台地址随之变为 `http://192.168.1.126:8889/`。

- **server.js 主端口自愈三层防御**：6s 定时兜底重探（`maybeReDetectBackend`）、ticker `busy`>15s 强制放行、`/v1/internal/stats` 空数据触发纠偏。修复换装开机时序竞态导致的「引擎在跑、`/metrics` 直连 200、仪表盘却恒 `{}`、代理打 8000」整页假死。
- **`SCRIPT_MODELS.base` 与快启预设按 32GB 内存账重固**：`pp:3`、二级缓存关（96/100GiB 档在 32GB 机必 OOM，降级为〔旧机档〕）、PLE 唯一可行档 INT8+disk；新 standard 档 `current-pp3-1m-mtp4-int8disk-32g` 逐键复刻 10-04 实跑实例（验收＝线上 `scriptModelLaunchPlan()` 输出与 `flash-next-w4a16-launch.env` 全键 diff 为零）。
- **cpu-ctl v3 跨平台化**：睿频通道自适应（`intel_pstate/no_turbo` ⇄ `cpufreq/boost`，语义自动反转）、温度自适应（coretemp 逐核 ⇄ k10temp/zenpower 封装级回落）、平台/机型串运行时生成，去除 X99/E5 硬编码；`cpu.html` 标题、睿频文案、逐核温度（缺逐核传感时显示封装温度带 `*`）同步适配。
- **启停脚本安全整改落地线上**：`start/stop/watchdog` 切换到 `lib/sudo-pass.sh` 口令链路（`~/.console-sudo`，600），受管机上的明文口令版本就此替换；watchdog 合并保留线上领先的栈路由逻辑。
- **文案卡数自适应**：「启动双卡/两卡合计/PP 双卡」等措辞改为全部卡/跨卡合计/PP 多卡；GPU 功耗与采样链路实测三卡全自动纳管（`gpu-ctl` 三卡 210W、能耗页「3 卡合计」）。
- `ops/` 脚本与文档的目标机指向 192.168.1.126。

---

## v1.0.0 — 2026-10-07

自 [v0.9.0](#v090--2026-09-23) 开源首发以来的首次正式发布，收录生产环境连续运行十余天沉淀下来的全部改动：**44 次提交、45 个文件、+11765 / −724 行**。页面版本戳 `20261006-r13`。

本版包含一项**安全相关变更**（见下节），并从 git 历史中移除了此前误提交的明文凭据——升级方式与其他版本一样是一次 `git pull`，但请务必读完「安全」一节。

### ⚠️ 安全：运维脚本不再含明文 sudo 口令

**问题**：`start-flash-next-w4a16.sh`、`stop-flash-next-w4a16.sh`、`fnx-18420-watchdog.sh`、`tools/gpu-ab-offset.sh`、`tools/postpower-diskcheck.sh` 等脚本里硬编码了形如 `echo <口令> | sudo -S` 的明文 root 口令。仓库是公开的，这等于把受管机器的 root 权限随源码一起发出，且明文已经进入 git 历史。

**现在的做法**：新增 `lib/sudo-pass.sh` 作为唯一的凭据入口，按优先级取口令，三者皆无则**直接报错退出**（绝不静默拿错口令去试）：

1. 环境变量 `CONSOLE_SUDO_PASS`
2. 文件 `${CONSOLE_SUDO_FILE:-~/.console-sudo}`（取首行，权限非 600 会提示）
3. 交互式输入（有 TTY 时）

```bash
umask 077 && printf '%s\n' '<你的sudo口令>' > ~/.console-sudo
```

细节与几处刻意的设计取舍（都做过实测，改动前请先读注释）：

- **无口令时自动回退裸 `sudo`**：对本机已配 `NOPASSWD` 白名单的用户（`cpu-ctl` / `gpu-ctl` 就是这条路数）零负担。
- **看门狗容灾**：`fnx-18420-watchdog.sh` 跑在 systemd user 定时器里，取不到口令时**只关闭「卡死取证」**（`py-spy dump` 需要 root），探活与自愈拉起照常工作；同时禁用交互式兜底，避免在无 TTY 环境堵在读输入上。
- **`sudo_run` 不注入 `-p ''`**：否则调用方自带的 `-p ''` 会变成重复参数，多出来的那个 `-p` 会把紧随其后的命令名当成提示语吃掉——表现为命令静默不执行。
- **不对口令做裁剪**：首尾空格可能就是口令的一部分。只对口令文件剥行尾 CR（兼容记事本保存的文件）。
- **凡是穿过 GNU `timeout` 的提权**（`timeout` 以 `env -i` 起子进程，父 shell 的函数与普通变量都过不去，bash < 4.3 甚至不支持导出函数；也别用 `timeout ... NAME=val cmd`，那个赋值前缀会绑到 `timeout` 自己身上并被当成命令名而直接报错），改用 `sudo_run_quoted`，借助 `printf %q` 把口令烤成命令串字面量。已针对含空格、单/双引号、`$`、反引号、`;()`、反斜杠等八类对抗性口令做**逐字节送达校验**。

**给老用户的提醒**：如果你在 v0.9.0 时代 clone 过本仓库，请把那时脚本里的口令视为**已经泄露**并尽快在受管机器上改密。

### 新增能力

#### 逐请求实时测速 v3（推翻旧架构）

并发面板的每行 tok/s 换成引擎真实的每步输出真值流。原先的做法是用 `/metrics` 的聚合直方图反推个体（驻留估计并发、总吞吐除以在跑行数），这在数学上不成立：各行恒定同值、整体滞后，行与请求的归属全靠到达时间猜。本版改为在引擎侧 hook `IterationStats.update_from_output`，逐 token 落盘 `vllm-live-stream.jsonl`，控制台按 `request_id` 维护各自的滑动窗口速度与真实首 token 时刻。

- 数据来源全部是官方现成字段（`output.request_id`、`req_stats.num_generation_tokens`、`arrival_time`），不额外造轮子。
- 验收金标准：与 `request-traces.jsonl` 记录的 `decode_tps` 全程均值对照，实测 65.2 = 65.2。
- 无插件的实例（SGLang、远端服务）自动降级到 `v2-hist` 分摊口径并在界面上标明来源，不与实测值混淆。
- 配套三轮尖峰治理：回放旧行整行丢弃、接管观测窗从实际观测点起算、碎窗钳制，根除「开局上千 tok/s」的假峰值；另有 skew EWMA 哨兵兜住时钟异常。
- 降级总闸：`DSH_STREAM_RT_DISABLE=1`。

#### SGLang 全链路适配

从只支持 vLLM 扩展到 vLLM + SGLang 双引擎：脚本栈参数走独立的 `SG_*` 下发链、实例按运行时归因、投机解码 gauge 单独解析，并新增彼此独立的引擎监控页 `/vllm.html`、`/sglang.html`。

#### KV 二级缓存可观测性

- 新增聚合接口 `GET /v1/internal/kv-detail`：连接器类型、容量、tmpfs 物理驻留、命中率、累计存入/取回、6 秒滑窗速率、整机内存压力。
- vLLM 标签页的详细二级缓存卡（进度条 + 四张明细表），仪表盘那张卡改为常驻三态（已启用 / 未启用 / 引擎离线），不再“没数据就整卡消失”。
- 驻留主值改用 `statfs('/dev/shm')` 求得——新版引擎不提供驻留量 gauge，而这条路既不需要 root 也不用 spawn 进程。
- 命中维度补上 `external_prefix_cache_queries/hits_total`，与 `prompt_tokens_by_source` 互补，可以区分「缓存建了但没命中」和「根本没启用」。
- 指标口径兼容性：旧栈（自研镜像 + kvfill 补丁）的 `kv_offload_cpu_cache_fill_perc` 与新栈上游的 `kv_offload_cpu_cache_usage_perc` 都能识别，并明确二者含义不同（后者是被在飞传输钉住的比例，空闲恒 0，**不等于驻留占比**），界面按 `metricKind` 分别标注口径。

#### 硬件与调优

- **GPU 功耗 / 频率调节卡**（硬件监视页）：设功耗上限、锁定/解锁 SM 频率，提权走 `gpu-ctl` + sudoers 固定路径白名单，`nvidia-smi` 全部 `timeout` 包裹。设功耗成功后**自动联动开机持久化**（写 systemd drop-in），避免“重启被打回默认值”这一常见坑。
- **GPU 显存温度**全链路显示；SM 数量改走 CUDA 属性直读 `cuDeviceGetAttribute(MULTIPROCESSOR_COUNT)`——先前按 NVML 核数折算有两重错误（GA102 每 SM 是 64 核而非 128，且 NVML 的核数字段是固件静态表，不随 SM 重配置变化）。
- **CPU 控制标签页**：X99-T8 / E5-2696 v4 平台定制版，逐核上下线、睿频开关、锁频（自动记忆原值可一键还原）、调速器、逐核温度与体质测试。全部是运行时写 sysfs 的软控制，重启回到 BIOS/内核默认。
- **CPU 核心上下线脚本** `ops/cpu-cores-127.sh`：同构核机器上按编号精确关停半数物理核的实验工具。

#### 可靠性工程（本版重点之一）

三处“页面看起来还活着、数字却已经定格”的顽疾被根除，方法论值得记下：

- **仪表盘停刷**（前端自愈准则）：停摆看门狗的判据只能取“渲染是否推进”，绝不能取“请求是否成功”——并发卡片有一条每 500 ms 独立拉数的旁路，它以请求为准就会被持续成功的旁路永久掩盖主链停摆。此外前端超时不能用 `AbortSignal.timeout()`：标签页被浏览器节能冻结后，解冻时 pending fetch 常被网络栈直接丢弃，既不 resolve 也不 reject 也不派发 abort，await 永不 settle。必须自建 `AbortController + setTimeout` 并在 settle 时清定时器。回前台要同时接 `visibilitychange`、`pageshow`、`focus`、`online`——只挂 `visibilitychange` 正是"必须刷新才恢复"的缺口。
- **后端端口横跳导致整页假死**：探不到后端进程时原先硬回落 `return 8000`（那里并没有监听），于是模型重启窗口会触发端口自愈把主端口横跳过去，`stats` 返回空对象 `{}`，而前端只挡 `!s` 挡不住 `{}`。改为探不到就返回 `null`、由调用方保持现状。**教训：任何“探不到就返回缺省值”的兜底，都可能被上层自愈机制当成真值。**
- **监控页误报「无运行中实例」**：两层根因缺一不可。后端为了取一个 `metadata.total_size` 把 34 MB 索引文件整份 `readFileSync + JSON.parse`（实测单次 267–390 ms，还被多处重复调用），同步按住事件循环，密集请求下甚至响应体截断；前端 `catch(() => null)` 之后把“取数失败”渲染成“没有实例”。修法是分块读到目标字段即停 + 两级缓存，前端把空态拆成三态（取数失败保留上一帧并标"上次成功"、本运行时实例消失要有 6 秒宽限期、从未有过才是正常空态）。
- **看门狗误判**：主进程死亡后 `setproctitle` 改名的 worker 成为孤儿，仍然匹配 `^VLLM::`，令旧版误以为“实例还活着”而静默不自愈（实测拖延 12 分钟，期间两个孤儿 worker 占着 126 GB 显存）。进程判据收紧为只认主 APIServer。
- **参数三跳静默失效**：脚本化模型的弹窗参数要走 `scriptModelLaunchPlan()` → 启动 wrapper 落盘 → chroot 内层 source 三跳，任何一跳漏键都会彻底静默失效（`sudo env_reset` 之下只有落进 env 文件的键能进 chroot）。启动 wrapper 的手写白名单改为动态扫描全部 `FN_*`，此后新增参数键不必再来改表。
- **前端脚本静默瘫痪**：一处分号/括号错误能让整页 JS 失效而 HTTP 仍返回 200。确立上线前铁律：提取"将要上线的那个文件"的全部内联 `<script>` 跑 `node --check`，再对改动的模板片段做渲染仿真。
- **轮询链单点脆弱**：`bench.html` 曾把渲染和末尾 `setTimeout(poll)` 写在同一个 `.then` 里，渲染函数任何一次抛错都会吃掉重排句柄，轮询永久停摆且刷新后第一帧再撞同一个错（看起来就是"图表全空白"）。现为 `applyState` + `safeRun` 分段兜底 + fetch 失败重试。
- **换栈后显示判据失配**：引擎升级到官方 0.30.0 后，控制台里两处“按旧栈写死”的判据同时静默失配（二级缓存卡整卡消失、PLE 运行参数两行为空）。确立通用判障顺序：**引擎真实 cmdline → `/metrics` 里的指标族真名 → 接口字段是空数组还是缺字段 → 最后才看前端 filter**。

#### 基准测试增强

测试结果新增 `env` 配置快照（按引擎真实 cmdline 解析的运行参数、落盘的启动 env、模型与生成配置、GPU 功耗上限），历史详情页展示「配置快照」卡，A/B 对比新增「配置差异」表——避免拿两次参数不同的测量互相比较。另修复单流模式图表空白与时区显示问题。

#### 运维修护与工具

- `ops/build-tailwind.sh` 的目标机改为 `CONSOLE_HOST` 变量（控制台机是 DHCP 地址，历史上多次变更）。
- 新增 GPU P2P 通路探针与 NCCL transport 判决探针（拓扑 / 能力 / 实际带宽三层取证，零中断复用生产 NCCL 变量抓取 `via P2P/IPC` 判决行）。**判障备忘**：`/dev/shm/nccl-*` 有映射不能作为“走 SHM”的证据，走 P2P 时同样持有百 MiB 级 nccl shm 映射。
- 新增新旧推理栈回退脚本 `ops/switch-to-old-stack-1003.sh`，按"停净 → 置哨兵 → 预热页缓存 → 拉起"的干净顺序执行。
- 新增 prefill 速率实测工具 `tools/prefill_probe_strata.py`：发互不相同的长 prompt 破除前缀复用、`max_tokens=1`，再用多档长度差分扣掉固定开销得到边际速率。
- **prefill 速度双口径**：实算 `(prompt − cached) / prefill_s` 与表观 `prompt / prefill_s` 相差可达数十倍，后者只是高缓存命中的红利，不得当作算力依据。

#### 快启预设演进

默认档多次随生产实跑参数固化而来（逐键反推自引擎真实 argv 与落盘 env 双源核对，并用 `scriptModelLaunchPlan()` 离线复算 + `FN_DRY_RUN` 打印 argv 两种方式验收），并新增 TP2 张量并行档与抗复读档，旧档降级为 `legacy` 保留在下拉里以便回退。

### 修复（小结）

| 现象 | 根因层面 |
|---|---|
| 仪表盘开久停刷、必须刷新 | 前端轮询链无自愈；`AbortSignal.timeout` 在冻结标签页失效 |
| 整页数字变空 / 假死 | 后端探不到端口硬回落缺省值，`stats` 返回 `{}` 未被前端识别 |
| 监控页误报无实例 | 同步重 IO 拖垮接口 + 前端把取数失败渲染成空态 |
| 实例挂了看不出来 | 看门狗把孤儿 worker 当存活 |
| 弹窗改参数不生效 | 三跳链路白名单漏键，`sudo env_reset` 后静默失效 |
| 二级缓存卡 / PLE 行不见 | 判据写死旧栈指标名与日志格式 |
| 基准测试图表空白 | 轮询排程写在渲染同一 `.then`，抛错即断链 |
| GPU 信息全空、整机被拖死 | `execSync nvidia-smi` 对 D 状态无效会永久阻塞事件循环 → 全部改异步 + 熔断 |

### 已知限制

- 大量功能与原作者的硬件/路径强绑定（chroot 镜像、模型权重路径、CMP 170HX 魔改驱动、X99 平台的 sysfs 布局），他人复现需按需改造，详见 README「复现边界」。
- 官方 0.30.0 新栈缺少「当前驻留 KV 量」的 gauge，仪表盘的该项数值在非单实例场景下无法切分到某一实例。
- 每请求 prefill 进度在新栈仍无真值（需要补调度器侧 hook），实时预填充面板对新栈暂无数据。
- `server.js` 仍有 71 处 `execSync` / `execFileSync`（`pgrep` / `lsof` / `nvidia-smi` 等），高负载或 GPU 驱动异常时会短暂按住事件循环。GPU 采样这条最危险的路径已改为异步 + 熔断，其余仍是同步；由于首发时为 63 处，本版实际是**净增**（新功能带来的欠债），列为后续待清理项。

---

## v0.9.0 — 2026-09-23

开源首发：生产环境 8889 控制台线上运行版，页面版本戳 `20260923-r1`。

- 单文件 Node.js 控制台（零 npm 依赖），实时性能仪表盘、多实例启停管理、OpenAI 兼容代理、硬件监视、日志查看、移动视图。
- 集成基准测试 bench-console v2.2.1（MIT）：单流解码 / 并发档位扫描 / 预填充 TTFT 三种模式。
- 性能改造：请求入口 async 化 + 全局异常兜底、上游 `/metrics` 400 ms TTL 单飞缓存、gzip/ETag 白名单（流式代理路径禁压缩）、前端 `visibilitychange` 门控轮询。
- 弃用浏览器端 Tailwind JIT，改预编译 `static/tailwind-build.css`。
- 可选控制台鉴权：`console-auth.json` 存在即拦截 `/v1/internal/` 的 POST，5 秒热生效。
