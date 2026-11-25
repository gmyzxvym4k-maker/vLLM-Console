#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[cmd-eqform-1124] 引擎参数等号形式归一化补丁（幂等）

背景（2026-11-24 实锤）：
新版启动脚本 ops/tep4/run-tep4.sh 用 `--flag=value`（等号）形式传参，
而控制台历史解析一律按 `--flag value`（空格）匹配：
  · resolveBackendPort() / listVllmInstances() 的 /--port\\s+(\\d+)/ 命中不了 `--port=8000`
  · --served-model-name / --model-path / --kv-offloading-size 同理
后果：docker 新引擎（dsv41-tep4）被漏检 → /v1/internal/model-manager instances=[]、
「最近完成请求」全部归入 "GPU ?" 组、运行参数/并发槽位退化。

修法：加 cmdNorm()/cmdArgv() 两个纯函数，在所有读取 /proc/<pid>/cmdline 的解析点
做一次归一化（只在 token 起首的 `--flag=` 处把等号换空格，JSON 值内不动）。

用法：
  python3 patches/patch-cmdlinenorm-1124.py            # 对仓库 server.js 打补丁
  python3 patches/patch-cmdlinenorm-1124.py --check    # 只预演
  python3 patches/patch-cmdlinenorm-1124.py --file /tmp/server.js
幂等：已含 [cmd-eqform-1124] 标记即跳过。自动备份 *.bak-cmdnorm-1124。
"""
import argparse
import shutil
import sys
import time

MARKER = '[cmd-eqform-1124]'

HELPER = r'''// [cmd-eqform-1124] 引擎参数归一化（等号形式 `--flag=value` → 空格形式 `--flag value`）
// 2026-11-24 实锤：TEP4 启动脚本（ops/tep4/run-tep4.sh）全用等号形式，控制台历史上只
// 认空格形式 → pgrep 到进程但 --port 解析不到 → listVllmInstances() 返回 [] →
// model-manager「无运行中实例」、「最近完成请求」全部落进 GPU ? 组（有数据但归不到卡）。
// 归一化只作用于 token 起首的 `--flag=`，JSON 值（如 --speculative-config={"a":1}）
// 内部的等号/引号不受影响；再 split 回 argv 时就是控制台熟悉的两 token 形式。
function cmdNorm(cmd) {
  return String(cmd == null ? '' : cmd)
    .replace(/(^|\s)--([A-Za-z0-9][A-Za-z0-9-]*)=/g, '$1--$2 ');
}
// 同上，用于「本来就要 argv 数组」的解析点（parseServerParams 等）
function cmdArgv(file) {
  const out = [];
  for (const tok of fs.readFileSync(file, 'utf8').split('\0').filter(Boolean)) {
    const m = tok.match(/^(--[A-Za-z0-9][A-Za-z0-9-]*)=([\s\S]*)$/);
    if (m) { out.push(m[1], m[2]); } else { out.push(tok); }
  }
  return out;
}

'''

# (old, new, 是否允许一次替换多处)
REPL = [
    # ---- 字符串形式（join('\0') → 空格）的 cmd 读取点：全局包一层 cmdNorm ----
    ("""const cmd = fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\\0').join(' ');""",
     """const cmd = cmdNorm(fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\\0').join(' '));""",
     'all'),
    ("""const cmd = fs.readFileSync(`/proc/${name}/cmdline`, 'utf8').split('\\0').join(' ');""",
     """const cmd = cmdNorm(fs.readFileSync(`/proc/${name}/cmdline`, 'utf8').split('\\0').join(' '));""",
     'all'),
    ("""const cmd = fs.readFileSync(`/proc/${inst.pid}/cmdline`, 'utf8').split('\\0').join(' ');""",
     """const cmd = cmdNorm(fs.readFileSync(`/proc/${inst.pid}/cmdline`, 'utf8').split('\\0').join(' '));""",
     'all'),
    ("""const cmd = fs.readFileSync('/proc/' + pid + '/cmdline', 'utf8').split('\\0').join(' ');""",
     """const cmd = cmdNorm(fs.readFileSync('/proc/' + pid + '/cmdline', 'utf8').split('\\0').join(' '));""",
     'all'),
    ("""const cmd = fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').replace(/\\0/g, ' ');""",
     """const cmd = cmdNorm(fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').replace(/\\0/g, ' '));""",
     'all'),
    ("""try { cmd = fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\\0').join(' '); } catch (e) { continue; }""",
     """try { cmd = cmdNorm(fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\\0').join(' ')); } catch (e) { continue; }""",
     'all'),
    ("""try { cmd = fs.readFileSync(`/proc/${name}/cmdline`, 'utf8').split('\\0').join(' '); } catch (e) { continue; }""",
     """try { cmd = cmdNorm(fs.readFileSync(`/proc/${name}/cmdline`, 'utf8').split('\\0').join(' ')); } catch (e) { continue; }""",
     'all'),

    # ---- argv 数组形式：改用 cmdArgv(file) ----
    ("""const cmdline = fs.readFileSync('/proc/' + inst.pid + '/cmdline', 'utf8').split('\\0').filter(Boolean);""",
     """const cmdline = cmdArgv('/proc/' + inst.pid + '/cmdline');""",
     'all'),
    ("""const cmdline = fs.readFileSync(`/proc/${inst.pid}/cmdline`, 'utf8').split('\\0').filter(Boolean);""",
     """const cmdline = cmdArgv(`/proc/${inst.pid}/cmdline`);""",
     'all'),
    ("""const cmdline = fs.readFileSync(`/proc/${out}/cmdline`, 'utf8').split('\\0').filter(Boolean);""",
     """const cmdline = cmdArgv(`/proc/${out}/cmdline`);""",
     'all'),

    # ---- 直接拿 procs 快照里的 c.cmd 解析端口的点 ----
    ("""const pm = String(c.cmd || '').match(/--port\\s+(\\d+)/);""",
     """const pm = cmdNorm(String(c.cmd || '')).match(/--port\\s+(\\d+)/);""",
     'all'),
    ("""const pm = c.cmd.match(/--port\\s+(\\d+)/);""",
     """const pm = cmdNorm(c.cmd).match(/--port\\s+(\\d+)/);""",
     'all'),
]

ANCHOR = 'function resolveBackendPort() {'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--file', default=None)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()

    path = args.file or 'server.js'
    src = open(path, encoding='utf-8').read()
    if MARKER in src:
        print('已打过补丁（%s 存在），跳过。' % MARKER)
        return 0
    if ANCHOR not in src:
        print('锚点缺失：%s' % ANCHOR, file=sys.stderr)
        return 2

    out = src.replace(ANCHOR, HELPER + ANCHOR, 1)
    stats = []
    for old, new, mode in REPL:
        cnt = out.count(old)
        if not cnt:
            stats.append((0, old[:60]))
            continue
        out = out.replace(old, new)
        stats.append((cnt, old[:60]))

    total = sum(c for c, _ in stats)
    print('替换点统计：')
    for c, s in stats:
        print('  %2d  %s' % (c, s))
    print('合计 %d 处' % total)
    if total == 0:
        print('没有命中任何替换点，未写入。', file=sys.stderr)
        return 3
    if args.check:
        print('--check 预演完成，未写入。')
        return 0

    bak = '%s.bak-cmdnorm-1124-%s' % (path, time.strftime('%Y%m%d-%H%M%S'))
    shutil.copy2(path, bak)
    open(path, 'w', encoding='utf-8').write(out)
    print('已写入 %s，备份 %s' % (path, bak))
    return 0


if __name__ == '__main__':
    sys.exit(main())
