# DSV4.1-Flash 专属配置服务（:8002）

线上位置：`/home/ll/dsv41-config-server.py`、`/home/ll/dsv41-config.html`，由系统级
`dsv41-config.service` 以 `ll` 用户运行，监听 `:8002`；8889 控制台的「DSV4.1 配置」标签
用 iframe 内嵌本页。

本目录保存的是这两份线上文件的源码副本（2026-11-11 抓取，md5 与线上一致后才修改；2026-11-16 增加默认配置编辑与 DSpark 设置）。
配方（recipe）路径：`/home/ll/dsv41-flash-cmp170hx-recipe`，配置文件为 recipe 下的 `.env`。

## 功能：默认启动配置（[default-start-1111]）

页面新增「默认启动配置」卡片，把一套确认可用的启动参数保存为可恢复的快照：

- **保存运行中配置为默认**：优先推荐。用当前容器真实 cmdline 的
  `--max-model-len / --max-num-seqs / --max-num-batched-tokens / --served-model-name`
  与宿主发布端口，覆盖到当前 `.env` 上生成快照；其余键（P2P、API Key 等）沿用 `.env`。
  这样即使 `.env` 里有尚未应用的「待生效」编辑，保存的也是实际在跑的那套参数。
- **保存 .env 为默认**：直接把当前 `.env` 存为快照（适用于容器未运行、或明确想保存
  下一次启动将使用的配置时）。
- **编辑默认配置**：直接修改默认快照的 7 个参数并保存，**不写当前 `.env`**（API Key 留空
  表示保持当前默认密钥）；保存后可用「载入默认配置到表单」或「用默认配置覆盖 .env」应用。
- **载入默认配置到表单**：只改表单，不写 `.env`；确认后点「保存」或「保存并应用」。
- **用默认配置覆盖 .env**：覆盖前自动备份当前 `.env`，不会重启容器；需再点
  「保存并应用」才生效。
- **清除默认配置**：只删除快照，不影响 `.env` 与运行中的容器。
- **启动模型时自动套用默认配置**（参数开关，缺省关闭）：启用后，「启动模型」会在
  `./start.sh start` 之前先把默认快照写回 `.env`（原 `.env` 自动备份到
  `logs/env-backups/`）；「保存并应用」（重建容器）不受此开关影响，始终使用表单保存的
  `.env`。套用失败会中止启动（fail closed），不会拿半改的 `.env` 去启动。

快照文件（均为 `600 ll:ll`）：

- `logs/default-start.env`：完整 `.env` 副本（含 API Key，仅在服务端可读）；
- `logs/default-start.json`：元数据（保存时间、来源 running/env/manual、操作者 IP、脱敏后的展示值、
  `auto_start` 开关、sha256）；
- `logs/default-backups/default-*.env`：上一份默认快照的自动备份，最多保留 10 份。

API：

- `GET /api/config`、`GET /api/status`：响应新增 `defaults` 字段；
- `GET /api/defaults`：只读快照摘要；
- `POST /api/defaults`（需 `X-Admin-Key`）：
  - `{"action":"save","source":"running"}` 或 `{"source":"env"}`；
  - `{"action":"save_edited","values":{...}}`（编辑默认快照，不写 `.env`）；
  - `{"action":"load"}`、`{"action":"clear"}`；
  - `{"action":"auto_start","value":true|false}`。
- `POST /api/config` 支持 `saveAsDefault: true`：保存表单到 `.env` 的同时更新默认快照
  （页面「同时存为默认启动配置」勾选框）。

## 功能：DSpark 投机 token 数（[dspark-config-1116]）

页面配置编辑区新增 **DSpark 投机 token 数**（`DSPARK`，0–7，缺省 7）：

