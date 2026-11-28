# Port `tools/perf-harness.js:parseMetrics` to Rust

You're in a Rust crate (napi-rs) fast-anything generated for this: `/Users/Apple/vll-console-opt/.fast/ports/tools.perf-harness.js.parseMetrics`.
Write `parseMetrics` in `src/lib.rs` so it behaves **exactly** like the JavaScript below, and runs fast.
Only edit files in this folder. Don't touch the JavaScript project.

## The original (tools/perf-harness.js:16)

```js
function parseMetrics(text) {
  const result = {};
  const lines = text.split('\n');
  for (const line of lines) {
    if (line.startsWith('#') || !line.trim()) continue;
    const idx = line.lastIndexOf(' ');
    if (idx === -1) continue;
    const metricPart = line.substring(0, idx).trim();
    const value = parseFloat(line.substring(idx + 1).trim());
    if (isNaN(value)) continue;
    let name = metricPart;
    let labels = {};
    // 与 /^(.+?)\{(.+)\}$/ 等价；这里写成 0x7B/0x7D 的转义形式是为了让 fast-anything 的括号匹配器
    // 不被正则字面量里的花括号带偏（它按字符数括号，会把 { } 当成函数体的一部分）。
    const labelMatch = metricPart.match(/^(.+?)\x7b(.+)\x7d$/);
    if (labelMatch) {
      name = labelMatch[1];
      for (const kv of labelMatch[2].split(',')) {
        const eqIdx = kv.indexOf('=');
        if (eqIdx > 0) {
          const k = kv.substring(0, eqIdx);
          const v = kv.substring(eqIdx + 1).replaceAll('"', ''); // 与 server.js 的 .replace(/"/g, '') 等价；写 replaceAll 是为了让 fast-anything 的 codeOnly 不把正则里的引号当成字符串起点
          labels[k] = v;
        }
      }
    }
    const key = name + '|' + JSON.stringify(labels);
    result[key] = value;
  }
  return result;
}
```

## Real calls

fast-anything recorded 500 real calls (out of 2,540 while the app ran). A few:

```
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
parseMetrics("# HELP vllm:num_requests_running synthetic metric for parseMetrics profiling\n# TYPE vllm:num_r…  ->  { vllm:num_requests_running|{"engine":"0","model_name":"Dee…
```

## Rules

- Same result for every input, edge cases included: empty input, zero, negatives, NaN and infinity, non-ASCII text, very long input. verify tests these too.
- JavaScript strings are UTF-16: `.length`, indexing and `charCodeAt` count UTF-16 code units. Use `s.encode_utf16()` for anything index- or length-based (bytes are fine after checking `is_ascii()`).
- JavaScript numbers are f64. Integer math is exact only up to 2^53; use `f64` unless the values are clearly small integers.
- Results are compared with a relative tolerance of 1e-9. Keep the same order of float operations.
- Where JavaScript throws, return `Err(Error::from_reason(...))`.
- Each call crosses from JavaScript into Rust: keep conversions cheap, don't clone big inputs.
- Make it fast: no needless allocation, borrow, `with_capacity`, fast paths for common cases.
- Keep `#[napi(js_name = "parseMetrics", catch_unwind)]` as it is.
- Note: no TypeScript types, types are inferred from recorded calls.

## Check

Run `cargo check` here. Then fast-anything builds the crate in release mode and replays all 500 recorded calls against it
(`fast-anything verify tools/perf-harness.js:parseMetrics`).
