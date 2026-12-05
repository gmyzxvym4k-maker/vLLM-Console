#!/usr/bin/env python3
"""patch-vllmlog-docker-sglang-1205.py — 8889 控制台「vLLM 运行日志」面板显示容器化 SGLang 日志

症状：qwen4-sglang（Qwen4-35B-A3B-FP8，docker 容器，端口 8080）在跑，但控制台
「vLLM 运行日志」面板显示的是陈年 /home/ll/deploy/vllm.log（fallback:true，2026-11-07 的旧内容）。

根因：getVllmLogSource() 的 ①½ docker 分支只遍历 procs.vllm；容器化 SGLang 引擎进程
（cmdline 含 `-m sglang.launch_server`）被 scanInferenceProcs 归入 procs.sglang，
永远进不了 docker 分支拿不到 cid → ④ SGLANG_LOG_PATH（sglang.log）不存在 → 落到 ⑤ 兜底。
dockerCidForPid() 走 /proc/<pid>/cgroup 取 docker-<cid>，对任意容器进程通用（已实测）。

修法：①½ 同时扫 procs.vllm + procs.sglang，多容器并存时主端口（config.vllmPort）优先、
其次 pid 小者。handler 的 docker 分支（docker logs --tail，合并 stdout+stderr）是通用的，无需改。

基线：线上 /home/ll/deploy/server.js（2026-12-05 16:15 版，md5 ad9c1f40b6887f354c2c4df3dec5dd31）。
用法：python3 patch-vllmlog-docker-sglang-1205.py [--check] [server.js 路径，默认 /home/ll/deploy/server.js]
  --check 只预演不落盘；正式跑自动备份 server.js.bak-logsrcsglang-1205-<HHMMSS>。
回滚：用备份覆盖回 server.js + systemctl --user restart dsh-console（docker 引擎不受连坐）。
"""
import shutil
import sys
import time

START_MARKER = '  // ①½ docker 容器化 vLLM（09-19）：'
SPAN_END = '\n  }\n'

NEW_BLOCK = r'''  // ①½ docker 容器化实例（09-19 vLLM；12-05 扩展覆盖 qwen4-sglang 等 SGLang 容器）：
  //     容器 json 日志属 root 不可直读，
  //     返回 cid 交给 handler 用 docker logs（ll 可经 daemon 读取）拉取。
  //     旧版只扫 procs.vllm：容器化 SGLang 进程被归入 procs.sglang，
  //     进不了本分支，落到 ⑤ 兜底陈年 vllm.log（日志面板显示无关旧日志）。
  try {
    const dcands = [];
    for (const arr of [procs.vllm, procs.sglang]) {
      for (const c of (arr || [])) {
        const cid = dockerCidForPid(c.pid);
        if (!cid) continue;
        const pm = cmdNorm(c.cmd).match(/--port\s+(\d+)/);
        dcands.push({ cid, pid: c.pid, port: pm ? parseInt(pm[1]) : null });
      }
    }
    if (dcands.length) {
      // 多容器并存时主端口（config.vllmPort）优先，其次 pid 小者
      const mainPort1 = (typeof config !== 'undefined' && config && config.vllmPort) ? String(config.vllmPort) : '';
      dcands.sort((a, b) => ((String(b.port) === mainPort1) - (String(a.port) === mainPort1)) || (a.pid - b.pid));
      const d0 = dcands[0];
      return { docker: d0.cid, tty: false, pid: d0.pid, port: d0.port, file: 'docker:' + d0.cid };
    }
  } catch (e) { /* ignore */ }
'''


def main():
    args = [a for a in sys.argv[1:] if a != '--check']
    check = '--check' in sys.argv
    path = args[0] if args else '/home/ll/deploy/server.js'
    s = open(path, encoding='utf-8').read()

    if 'dcands.sort' in s and '12-05 扩展覆盖 qwen4-sglang' in s:
        print('ALREADY-PATCHED: 无需重复打补丁')
        return 0

    if s.count(START_MARKER) != 1:
        print(f'ABORT: 起始标记出现 {s.count(START_MARKER)} 次（应为 1），基线可能已变，请重新核对线上')
        return 1
    i = s.find(START_MARKER)
    j = s.find(SPAN_END, i)
    if j < 0:
        print('ABORT: 未找到块结束标记')
        return 1
    span = s[i:j + len(SPAN_END)]
    if 'for (const c of procs.vllm)' not in span or 'dockerCidForPid' not in span:
        print('ABORT: 块内容与预期不符，请人工核对')
        return 1

    out = s[:i] + NEW_BLOCK + s[j + len(SPAN_END):]
    if check:
        print(f'CHECK-OK: 将替换 {len(span)} 字符为 {len(NEW_BLOCK)} 字符（{path}）')
        return 0

    bak = f'{path}.bak-logsrcsglang-1205-{time.strftime("%H%M%S")}'
    shutil.copy2(path, bak)
    open(path, 'w', encoding='utf-8').write(out)
    print(f'PATCHED: {path}（备份 {bak}）；记得 node --check + systemctl --user restart dsh-console')
    return 0


if __name__ == '__main__':
    sys.exit(main())