- `0`：关闭 DSpark（`--speculative-config None`，启动检查自动走 `--no-draft`）；
- `1–4`：固定草稿数，关闭自适应深度/行掩码策略（DSpark 的 5 宽 draft floor 不适用于更低值）；
- `5–7`：启用自适应深度；`adaptive_k.by_load` 与 `VLLM_DSPARK_DEPTH_HINT` 随值收窄
  （5 → `full=5,5;base=5,5`，6 → `full=6,5;base=5,5`，7 → 原 `full=7,5;base=5,5`）。

实现链路：`.env` 的 `DSPARK` → `start.sh` 的 `CONTAINER_KEYS` → 宿主 `serve.sh`（仅当
`DSPARK` 存在时绑定挂载覆盖镜像 `/opt/recipe/serve.sh:ro`，避免重建后丢失）→
`--speculative-config`。镜像原 `serve.sh` 的 DSPARK 缺省仍为 7；若配方升级覆盖宿主
`serve.sh`，需重放本补丁（备份见下）。页面改值后需 **保存并应用（重建容器）** 才生效，
不会热更新；`start.sh`/`serve.sh` 已用 `DRY=1` 验证 0/3/5/7 四档 argv。

2026-11-16 配方改动备份（recipe 根目录）：

- `serve.sh.bak-dspark-1116-20261116-133733`
- `start.sh.bak-dspark-1116-20261116-133733`
- `start.sh.bak-dspark2-1116-20261116-134352`（补 DSPARK 补丁缺失守卫）
- `docker-compose.yml.bak-dspark-1116-20261116-133733`
- `.env.bak-dspark-1116-20261116-133733`

对应的 recipe 补丁归档在 [dspark-recipe-1116.patch](<dspark-recipe-1116.patch>)（serve.sh / start.sh /
docker-compose.yml；`.env` 只需追加 `DSPARK=7`）。应用方式：在 recipe 根目录 `patch -p0 < .../dspark-recipe-1116.patch`。

## 部署

线上文件不在 8889 控制台的 `/home/ll/deploy` 下，而在 `/home/ll` 根目录：

```bash
ssh ll@192.168.1.127 '
  cd /home/ll
  cp -p dsv41-config-server.py dsv41-config-server.py.bak-$(date +%Y%m%d-%H%M%S)
  cp -p dsv41-config.html   dsv41-config.html.bak-$(date +%Y%m%d-%H%M%S)
'
scp dsv41-config-server.py ll@192.168.1.127:/home/ll/dsv41-config-server.py
scp dsv41-config.html      ll@192.168.1.127:/home/ll/dsv41-config.html
ssh ll@192.168.1.127 'python3 -m py_compile /home/ll/dsv41-config-server.py; \
  PW=$(cat ~/.console-sudo); echo "$PW" | sudo -S -p "" systemctl restart dsv41-config.service'
```

页面 HTML 每次请求读盘并返回 `Cache-Control: no-store`；修改页面**不需要重启服务**。
修改 Python 服务需要重启 `dsv41-config.service`（不影响 `dsv41-flash` 容器）。
控制台标签内的「重载页面」按钮会重新拉取 iframe。

2026-11-11 本次上线备份：

- `dsv41-config-server.py.bak-defaultcfg-1111-20261111-110219`
- `dsv41-config.html.bak-defaultcfg-1111-20261111-110219`
- `dsv41-config-*.bak-defaultcfg2-1111-20261111-110646`
- `dsv41-config-*.bak-defaultcfg3-1111-20261111-111022`
- `dsv41-config-server.py.bak-defaultcfg4-1111-20261111-111426`
- `dsv41-config-server.py.bak-defaultcfg5-1111-20261111-111650`

2026-11-16 本次上线备份（配置服务）：

- `dsv41-config-server.py.bak-dsparkedit-1116-20261116-133855`
- `dsv41-config.html.bak-dsparkedit-1116-20261116-133855`

## 测试

```bash
cd dsv41-config
python3 test_default_config.py     # 纯标准库；在临时目录里跑，不碰生产 recipe
```

