#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Make the TEP4 card configurable: params.json + validated save/apply APIs + form."""
import json
import re
import shutil
import time
from pathlib import Path

SERVER = Path("/home/ll/dsv41-config-server.py")
PAGE = Path("/home/ll/dsv41-config.html")
PARAMS = Path("/media/ll/data/tep4/params.json")

DEFAULTS = {
    "PORT": 8000,
    "SERVED_MODEL_NAME": "DeepSeek-V4.1-Flash",
    "API_KEY": "3124",
    "MODEL_PATH": "/models/DeepSeek-V4.1-Flash-1017",
    "MAX_MODEL_LEN": 1048576,
    "MAX_SEQS": 32,
    "MAX_BATCHED": 3072,
    "DSPARK": 5,
    "KV_CACHE_GB": 2.2,
    "GRAPH_CAPTURE": 192,
    "POWER_LIMIT": 250,
    "EXTRA_ARGS": "",
}

SERVER_BLOCK = r'''
TEP4_PARAMS = Path("/media/ll/data/tep4/params.json")
TEP4_DEFAULTS = {
    "PORT": 8000,
    "SERVED_MODEL_NAME": "DeepSeek-V4.1-Flash",
    "API_KEY": "3124",
    "MODEL_PATH": "/models/DeepSeek-V4.1-Flash-1017",
    "MAX_MODEL_LEN": 1048576,
    "MAX_SEQS": 32,
    "MAX_BATCHED": 3072,
    "DSPARK": 5,
    "KV_CACHE_GB": 2.2,
    "GRAPH_CAPTURE": 192,
    "POWER_LIMIT": 250,
    "EXTRA_ARGS": "",
}
TEP4_RESERVED_PORTS = {8001, 8002, 8889, 5173, 9230}


def _tep4_params():
    out = dict(TEP4_DEFAULTS)
    try:
        raw = json.loads(TEP4_PARAMS.read_text(encoding="utf-8"))
        for k in TEP4_DEFAULTS:
            if k in raw and raw[k] is not None:
                out[k] = raw[k]
    except Exception:
        pass
    return out


def _tep4_int(name, value, lo, hi, errors):
    try:
        n = int(str(value).strip())
    except Exception:
        errors.append("%s 必须是整数" % name)
        return None
    if n < lo or n > hi:
        errors.append("%s 必须在 %d–%d 之间" % (name, lo, hi))
        return None
    return n


def _tep4_save(values):
    """Validate + persist the tunables. Returns (params, errors)."""
    merged = _tep4_params()
    errors = []
    v = values or {}
    if "PORT" in v:
        n = _tep4_int("端口", v["PORT"], 1024, 65535, errors)
        if n is not None:
            if n in TEP4_RESERVED_PORTS:
                errors.append("端口 %d 已被控制台/配置服务占用" % n)
            merged["PORT"] = n
    if "SERVED_MODEL_NAME" in v:
        s = str(v["SERVED_MODEL_NAME"]).strip()
        if not s or len(s) > 120 or not re.fullmatch(r"[A-Za-z0-9._/\-]+", s):
            errors.append("模型名称只能包含字母、数字、. _ / - 且不超过 120 字符")
        else:
            merged["SERVED_MODEL_NAME"] = s
    if "API_KEY" in v:
        s = str(v["API_KEY"]).strip()
        if s:
            if len(s) > 200 or re.search(r"\s", s):
                errors.append("API Key 不能包含空白且不超过 200 字符")
            else:
                merged["API_KEY"] = s
    if "MODEL_PATH" in v:
        s = str(v["MODEL_PATH"]).strip()
        if not s.startswith("/") or len(s) > 300:
            errors.append("模型路径必须是容器内绝对路径（/ 开头）")
        else:
            merged["MODEL_PATH"] = s
    if "MAX_MODEL_LEN" in v:
        n = _tep4_int("上下文", v["MAX_MODEL_LEN"], 8192, 1048576, errors)
        if n is not None:
            merged["MAX_MODEL_LEN"] = n
    if "MAX_SEQS" in v:
        n = _tep4_int("并发数", v["MAX_SEQS"], 1, 32, errors)
        if n is not None:
            merged["MAX_SEQS"] = n
    if "MAX_BATCHED" in v:
        n = _tep4_int("批量 Token", v["MAX_BATCHED"], 256, 8192, errors)
        if n is not None:
            merged["MAX_BATCHED"] = n
    if "DSPARK" in v:
        n = _tep4_int("DSpark", v["DSPARK"], 0, 7, errors)
        if n is not None:
            merged["DSPARK"] = n
    if "GRAPH_CAPTURE" in v:
        n = _tep4_int("图捕获", v["GRAPH_CAPTURE"], 0, 512, errors)
        if n is not None:
            merged["GRAPH_CAPTURE"] = n
    if "POWER_LIMIT" in v:
        n = _tep4_int("功耗上限", v["POWER_LIMIT"], 100, 300, errors)
        if n is not None:
            merged["POWER_LIMIT"] = n
    if "KV_CACHE_GB" in v:
        try:
            f = float(str(v["KV_CACHE_GB"]).strip())
        except Exception:
            errors.append("KV 显存必须是数字（GB）")
            f = None
        if f is not None:
            if f < 1.0 or f > 8.0:
                errors.append("KV 显存必须在 1–8 GB/rank")
            else:
                merged["KV_CACHE_GB"] = round(f, 2)
    if "EXTRA_ARGS" in v:
        s = str(v["EXTRA_ARGS"]).strip()
        if len(s) > 500:
            errors.append("附加参数不超过 500 字符")
        else:
            merged["EXTRA_ARGS"] = s
    if errors:
        return merged, errors
    stamp = time.strftime("%Y%m%d-%H%M%S")
    try:
        if TEP4_PARAMS.exists():
            shutil.copy2(TEP4_PARAMS, TEP4_PARAMS.with_suffix(".json.bak-" + stamp))
    except Exception:
        pass
    TEP4_PARAMS.parent.mkdir(parents=True, exist_ok=True)
    tmp = TEP4_PARAMS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(TEP4_PARAMS)
    return merged, []


def _tep4_live_port(cfg=None):
    cfg = cfg or {}
    try:
        return int(cfg.get("port") or _tep4_params().get("PORT") or 8000)
    except Exception:
        return 8000


def _tep4_pending(cfg, params):
    if not cfg:
        return []
    pairs = [
        ("端口", "PORT", str(params.get("PORT", "")), cfg.get("port", "")),
        ("模型名称", "SERVED_MODEL_NAME", str(params.get("SERVED_MODEL_NAME", "")), cfg.get("served", "")),
        ("上下文", "MAX_MODEL_LEN", str(params.get("MAX_MODEL_LEN", "")), cfg.get("ctx", "")),
        ("并发数", "MAX_SEQS", str(params.get("MAX_SEQS", "")), cfg.get("seqs", "")),
        ("批量 Token", "MAX_BATCHED", str(params.get("MAX_BATCHED", "")), cfg.get("batched", "")),
        ("DSpark", "DSPARK", str(params.get("DSPARK", "")), str(cfg.get("spec_k", ""))),
        ("KV 显存", "KV_CACHE_GB", "%.2f" % float(params.get("KV_CACHE_GB", 0)), "%.2f" % (float(cfg.get("kvmem") or 0) / 1e9) if cfg.get("kvmem") else ""),
        ("图捕获", "GRAPH_CAPTURE", str(params.get("GRAPH_CAPTURE", "")), str(cfg.get("graph", ""))),
        ("模型路径", "MODEL_PATH", str(params.get("MODEL_PATH", "")), cfg.get("model_path", "")),
    ]
    out = []
    for label, key, want, live in pairs:
        if live != "" and str(want) != str(live):
            out.append({"label": label, "key": key, "saved": want, "live": live})
    return out


def tep4_status():
    status, started, image = "absent", "", ""
    rc, out = run(["docker", "inspect", "-f",
                   "{{.State.Status}}|{{.State.StartedAt}}|{{.Config.Image}}",
                   TEP4_CONTAINER], 6)
    if rc == 0 and out.strip():
        parts = (out.strip().split("|") + ["", "", ""])[:3]
        status, started, image = parts
    cfg, cmdline = _tep4_cmdline() if status == "running" else ({}, "")
    port = _tep4_live_port(cfg)
    key = _tep4_params().get("API_KEY", "") or parse_env().get("API_KEY", "")
    hcode, _ = http_json("http://127.0.0.1:%d/health" % port, timeout=3)
    mcode, models = http_json("http://127.0.0.1:%d/v1/models" % port, key, 4)
    live_model, live_len = "", ""
    if models.get("data"):
        live_model = models["data"][0].get("id", "")
        live_len = str(models["data"][0].get("max_model_len", ""))
    metrics = _tep4_metrics(port) if status == "running" else {}
    gpus = []
    rc2, gpu = run(["nvidia-smi", "--query-gpu=index,memory.used,temperature.gpu,"
                    "power.draw,power.limit", "--format=csv,noheader"], 8)
    if rc2 == 0:
        for line in gpu.strip().splitlines():
            p = [x.strip() for x in line.split(",")]
            if len(p) >= 5:
                gpus.append({"index": p[0], "mem": p[1], "temp": p[2],
                             "power": p[3], "limit": p[4]})
    params = _tep4_params()
    shown = dict(params)
    if shown.get("API_KEY"):
        shown["API_KEY"] = "******"
    return {
        "container": TEP4_CONTAINER, "container_status": status,
        "started_at": started[:19], "image": image, "service_port": port,
        "health": hcode, "models_http": mcode,
        "model": live_model or cfg.get("served", ""),
        "max_model_len": live_len or cfg.get("ctx", ""),
        "kv_tokens": metrics.get("kv_tokens"),
        "kv_blocks": metrics.get("kv_blocks"),
        "running": metrics.get("running"),
        "config": cfg, "cmdline": cmdline[:1600], "gpus": gpus,
        "params": shown, "pending": _tep4_pending(cfg, params),
        "checked_at": datetime.now().strftime("%H:%M:%S"),
    }
'''

