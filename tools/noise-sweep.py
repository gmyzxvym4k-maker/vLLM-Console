#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""noise-sweep.py — 四档功耗/锁频扫描：下发设置 → 卡时间点提示录音 → 出一张"降噪代价表"。

为什么要它：啸叫的响度跟相电流纹波走，而"把功耗墙降到多少、要不要锁频"这个决定
必须用同一台机、同一机位的配对录音来判，靠耳朵听不出 2 dB 的差别。本脚本把
「切档 → 等稳态 → 提示录 15 秒 → 记录当档功耗」串起来，事后用 noise-lab 的
excess 口径（满载−空载谱差值）算每档的 HF 超量，最后给出取舍建议。

两个子命令：

  run     交互式扫描：逐档下发 gpu-ctl 设置、倒计时提示录音、采样功耗/频率；
          结束时（含 Ctrl-C）一定回滚到初始设置
  report  拿录回来的文件出表：档位 → HF 超量 → 最强频段 → dB(A) → 功耗 → 建议

用法（在 Mac 上跑、机器在 ssh 后面）：
  python3 tools/noise-sweep.py run \\
      --ctl "ssh ll@10.0.0.127 sudo -n /usr/local/bin/gpu-ctl" \\
      --out noise

  # 录完把这些文件拷进 noise/（文件名随便），按档位顺序传给 report：
  python3 tools/noise-sweep.py report --dir noise --idle noise/idle.m4a \\
      noise/s1.m4a noise/s2.m4a noise/s3.m4a noise/s4.m4a

在 GPU 机上直接跑就把 --ctl 写成 "sudo -n /usr/local/bin/gpu-ctl" 或省略（默认本机）。

安全约束（与 gpu-ctl 一致）：
  · 只调功耗墙 / 频率锁，不碰引擎参数、不重启实例
  · 频率锁重启自动解除；功耗墙会按初始值回滚（run 结束前必做）
  · 所有外部命令带超时，避免 nvidia-smi 进 D 状态时把脚本挂住