测试覆盖：快照保存/权限/元数据脱敏、`.env` 差异计算、自动套用参数、显式 load、
`_service_worker("start")` 的 fail-closed 套用路径、HTTP `/api/config`、`/api/status`、
`/api/defaults` 各 action（含 `save_edited` 与 DSPARK 校验），以及「无字段改动 + saveAsDefault」的 no-op 快照。

## 注意

- 默认快照是完整的 `.env` 副本，含 API Key；不要把它复制到仓库或对外发送。
- DSPARK 的宿主 `serve.sh` 覆盖镜像副本；配方 `./start.sh update` 后须确认 `serve.sh` 仍含 `[dspark-config-1116]` 段，缺失则重放补丁。
- 生产 `.env` 与默认快照是两份独立文件；页面会显示两者的字段级差异。
- 若容器正在加载（`/health` 非 200），「保存运行中配置」按钮禁用，避免把回落的
  `.env` 值当成运行值保存。
- 配方升级（`./start.sh update`）不会自动改动 `logs/default-start.*`；如需保留旧默认，
  先在页面「保存 .env 为默认」或另存副本。

## 功能：权重变体切换（[variant-1122]）

页面（:8002）新增「权重变体」卡片，四档 EXL3 构建一键切换，每个档位显示本机实测值：

| key | 专家比特 | 整机权重 | KV（1M 并发） | ppl code/prose | decode |
| --- | --- | --- | --- | --- | --- |
| `29bpw` | 35×3bit + 5×2bit，草稿 4bit | 199.65 GiB | 5.28× | 3.5011 / 7.7645 | 163~176 |
| `mix3bpw`（当前默认） | 40×3bit，草稿 4bit | 207.56 GiB | 4.72× | 3.4907 / 7.7285 | 163~180 |
| `ext4bit` | 10×4bit + 30×3bit，草稿 4bit | 223.38 GiB | 3.58× | 3.4829 / 7.7046 | 118~134 |
| `35bpw` | 20×4bit + 20×3bit，草稿 6bit | 242.37 GiB | 2.21× | 3.4892 / 7.6972 | 105~114 |

切换动作（服务端后台任务，复用「任务进度」卡片与 `logs/config-apply.log`）：

1. 改写 recipe pin：`docker/prepare.sh`（`EXPORT_REPO/REVISION/DIR`）、`start.sh`
   （`EXPORT_REPO/EXPORT_MOUNT`）、`docker-compose.yml`（两条挂载），每文件留
   `*.bak-variant-<时间戳>`；
2. `./start.sh stop` → 清空 hybrid 链接目录 → 用 `build_hybrid_checkpoint.py` 从该导出重建；
3. 回写变体真实位宽到 hybrid 元数据（`exl3_export.avg_bits/mtp_bits`），再刷新
   `HYBRID_SHA256`（否则 `prepare.sh` 会拒绝非"验证过的字节"）；
4. `./start.sh start`（约 7 分钟），健康后重置 `restart=unless-stopped` 并同步端口网关。

API：

- `GET /api/variants`：四档列表（`ready` = 导出目录通过 `prepare.sh check`）、当前 pin、
  hybrid 索引体积、最近一次切换任务状态；
- `POST /api/variants`（需 `X-Admin-Key`）：`{"action":"switch","key":"mix3bpw","restart":true}`；
  已有任务进行中返回 409，未知 key 返回 400，导出不完整返回 409。

**元数据注意**：hybrid 构建是"复制导出的 config.json"，而 EXL3 导出器把 `avg_bits` 放在
`quantization_config` 顶层；合成导出（`merge_exports.py`）历史上复制了 2.9bpw 的 config，
导致控制台把 mix3bpw 显示成"平均 2.90 bpw"。现在三层防护：合成导出按张量头实算位宽、
修正两个合成导出的 config、切换时按变体表回写 hybrid 元数据。