PAGE_FORM = '''<div class="grid" id="tep4Form" style="margin-bottom:12px">
  <div class="fld"><label>服务端口 <span title="引擎 --port">(?)</span></label>
    <input id="f_t4_PORT" type="number" min="1024" max="65535" oninput="tep4Dirty=true">
    <div class="tip">改端口后需重启；客户端 Base URL 要同步改。</div></div>
  <div class="fld"><label>并发数 <span title="--max-num-seqs">(?)</span></label>
    <input id="f_t4_MAX_SEQS" type="number" min="1" max="32" oninput="tep4Dirty=true">
    <div class="tip">1–32；1M 上下文下受 KV 容量限制（约 1.9 路）。</div></div>
  <div class="fld"><label>上下文 <span title="--max-model-len">(?)</span></label>
    <input id="f_t4_MAX_MODEL_LEN" type="number" min="8192" max="1048576" step="1024" oninput="tep4Dirty=true">
    <div class="chips" id="t4CtxChips">
      <button type="button" class="chip" onclick="tep4SetCtx(131072)">128K</button>
      <button type="button" class="chip" onclick="tep4SetCtx(262144)">256K</button>
      <button type="button" class="chip" onclick="tep4SetCtx(524288)">512K</button>
      <button type="button" class="chip" onclick="tep4SetCtx(1048576)">1M</button>
    </div>
    <div class="tip">8192–1048576（模型原生 1M）。</div></div>
  <div class="fld"><label>批量 Token <span title="--max-num-batched-tokens">(?)</span></label>
    <input id="f_t4_MAX_BATCHED" type="number" min="256" max="8192" step="128" oninput="tep4Dirty=true">
    <div class="tip">256–8192，越大 prefill 越快、单步延迟越高。</div></div>
  <div class="fld"><label>DSpark K <span title="num_speculative_tokens">(?)</span></label>
    <input id="f_t4_DSPARK" type="number" min="0" max="7" oninput="tep4Dirty=true">
    <div class="tip">0 关闭；1–4 固定；5–7 自适应。</div></div>
  <div class="fld"><label>KV 显存 (GB/rank) <span title="--kv-cache-memory">(?)</span></label>
    <input id="f_t4_KV_CACHE_GB" type="number" min="1" max="8" step="0.1" oninput="tep4Dirty=true">
    <div class="tip">nvfp4_ds_mla；2.2 GB ≈ 2.01M tokens。</div></div>
  <div class="fld"><label>图捕获上限 <span title="max_cudagraph_capture_size">(?)</span></label>
    <input id="f_t4_GRAPH_CAPTURE" type="number" min="0" max="512" step="8" oninput="tep4Dirty=true">
    <div class="tip">decode CUDA Graph 行数上限，192 为当前档。</div></div>
  <div class="fld"><label>模型名称 <span title="--served-model-name">(?)</span></label>
    <input id="f_t4_SERVED_MODEL_NAME" type="text" spellcheck="false" oninput="tep4Dirty=true"></div>
  <div class="fld"><label>模型路径 <span title="容器内 checkpoint 路径">(?)</span></label>
    <input id="f_t4_MODEL_PATH" type="text" spellcheck="false" oninput="tep4Dirty=true"></div>
  <div class="fld"><label>功耗上限 (W) <span title="每卡">(?)</span></label>
    <input id="f_t4_POWER_LIMIT" type="number" min="100" max="300" oninput="tep4Dirty=true">
    <div class="tip">100–300；点「应用功耗」立即生效并持久化。</div></div>
  <div class="fld"><label>API Key <span title="留空=不修改">(?)</span></label>
    <input id="f_t4_API_KEY" type="text" spellcheck="false" autocomplete="off" placeholder="留空 = 不修改" oninput="tep4Dirty=true"></div>
</div>
<div class="actions" style="margin-top:0">
  <button class="primary" onclick="tep4Save(false)">保存参数（不重启）</button>
  <button class="primary" onclick="tep4Save(true)">保存并应用（重启）</button>
  <button onclick="tep4Power()">应用功耗</button>
  <span class="sub" id="tep4Pending">—</span>
</div>
'''

