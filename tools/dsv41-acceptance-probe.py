#!/usr/bin/env python3
"""DSV4.1-Flash 投机解码验收探针（在 192.168.1.127 本机跑）。

改写自 Wiziechen/cmp170hx-glm53-dflash2-pp-fix 的验收电池（docs/RUNBOOK.zh-CN.md P4），
按本机形态（TP4/PP1、dspark by_load 深度随负载收窄、MAX_SEQS=4）做了三处改造：

  1. 不再假设"位置 0 必须非 0 才算健康"，而是先按 running 数找出**当前生效深度**，
     把深度之外的位置 0 读作"设计"，判据改成"位置之和 + 1 = 平均接受长度"自洽；
  2. 每个阶段各自截取 docker logs 窗口，逐阶段给判据，而不是事后人工翻日志；
  3. 加了 plain×2 对照组（仓库用它证明"触发条件只落在结构化/tool 上"）和槽复用轮次。

用法（低峰窗口，会真实打流量）：
    python3 dsv41-acceptance-probe.py --phase all
    python3 dsv41-acceptance-probe.py --phase single
    python3 dsv41-acceptance-probe.py --phase struct --container dsv41-flash

API Key：默认从 recipe 的 .env 读（`--env-file`），不写死在脚本里。
只用标准库；不写任何文件，不改任何配置。
"""

import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

# ---------- 参数与工具 ----------

DEFAULT_BASE = "http://127.0.0.1:8000/v1"
DEFAULT_MODEL = "DeepSeek-V4.1-Flash"
DEFAULT_ENV = "/home/ll/dsv41-flash-cmp170hx-recipe/.env"
DEFAULT_CONTAINER = "dsv41-flash"

# by_load 深度表（来自本机 --speculative-config；改 DSPARK 后按 serve.sh 重算，这里只是判读用）
BY_LOAD = [7, 5, 5, 5, 5, 5, 5, 5, 1, 2, 3, 4, 5]


def depth_for(running: int) -> int:
    """按 running 数查当前生效验证深度（by_load 索引 1 起）。"""
    i = max(1, min(int(running or 1), len(BY_LOAD)))
    return BY_LOAD[i - 1]


