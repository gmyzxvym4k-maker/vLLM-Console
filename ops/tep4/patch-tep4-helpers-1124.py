#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Restore the TEP4 helper functions deleted by the status replacement."""
from pathlib import Path

P = Path("/home/ll/dsv41-config-server.py")
s = P.read_text(encoding="utf-8")

if "def _tep4_cmdline():" in s:
    print("helpers already present")
    raise SystemExit(0)

HELPERS = r'''
def _tep4_json_flag(text, flag):
    m = re.search(re.escape(flag) + r"(?:\s+|=)(\{.*?\})(?=\s+--|\s*$)", text)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except Exception:
        return {}


def _tep4_cmdline():
    rc, out = run(["docker", "exec", TEP4_CONTAINER, "sh", "-c",
                   "ps -eo args | grep 'vllm serve' | grep -v grep"], 8)
    text = out.splitlines()[0] if rc == 0 and out.strip() else ""
    if not text:
        return {}, ""

    def flag(name):
        m = re.search(re.escape(name) + r"(?:\s+|=)(\S+)", text)
        return m.group(1) if m else ""

    spec = _tep4_json_flag(text, "--speculative-config")
    comp = _tep4_json_flag(text, "--compilation-config")
    engram = _tep4_json_flag(text, "--engram-config")
    mm = re.search(r"vllm serve\s+(\S+)", text)
    cfg = {
        "model_path": mm.group(1) if mm else "",
        "served": flag("--served-model-name"),
        "port": flag("--port"),
        "tp": flag("--tensor-parallel-size"),
        "pp": flag("--pipeline-parallel-size"),
        "dcp": flag("--decode-context-parallel-size"),
        "ep": "--enable-expert-parallel" in text,
        "ctx": flag("--max-model-len"),
        "seqs": flag("--max-num-seqs"),
        "batched": flag("--max-num-batched-tokens"),
        "kvmem": flag("--kv-cache-memory"),
        "spec_method": spec.get("method", ""),
        "spec_k": spec.get("num_speculative_tokens"),
        "engram": bool(engram.get("cpu_offload")),
        "graph": comp.get("max_cudagraph_capture_size"),
    }
    return cfg, text


def _tep4_metrics(port=8000):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/metrics" % port, timeout=5) as r:
            text = r.read().decode("utf-8", "replace")
    except Exception:
        return {}
    out = {}
    m = re.search(r'kv_cache_size_tokens="?(\d+)', text)
    if m:
        out["kv_tokens"] = int(m.group(1))
    m = re.search(r'num_gpu_blocks="?(\d+)', text)
    if m:
        out["kv_blocks"] = int(m.group(1))
    m = re.search(r'num_requests_running\{[^}]*\}\s+([0-9.]+)', text)
    if m:
        out["running"] = float(m.group(1))
    return out


'''

anchor = "def tep4_status():"
if anchor not in s:
    raise SystemExit("tep4_status anchor missing")
s = s.replace(anchor, HELPERS + anchor, 1)
P.write_text(s, encoding="utf-8")
print("helpers restored")
