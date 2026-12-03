#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[manual-poweroff 1203] 导航栏「⏻ 关机」按钮 —— 后端补丁（幂等）

需求：在控制台导航栏最右（⚙ 设置左侧，截图红框位置）加一个关机按钮，
     向控制台所在机（192.168.1.127）下发 sudo shutdown -h now。

链路：
  前端 POST /v1/internal/system-power/cmd {action:'shutdown', confirm:'SHUTDOWN'}
    → 本模块先回 HTTP 回执 → 1.5s 后 execFile('/usr/local/bin/gpu-ctl', ['poweroff'])
    → gpu-ctl poweroff（root:root 0755 + sudoers.d/ll-gpu-ctl NOPASSWD）
    → sync 落盘（≤8s）→ shutdown -h now

为什么先回执再执行：shutdown 会立刻杀掉本进程所在机器，若同步等待命令结束，
HTTP 响应必然发不出去，前端只能看到"网络错误"，分不清「已受理」与「失败了」。

安全：
  · POST /v1/internal/ 统一受 console-auth.json 口令拦截（与其他控制面同规）；
  · 必须带确认串 confirm=SHUTDOWN（防裸 POST / 误调用）；
  · 5s 冷却窗口内重复请求返回 429（防连点重复排队）；
  · 只调用固定路径 gpu-ctl 的白名单子命令，不接受任何外部参数（无注入面）。

用法：
  python3 patches/manual-poweroff-1203.py <server.js>            # 打补丁（自动备份）
  python3 patches/manual-poweroff-1203.py <server.js> --check    # 只预演，不写文件
