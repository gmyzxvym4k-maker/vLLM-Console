"""dsh-stream-loader —— dsv41-flash 容器内的 rt-patch #11 装载器（2026-11-10）。

为什么需要它：并发卡「每路实时 tok/s」必须由引擎侧逐请求吐出真值
（聚合 /metrics 反推个体在数学上不可行）。官方 0.32.1rc1 的 IterationStats
手里就有 (rid, 累计 gen, arrival, 首 token 标记)，钩子把它们搭车挂到
iteration_stats._dsh_reqs，由**已挂载**的 dsh_vllm_logger 插件
（/opt/venv/.../dsh_vllm_logger/_write_stream）逐步落盘
/cache/dsh-vllm-logger/vllm-live-stream.jsonl。缺本装载器时 _dsh_reqs 恒为空
→ stream 文件永不生成 → 控制台如实回落 v2-hist 分摊（实例吞吐÷并发行数，
各行同值，speed_src=v2-hist）——这正是「几路速度完全一样」的成因。

装载方式：容器 env 已有 PYTHONPATH=/opt/assembly/engine:/opt/assembly/plugin，
CPython 启动时 site.py 会 import sys.path 上首个 sitecustomize.py，即本文件
（不经 -S 的进程；vLLM 各进程均为常规启动）。本文件只对目标模块挂
exec_module 包装，不 import vllm，不建 CUDA 上下文，子进程重复装载安全。

签名核对（逐参数对照 0.32.1rc1.dev515 /opt/assembly/engine/vllm/v1/metrics/
stats.py:509）：update_from_output(output, engine_core_timestamp, is_prefilling,
req_stats, lora_states, lora_name) —— 与 0.30.0 的同名方法一致，故 dsh_stream_rt
原样可用。

紧急总闸：DSH_STREAM_RT_DISABLE=1 ⇒ 不装载（控制台自动回落分摊口径）。
"""
from __future__ import annotations

import importlib.abc
import os
import sys


def _log(msg: str) -> None:
    sys.stderr.write(f"[rt-patch-stream-loader] {msg}\n")
    sys.stderr.flush()


class _PatchFinder(importlib.abc.MetaPathFinder):
    """只在目标模块首次 import 时包一层 exec_module，不改上游任何文件。"""

    def __init__(self, patches):
        self._patches = patches

    def find_spec(self, fullname, path=None, target=None):
        callback = self._patches.get(fullname)
        if callback is None or target is not None:
            return None
        from importlib.machinery import PathFinder

        spec = PathFinder.find_spec(fullname, path)
        if spec is None or spec.loader is None:
            return None
        origin_exec = spec.loader.exec_module

        def exec_module(module, _orig=origin_exec, _cb=callback, _n=fullname):
            _orig(module)
            try:
                _cb(module)
            except Exception as exc:  # 补丁失败绝不炸掉导入链路
                _log(f"{_n} 打补丁失败：{type(exc).__name__}: {exc}")

        spec.loader.exec_module = exec_module
        return spec


def _install() -> None:
    if os.environ.get("DSH_STREAM_RT_DISABLE", "") == "1":
        _log("DSH_STREAM_RT_DISABLE=1 ⇒ #11 不装载")
        return
    # 幂等哨兵用 sys 属性（每进程独立）：mp 子进程继承环境变量会被误判"已装载"，
    # 09-30 旧栈实测踩过这个坑。
    if getattr(sys, "_dsh_stream_loader_installed", False):
        return
    try:
        import dsh_stream_rt
    except Exception as exc:
        _log(f"dsh_stream_rt 导入失败（钩子未激活，并发卡回落分摊）：{type(exc).__name__}: {exc}")
        return
    sys._dsh_stream_loader_installed = True
    sys.meta_path.insert(0, _PatchFinder(dsh_stream_rt.PATCHES))
    _log(f"已挂载：{', '.join(sorted(dsh_stream_rt.PATCHES))}")


try:
    _install()
except Exception as exc:  # 装载器自身故障绝不能拖垮引擎启动
    _log(f"装载器异常（忽略）：{type(exc).__name__}: {exc}")