测试：`python3 test_default_config.py` 覆盖 pin 改写（含幂等）、当前变体识别、hybrid 哈希回写、
未知变体拒绝；全部通过。

### 默认启动项（[variant-default-1122]）

变体卡片上点「设为默认」会把该档写入 `logs/variant-default.json`（`key/label/dir/repo/revision/
avg_bits/mtp_bits/saved_at/saved_by`），只写记录、不重建不重启：

- 卡片显示「默认」徽标，`GET /api/variants` 返回 `default` / `default_label` / `default_saved_at`；
- 「恢复默认」按钮（`POST /api/variants {"action":"restore_default"}`）会按默认档重放
  pin 改写 → 重建 hybrid → 冷启，用于误切到别的档位后一键回来；
- 默认档不改变 recipe 的启动参数快照：`logs/default-start.env`（`MAX_SEQS=4`、`MAX_BATCHED=4096`、
  `DSPARK=7`、`MAX_MODEL_LEN=1048576`、`auto_start: true`）仍是"启动时自动套用的参数"，
  两者互补：**参数**由 default-start 快照管，**权重档位**由 variant-default 记录管。

当前值（2026-11-22 13:07 设置）：`mix3bpw · 综合最优`，pin 与之一致；`DRY=1 ./start.sh start`
已验证它确实把 `…-EXL3-mix3bpw` 挂进容器。

## 适配 Pure-TP4 运行栈（[tep4-adapt-1126]，2026-11-26）

本页原有两块：**TEP4 满血部署**卡（[tep4-card-1124]）与 recipe 卡（配置编辑 / 默认启动配置 / 权重变体，
只对 `dsv41-flash` + `recipe/.env` + `./start.sh` 生效）。11-25 起 8000 端口实际由
`/media/ll/data/tep4/` 那套 **Pure TP4** 栈服务（`dsv41-tep4` + `dsv41-lmcache`），本次把 TEP4 卡片
对齐到真实栈：

- **启动脚本纠正**：`TEP4_RUN_SCRIPT` 由 `run-tep4.sh`（旧镜像 `localhost/vllm-main-sm80:…-tep4`，
  legacy TEP4、无 LMCache、`swa-bounded-replay` 默认开）改为 **`run-dsv41.sh`**（新镜像
  `ghcr.io/canoziia/vllm-sm80:latest` + Pure TP4 + params.json 驱动 + LMCache 挂载 +
  `--no-swa-bounded-replay`）。此前从卡片点「启动/重启」会静默退回旧栈。
- **回滚按钮语义**：`TEP4_ROLLBACK_SCRIPT` 改指 `run-tep4.sh`，按钮文案改为「回滚旧 TEP4 栈」。
- **默认值对齐**：`TEP4_DEFAULTS` 的 `MAX_SEQS 32→6`、`POWER_LIMIT 250→180`（仅补 params.json 缺键时的兜底）。
- **二级缓存真值**：`/api/tep4` 新增 `lmcache`（读 `127.0.0.1:18556/status` 的
  `storage_manager.l1_manager.memory_total_bytes`，即 L1 内存档容量/已用/对象数/L2 adapter 数）
  与 `launcher`、`extra_args`；卡片「二级缓存」行与「启动脚本」行据此显示。
- **不再伪造运行态**：recipe 容器缺失时 `container_cmdline()` 不再返回 `dspark=0`，
  `diff_config()` 直接返回空（此前会凭空报「DSpark 7→0」的假 pending）。
- **栈标识**：`/api/config` 新增 `live_stack`（`tep4`/`recipe`）；TEP4 在线时 recipe 配置卡顶部
  显示橙色提示「本卡不生效，请用 TEP4 卡片」。

`/api/tep4` 的 `pending` 仍按真值比对，例如当前 `POWER_LIMIT` 保存 180 而 GPU 实际 250，
会如实列出——要不要把功耗降到 180 由操作者点「应用功耗」决定（会改变吞吐）。
