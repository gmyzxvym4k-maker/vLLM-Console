# fast-anything 热点评估与 Rust 移植验证（2026-11-28，[fastanything-1128]）

## 背景

用户要求「用 fast-anything 优化」控制台。本项目是 Node 服务端（`server.js`，约 1.78 万行）+ 内联前端，
线上跑在 `192.168.1.127:8889`（容器引擎 `dsv41-tep4`）。

本机 macOS 没有 vLLM 后端，直接启动 `server.js` 的采样路径拿不到 `/metrics` 数据。做法：
写 `tools/perf-harness.js`，从 `server.js` 切片最热的纯函数 **`parseMetrics`**
（每次 500ms stats 轮询都要解析一份 64–140KB 的 Prometheus 文本），合成与 vLLM `/metrics`
同构的 139KB 文本做真实压力（HELP/TYPE、多 label、直方图分桶，1296 个 key）。

## 扫描（fast_scan）

```bash
node tools/perf-harness.js 2500      # 约 4s
```

结果：

| 函数 | share | 可移植 |
|---|---|---|
| `tools/perf-harness.js:parseMetrics` | **91.0%** | ✅ worth_porting = true，无 blockers |

> 注：fast-anything 的 `codeOnly` 不认正则字面量，函数体里的 `/^(.+?)\{(.+)\}$/` 与 `/"/g`
> 会让它的括号匹配器把 `{ }` / `"` 当成代码结构，导致函数体解析失败（表现为 hotspots 为空）。
> 解法：harness 副本里把这两处改写成**语义等价**的形式——`\x7B`/`\x7D` 与 `replaceAll('"', '')`，
> 其余实现与 `server.js` 逐字节一致（`assertSameAsServer()` 做结构级校验，不一致会告警）。
> 这与项目路径是否含中文无关（ASCII 路径副本同样复现）。

## 移植（fast_port + 手写 src/lib.rs）

- 记录 **500 条真实调用**（`recordings.jsonl`，160MB，未入库）。
- Rust 实现逐条对齐 JS 语义，容易踩的点都覆盖了：
  - `split('\n')`、跳过 `#` 开头或 trim 后为空的行；
  - `String.trim` 的完整空白集合（Unicode WhiteSpace + LineTerminator，含 `U+FEFF`）；
  - `parseFloat` 的「最长数字前缀」规则（`1e` → 1、`.` → NaN、`Infinity`、`+/-`）；
  - `/^(.+?)\{(.+)\}$/` 的非贪婪前缀 + 贪婪正文 + 结尾 `}` 规则（含 `a{}` 不匹配、`a{}b}` 匹配）；
  - label 的 `split(',')`、`indexOf('=')` 与去引号；
  - `JSON.stringify(labels)` 的**键序**（数组索引键升序 + 其余插入序）与 JS 转义规则。

## 验证（fast_verify）

**708/708 通过**（500 条真实调用 + 208 条派生用例 + 8 条边界），0 失败。

## 性能（micro + fast_bench）

| 版本 | 每次调用 | 相对 JS |
|---|---|---|
| 生产 JS（harness 内 JIT 稳定） | 1.64 ms | 1.00× |
| Rust · serde_json 返回 | 1.83 ms | **0.90×** |
| Rust · napi Object 直接返回 | 1.88 ms | 0.86× |

- 已做过的优化：字节扫描代替 `Vec<char>`、复用缓冲区、避免 `format!`、返回对象改为 `Map::with_capacity`。
- **结论：不启用（不 fast_enable）。** 解析本身并不慢，慢在**跨语言边界**：每次调用要把 138KB 字符串
  传进 Rust，再把 1296 个键的对象传回 JS；这两段开销超过了 Rust 解析带来的收益。
- `fast_bench`（未启用任何 port）：3.87s vs 3.97s，报告显示 1.0×（噪声）。

## 后续可选方向（若要继续提速）

1. **缩小跨边界载荷**：让调用方只取需要的字段，或 Rust 直接返回「解析 + 常用聚合」的结果
   （如 `counterTotal(prefix)` 直接给数字），把多次跨界合并成一次。
2. **真正的瓶颈不在这**：控制台 CPU 主要花在每 500ms 的多次 stats 重算与子进程（`nvidia-smi`、`pgrep`、`lsof`）。
   已有 350ms stats 结果缓存、GPU 采样单飞 + 熔断、`skip` 等优化；继续提速应从采样合并/缓存下手。
3. 如果以后改为「引擎侧推送结构化指标」，解析成本会直接消失——那是比 Rust 化更彻底的方向。

## 复现

```bash
# 1) 采样（在原项目根目录即可）
node tools/perf-harness.js 2500

# 2) fast-anything 的 scan/port/verify 建议在 ASCII 路径的项目副本里跑
#    （本项目路径含中文，工具的文件定位偶发不稳；这是工具的问题，不是项目的）
mkdir -p /Users/Apple/vll-console-opt/tools
cp server.js index.html /Users/Apple/vll-console-opt/
cp tools/perf-harness.js /Users/Apple/vll-console-opt/tools/
#    然后对 /Users/Apple/vll-console-opt 执行 fast_scan / fast_port / fast_verify
```

## 产物

- `parseMetrics/Cargo.toml`、`parseMetrics/src/lib.rs`：验证通过的 Rust 实现（未启用）
- `parseMetrics/TASK.md`：fast-anything 生成的移植任务与原函数
- `fast-anything-report.md` / `.svg`：工具生成的报告（未启用 port 时的 1.0× 形态）
- `../../tools/perf-harness.js`：可重复的压测入口
