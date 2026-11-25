#!/usr/bin/env python3
"""四卡 P2P 速度探针（libcuda 直连，无需 CUDA toolkit）。

回答两件事：
  1) 6 对 GPU 的 cuDeviceCanAccessPeer 是否真的放行；
  2) cuMemcpyPeer 的实测带宽 + 数据校验（不只看返回值）。

判读口径（Gen3 x16 线速 ≈ 12–13 GB/s）：
  P2P ≥ 10 GB/s  → 卡间直连在承载数据；
  P2P ≈ 6–7 GB/s → 疑似经主机内存中转（D2H+H2D 一半带宽）；
  can=1 但数据 FAIL → trap31 没 arm 上，拷贝是坏的（技能坑 #15）。

用法（在 127 宿主上跑，python3.8 即可）：
  python3 gpu-p2p-speed-127.py [--mb-big 64] [--mb-small 8] [--iters 20]
只读性质：不碰驱动配置，只在各卡临时分配缓冲，进程退出即释放。
运行中的推理引擎会抢链路带宽，测值偏保守。
"""
import argparse
import ctypes
import sys
import time

P = ctypes.POINTER


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mb-big", type=int, default=64, help="GPU0<->GPU1 用的 MiB")
    ap.add_argument("--mb-small", type=int, default=8, help="其余对用的 MiB（显存紧张）")
    ap.add_argument("--iters", type=int, default=20)
    ap.add_argument("--no-h2d", action="store_true", help="跳过 H2D/D2H 对照")
    a = ap.parse_args()

    cu = ctypes.CDLL("libcuda.so.1")
    cu.cuInit.argtypes = [ctypes.c_uint]
    cu.cuDeviceGetCount.argtypes = [P(ctypes.c_int)]
    cu.cuDeviceGet.argtypes = [P(ctypes.c_int), ctypes.c_int]
    cu.cuDeviceCanAccessPeer.argtypes = [P(ctypes.c_int), ctypes.c_int, ctypes.c_int]
    cu.cuDevicePrimaryCtxRetain.argtypes = [P(ctypes.c_void_p), ctypes.c_int]
    cu.cuCtxPushCurrent_v2.argtypes = [ctypes.c_void_p]
    cu.cuCtxPopCurrent_v2.argtypes = [P(ctypes.c_void_p)]
    cu.cuMemAlloc_v2.argtypes = [P(ctypes.c_void_p), ctypes.c_size_t]
    cu.cuMemFree_v2.argtypes = [ctypes.c_void_p]
    cu.cuMemHostAlloc.argtypes = [P(ctypes.c_void_p), ctypes.c_size_t, ctypes.c_uint]
    cu.cuMemFreeHost.argtypes = [ctypes.c_void_p]
    cu.cuMemcpyHtoD_v2.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    cu.cuMemcpyDtoH_v2.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    cu.cuMemcpyPeer.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_void_p, ctypes.c_size_t]
    cu.cuCtxEnablePeerAccess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    cu.cuCtxSynchronize.argtypes = []
    cu.cuMemGetInfo_v2.argtypes = [P(ctypes.c_size_t), P(ctypes.c_size_t)]
    for f in (cu.cuInit, cu.cuDeviceGetCount, cu.cuDeviceGet, cu.cuDeviceCanAccessPeer,
              cu.cuDevicePrimaryCtxRetain, cu.cuCtxPushCurrent_v2, cu.cuCtxPopCurrent_v2,
              cu.cuMemAlloc_v2, cu.cuMemFree_v2, cu.cuMemHostAlloc, cu.cuMemFreeHost,
              cu.cuMemcpyHtoD_v2, cu.cuMemcpyDtoH_v2, cu.cuMemcpyPeer,
              cu.cuCtxEnablePeerAccess, cu.cuCtxSynchronize, cu.cuMemGetInfo_v2):
        f.restype = ctypes.c_int

    def chk(rc, what):
        if rc != 0:
            raise RuntimeError("%s failed: rc=%d" % (what, rc))

    chk(cu.cuInit(0), "cuInit")
    n = ctypes.c_int()
    chk(cu.cuDeviceGetCount(ctypes.byref(n)), "cuDeviceGetCount")
    print("GPU count = %d" % n.value)
    if n.value < 2:
        return 2

    devs, ctxs = [], []
    for i in range(n.value):
        d = ctypes.c_int()
        chk(cu.cuDeviceGet(ctypes.byref(d), i), "cuDeviceGet")
        c = ctypes.c_void_p()
        chk(cu.cuDevicePrimaryCtxRetain(ctypes.byref(c), d), "primaryCtxRetain")
        devs.append(d)
        ctxs.append(c)
        cur = ctypes.c_void_p()
        chk(cu.cuCtxPushCurrent_v2(c), "push")
        free_b, total_b = ctypes.c_size_t(), ctypes.c_size_t()
        cu.cuMemGetInfo_v2(ctypes.byref(free_b), ctypes.byref(total_b))
        chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop")
        print("  GPU%d free = %d MiB / %d MiB" % (i, free_b.value >> 20, total_b.value >> 20))

    # ---------- 能力层 ----------
    print("\n=== 能力层 cuDeviceCanAccessPeer ===")
    pairs = [(i, j) for i in range(n.value) for j in range(i + 1, n.value)]
    caps = {}
    for s, d in pairs:
        can = ctypes.c_int()
        rc = cu.cuDeviceCanAccessPeer(ctypes.byref(can), devs[s], devs[d])
        caps[(s, d)] = bool(can.value)
        print("  GPU%d -> GPU%d : rc=%d can=%d" % (s, d, rc, can.value))

    # ---------- 通路层 ----------
    print("\n=== 通路层 cuMemcpyPeer（数据校验 + 带宽）===")

    def pattern(size):
        tile = bytes((k * 131 + 7) & 0xFF for k in range(4096))
        return tile * (size // 4096) + tile[:size % 4096]

    def run_pair(s, d, mb):
        size = mb * 1024 * 1024
        pat = pattern(size)
        host_a, host_b = ctypes.c_void_p(), ctypes.c_void_p()

        cur = ctypes.c_void_p()
        src = ctypes.c_void_p()
        dst = ctypes.c_void_p()

        # cuMemHostAlloc 需要当前上下文（CUDA 12+ 弃用接口仍如此），在 src 上下文里分配
        chk(cu.cuCtxPushCurrent_v2(ctxs[s]), "push src")
        chk(cu.cuMemHostAlloc(ctypes.byref(host_a), size, 0x01), "hostAlloc")
        chk(cu.cuMemHostAlloc(ctypes.byref(host_b), size, 0x01), "hostAlloc")
        ctypes.memmove(host_a.value, pat, size)
        rc = cu.cuMemAlloc_v2(ctypes.byref(src), size)
        chk(rc, "alloc src GPU%d" % s)
        chk(cu.cuMemcpyHtoD_v2(src, host_a, size), "H2D seed")
        chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop src")

        chk(cu.cuCtxPushCurrent_v2(ctxs[d]), "push dst")
        rc = cu.cuMemAlloc_v2(ctypes.byref(dst), size)
        chk(rc, "alloc dst GPU%d" % d)
        rc = cu.cuCtxEnablePeerAccess(ctxs[s], 0)
        peer_on = "OK" if rc == 0 else ("already" if rc == 900 else "rc=%d" % rc)
        chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop dst")

        # 单次拷贝 + 校验
        ctypes.memset(host_b.value, 0xCC, size)
        chk(cu.cuCtxPushCurrent_v2(ctxs[d]), "push dst")
        t0 = time.perf_counter()
        rc = cu.cuMemcpyPeer(dst, ctxs[d], src, ctxs[s], size)
        sync = cu.cuCtxSynchronize()
        dt = time.perf_counter() - t0
        chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop")
        chk(cu.cuCtxPushCurrent_v2(ctxs[d]), "push dst r")
        chk(cu.cuMemcpyDtoH_v2(host_b, dst, size), "DtoH readback")
        chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop")

        got = ctypes.string_at(host_b.value, size)
        ok = got == pat
        band = size / dt / 1e9 if dt > 0 else 0.0

        band_multi = 0.0
        if ok:
            chk(cu.cuCtxPushCurrent_v2(ctxs[d]), "push dst b")
            chk(cu.cuCtxSynchronize(), "sync")
            t0 = time.perf_counter()
            for _ in range(a.iters):
                chk(cu.cuMemcpyPeer(dst, ctxs[d], src, ctxs[s], size), "memcpyPeer")
            chk(cu.cuCtxSynchronize(), "sync")
            dt2 = time.perf_counter() - t0
            chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop")
            band_multi = size * a.iters / dt2 / 1e9

        # 释放（host 内存也要在上下文里释放）
        chk(cu.cuCtxPushCurrent_v2(ctxs[s]), "push free s")
        cu.cuMemFree_v2(src)
        cu.cuMemFreeHost(host_a)
        cu.cuMemFreeHost(host_b)
        chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop")
        chk(cu.cuCtxPushCurrent_v2(ctxs[d]), "push free d")
        cu.cuMemFree_v2(dst)
        chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop")

        print("  GPU%d -> GPU%d  %3d MiB  rc=%d sync=%d  peerEnable=%s" %
              (s, d, mb, rc, sync, peer_on))
        print("      单次 %.3f s => %.2f GB/s | %d 次平均 %.2f GB/s | 数据校验: %s" %
              (dt, band, a.iters, band_multi, "PASS" if ok else "FAIL"))
        return ok, band_multi

    results = {}
    for s, d in pairs:
        mb = a.mb_big if (s, d) == (0, 1) else a.mb_small
        try:
            ok, band = run_pair(s, d, mb)
            results[(s, d)] = (ok, band, mb)
        except RuntimeError as e:
            print("  GPU%d -> GPU%d  %d MiB  失败: %s（显存不足时属预期）" % (s, d, mb, e))
            results[(s, d)] = (None, 0.0, mb)

    # ---------- H2D/D2H 对照 ----------
    if not a.no_h2d:
        print("\n=== 对照：GPU0 H2D/D2H（pinned，反映链路线速）===")
        mb = min(a.mb_big, 64)
        size = mb * 1024 * 1024
        host = ctypes.c_void_p()
        cur = ctypes.c_void_p()
        ptr = ctypes.c_void_p()
        chk(cu.cuCtxPushCurrent_v2(ctxs[0]), "push")
        try:
            chk(cu.cuMemHostAlloc(ctypes.byref(host), size, 0x01), "hostAlloc")
            ctypes.memset(host.value, 0x5A, size)
            chk(cu.cuMemAlloc_v2(ctypes.byref(ptr), size), "alloc")
            for _ in range(3):
                cu.cuMemcpyHtoD_v2(ptr, host, size)
            chk(cu.cuCtxSynchronize(), "sync")
            t0 = time.perf_counter()
            for _ in range(a.iters):
                chk(cu.cuMemcpyHtoD_v2(ptr, host, size), "H2D")
            chk(cu.cuCtxSynchronize(), "sync")
            h2d = size * a.iters / (time.perf_counter() - t0) / 1e9
            t0 = time.perf_counter()
            for _ in range(a.iters):
                chk(cu.cuMemcpyDtoH_v2(host, ptr, size), "D2H")
            chk(cu.cuCtxSynchronize(), "sync")
            d2h = size * a.iters / (time.perf_counter() - t0) / 1e9
            print("  %d MiB x %d：H2D %.2f GB/s / D2H %.2f GB/s" % (mb, a.iters, h2d, d2h))
            cu.cuMemFree_v2(ptr)
        finally:
            if host:
                cu.cuMemFreeHost(host)
            chk(cu.cuCtxPopCurrent_v2(ctypes.byref(cur)), "pop")

    # ---------- 小结 ----------
    print("\n=== 小结 ===")
    bad = [k for k, v in results.items() if v[0] is False]
    unknown = [k for k, v in results.items() if v[0] is None]
    for (s, d), (ok, band, mb) in results.items():
        if ok:
            verdict = "直连" if band >= 10 else ("疑似主机中转" if band <= 7.5 else "待定")
            print("  GPU%d<->GPU%d %.2f GB/s (%d MiB) %s" % (s, d, band, mb, verdict))
    if bad:
        print("  !! 数据校验失败的对: %s" % bad)
    if unknown:
        print("  !! 未能测的对（多为显存不足）: %s" % unknown)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