"""
import argparse
import glob
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CTL = "sudo -n /usr/local/bin/gpu-ctl"

# 默认四档：从现状出发，逐级往下压；锁频用 1200–1300（与 gpu-ctl lock 的区间语义一致）
DEFAULT_STEPS = [
    {"id": "s1", "label": "210 W · 不锁频（现状基准）", "pl": 210, "lock": None},
    {"id": "s2", "label": "210 W · 锁 1200–1300 MHz", "pl": 210, "lock": (1200, 1300)},
    {"id": "s3", "label": "180 W · 不锁频", "pl": 180, "lock": None},
    {"id": "s4", "label": "150 W · 不锁频", "pl": 150, "lock": None},
]


def load_lab():
    spec = importlib.util.spec_from_file_location("noise_lab", os.path.join(HERE, "noise-lab.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sh(cmd, timeout=25, dry=False):
    """跑一条外部命令；返回 (ok, stdout+stderr)。dry=True 只打印不执行。"""
    if dry:
        print("    [dry-run] " + cmd)
        return True, ""
    try:
        r = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return False, "超时（%ss）" % timeout
    except Exception as e:  # noqa: BLE001 - 外部命令失败只需如实上报
        return False, "%s: %s" % (type(e).__name__, e)


def apply_step(ctl, step, dry=False):
    cmds = ["pl %d all" % step["pl"]]
    if step["lock"]:
        cmds.append("lock %d %d all" % (step["lock"][0], step["lock"][1]))
    else:
        cmds.append("unlock all")
    oks = []
    for c in cmds:
        ok, out = sh("%s %s" % (ctl, c), dry=dry)
        print("    %s %s" % ("✓" if ok else "✗", c if ok else "%s → %s" % (c, out)))
        oks.append(ok)
    return all(oks)


def sample_power(ctl, dry=False):
    """用 gpu-ctl status --json 采样一次，返回 (平均功耗, 平均 SM 频率, 各卡功耗列表)。"""
    ok, out = sh("%s status --json" % ctl, dry=dry)
    if not ok or not out:
        return None, None, []
    try:
        d = json.loads(out[out.index("{"):])
    except ValueError:
        return None, None, []
    gpus = d.get("gpus") or []
    pw = [g.get("power_draw") for g in gpus if g.get("power_draw") is not None]
    cl = [g.get("sm_clock") for g in gpus if g.get("sm_clock") is not None]
    return (sum(pw) / len(pw) if pw else None,
            sum(cl) / len(cl) if cl else None,
            [round(p, 1) for p in pw])


def sample_toks(source):
    """从 vLLM 的 /metrics 抓当前生成吞吐（tok/s）。

    source 可以是 http URL，也可以是本地文件路径（便于离线自测）。
    只读 `avg_generation_throughput_toks_per_s`——引擎自己算的窗口均值，
    比拿请求计时反推更稳；抓不到就返回 None，表里如实留空，不拿 0 冒充。
    """
    if not source:
        return None
    try:
        if source.startswith(("http://", "https://")):
            with urllib.request.urlopen(source, timeout=5) as r:
                text = r.read().decode("utf-8", "replace")
        else:
            with open(source, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
    except Exception:  # noqa: BLE001 - 指标取不到不该让扫描中断
        return None
    vals = []
    for line in text.splitlines():
        if line.startswith("#") or "avg_generation_throughput_toks_per_s" not in line:
            continue
        try:
            vals.append(float(line.split()[-1]))
        except (ValueError, IndexError):
            continue
    return sum(vals) / len(vals) if vals else None


def countdown(secs, lead=3):
    """录音倒计时：先在终端报 lead 秒预备，再走 secs 秒，两端各响一声提示音。"""
    sys.stdout.write("\n")
    for i in range(lead, 0, -1):
        sys.stdout.write("\r  ▶ 预备… %d " % i)
        sys.stdout.flush()
        time.sleep(1)
    sys.stdout.write("\a\r  ● 开始录音 → 持续 %d 秒        \n" % secs)
    sys.stdout.flush()
    t0 = time.time()
    while True:
        el = time.time() - t0
        if el >= secs:
            break
        sys.stdout.write("\r    已录 %4.1f / %d s" % (el, secs))
        sys.stdout.flush()
        time.sleep(0.25)
    sys.stdout.write("\r  ■ 停！已录 %d 秒\a                        \n" % secs)
    sys.stdout.flush()


def cmd_run(args):
    steps = DEFAULT_STEPS
    os.makedirs(args.out, exist_ok=True)
    session = {"started": time.strftime("%Y-%m-%dT%H:%M:%S"), "ctl": args.ctl,
               "secs": args.secs, "steps": []}
    orig_pl, orig_clk, _ = sample_power(args.ctl, dry=args.dry_run)
    session["orig_pl"] = orig_pl
    session["orig_sm_clock"] = orig_clk

    print("=" * 72)
    print("四档扫描 · 每档 %d 秒录音；切档后等 %d 秒稳态" % (args.secs, args.settle))
    print("机位固定不动（胶带记号）；手机录音机请关「降噪」、选「单声道」")
    print("文件命名建议：%s/<档位id>.m4a —— report 按顺序取用" % args.out)
    print("=" * 72)

    try:
        for i, step in enumerate(steps, 1):
            print("\n[%d/%d] %s" % (i, len(steps), step["label"]))
            if not apply_step(args.ctl, step, dry=args.dry_run):
                print("  ⚠ 设置未全部成功，继续（这一档数据要打折）")
            print("  等 %d 秒让频率/温度稳态…" % args.settle)
            time.sleep(0 if args.dry_run else args.settle)
            p, c, per = sample_power(args.ctl, dry=args.dry_run)
            print("  当档实测：平均功耗 %s W · 平均 SM %s MHz" %
                  ("%.1f" % p if p else "--", "%.0f" % c if c else "--"))
            countdown(0 if args.dry_run else args.secs, lead=0 if args.dry_run else 3)
            p2, c2, per2 = sample_power(args.ctl, dry=args.dry_run)
            tok = sample_toks(args.metrics_url) if args.metrics_url else None
            rec = {"id": step["id"], "label": step["label"], "pl": step["pl"],
                   "lock": step["lock"], "ts": time.time(),
                   "power_w": p2 if p2 is not None else p,
                   "sm_clock": c2 if c2 is not None else c,
                   "tok_s": round(tok, 1) if tok is not None else None,
                   "per_gpu_w": per2 or per}
            print("  当档吞吐：%s tok/s" % ("%.1f" % tok if tok is not None else "--（未接指标源）"))
            session["steps"].append(rec)
            print("  这一档的录音请命名：%s.m4a（或任意名，report 时按顺序传）" % step["id"])
            if i < len(steps) and not args.dry_run:
                input("  按回车进入下一档…")

        print("\n[参考档] 空载")
        print("  现在停掉推理实例，等 30 s 后录音；这段是 excess 的基准，必须和满载同机位。")
        if not args.dry_run:
            input("  准备好了按回车开始倒计时…")
        countdown(0 if args.dry_run else args.secs, lead=0 if args.dry_run else 3)
        session["steps"].append({"id": "idle", "label": "空载参考", "ts": time.time()})
        session["idle_file_hint"] = "idle"
    finally:
        print("\n回滚到初始设置（PL %s / 解锁频率）…" % ("%.0f" % orig_pl if orig_pl else "--"))
        rollback = {"pl": int(round(orig_pl)) if orig_pl else 210, "lock": None}
        apply_step(args.ctl, rollback, dry=args.dry_run)
        session["rolled_back"] = True
        path = os.path.join(args.out, "session.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(session, fh, ensure_ascii=False, indent=2)
        print("会话记录已写：%s" % path)


def hf_excess(lab, load_spec, idle_spec):
    """满载/空载两段 → (2k-20k 超量 dB, 全带超量 dB, 最强 1/3 倍频程, dB(A) 差)。"""
    fr, L, _, _ = lab._psd_of(load_spec)
    _, I, _, _ = lab._psd_of(idle_spec)
    def ratio(lo, hi):
        m = (fr >= lo) & (fr < hi)
        e = float(np.sum(L[m])) / max(float(np.sum(I[m])), 1e-30)
        return 10.0 * float(np.log10(max(e, 1e-30)))
    diff = 10.0 * np.log10(np.maximum(L, 1e-30)) - 10.0 * np.log10(np.maximum(I, 1e-30))
    peak = max(lab.THIRD_OCT, key=lambda c: float(diff[(fr >= c * 2 ** (-1 / 6.0)) & (fr < c * 2 ** (1 / 6.0))].mean()))
    a_load = lab.analyze_file(load_spec)
    a_idle = lab.analyze_file(idle_spec)
    return ratio(2000, 20000), ratio(20, 20000), peak, a_load["dba_dbfs"], a_load["dba_dbfs"] - a_idle["dba_dbfs"]


def cmd_report(args):
    lab = load_lab()
    session = {}
    sp = os.path.join(args.dir, "session.json")
    if os.path.exists(sp):
        with open(sp, encoding="utf-8") as fh:
            session = json.load(fh)
    by_id = {s["id"]: s for s in (session.get("steps") or [])}

    idle = args.idle
    if not idle:
        cands = sorted(glob.glob(os.path.join(args.dir, "idle.*")))
        if cands:
            idle = cands[0]
        else:
            sys.exit("缺少空载参考录音：用 --idle 指定（必须与满载同机位）")

    rows = []
    for f in args.files:
        base = os.path.basename(f)
        key = base.split(".")[0]
        meta = by_id.get(key) or {}
        hf, full, peak, dba, ddba = hf_excess(lab, f, idle)
        rows.append({"file": base, "label": meta.get("label", key),
                     "power_w": meta.get("power_w"), "tok_s": meta.get("tok_s"),
                     "hf": hf, "full": full, "peak": peak, "dba": dba, "ddba": ddba})

    print("%-26s %8s %8s %9s %8s %8s %9s" %
          ("档位", "HF超量", "全带", "最强频段", "dB(A)", "功耗", "吞吐 tok/s"))
    print("-" * 96)
    for r in rows:
        print("%-26s %+7.1f %+7.1f %8.0f Hz %8.1f %8s %9s"
              % (r["label"][:26], r["hf"], r["full"], r["peak"], r["dba"],
                 ("%.0f W" % r["power_w"]) if r.get("power_w") else "—",
                 ("%.1f" % r["tok_s"]) if r.get("tok_s") else "—"))
    print("-" * 96)
    print("读法：HF超量 = 2–20 kHz 相对空载的能量比。这是唯一该看的指标——")
    print("      全带/A计权会被低频环境声淹没（实测一份录音整段只差 2.4 dB，HF 却差 7.4 dB）。")
    print("      吞吐列取自当刻引擎指标，只有在各档负载请求一致（同并发/同 prompt 集）时才可比。")

    if rows:
        best = min(rows, key=lambda r: r["hf"])
        print("\nHF 超量最低档：%s（%+.1f dB，最强 %.0f Hz）" % (best["label"], best["hf"], best["peak"]))
        base = rows[0]
        print("相对基准档（%s）降低 %.1f dB" % (base["label"], base["hf"] - best["hf"]))
        if best["hf"] >= 3.0:
            print("⚠ 最好的档位仍在 +3 dB 以上：软件调参到头了，下一步走隔声/减振/电源。")
        else:
            print("✓ 已压到 +3 dB 以内，可考虑锁定这一档。")
        tb, tp = base.get("tok_s"), best.get("tok_s")
        d_hf = base["hf"] - best["hf"]
        if tb and tp and d_hf > 0.3:
            loss = (tb - tp) / tb * 100.0
            print("吞吐代价   ：%.1f → %.1f tok/s（−%.1f%%），HF 降 %.1f dB"
                  % (tb, tp, loss, d_hf))
            print("            每降 1 dB HF 代价 %.1f%% 吞吐 —— %s"
                  % (loss / d_hf, "划算" if loss / d_hf <= 2.0 else
                     "偏高，建议折中选一档" if loss / d_hf <= 5.0 else "不值得"))
        else:
            print("\n取舍建议：把这一档的 tok/s 跟上表并列，算「每降 1 dB HF 代价多少吞吐」；")
            print("          一般 HF 每降 1 dB 换 ≤2% 吞吐是划算的，超过 5% 就别为耳朵牺牲产能了。")


def main():
    ap = argparse.ArgumentParser(description="四档功耗/锁频扫描 + 降噪代价表")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="交互式扫描（下发 + 提示录音 + 采样功耗）")
    r.add_argument("--ctl", default=DEFAULT_CTL, help="gpu-ctl 前缀命令，默认 %s" % DEFAULT_CTL)
    r.add_argument("--out", default="noise", help="会话记录目录（默认 noise/）")
    r.add_argument("--secs", type=int, default=15, help="每档录音秒数（默认 15）")
    r.add_argument("--settle", type=int, default=20, help="切档后稳态等待秒数（默认 20）")
    r.add_argument("--metrics-url",
                   help="vLLM /metrics 地址（如 http://10.0.0.127:18420/metrics）；给了才抓 tok/s")
    r.add_argument("--dry-run", action="store_true", help="只打印命令与提示，不真的执行/等待")
    r.set_defaults(func=cmd_run)

    p = sub.add_parser("report", help="录音出表")
    p.add_argument("files", nargs="+", help="按档位顺序的录音（文件名前半段与档位 id 对应即可）")
    p.add_argument("--idle", help="空载参考录音")
    p.add_argument("--dir", default="noise", help="session.json 所在目录（默认 noise/）")
    p.set_defaults(func=cmd_report)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
