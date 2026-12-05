#!/usr/bin/env python3
"""patch-qwen4-quickstart-1205.py — 8889 控制台接入 qwen4-sglang 快启项（GPU0 · 1M · DFlash2×8）

两处改动（各自幂等、自动备份）：
1. server.js：SCRIPT_MODELS['qwen4-sglang'] 注册条目（插在 MODEL_ALIASES['qwen3.8-flash-next-w4a16'] 锚点前）。
   快启链路：qwen4 卡 preset → qsLaunchScript → scriptModelForName('Qwen4-35B-A3B-FP8' 经 dirNames)
   → scriptModelLaunchPlan 下发 FN_*（dflash 分支 → FN_SPEC JSON，草稿=sm.dflashDraftModel）
   → /home/ll/deploy/qwen4-sglang/start-qwen4-sglang.sh（映射容器路径 → run-qwen4-sglang.sh docker run -d）。
   已知限制：docker 容器引擎无法被 scriptModelInstance 祖先链认领（恒 null），
   「运行中」状态由 scanInferenceProcs 的 sglang 进程扫描兜底显示。
2. quickstart-presets.json：新增 qwen4 卡（gpu 0 / port 8080 / scriptModel qwen4-sglang），
   standard 档 gpu0-1m-dflash2 = 12-05 A/B 实测定档（DFlash2 378 tok/s = 1.66× MTP×5）。

用法：python3 patch-qwen4-quickstart-1205.py [--check] [server路径 预设路径]
  缺省 server=/home/ll/deploy/server.js、预设=/home/ll/deploy/quickstart-presets.json
  --check 只预演；正式跑自动备份 *.bak-qwen4qs-1205-*
生效：server.js 需 node --check + systemctl --user restart dsh-console（docker 引擎不连坐）；
     quickstart-presets.json 每请求热读，落盘即生效。
回滚：两个 .bak 覆盖回去 + 重启控制台。
"""
import json
import shutil
import sys
import time

SERVER_ANCHOR = "MODEL_ALIASES['qwen3.8-flash-next-w4a16'] = 'qwen3.8-flash-next';"

SM_BLOCK = """// [qwen4-quickstart-1205] Qwen4-35B-A3B-FP8 · SGLang SM80 补丁容器（GPU0:8080）注册为脚本模型：
// 快启卡 qwen4 → qsLaunchScript → 本条目 → start wrapper（FN_* 映射容器路径 → docker run -d）。
// 已知限制：引擎在 docker 容器内，scriptModelInstance 祖先链认领够不到（恒 null）——
// 「运行中」状态由 scanInferenceProcs 的 sglang 进程扫描兜底（model-manager/仪表盘正常显示 8080）；
// 启动=替换语义（run 脚本先 docker rm -f 旧容器），无需先手动停止。
SCRIPT_MODELS['qwen4-sglang'] = {
  dirNames: ['Qwen4-35B-A3B-FP8'],
  modelPath: '/media/ll/data/models/Qwen4-35B-A3B-FP8',
  script: '/home/ll/deploy/qwen4-sglang/start-qwen4-sglang.sh',
  stopScript: '/home/ll/deploy/qwen4-sglang/stop-qwen4-sglang.sh',
  port: 8080,
  served: 'Qwen4-35b-a3b',
  log: '/home/ll/deploy/qwen4-sglang/launch.log',
  dflashDraftModel: '/media/ll/data/models/Qwen4-35B-A3B-Dflash2',
  note: 'Qwen4-35B-A3B-FP8 · SGLang SM80 补丁容器（GPU0:8080，ctx 1M，DFlash2×8 块验证），冷启动约 6 分钟；12-05 A/B：DFlash2 378 tok/s vs MTP×5 227 tok/s（1.66×）',
  base: {
    maxModelLen: 1048576, gpuMemUtil: 0.92, maxNumSeqs: 4, maxBatchedTokens: 16384,
    blockSize: 64,
    temperature: 1.0, topP: 0.95, topK: 20, minP: 0.0,
    presencePenalty: 0.0, repetitionPenalty: 1.0,
    pp: 1, mtpTokens: 8,
  },
};

"""

