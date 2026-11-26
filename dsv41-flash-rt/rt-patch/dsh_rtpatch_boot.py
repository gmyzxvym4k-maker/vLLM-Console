"""dsh-rtpatch bootstrap —— 由 .pth 里的 `import dsh_rtpatch_boot` 触发。

为什么需要：部分镜像（ghcr.io/canoziia/vllm-sm80，Ubuntu 24.04）自带
/usr/lib/python3.12/sitecustomize.py（apport hook），它在 sys.path 上比
本目录更靠前，site.py 的 execsitecustomize() 会命中系统那份，本目录的
sitecustomize.py（rt-patch 装载器）永远不会执行。故改为显式 import 本模块，
再按文件路径加载本目录的 sitecustomize.py。

幂等：sitecustomize.py 的 _install() 自带 sys._dsh_stream_loader_installed
哨兵，重复执行安全。任何异常只打日志，绝不拖垮引擎启动。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))

try:
    if not getattr(sys, "_dsh_stream_loader_installed", False):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "_dsh_stream_loader", os.path.join(_HERE, "sitecustomize.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["_dsh_stream_loader"] = mod
        spec.loader.exec_module(mod)
except Exception as exc:
    sys.stderr.write("[rt-patch-stream-loader] bootstrap failed: %r\n" % (exc,))
    sys.stderr.flush()