JS_ADD = r'''
// ------------------------------------------------- TEP4 editable params [1124]
let tep4Dirty = false;
function t4(id){ const e=$(id); return e ? e.value.trim() : ''; }
function tep4SetCtx(n){ $('f_t4_MAX_MODEL_LEN').value = n; tep4Dirty = true; }
function fillTep4Form(t){
  const p = (t && t.params) || {};
  const set = (id, v, force) => {
    if(!force && tep4Dirty) return;
    const e = $(id); if(e && document.activeElement !== e) e.value = (v==null?'':v);
  };
  if(!tep4Dirty){
    set('f_t4_PORT', p.PORT);
    set('f_t4_MAX_SEQS', p.MAX_SEQS);
    set('f_t4_MAX_MODEL_LEN', p.MAX_MODEL_LEN);
    set('f_t4_MAX_BATCHED', p.MAX_BATCHED);
    set('f_t4_DSPARK', p.DSPARK);
    set('f_t4_KV_CACHE_GB', p.KV_CACHE_GB);
    set('f_t4_GRAPH_CAPTURE', p.GRAPH_CAPTURE);
    set('f_t4_SERVED_MODEL_NAME', p.SERVED_MODEL_NAME);
    set('f_t4_MODEL_PATH', p.MODEL_PATH);
    set('f_t4_POWER_LIMIT', p.POWER_LIMIT);
    set('f_t4_API_KEY', '');
  }
  renderTep4Pending(t);
}
function renderTep4Pending(t){
  const el = $('tep4Pending'); if(!el) return;
  const pend = (t && t.pending) || [];
  if(!pend.length){ el.textContent = tep4Dirty ? '有未保存的修改' : '参数与运行中一致'; return; }
  el.textContent = '待生效：' + pend.map(x => x.label + ' ' + x.live + ' → ' + x.saved).join('；');
}
function tep4Collect(){
  const v = {
    PORT: t4('f_t4_PORT'),
    MAX_SEQS: t4('f_t4_MAX_SEQS'),
    MAX_MODEL_LEN: t4('f_t4_MAX_MODEL_LEN'),
    MAX_BATCHED: t4('f_t4_MAX_BATCHED'),
    DSPARK: t4('f_t4_DSPARK'),
    KV_CACHE_GB: t4('f_t4_KV_CACHE_GB'),
    GRAPH_CAPTURE: t4('f_t4_GRAPH_CAPTURE'),
    SERVED_MODEL_NAME: t4('f_t4_SERVED_MODEL_NAME'),
    MODEL_PATH: t4('f_t4_MODEL_PATH'),
    POWER_LIMIT: t4('f_t4_POWER_LIMIT'),
  };
  const k = t4('f_t4_API_KEY'); if(k) v.API_KEY = k;
  return v;
}
async function tep4Save(apply){
  if(!key()){ msg('保存 TEP4 参数需要管理密钥：请先在「管理密钥」输入框填入当前 API Key。','warn'); $('adminKey').focus(); return; }
  if(apply && !confirm('保存并应用会重启 TEP4 引擎（约 15 分钟冷启动，期间 API 不可用）。确定？')) return;
  try{
    const d = await api('/api/tep4', {method:'POST', headers:headers(),
      body:JSON.stringify({action: apply ? 'save_apply' : 'save', values: tep4Collect()})});
    tep4Dirty = false;
    msg(apply ? '参数已保存，正在重启 TEP4…' : '参数已保存（未重启，下次启动生效）', 'ok');
    if(d.tep4) renderTep4(d.tep4);
    if(apply){ let n=0; const tick=setInterval(async()=>{ n++; await loadTep4(); if(n>=40) clearInterval(tick); }, 5000); }
  }catch(e){ msg('保存 TEP4 参数失败：' + esc(e.message), 'err'); }
}
async function tep4Power(){
  if(!key()){ msg('应用功耗需要管理密钥：请先在「管理密钥」输入框填入当前 API Key。','warn'); $('adminKey').focus(); return; }
  const w = parseInt(t4('f_t4_POWER_LIMIT'), 10);
  if(!w){ msg('请先填写功耗上限（100–300 W）','warn'); return; }
  try{
    await api('/api/tep4', {method:'POST', headers:headers(), body:JSON.stringify({action:'power', power:w})});
    msg('已把四卡功耗上限设为 ' + w + ' W 并写入持久化','ok');
    await loadTep4();
  }catch(e){ msg('设置功耗失败：' + esc(e.message), 'err'); }
}
'''


