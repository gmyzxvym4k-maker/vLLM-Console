#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""[gpu-bench-1128] 卡算力实测：在 vLLM 容器内跑各精度 matmul + 显存带宽，输出 JSON。

由控制台后端以 `docker exec -i <容器> python3 -`（stdin 喂脚本）执行，不落容器磁盘、不需要重启引擎。
测试期间会占用 GPU 几秒（vLLM 推理会短暂变慢），由用户在「卡算力」页主动触发。

输出：
  {"ts": "...", "matrix": 4096, "torch": "...", "cards": [
     {"index": 0, "name": "NVIDIA CMP 170HX", "results": {
        "fp32": {"ms": 8.1, "tflops": 17.2},
        "tf32": {"ms": 1.2, "tflops": 130.5},
        "fp16": {...}, "bf16": {...}, "int8": {"ms":..,"tops":..},
        "mem_bw": {"gbps": 1234.5}
     }}, ...]}
"""
import json
import sys
import time

try:
    import torch
except Exception as e:  # 容器里没 torch 时如实报错，不伪造数据
    print(json.dumps({'error': 'import torch failed: %s' % e}))
    sys.exit(0)


def bench(fn, warmup=2, iters=5):
    """返回中位耗时（秒）。失败抛异常由调用方吞掉。"""
    for _ in range(warmup):
        fn()
    torch.cuda.synchronize()
    ts = []
    for _ in range(iters):
        t0 = time.perf_counter()
        fn()
        torch.cuda.synchronize()
        ts.append(time.perf_counter() - t0)
    ts.sort()
    return ts[len(ts) // 2]


def run_matmul(dev, n, dtype, tag, allow_tf32=None):
    if allow_tf32 is not None:
        torch.backends.cuda.matmul.allow_tf32 = allow_tf32
    a = torch.randn(n, n, device=dev, dtype=torch.float32 if tag in ('fp32', 'tf32') else dtype)
    b = torch.randn(n, n, device=dev, dtype=torch.float32 if tag in ('fp32', 'tf32') else dtype)
    a = a.to(dtype)
    b = b.to(dtype)
    t = bench(lambda: torch.mm(a, b))
    del a, b
    torch.cuda.empty_cache()
    flops = 2.0 * n * n * n
    return {'ms': round(t * 1000, 3), 'tflops': round(flops / t / 1e12, 2)}


def run_int8(dev, n):
    a = torch.randint(-127, 127, (n, n), device=dev, dtype=torch.int8)
    b = torch.randint(-127, 127, (n, n), device=dev, dtype=torch.int8)
    t = bench(lambda: torch._int_mm(a, b))
    del a, b
    torch.cuda.empty_cache()
    ops = 2.0 * n * n * n
    return {'ms': round(t * 1000, 3), 'tops': round(ops / t / 1e12, 2)}


def run_mem_bw(dev, mb=256):
    nelem = int(mb * 1024 * 1024 / 4)
    a = torch.empty(nelem, device=dev, dtype=torch.float32)
    b = torch.empty_like(a)
    t = bench(lambda: b.copy_(a), warmup=1, iters=5)
    del a, b
    torch.cuda.empty_cache()
    # 读 + 写各 mb
    return {'gbps': round(2.0 * mb / 1024 / t, 1)}


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 4096
    out = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'matrix': n,
        'torch': torch.__version__,
        'cuda': torch.version.cuda,
        'cards': [],
    }
    if not torch.cuda.is_available():
        out['error'] = 'cuda not available'
        print(json.dumps(out, ensure_ascii=False))
        return
    for di in range(torch.cuda.device_count()):
        rec = {'index': di, 'name': torch.cuda.get_device_name(di), 'results': {}}
        try:
            dev = torch.device('cuda', di)
            torch.cuda.set_device(dev)
            free, total = torch.cuda.mem_get_info(di)
            rec['mem_free_mb'] = round(free / 1024 / 1024)
            rec['mem_total_mb'] = round(total / 1024 / 1024)
            # 显存很紧时（vLLM 几乎占满）按可用量自动降矩阵/带宽 buffer，避免 OOM 把测试搞挂。
            # 4096 的 fp32 matmul 峰值约 192MB（3 张 64MB 张量），420MB 空闲就够，不必退到 2048。
            free_mb = free / 1024 / 1024
            nn = n
            if free_mb < 420:
                nn = 2048 if free_mb >= 200 else 1024
            rec['matrix'] = nn
            bw_mb = 256 if free_mb >= 900 else (128 if free_mb >= 420 else 64)
            steps = [
                ('fp32', lambda: run_matmul(dev, nn, torch.float32, 'fp32', allow_tf32=False)),
                ('tf32', lambda: run_matmul(dev, nn, torch.float32, 'tf32', allow_tf32=True)),
                ('fp16', lambda: run_matmul(dev, nn, torch.float16, 'fp16')),
                ('bf16', lambda: run_matmul(dev, nn, torch.bfloat16, 'bf16')),
                ('int8', lambda: run_int8(dev, nn)),
                ('mem_bw', lambda: run_mem_bw(dev, bw_mb)),
            ]
            for tag, fn in steps:
                try:
                    rec['results'][tag] = fn()
                except Exception as e:
                    rec['results'][tag] = {'error': str(e)[:160]}
        except Exception as e:
            rec['error'] = str(e)[:200]
        out['cards'].append(rec)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == '__main__':
    main()