CARD = {
    "gpu": 0,
    "port": 8080,
    "scriptModel": "qwen4-sglang",
    "presets": [
        {
            "key": "gpu0-1m-dflash2",
            "name": "Qwen4-35B-A3B-FP8 · GPU0 · 1M · DFlash2×8 块验证〔12-05 A/B 实测 378 tok/s · 1.66× MTP×5〕",
            "engine": "script",
            "standard": True,
            "port": 8080,
            "modelName": "Qwen4-35B-A3B-FP8",
            "log": "/home/ll/deploy/qwen4-sglang/launch.log",
            "params": {
                "port": 8080,
                "modelName": "Qwen4-35B-A3B-FP8",
                "servedName": "Qwen4-35b-a3b",
                "maxModelLen": "1048576",
                "ctxLen": "1048576",
                "parallelMode": "pp",
                "gpuCount": "1",
                "maxNumSeqs": "4",
                "maxBatchedTokens": "16384",
                "gpuMemUtil": "0.92",
                "dflash": "1",
                "mtpTokens": "8",
                "specDraftModel": "/media/ll/data/models/Qwen4-35B-A3B-Dflash2",
                "runtime": "sglang",
            },
            "note": "12-05 快启接入：params 与 A/B 实测定档逐项一致（GPU1 测试实例中位 378 tok/s）。"
                    "plan dflash 分支下发 FN_SPEC={method:dflash, model:specDraftModel, num_speculative_tokens:8}"
                    " → wrapper 映射容器路径 → docker run（DFLASH + block-size 8 + window 2048 + block-verification + token-map 148k）。"
                    "启动=替换语义（run 脚本先 docker rm -f 旧容器）。冷启动约 6 分钟。"
                    "回滚 MTP×5：params 改 mtp=\"1\"/mtpTokens=\"5\" 并去掉 dflash/specDraftModel 键；"
                    "或手工 SPEC=mtp bash /media/ll/data/qwen4/run-qwen4-sglang.sh。",
        }
    ],
}


def patch_server(path, check):
    s = open(path, encoding='utf-8').read()
    if "SCRIPT_MODELS['qwen4-sglang']" in s:
        print('server.js: ALREADY-PATCHED')
        return False
    if s.count(SERVER_ANCHOR) != 1:
        print(f'server.js: ABORT 锚点出现 {s.count(SERVER_ANCHOR)} 次（应为 1）')
        sys.exit(1)
    out = s.replace(SERVER_ANCHOR, SM_BLOCK + SERVER_ANCHOR)
    if check:
        print(f'server.js: CHECK-OK（将插入 {len(SM_BLOCK)} 字符）')
        return True
    bak = f'{path}.bak-qwen4qs-1205-{time.strftime("%H%M%S")}'
    shutil.copy2(path, bak)
    open(path, 'w', encoding='utf-8').write(out)
    print(f'server.js: PATCHED（备份 {bak}）')
    return True


def patch_presets(path, check):
    d = json.load(open(path, encoding='utf-8'))
    if 'qwen4' in d:
        print('quickstart-presets.json: ALREADY-PATCHED（qwen4 卡已存在）')
        return False
    if check:
        print('quickstart-presets.json: CHECK-OK（将新增 qwen4 卡）')
        return True
    bak = f'{path}.bak-qwen4qs-1205-{time.strftime("%H%M%S")}'
    shutil.copy2(path, bak)
    d['qwen4'] = CARD
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(f'quickstart-presets.json: PATCHED（备份 {bak}）')
    return True


def main():
    args = [a for a in sys.argv[1:] if a != '--check']
    check = '--check' in sys.argv
    sp = args[0] if len(args) > 0 else '/home/ll/deploy/server.js'
    pp = args[1] if len(args) > 1 else '/home/ll/deploy/quickstart-presets.json'
    a = patch_server(sp, check)
    b = patch_presets(pp, check)
    if not check and (a or b):
        print('DONE：server.js 需 node --check + systemctl --user restart dsh-console；预设热加载即生效')


if __name__ == '__main__':
    main()