def read_key(env_file: str) -> str:
    try:
        with open(env_file, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("API_KEY="):
                    val = line.split("=", 1)[1].strip().strip("'\"")
                    return val
    except OSError:
        pass
    return ""


def post_json(url: str, payload: dict, key: str, timeout: int = 900) -> dict:
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def chat(base, key, payload, timeout=900):
    return post_json(base.rstrip("/") + "/chat/completions", payload, key, timeout)


def run_concurrent(fn, n):
    with cf.ThreadPoolExecutor(max_workers=max(1, n)) as pool:
        return list(pool.map(fn, range(n)))


# ---------- 四个场景的请求体 ----------

def req_single(model):
    return {
        "model": model,
        "messages": [{"role": "user", "content":
                      "Write a 900-word essay about the sea, in English."}],
        "temperature": 0,
        "max_tokens": 1200,
    }


STRUCUTRED_PROMPT = (
    "Return a JSON object with key items: an array of 30 objects, each with "
    "name (a long descriptive string) and value (an integer)."
)


def req_struct(model):
    return {
        "model": model,
        "messages": [{"role": "user", "content": STRUCUTRED_PROMPT}],
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_tokens": 4096,
    }


def req_tool(model):
    return {
        "model": model,
        "messages": [{"role": "user", "content":
                      "Use the get_weather tool to get the weather in Beijing, "
                      "then answer in one sentence."}],
        "tools": [{"type": "function", "function": {
            "name": "get_weather",
            "description": "Get current weather",
            "parameters": {"type": "object",
                           "properties": {"city": {"type": "string"}},
                           "required": ["city"]}}}],
        "temperature": 0,
        "max_tokens": 2048,
    }


def req_plain(model):
    return {
        "model": model,
        "messages": [{"role": "user", "content":
                      "Write a 600-word essay about the sea."}],
        "temperature": 0,
        "max_tokens": 2048,
    }


# ---------- 日志窗口解析 ----------

SPEC_RE = re.compile(
    r"SpecDecoding metrics: Mean acceptance length: ([\d.]+).*?"
    r"Accepted: (\d+) tokens, Drafted: (\d+) tokens, "
    r"Per-position acceptance rate: ([\d.,\s]+?), "
    r"Avg Draft acceptance rate: ([\d.]+)%")
RUN_RE = re.compile(
    r"Avg generation throughput: ([\d.]+) tokens/s, Running: (\d+) reqs")
GEN_RE = re.compile(r"Avg generation throughput: ([\d.]+) tokens/s")


def log_window(container: str, since_iso: str) -> str:
    try:
        out = subprocess.run(
            ["docker", "logs", "--since", since_iso, container],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        return out.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return "[probe] docker logs failed: %s" % exc


def parse_window(text: str):
    windows, running, gen = [], [], []
    for line in text.splitlines():
        m = SPEC_RE.search(line)
        if m:
            rates = [float(x) for x in re.findall(r"[\d.]+", m.group(4))]
            windows.append({
                "mean": float(m.group(1)),
                "accepted": int(m.group(2)),
                "drafted": int(m.group(3)),
                "rates": rates,
                "agg": float(m.group(5)),
            })
        r = RUN_RE.search(line)
        if r:
            running.append(int(r.group(2)))
            gen.append(float(r.group(1)))
            continue
        g = GEN_RE.search(line)
        if g:
            gen.append(float(g.group(1)))
    return windows, running, gen


def selfcheck(w: dict) -> bool:
    """位置之和 + 1 = 平均接受长度（仓库的自洽核验）。"""
    return abs(sum(w["rates"]) + 1.0 - w["mean"]) <= 0.03


# ---------- 单阶段执行 ----------

def do_phase(name, count, maker, base, key, model, container):
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
    t0 = time.time()
    try:
        results = run_concurrent(lambda _: chat(base, key, maker(model)), count)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        print("  ✗ 请求失败: %s" % exc)
        return {"name": name, "ok": False, "error": str(exc)}
    wall = time.time() - t0
    time.sleep(11)  # 等一个完整的 10s 指标窗落盘

    rows = []
    for r in results:
        ch = (r.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        content = msg.get("content") or ""
        finish = ch.get("finish_reason")
        tool_calls = msg.get("tool_calls")
        ok_json, items = False, 0
        if tool_calls:
            try:
                json.loads(tool_calls[0]["function"]["arguments"])
                ok_json = True
            except (ValueError, KeyError, TypeError):
                pass
        elif content:
            try:
                parsed = json.loads(content)
                ok_json = True
                items = len(parsed.get("items", [])) if isinstance(parsed, dict) else 0
            except ValueError:
                ok_json = False
        rows.append({
            "finish": finish,
            "tool_call": bool(tool_calls),
            "json_ok": ok_json,
            "items": items,
            "chars": len(content),
            "usage": r.get("usage") or {},
        })

    text = log_window(container, since)
    windows, running, gen = parse_window(text)
    return {"name": name, "count": count, "wall": round(wall, 1),
            "rows": rows, "windows": windows, "running": running,
            "gen": gen}


def verdict(p: dict):
    """按仓库判据给每个阶段结论。"""
    if p.get("error"):
        return False, ["请求失败"]
    notes, ok = [], True

    wins = p.get("windows") or []
    if not wins:
        return False, ["窗口里没有 SpecDecoding 指标（请求太快或日志窗口错位）"]

    run_max = max(p.get("running") or [1])
    depth = depth_for(run_max)
    pos0 = [w["rates"][0] for w in wins if w["rates"]]
    means = [w["mean"] for w in wins]
    bad = [w for w in wins if not selfcheck(w)]
    tail_zero = all(
        all(r == 0.0 for r in w["rates"][depth:]) for w in wins if len(w["rates"]) > depth)

    notes.append("窗口 %d 个 · running 峰值 %d · 生效深度 %d" % (len(wins), run_max, depth))
    notes.append("位置0 %.3f–%.3f · 平均接受 %.2f–%.2f · 聚合接受 %.1f%%–%.1f%%" % (
        min(pos0), max(pos0), min(means), max(means),
        min(w["agg"] for w in wins), max(w["agg"] for w in wins)))
    if bad:
        ok = False
        notes.append("✗ 自洽核验失败 %d 个窗口（位置之和+1 ≠ 平均接受长度，指标本身可疑）" % len(bad))
    if not tail_zero:
        notes.append("! 深度之外仍有非零位置（深度表与实际不符，先核对 --speculative-config）")

    name = p["name"]
    if name == "single":
        # 单流历史带宽（本机 72h 实测）：位置0 0.75–0.98、平均接受长度 3.4–5.9，随内容浮动；
        # 因此单流只卡"不要归零"，具体高低只报数（崩塌特征恰为 0.000）。
        avg_pos0 = sum(pos0) / len(pos0)
        if avg_pos0 < 0.60:
            ok = False
            notes.append("✗ 单流位置0 均值 %.3f < 0.60（历史带宽 0.75–0.98，已接近崩塌特征）" % avg_pos0)
        else:
            notes.append("单流位置0 均值 %.3f（历史带宽 0.75–0.98）· 平均接受 %.2f（历史带宽 3.4–5.9）"
                         % (avg_pos0, max(means)))
        if run_max > 1:
            notes.append("! 窗口里混入了并发流量（running 峰值 %d），单流判据只作参考" % run_max)
        if depth >= 7 and wins and wins[-1]["rates"] and wins[-1]["rates"][-1] == 0.0:
            notes.append("（深度 7 末位 0 属正常衰减，不作为判据）")
    else:
        if max(pos0) < 0.4:
            ok = False
            notes.append("✗ 位置0 %.3f < 0.4（接近仓库的崩塌特征，先立锚再谈优化）" % max(pos0))
        if max(means) < 2.0:
            ok = False
            notes.append("✗ 平均接受 %.2f < 2.0" % max(means))

    # 正确性（仓库的硬要求：删守卫类改动必须证明输出合法，这里只做抽检）
    for r in p["rows"]:
        if name in ("struct", "churn") and not r.get("tool_call") and not r["json_ok"]:
            ok = False
            notes.append("✗ 输出不是合法 JSON（finish=%s）" % r["finish"])
            break
    if name == "tool":
        for r in p["rows"]:
            if not r["tool_call"] or not r["json_ok"]:
                ok = False
                notes.append("✗ tool 参数不合法或未触发 tool_calls（finish=%s）" % r["finish"])
                break
    return ok, notes


PHASES = {
    "single": (1, req_single),
    "struct": (2, req_struct),
    "tool": (2, req_tool),
    "plain": (2, req_plain),
    "churn": (2, req_struct),  # 由 main 里串联 struct→plain→struct
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="DSV4.1-Flash 投机解码验收探针")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--key", default=os.environ.get("DSV41_API_KEY", ""))
    ap.add_argument("--env-file", default=DEFAULT_ENV)
    ap.add_argument("--container", default=DEFAULT_CONTAINER)
    ap.add_argument("--phase", default="all",
                    choices=["all", "single", "struct", "tool", "plain", "churn"])
    ap.add_argument("--repeat", type=int, default=1, help="每阶段重复轮数（取最好一轮判据）")
    args = ap.parse_args(argv)

    key = args.key or read_key(args.env_file)
    if not key:
        print("[probe] 未拿到 API Key（--key / DSV41_API_KEY / %s），将按无鉴权请求" % args.env_file)

    names = ["single", "struct", "tool", "plain"] if args.phase == "all" else [args.phase]
    summary = []
    print("[probe] base=%s model=%s container=%s" % (args.base, args.model, args.container))

    for name in names:
        for rep in range(args.repeat):
            if name == "churn":
                # 槽复用：结构化 → plain → 结构化 交替，两两交叠，复现 #61348 的 id 复用场景
                print("\n== %s 第 %d 轮（结构化↔plain↔结构化 交叠）==" % (name, rep + 1))
                since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
                t0 = time.time()
                seq = [req_struct, req_plain, req_struct]
                rows = []
                for maker in seq:
                    try:
                        res = run_concurrent(lambda _: chat(args.base, key, maker(args.model)), 2)
                    except (urllib.error.URLError, OSError) as exc:
                        print("  ✗ 请求失败: %s" % exc)
                        res = []
                    for r in res:
                        msg = (r.get("choices") or [{}])[0].get("message") or {}
                        content = msg.get("content") or ""
                        try:
                            json.loads(content)
                            ok_json = True
                        except ValueError:
                            ok_json = False
                        rows.append({"finish": (r.get("choices") or [{}])[0].get("finish_reason"),
                                     "json_ok": ok_json, "chars": len(content),
                                     "usage": r.get("usage") or {}})
                time.sleep(11)
                text = log_window(args.container, since)
                windows, running, gen = parse_window(text)
                p = {"name": name, "count": 2, "wall": round(time.time() - t0, 1),
                     "rows": rows, "windows": windows, "running": running, "gen": gen}
            else:
                count, maker = PHASES[name]
                print("\n== %s 第 %d 轮（%d 并发）==" % (name, rep + 1, count))
                p = do_phase(name, count, maker, args.base, key, args.model, args.container)

            ok, notes = verdict(p)
            for n in notes:
                print("   - " + n)
            print("   结论: %s" % ("PASS" if ok else "FAIL"))
            for r in p.get("rows") or []:
                print("   · finish=%-12s tool=%-5s json_ok=%-5s items=%-3d chars=%d tok=%s" % (
                    r.get("finish"), r.get("tool_call"), r.get("json_ok"),
                    r.get("items", 0), r.get("chars", 0),
                    (r.get("usage") or {}).get("completion_tokens")))
            summary.append((name, rep + 1, ok))

    print("\n== 汇总 ==")
    for name, rep, ok in summary:
        print("  %-8s 第%d轮  %s" % (name, rep, "PASS" if ok else "FAIL"))
    failed = [s for s in summary if not s[2]]
    print("\n%s" % ("全部通过：当前运行点与判据一致，可作为后续改动的锚。" if not failed
                    else "有 %d 项未过 —— 先按报告第五节核对运行参数（深度表/running/输出合法性），"
                         "不要直接下'退化'结论。" % len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