"""
import os
import re
import shutil
import subprocess
import sys
import time

MARKER = '[manual-poweroff 1203]'

MODULE_ANCHOR = "// ====== [gpu-hotshield 1009] GPU 高温自动关机守护 ======"
ROUTE_ANCHOR = "  // === GPU 高温自动关机守护 API（[gpu-hotshield 1009] + [gpu-hotshield-templog 1105]："

MODULE = r'''// ====== [manual-poweroff 1203] 控制台导航栏「⏻ 关机」按钮（手动立即关机）======
// 需求：导航栏最右（⚙ 设置左侧）的「⏻ 关机」按钮 → 向控制台所在机（192.168.1.127）下发
//       sudo shutdown -h now。
// 提权链：gpu-ctl（/usr/local/bin，root:root 0755 + sudoers.d/ll-gpu-ctl NOPASSWD）新增
//       poweroff 子命令：sync 落盘（最长等 8s）→ shutdown -h now（缺失则 systemctl poweroff）。
//       server.js 以 ll 身份 execFile 该固定路径，不接受任何外部参数 → 无注入面。
// 安全与可用性：
//  · POST 走 /v1/internal/ 统一口令拦截（console-auth.json 存在时与其他控制面同规）；
//  · 必须带确认串 confirm=SHUTDOWN（前后端双重，防裸 POST / 误触发）；
//  · **先回 HTTP 回执、1.5s 后才真正执行**——shutdown 会立刻杀掉本进程，同步等待则响应
//    发不出去，前端只能看到网络错误，分不清「已受理」与「失败」；
//  · 5s 冷却窗口内重复请求 429（防连点/多标签重复排队）。
// 日志前缀 [poweroff]，结果同步进 GET 状态的 last 字段供事后核对。
const SYS_POWER_CONFIRM = 'SHUTDOWN';
const SYS_POWER_DELAY_MS = 1500;
const SYS_POWER_COOLDOWN_MS = 5000;
let __sysPowerAcceptedAt = 0;
let __sysPowerLast = null;

async function sysPowerHandle(req, res, urlObj) {
  const reply = (code, obj) => { res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' }); res.end(JSON.stringify(obj)); };
  const sub = urlObj.pathname.slice('/v1/internal/system-power'.length);
  if (req.method === 'GET' && sub === '') {
    return reply(200, {
      ok: true,
      host: require('os').hostname(),
      confirm_required: SYS_POWER_CONFIRM,
      cooldown_ms: SYS_POWER_COOLDOWN_MS,
      pending: !!(__sysPowerAcceptedAt && Date.now() - __sysPowerAcceptedAt < SYS_POWER_COOLDOWN_MS),
      last: __sysPowerLast,
    });
  }
  if (req.method === 'POST' && sub === '/cmd') {
    const body = await cpuCtlReadBody(req);
    if (!body) return reply(400, { ok: false, msg: '请求体不是合法 JSON' });
    if (String(body.action || '') !== 'shutdown') return reply(400, { ok: false, msg: "action 只允许 'shutdown'" });
    if (String(body.confirm || '') !== SYS_POWER_CONFIRM) {
      return reply(400, { ok: false, msg: "缺少确认串 confirm='" + SYS_POWER_CONFIRM + "'（防误触发）" });
    }
    const now = Date.now();
    if (__sysPowerAcceptedAt && now - __sysPowerAcceptedAt < SYS_POWER_COOLDOWN_MS) {
      return reply(429, { ok: false, msg: '关机指令刚刚已受理（冷却 ' + Math.ceil((SYS_POWER_COOLDOWN_MS - (now - __sysPowerAcceptedAt)) / 1000) + 's），不会重复下发' });
    }
    __sysPowerAcceptedAt = now;
    const from = (req.socket && req.socket.remoteAddress) || '-';
    console.warn('[poweroff] 收到手动关机请求（来源 ' + from + '）：' + SYS_POWER_DELAY_MS + 'ms 后执行 sudo gpu-ctl poweroff（sync + shutdown -h now）');
    reply(200, { ok: true, accepted: true, ts: now, delay_ms: SYS_POWER_DELAY_MS, msg: '关机指令已受理，' + (SYS_POWER_DELAY_MS / 1000) + ' 秒后执行（先 sync 落盘）' });
    setTimeout(() => {
      gpuCtlRun(['poweroff'], 15000).then((r) => {
        __sysPowerLast = { ts: Date.now(), ok: r.ok, output: String(r.output || '').slice(0, 500) };
        console.warn('[poweroff] 执行结果：' + (r.ok ? '已下发 shutdown -h now（sync 完成）' : ('失败 — ' + String(r.output).slice(0, 300))));
      }).catch((e) => {
        __sysPowerLast = { ts: Date.now(), ok: false, output: String((e && e.message) || e).slice(0, 500) };
        console.warn('[poweroff] 执行异常：' + String((e && e.message) || e));
      });
    }, SYS_POWER_DELAY_MS);
    return;
  }
  return reply(404, { ok: false, msg: 'system-power: 未知路由' });
}

'''

ROUTE = r'''  // === 手动关机 API（[manual-poweroff 1203]：导航栏「⏻ 关机」→ sync + sudo shutdown -h now）===
  // GET  /v1/internal/system-power        只读状态（主机名/确认串/冷却/last 执行结果）
  // POST /v1/internal/system-power/cmd    {action:'shutdown', confirm:'SHUTDOWN'}
  //   先回执、1.5s 后执行；5s 冷却防连点；POST 受 /v1/internal/ 口令拦截。
  if (pathname === '/v1/internal/system-power' || pathname.startsWith('/v1/internal/system-power/')) {
    return Promise.resolve(sysPowerHandle(req, res, urlObj)).catch((e) => {
      try { res.writeHead(500, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ ok: false, error: String((e && e.message) || e) })); } catch (_) {}
    });
  }

'''


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    path = sys.argv[1]
    check_only = '--check' in sys.argv[2:]
    if not os.path.isfile(path):
        print('找不到目标文件：%s' % path)
        return 2
    src = open(path, 'r', encoding='utf-8').read()

    if MARKER in src:
        print('已包含 %s，跳过（幂等）' % MARKER)
        return 0

    if MODULE_ANCHOR not in src:
        print('锚点缺失（模块插入点）：%s' % MODULE_ANCHOR)
        return 3
    if ROUTE_ANCHOR not in src:
        print('锚点缺失（路由插入点）：%s' % ROUTE_ANCHOR)
        return 3
    if src.count(MODULE_ANCHOR) != 1 or src.count(ROUTE_ANCHOR) != 1:
        print('锚点不唯一（模块 %d 次 / 路由 %d 次），拒绝改动'
              % (src.count(MODULE_ANCHOR), src.count(ROUTE_ANCHOR)))
        return 3

    out = src.replace(MODULE_ANCHOR, MODULE + MODULE_ANCHOR, 1)
    out = out.replace(ROUTE_ANCHOR, ROUTE + ROUTE_ANCHOR, 1)

    if check_only:
        print('[check] 锚点唯一、尚未打补丁；将插入模块 %d 字节、路由 %d 字节。未写文件。'
              % (len(MODULE), len(ROUTE)))
        return 0

    bak = path + '.bak-poweroff-1203-' + time.strftime('%Y%m%d-%H%M%S')
    shutil.copy2(path, bak)
    # 临时文件名必须以 .js 结尾：node --check 按扩展名判定模块类型，
    # 未知扩展名会直接抛 ERR_UNKNOWN_FILE_EXTENSION（实测踩过）。
    tmp = path + '.tmp-poweroff-1203.js'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(out)
    try:
        r = subprocess.run(['node', '--check', tmp], capture_output=True, text=True)
    except FileNotFoundError:
        r = None
    if r is not None and r.returncode != 0:
        os.remove(tmp)
        print('node --check 失败，已放弃（原文件未动）：\n' + (r.stderr or ''))
        return 4
    os.replace(tmp, path)
    print('已打补丁：%s（备份 %s）' % (path, os.path.basename(bak)))
    print('  + 模块 %.0f 字节 / 路由 %.0f 字节' % (len(MODULE), len(ROUTE)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
