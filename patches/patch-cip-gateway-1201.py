#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""patch-cip-gateway-1201.py — 让「调用方 IP」重新看得见真实来源。

背景（2026-12-01 实测）
----------------------
2026-11-30 10:08 起 `dsv41-pna-redirect.service` 生效，用
    iptables -t nat -A PREROUTING -i enp23s0 -p tcp --dport 8000 -j REDIRECT --to-ports 8001
把 LAN 进引擎的流量送到 `dsv41-cors-proxy`（PNA/CORS 预检网关），网关再用
127.0.0.1 新建连接转发到 :8000（且原先不带 X-Forwarded-For，引擎也没开
--proxy-headers）→ 引擎访问日志里的调用方一律记成 127.0.0.1，
控制台「调用方 IP」因此只剩一个回环条目，真实 IP 全部消失。

本补丁给控制台增加第二个采集源：网关的访问日志（格式镜像 uvicorn，同一套正则），
并在网关在采期间跳过引擎日志里的回环 model 行，避免同一请求被记两次。

判据（可复用）
--------------
从别的机器直连 http://<host>:8000/<唯一路径>，若 `docker logs --since 30s <容器>`
里记成 127.0.0.1 而非该机器 IP，即被 REDIRECT + 反向代理抹掉了源地址。

用法
----
  python3 patch-cip-gateway-1201.py --check     # 只预演，不写盘
  python3 patch-cip-gateway-1201.py             # 应用（自动备份 + node --check）
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

MARK = "[cip-gateway-1201]"
DEFAULT_TARGET = "/home/ll/deploy/server.js"

# 1) cipGw 状态（必须定义在 cipIngestLine 之前：那里要读 cipGw.active）
ANCHOR_INGEST_DEF = "function cipIngestLine(line, ts) {"
REPL_INGEST_DEF = """// ---- [cip-gateway-1201] PNA CORS 网关访问日志源 ----
// 2026-11-30 起 LAN→:8000 被 dsv41-pna-redirect.service 用 iptables REDIRECT 到 :8001 的
// dsv41-cors-proxy（浏览器 Private Network Access 预检网关）。网关以 127.0.0.1 重连 backend，
// 引擎访问日志里的调用方因此一律是 127.0.0.1；真实地址只剩网关自己这份访问日志
// （2026-12-01 实锤：Mac 直连 :8000 的一发请求在容器日志里记成 127.0.0.1）。
// 网关行格式镜像 uvicorn，所以复用下面同一个 CIP_ACCESS_RE 解析。
const CIP_GATEWAY_LOG = path.join(__dirname, 'dsv41-gateway-access.log');
const cipGw = { ino: null, offset: 0, residue: '', active: false, lines: 0, lastAt: 0, pending: [] };
// 引擎源是否仍在把 model 调用记成回环。网关补上 X-Forwarded-For 后，vLLM 的 uvicorn
// （proxy_headers 默认开、forwarded_allow_ips 含 127.0.0.1）已能显示真实 IP，
// 此时再用网关日志记账就是双计；只有引擎源持续只吐回环行（XFF 失效/版本改动）才切成网关源。
const cipEngine = { loop: 0, real: 0, win: 0, blind: false };
function cipEngineMark(isLoop) {
  const w = Math.floor(Date.now() / 60000);
  if (cipEngine.win !== w) { cipEngine.win = w; cipEngine.loop = 0; cipEngine.real = 0; }
  if (isLoop) cipEngine.loop++; else cipEngine.real++;
  // 回环占多数、且至少连着两发，才算「引擎源失明」：第一发永远照记，宁可多记一条也不能
  // 在网关源缺席（网关没跑/日志轮转首拍）时把数据整个吞掉；偶发本机直连不该触发切换。
  cipEngine.blind = cipEngine.loop >= 2 && cipEngine.loop >= cipEngine.real;
}
function cipIngestLine(line, ts, src) {"""

# 2) 跳过重复记账 + 标记来源
ANCHOR_SKIP = """  if (kind === 'model' && ts && cipNetClass(ip) === 'loopback' && cipProxyPending > 0) { cipProxyPending--; return; }
  const e = cipTouch(ip, ts || 0);
  if (kind === 'model') e.model++; else if (kind === 'probe') e.probe++; else e.other++;"""
REPL_SKIP = """  if (kind === 'model' && ts && cipNetClass(ip) === 'loopback' && cipProxyPending > 0) { cipProxyPending--; return; }
  // [cip-gateway-1201] 引擎源失明判定：只统计真实来源（网关源与代理对账过的行不算，否则会自己把自己
  // 判成「看得见」而永不切换）。blind 为真时，引擎侧回环 model 行改由网关日志记账，这里跳过以防双计。
  const cipLoop = cipNetClass(ip) === 'loopback';
  if (src !== 'gateway' && kind === 'model') cipEngineMark(cipLoop);
  if (kind === 'model' && src !== 'gateway' && cipEngine.blind && cipLoop) return;
  const e = cipTouch(ip, ts || 0);
  if (src === 'gateway' && kind === 'model') e.viaProxy = true;
  if (kind === 'model') e.model++; else if (kind === 'probe') e.probe++; else e.other++;"""