def patch_server():
    s = SERVER.read_text(encoding="utf-8")
    if "TEP4_PARAMS" in s:
        print("server already has params support")
        return
    anchor = 'TEP4_PORT = 8000\n'
    assert anchor in s
    s = s.replace(anchor, anchor + SERVER_BLOCK, 1)

    # replace the old tep4_status() (up to _tep4_worker) with the new one
    start = s.index("def tep4_status():")
    end = s.index("def _tep4_worker(")
    new_status = SERVER_BLOCK.split("def tep4_status():", 1)[1].split("'''", 1)[0]
    new_status = "def tep4_status():" + new_status
    s = s[:start] + new_status + s[end:]

    # metrics needs a port argument
    s = s.replace("def _tep4_metrics():\n", "def _tep4_metrics(port=8000):\n", 1)
    s = s.replace('urllib.request.urlopen("http://127.0.0.1:%d/metrics" % TEP4_PORT,',
                  'urllib.request.urlopen("http://127.0.0.1:%d/metrics" % port,', 1)

    # extend the POST handler
    old_post = '''        if path == "/api/tep4":
            action = str(body.get("action", "")).strip()
            if action not in ("start", "stop", "restart", "rollback"):
                return self._send(400, {"ok": False,
                    "error": "action 只能是 start / stop / restart / rollback"})
            st = tep4_status()["container_status"]
            if action == "start" and st == "running":
                return self._send(409, {"ok": False, "error": "TEP4 容器已在运行"})
            if action == "stop" and st != "running":
                return self._send(409, {"ok": False, "error": "TEP4 容器当前未运行（%s）" % st})
            threading.Thread(target=_tep4_worker, args=(action,), daemon=True).start()
            return self._send(200, {"ok": True, "action": action, "tep4": tep4_status()})
'''
    new_post = '''        if path == "/api/tep4":
            action = str(body.get("action", "")).strip()
            allowed = ("start", "stop", "restart", "rollback", "save", "save_apply", "power")
            if action not in allowed:
                return self._send(400, {"ok": False,
                    "error": "action 只能是 " + " / ".join(allowed)})
            if action in ("save", "save_apply"):
                merged, errs = _tep4_save(body.get("values") or {})
                if errs:
                    return self._send(400, {"ok": False, "errors": errs,
                                            "error": "；".join(errs)})
                if action == "save_apply":
                    threading.Thread(target=_tep4_worker, args=("restart",),
                                     daemon=True).start()
                return self._send(200, {"ok": True, "action": action,
                                        "params": {k: ("******" if k == "API_KEY" and v else v)
                                                   for k, v in merged.items()},
                                        "tep4": tep4_status()})
            if action == "power":
                try:
                    watts = int(str(body.get("power", "")).strip())
                except Exception:
                    return self._send(400, {"ok": False, "error": "功耗必须是整数"})
                if watts < 100 or watts > 300:
                    return self._send(400, {"ok": False, "error": "功耗必须在 100–300 W"})
                rc1, out1 = run(["sudo", "-n", "/usr/local/bin/gpu-ctl", "pl",
                                 str(watts), "all"], 30)
                rc2, out2 = run(["sudo", "-n", "/usr/local/bin/gpu-ctl", "persist-pl",
                                 str(watts)], 30)
                if rc1 != 0:
                    return self._send(500, {"ok": False,
                                            "error": "设置功耗失败：%s" % (out1 or out2)[-300:]})
                merged, _ = _tep4_save({"POWER_LIMIT": watts})
                return self._send(200, {"ok": True, "power": watts,
                                        "persist": rc2 == 0,
                                        "tep4": tep4_status()})
            st = tep4_status()["container_status"]
            if action == "start" and st == "running":
                return self._send(409, {"ok": False, "error": "TEP4 容器已在运行"})
            if action == "stop" and st != "running":
                return self._send(409, {"ok": False, "error": "TEP4 容器当前未运行（%s）" % st})
            threading.Thread(target=_tep4_worker, args=(action,), daemon=True).start()
            return self._send(200, {"ok": True, "action": action, "tep4": tep4_status()})
'''
    assert old_post in s
    s = s.replace(old_post, new_post, 1)
    SERVER.write_text(s, encoding="utf-8")
    print("server patched")


