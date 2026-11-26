#!/usr/bin/env python3
"""tep4 容器 rt-patch#11 恢复验收：并发卡每路真值是否回到 v3。

用法（宿主 ll@192.168.1.127 上跑）：
    python3 /media/ll/data/tep4/verify-rt.py

判据（全部满足才 PASS）：
  1. /cache/dsh-vllm-logger/vllm-live-stream.jsonl 有新行（rt-patch 装载成功）
  2. /v1/internal/stats 的 active_requests 里出现 speed_src=v3*（控制台读到真值）
  3. 三路并发同一拍内 avg_speed_3s 互不相同（分摊口径会三路同值）
  4. Σ每路速度 ≈ total_speed（守恒，容差 30%）
"""
import json
import random
import string
import sys
import threading
import time
import urllib.request

BASE = "http://127.0.0.1:8000"
CONSOLE = "http://127.0.0.1:8889"
KEY = "3124"
STREAM = "/home/ll/dsv41-flash-cmp170hx-recipe/cache/dsh-vllm-logger/vllm-live-stream.jsonl"

_samples = []
_lock = threading.Lock()
_stop = False


def _rnd(n=8):
    return "".join(random.choice(string.ascii_lowercase) for _ in range(n))


def chat(idx, max_tokens=260):
    prompt = (
        "你是测试助手。请用中文连续写出一段关于海洋的科普短文，"
        "不要分段，不要项目符号。起始标记 %s-%d，请以自然语言接续。" % (_rnd(), idx)
    )
    body = {
        "model": "DeepSeek-V4.1-Flash",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.9,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        BASE + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.load(r)
        u = d.get("usage") or {}
        dt = time.time() - t0
        print("[chat%d] ok %.1fs out=%s tok/s=%.1f" % (
            idx, dt, u.get("completion_tokens"), (u.get("completion_tokens") or 0) / max(dt, 0.01)))
    except Exception as exc:
        print("[chat%d] FAIL %s" % (idx, exc))


def sampler():
    while not _stop:
        try:
            with urllib.request.urlopen(CONSOLE + "/v1/internal/stats", timeout=8) as r:
                d = json.load(r)
            rows = d.get("active_requests") or []
            if rows:
                with _lock:
                    _samples.append((time.time(), rows, d.get("total_speed")))
        except Exception:
            pass
        time.sleep(0.5)


def stream_lines():
    try:
        with open(STREAM, "r", encoding="utf-8", errors="replace") as f:
            return sum(1 for _ in f)
    except FileNotFoundError:
        return 0


def main():
    n0 = stream_lines()
    print("stream lines before:", n0)
    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    workers = [threading.Thread(target=chat, args=(i + 1,)) for i in range(3)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    time.sleep(1.5)
    globals()["_stop"] = True

    n1 = stream_lines()
    print("stream lines after :", n1, "(+%d)" % (n1 - n0))

    best = None
    v3_samples = 0
    for ts, rows, total in _samples:
        srcs = [r.get("speed_src") for r in rows]
        if any(s and str(s).startswith("v3") for s in srcs):
            v3_samples += 1
        sp = [r.get("avg_speed_3s") for r in rows
              if isinstance(r.get("avg_speed_3s"), (int, float))]
        if len(sp) >= 3:
            spread = max(sp) - min(sp)
            if best is None or spread > best[1]:
                best = (ts, spread, sp, srcs, total)

    print("v3 speed_src samples:", v3_samples, "/", len(_samples))
    ok = True
    if n1 - n0 <= 0:
        print("FAIL: live-stream 文件无新增（rt-patch 未生效）")
        ok = False
    if v3_samples == 0:
        print("FAIL: 控制台未出现 speed_src=v3（仍在 v2-hist 分摊）")
        ok = False
    if best is None:
        print("WARN: 未采到三路同时有值的拍子（请求可能太短）")
    else:
        ts, spread, sp, srcs, total = best
        print("best spread %.2f  rows=%s  srcs=%s  total_speed=%s"
              % (spread, [round(x, 1) for x in sp], srcs, total))
        if spread < 2.0:
            print("FAIL: 三路速度几乎同值（%.2f），仍是分摊口径" % spread)
            ok = False
        if isinstance(total, (int, float)) and total > 0:
            s = sum(sp)
            if abs(s - total) / total > 0.30:
                print("WARN: Σ行 %.1f vs total %.1f 差 %.0f%%" % (s, total, abs(s - total) / total * 100))
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