# 3) 采集函数（放在 cipTick 之前；函数声明会提升，位置只影响可读性）
ANCHOR_TICK = "function cipTick() {\n  cipLoadCfg();"
REPL_TICK = """// [cip-gateway-1201] 网关访问日志增量采集（兜底源）。与文件源的三点不同：
//  · 行内没有时间戳 → lastSeen 取记账时观测时刻（页面口径已注明精度 ±轮询间隔）；
//  · 判「网关在跑」用 mtime 10 分钟内仍在更新，停机后陈旧文件不得冒充实时来源；
//  · 首次/轮转（inode 变）对齐到文件末尾，只采新增：历史部分引擎源已经记过。
// 记账要延后一拍：本拍读到的行先入 pending，等引擎源判定完 blind 再决定记不记，
// 否则「拍 N 网关先跑(还不知道失明)、拍 N 引擎才判出失明」会让这批请求既跳过又没补记。
function cipGatewayTick() {
  let st = null;
  try { st = fs.statSync(CIP_GATEWAY_LOG); } catch (e) {
    cipGw.active = false; cipGw.pending = []; return;
  }
  cipGw.active = (Date.now() - st.mtimeMs) < 10 * 60000;
  if (cipGw.ino !== st.ino) { cipGw.ino = st.ino; cipGw.offset = st.size; cipGw.residue = ''; cipGw.pending = []; return; }
  if (st.size < cipGw.offset) cipGw.offset = 0;  // 被截断/原地重写
  const need = st.size - cipGw.offset;
  if (need > 0) {
    const cap = Math.min(need, 1 << 20);
    let fd;
    try {
      fd = fs.openSync(CIP_GATEWAY_LOG, 'r');
      const buf = Buffer.allocUnsafe(cap);
      const got = fs.readSync(fd, buf, 0, cap, cipGw.offset);
      cipGw.offset += got;
      const data = cipGw.residue + buf.toString('utf8', 0, got);
      const nl = data.lastIndexOf('\\n');
      if (nl < 0) { cipGw.residue = data.slice(0, 4096); }
      else {
        cipGw.residue = data.slice(nl + 1).slice(0, 4096);
        for (const ln of data.slice(0, nl).split('\\n')) {
          if (ln.indexOf(' - "') > 0) { cipGw.pending.push(ln); cipGw.lines++; }
        }
        if (cipGw.pending.length > 2000) cipGw.pending = cipGw.pending.slice(-2000);
      }
    } catch (e) { /* 文件被占/消失：下一拍重试 */ } finally { if (fd != null) { try { fs.closeSync(fd); } catch (e) {} } }
  }
  if (!cipGw.pending.length) return;
  const take = cipGw.pending; cipGw.pending = [];
  // 引擎源看得见真实来源（XFF 生效）时不重复记账；引擎源失明才用网关这份补上。
  const engineOk = !!(cipLastSrc && (cipLastSrc.docker || cipLastSrc.file));
  if (!cipEngine.blind && engineOk) return;
  const now = Date.now();
  let n = 0;
  for (const ln of take) { cipIngestLine(ln, now, 'gateway'); n++; }
  if (n) cipGw.lastAt = now;
}
function cipTick() {
  cipLoadCfg();
  try { cipGatewayTick(); } catch (e) {}   // [cip-gateway-1201] 与引擎源选择无关，每拍恒采"""

# 4) docker 源打上来源标记
ANCHOR_DOCKER_CALL = "      cipIngestLine(body, ts);"
REPL_DOCKER_CALL = "      cipIngestLine(body, ts, 'docker');"

# 5) meta 透出网关源状态（排查用：active=false 即网关停了或日志没在写）
ANCHOR_META = """    logFile: cipTail.file || (cipLastSrc && cipLastSrc.file) || null, logKind: kind, logParsable,"""
REPL_META = """    logFile: cipTail.file || (cipLastSrc && cipLastSrc.file) || null, logKind: kind, logParsable,
    gateway: { log: CIP_GATEWAY_LOG, active: cipGw.active, offset: cipGw.offset, lines: cipGw.lines, lastAt: cipGw.lastAt || null, blind: cipEngine.blind, engineLoop: cipEngine.loop, engineReal: cipEngine.real },"""


def apply(src, pairs):
    out = src
    missing = []
    for anchor, repl in pairs:
        if anchor not in out:
            missing.append(anchor.splitlines()[0][:70])
            continue
        if out.count(anchor) != 1:
            raise SystemExit("锚点不唯一（%d 处）：%s" % (out.count(anchor), anchor.splitlines()[0][:70]))
        out = out.replace(anchor, repl, 1)
    return out, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default=DEFAULT_TARGET)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(args.target):
        raise SystemExit("找不到目标文件：%s" % args.target)
    src = open(args.target, encoding="utf-8").read()
    if MARK in src:
        print("[skip] 已经打过补丁（找到标记 %s），无需重复应用。" % MARK)
        return 0

    pairs = [
        (ANCHOR_INGEST_DEF, REPL_INGEST_DEF),
        (ANCHOR_SKIP, REPL_SKIP),
        (ANCHOR_TICK, REPL_TICK),
        (ANCHOR_DOCKER_CALL, REPL_DOCKER_CALL),
        (ANCHOR_META, REPL_META),
    ]
    out, missing = apply(src, pairs)
    if missing:
        raise SystemExit("以下锚点未命中，补丁未应用：\n  - " + "\n  - ".join(missing))

    if args.check:
        print("[check] 5 处锚点全部命中，可安全应用。")
        print("[check] 新增行数：%d" % (out.count("\n") - src.count("\n")))
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = "%s.bak-cipgateway-1201-%s" % (args.target, stamp)
    shutil.copy2(args.target, bak)
    print("[backup] %s" % bak)

    # 必须带 .js 后缀：Node 22 对无扩展名文件跑 --check 会抛 ERR_UNKNOWN_FILE_EXTENSION
    tmp = args.target + ".tmp-cipgateway.js"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(out)
    rc = subprocess.run(["node", "--check", tmp], capture_output=True, text=True)
    if rc.returncode != 0:
        os.unlink(tmp)
        raise SystemExit("node --check 失败，未上线：\n" + rc.stderr)
    shutil.move(tmp, args.target)
    shutil.copymode(bak, args.target)
    print("[ok] 补丁已应用（node --check 通过）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
