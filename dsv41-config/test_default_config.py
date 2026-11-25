#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for the [default-start-1111] default startup config.

Runs against a throw-away copy of the recipe .env; it never touches the real
recipe.  Run with:  python3 test_default_config.py
"""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOD_PATH = HERE / "dsv41-config-server.py"


def load_module():
    spec = importlib.util.spec_from_file_location("dsv41cfg", str(MOD_PATH))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ENV = """\
# test env
PORT=8000
HOST=0.0.0.0
API_KEY=test-secret-1234
SERVED_MODEL_NAME=DeepSeek-V4.1-Flash
MODELS_DIR=/tmp/models
P2P=auto
EXTRA_ARGS='--allowed-origins ["*"] --max-model-len 262144'
MAX_SEQS=8
MAX_BATCHED=2048
DSPARK=7
"""


def setup_module():
    mod = load_module()
    tmp = Path(tempfile.mkdtemp(prefix="dsv41-default-test-"))
    repo = tmp / "recipe"
    logs = repo / "logs"
    logs.mkdir(parents=True)
    (repo / ".env").write_text(ENV, encoding="utf-8")
    (repo / "logs" / "serve.log").write_text("GPU KV cache size: 1,000 tokens\n", encoding="utf-8")
    mod.REPO = repo
    mod.ENV_FILE = repo / ".env"
    mod.LOG_DIR = logs
    mod.BACKUP_DIR = logs / "env-backups"
    mod.APPLY_LOG = logs / "config-apply.log"
    mod.DEFAULT_ENV = logs / "default-start.env"
    mod.DEFAULT_META = logs / "default-start.json"
    mod.DEFAULT_BACKUP_DIR = logs / "default-backups"
    mod.PAGE_FILE = HERE / "dsv41-config.html"
    return mod, tmp


def fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


def assert_eq(got, want, label):
    if got != want:
        fail("%s: got %r want %r" % (label, got, want))


def main():
    mod, tmp = setup_module()

    # 1. no snapshot yet
    s = mod.default_summary()
    assert_eq(s["exists"], False, "initial exists")
    assert_eq(s["auto_start"], False, "initial auto_start")

    # 2. save current .env as default
    s = mod.save_default("127.0.0.1")
    assert_eq(s["exists"], True, "saved exists")
    assert_eq(s["matches_env"], True, "saved matches env")
    assert_eq(s["auto_start"], False, "saved auto_start")
    assert_eq(s["values"]["MAX_SEQS"], "8", "saved max seqs")
    if s["values"]["API_KEY"] == "test-secret-1234":
        fail("API key leaked in summary")
    if not (mod.DEFAULT_ENV.exists() and mod.DEFAULT_META.exists()):
        fail("snapshot files missing")
    mode = stat.S_IMODE(mod.DEFAULT_ENV.stat().st_mode)
    assert_eq(mode, 0o600, "snapshot mode")
    meta = json.loads(mod.DEFAULT_META.read_text(encoding="utf-8"))
    if "test-secret-1234" in json.dumps(meta):
        fail("API key stored in metadata")

    # 3. change .env -> summary must show a diff, not "matches"
    mod.ENV_FILE.write_text(ENV.replace("MAX_SEQS=8", "MAX_SEQS=4"), encoding="utf-8")
    s = mod.default_summary()
    assert_eq(s["matches_env"], False, "changed matches")
    assert_eq(s["diff_count"], 1, "diff count")
    assert_eq(s["diff"][0]["key"], "MAX_SEQS", "diff key")

    # 4. auto-start parameter persists
    s = mod.set_auto_start(True)
    assert_eq(s["auto_start"], True, "auto_start true")
    s = mod.default_summary()
    assert_eq(s["auto_start"], True, "auto_start persisted")

    # 5. apply before start restores .env and keeps a backup
    res = mod.apply_default_before_start()
    assert_eq(res["applied"], True, "apply before start")
    assert_eq(mod.ENV_FILE.read_text(encoding="utf-8"), ENV, "env restored")
    backups = list(mod.BACKUP_DIR.glob("env-*.env"))
    assert_eq(len(backups), 1, "env backup count")
    res2 = mod.apply_default_before_start()
    assert_eq(res2["applied"], False, "second apply no-op")
    assert_eq(res2["reason"], "already_same", "second apply reason")

    # 6. load default (explicit) writes .env and backs up
    mod.ENV_FILE.write_text(ENV.replace("MAX_SEQS=8", "MAX_SEQS=2"), encoding="utf-8")
    res = mod.load_default("127.0.0.1")
    if not res.get("backup"):
        fail("load_default returned no backup")
    assert_eq(mod.ENV_FILE.read_text(encoding="utf-8"), ENV, "load restored env")

    # 7. save again -> previous default is backed up
    mod.save_default("127.0.0.1")
    defs = list(mod.DEFAULT_BACKUP_DIR.glob("default-*.env"))
    assert_eq(len(defs), 1, "default backup count")

    # 7b. running snapshot: .env may be edited but not applied; the running
    #     command line must win for the saved default.
    pending_env = ENV.replace("MAX_SEQS=8", "MAX_SEQS=4").replace(
        "--max-model-len 262144", "--max-model-len 524288")
    mod.ENV_FILE.write_text(pending_env, encoding="utf-8")

    def fake_running(force=False):
        return {"health": 200, "cmdline": {
                    "max-model-len": "262144", "max-num-seqs": "8",
                    "max-num-batched-tokens": "2048",
                    "served-model-name": "DeepSeek-V4.1-Flash", "port": "8000",
                    "speculative-config": '{"method":"dspark","num_speculative_tokens":7}',
                    "dspark": "7"},
                "container": "running", "published_port": "8000",
                "checked_at": "11:00:00", "gpus": []}
    mod.runtime_status = fake_running
    text, detail = mod.running_env_text()
    if "MAX_SEQS=8" not in text:
        fail("running snapshot did not use live MAX_SEQS")
    live_vals = mod.current_values_from_text(text)
    assert_eq(live_vals["MAX_MODEL_LEN"], "262144", "running snapshot live ctx")
    if "--max-model-len 524288" in text:
        fail("running snapshot kept the pending 512K flag")
    s = mod.save_default("127.0.0.1", text=text, source="running", source_detail=detail)
    assert_eq(s["source"], "running", "running source")
    assert_eq(s["values"]["MAX_SEQS"], "8", "running max seqs")
    assert_eq(s["values"]["MAX_MODEL_LEN"], "262144", "running ctx")
    assert_eq(s["matches_env"], False, "running snapshot differs from pending .env")
    mod.ENV_FILE.write_text(ENV, encoding="utf-8")

    # 8. HTTP endpoints
    mod.runtime_status = fake_running

    srv = mod.Server(("127.0.0.1", 0), mod.Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = "http://127.0.0.1:%d" % port

    def get(path):
        with urllib.request.urlopen(base + path, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json",
                                              "X-Admin-Key": "test-secret-1234"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    code, data = get("/api/config")
    assert_eq(code, 200, "GET /api/config")
    assert_eq(data["defaults"]["exists"], True, "GET defaults exists")
    assert_eq(data["defaults"]["auto_start"], True, "GET defaults auto_start")

    code, data = get("/api/status")
    assert_eq(code, 200, "GET /api/status")
    assert_eq(data["defaults"]["exists"], True, "status defaults exists")

    # save again via API
    code, data = post("/api/defaults", {"action": "save"})
    assert_eq(code, 200, "POST save")
    assert_eq(data["defaults"]["exists"], True, "POST save exists")

    # save the running config via API
    code, data = post("/api/defaults", {"action": "save", "source": "running"})
    assert_eq(code, 200, "POST save running")
    assert_eq(data["defaults"]["source"], "running", "POST save running source")

    # edit the default snapshot itself (does not touch .env)
    code, data = post("/api/defaults", {"action": "save_edited", "values": {
        "SERVED_MODEL_NAME": "DeepSeek-V4.1-Flash",
        "MAX_SEQS": "6", "MAX_MODEL_LEN": "131072", "MAX_BATCHED": "2048",
        "DSPARK": "5", "PORT": "8000", "P2P": "auto"}})
    assert_eq(code, 200, "POST save_edited")
    assert_eq(data["defaults"]["source"], "manual", "save_edited source")
    assert_eq(data["defaults"]["values"]["MAX_SEQS"], "6", "save_edited max seqs")
    assert_eq(data["defaults"]["values"]["MAX_MODEL_LEN"], "131072", "save_edited ctx")
    assert_eq(data["defaults"]["values"]["DSPARK"], "5", "save_edited dspark")
    code, data = post("/api/defaults", {"action": "save_edited", "values": {
        "DSPARK": "8"}})
    assert_eq(code, 400, "save_edited rejects dspark 8")

    # no-op config save + saveAsDefault must still snapshot
    code, data = post("/api/config", {"values": {}, "saveAsDefault": True})
    assert_eq(code, 200, "POST config noop + saveAsDefault")
    assert_eq(data["changed"], [], "noop changed")
    assert_eq(data["default_saved"]["exists"], True, "noop default saved")

    # toggle auto_start via API
    code, data = post("/api/defaults", {"action": "auto_start", "value": False})
    assert_eq(code, 200, "POST auto_start false")
    assert_eq(data["defaults"]["auto_start"], False, "API auto_start false")

    # 9. _service_worker("start") must restore the default before launching when
    #    auto_start is on.  Fake the subprocess so no real start.sh runs.
    mod.ENV_FILE.write_text(pending_env, encoding="utf-8")
    mod.set_auto_start(True)

    class FakePopen(object):
        def __init__(self, args, **kwargs):
            self.args = args
        def wait(self):
            return 0
    import types
    import subprocess as real_subprocess
    mod.subprocess = types.SimpleNamespace(Popen=FakePopen, STDOUT=real_subprocess.STDOUT)
    mod.run = lambda *a, **k: (0, "")
    mod.sync_gateway = lambda: (0, "ok")
    mod._apply_lock.acquire()
    mod._service_worker("start")
    default_text = mod.DEFAULT_ENV.read_text(encoding="utf-8")
    assert_eq(mod.ENV_FILE.read_text(encoding="utf-8"), default_text,
              "start applied default env")
    st = mod.apply_status()
    assert_eq(st["phase"], "done", "start phase")
    if "已套用默认启动配置" not in st["message"]:
        fail("start message missing default note: %r" % st["message"])
    mod.subprocess = real_subprocess

    # restore + clear
    code, data = post("/api/defaults", {"action": "load"})
    assert_eq(code, 200, "POST load")
    assert_eq(data["restored"], "default-start.env", "restored name")
    mod.set_auto_start(False)
    code, data = post("/api/defaults", {"action": "clear"})
    assert_eq(code, 200, "POST clear")
    assert_eq(data["defaults"]["exists"], False, "cleared")


    # ---------------------------------------------------------------- [variant-1122]
    # 权重变体：pin 改写、当前变体识别、hybrid 哈希回写、就绪判断。
    fake_repo = tmp / "recipe-variant"
    (fake_repo / "docker").mkdir(parents=True)
    (fake_repo / "logs").mkdir(parents=True)
    (fake_repo / ".env").write_text(ENV.replace("/tmp/models", str(tmp / "models")),
                                    encoding="utf-8")
    (fake_repo / "docker/prepare.sh").write_text(
        'EXPORT_REPO="${EXPORT_REPO:-local/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw}"\n'
        'EXPORT_REVISION="${EXPORT_REVISION:-}"\n'
        'EXPORT_DIR=/models/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw\n'
        'HYBRID_SHA256="config.json=aaa\nmodel.safetensors.index.json=bbb\n'
        'quantization_config.json=ccc"\n', encoding="utf-8")
    (fake_repo / "start.sh").write_text(
        'EXPORT_REPO="${EXPORT_REPO:-local/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw}"\n'
        'EXPORT_MOUNT=/models/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw\n', encoding="utf-8")
    (fake_repo / "docker-compose.yml").write_text(
        "      - ${MODELS_DIR:-./models}/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw:"
        "/models/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw\n"
        "      - ${MODELS_DIR:-./models}/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw:"
        "/models/DeepSeek-V4.1-Flash-1017-EXL3-mix3bpw:ro\n", encoding="utf-8")
    models = tmp / "models"
    for v in mod.VARIANTS:
        d = models / v["dir"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "model.safetensors.index.json").write_text(
            json.dumps({"metadata": {"total_size": 1}, "weight_map": {}}), encoding="utf-8")
    hybrid = models / mod.VARIANT_HYBRID_DIR
    hybrid.mkdir(parents=True, exist_ok=True)
    for name in ("config.json", "model.safetensors.index.json", "quantization_config.json"):
        (hybrid / name).write_text("{}", encoding="utf-8")
    # fake prepare.sh check always succeeds for a dir holding the index
    (fake_repo / "docker/prepare.sh").write_text(
        (fake_repo / "docker/prepare.sh").read_text(encoding="utf-8") +
        'if [ "${1:-}" = check ]; then [ -f "$2/model.safetensors.index.json" ]; exit $?; fi\n',
        encoding="utf-8")
    mod.REPO = fake_repo
    mod.ENV_FILE = fake_repo / ".env"
    mod.LOG_DIR = fake_repo / "logs"
    mod.VARIANT_STATE = mod.LOG_DIR / "variant-state.json"
    mod.APPLY_LOG = mod.LOG_DIR / "config-apply.log"

    assert_eq(mod._current_variant_key(), "mix3bpw", "current variant detected")
    table = mod.variant_table()
    assert_eq([r["key"] for r in table["variants"]], ["29bpw", "mix3bpw", "ext4bit", "35bpw"],
              "variant order")
    assert_eq(sum(1 for r in table["variants"] if r["current"]), 1, "one current variant")
    assert_eq(all(r["ready"] for r in table["variants"]), True, "all variants ready")

    changed = mod._rewrite_variant_pins(mod.VARIANT_BY_KEY["ext4bit"])
    assert_eq(len(changed), 3, "three files rewritten")
    assert_eq(mod._current_variant_key(), "ext4bit", "current variant after rewrite")
    prep = (fake_repo / "docker/prepare.sh").read_text(encoding="utf-8")
    if "EXPORT_DIR=/models/DeepSeek-V4.1-Flash-1017-EXL3-mix3ext" not in prep:
        fail("prepare.sh EXPORT_DIR not rewritten")
    start = (fake_repo / "start.sh").read_text(encoding="utf-8")
    if "EXPORT_MOUNT=/models/DeepSeek-V4.1-Flash-1017-EXL3-mix3ext" not in start:
        fail("start.sh EXPORT_MOUNT not rewritten")
    comp = (fake_repo / "docker-compose.yml").read_text(encoding="utf-8")
    comp_lines = [ln for ln in comp.splitlines() if "DeepSeek-V4.1-Flash-1017-EXL3-mix3ext" in ln]
    assert_eq(len(comp_lines), 2, "compose mounts rewritten")
    backups = list((fake_repo / "docker").glob("prepare.sh.bak-variant-*"))
    assert_eq(len(backups), 1, "prepare.sh backup written")

    # idempotent: rewriting the same variant again must not create new backups
    mod._rewrite_variant_pins(mod.VARIANT_BY_KEY["ext4bit"])
    assert_eq(len(list((fake_repo / "docker").glob("prepare.sh.bak-variant-*"))), 1,
              "no backup on no-op rewrite")

    # hybrid sha256 refresh
    lines = mod._hybrid_hashes()
    assert_eq(len(lines), 3, "three hashes")
    mod._set_hybrid_sha256(lines)
    prep = (fake_repo / "docker/prepare.sh").read_text(encoding="utf-8")
    if lines[0] not in prep:
        fail("HYBRID_SHA256 not updated")

    # unknown variant => POST rejects before touching anything
    code, data = post("/api/variants", {"action": "switch", "key": "nope"})
    assert_eq(code, 400, "unknown variant rejected")


    # default startup variant: record + API actions
    mod.VARIANT_DEFAULT_FILE = mod.LOG_DIR / "variant-default.json"
    assert_eq(mod.default_variant(), {}, "no default before setting")
    rec = mod.set_default_variant("mix3bpw", "test")
    assert_eq(rec["key"], "mix3bpw", "default key")
    assert_eq(mod.default_variant()["key"], "mix3bpw", "default persisted")
    tbl = mod.variant_table()
    assert_eq(tbl["default"], "mix3bpw", "table default")
    assert_eq([r["key"] for r in tbl["variants"] if r["default"]], ["mix3bpw"], "one default flag")
    try:
        mod.set_default_variant("nope")
        fail("unknown default accepted")
    except ValueError:
        pass
    code, data = post("/api/variants", {"action": "set_default", "key": "nope"})
    assert_eq(code, 400, "unknown set_default rejected")
    code, data = post("/api/variants", {"action": "restore_default"})
    assert_eq(code, 200, "restore_default accepted (background)")

    # restore original paths for anything after this point
    mod.REPO = tmp / "recipe"
    mod.ENV_FILE = mod.REPO / ".env"
    mod.LOG_DIR = mod.REPO / "logs"
    mod.VARIANT_STATE = mod.LOG_DIR / "variant-state.json"

    srv.shutdown()
    print("ALL OK")
    # best-effort cleanup
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