def patch_page():
    s = PAGE.read_text(encoding="utf-8")
    if "f_t4_PORT" in s:
        print("page already has the form")
        return
    anchor = '<div class="kv" id="tep4Kv">'
    assert anchor in s
    s = s.replace(anchor, PAGE_FORM + anchor, 1)

    # renderTep4: fill the form + pending after rendering
    a2 = "function renderTep4(t){"
    assert a2 in s
    s = s.replace(a2, a2 + "\n  fillTep4Form(t);", 1)

    a3 = "async function loadTep4(){"
    assert a3 in s
    s = s.replace(a3, JS_ADD + "\n" + a3, 1)
    PAGE.write_text(s, encoding="utf-8")
    print("page patched")


def ensure_params():
    if not PARAMS.exists():
        PARAMS.parent.mkdir(parents=True, exist_ok=True)
        PARAMS.write_text(json.dumps(DEFAULTS, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        print("params.json created")
    else:
        cur = json.loads(PARAMS.read_text(encoding="utf-8"))
        missing = {k: v for k, v in DEFAULTS.items() if k not in cur}
        if missing:
            cur.update(missing)
            PARAMS.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
            print("params.json completed:", ", ".join(missing))
        else:
            print("params.json ok")


def main():
    ensure_params()
    patch_server()
    patch_page()


if __name__ == "__main__":
    main()
