# ⚡ vll-console-opt: 1.0× faster

`/Users/Apple/.nvm/versions/node/v22.23.2/bin/node tools/perf-harness.js 2500` went from **3.87s** to **3.97s** (median of 3 runs each, original and Rust interleaved).

![fast-anything report](report.svg)

| function | per call | checked against |
|---|---|---|

The original code stays in place: set `FAST_ANYTHING_DISABLE=1` to run it, or `fast-anything disable <id>` to remove the switch.

<sub>Made with [fast-anything](https://github.com/EL4CTEO/fast-anything)</sub>
