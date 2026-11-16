#!/usr/bin/env python3
"""Give the benchmark's managed local service the engine API key.

Why: dsv41-flash (the container behind :8000) requires Authorization.  The
bench module built its `local` service without `apiKey`, so `/v1/models`, the
warmup chat and every timed request were answered 401; the page showed
`hasKey:false / healthy:false / model:null` and could not benchmark at all.

The key is discovered by the existing model-detail module (cmdline > process
env > docker Config.Env > engine-api-keys.json).  When that async cache is not
warm yet (the benchmark page can open first), the managed container recipe's
.env is read as a fallback.  The key stays server-side: publicSvc() strips
apiKey before /services is returned to the browser.

Idempotent; backs up server.js; runs node --check.
"""
import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

MARK = "[bench-auth-1116]"
OLD = """  function localSvc() {
    const port = config.vllmPort;
    return { id: 'local', port, name: '受管实例 · :' + port, desc: '控制台当前 vLLM 后端（跟随端口自愈）', baseUrl: 'http://127.0.0.1:' + port };
  }
"""
NEW = """  // [bench-auth-1116] 容器化受管实例（dsv41-flash）的 /v1 需要 API_KEY；
  // 原来的 local 服务不带 Authorization，预热/测速全被 401 打死。
  // key 只在服务端使用（publicSvc 会剔除），前端只看到 hasKey=true。
  function localApiKey(port) {
    try {
      const h = modelDetailModule.engineHeaders(port);
      const m = /^Bearer\\s+(.+)$/.exec((h && h.Authorization) || '');
      if (m && m[1]) return m[1];
    } catch (e) {}
    // 模型详情模块的 key 发现是异步预热；页面在这之前打开时用 recipe .env 兜底。
    try {
      const txt = fs.readFileSync('/home/ll/dsv41-flash-cmp170hx-recipe/.env', 'utf8');
      const m = /^\\s*API_KEY\\s*=\\s*(.+)$/m.exec(txt);
      if (m) return String(m[1]).trim().replace(/^(['"])(.*)\\1$/, '$2');
    } catch (e) {}
    return '';
  }
  function localSvc() {
    const port = config.vllmPort;
    return { id: 'local', port, name: '受管实例 · :' + port, desc: '控制台当前 vLLM 后端（跟随端口自愈）', baseUrl: 'http://127.0.0.1:' + port, apiKey: localApiKey(port) };
  }
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target", nargs="?", default="/home/ll/deploy/server.js")
    ap.add_argument("--check", action="store_true", help="only report whether it is patched")
    args = ap.parse_args()
    p = Path(args.target)
    if not p.is_file():
        sys.exit("not a file: %s" % p)
    s = p.read_text(encoding="utf-8")
    if MARK in s:
        print("already patched: %s" % p)
        return
    if OLD not in s:
        sys.exit("baseline localSvc() not found in %s (online server.js changed?)" % p)
    if args.check:
        print("would patch: %s" % p)
        return
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = p.with_name(p.name + ".bak-benchauth-1116-" + stamp)
    shutil.copy2(p, bak)
    p.write_text(s.replace(OLD, NEW, 1), encoding="utf-8")
    print("backup:", bak)
    r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True)
    if r.returncode:
        sys.exit("node --check failed:\n" + r.stderr)
    print("patched and syntax-checked:", p)


if __name__ == "__main__":
    main()
