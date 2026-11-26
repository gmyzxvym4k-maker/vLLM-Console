"""真实装载链上的行为验证（不重启引擎、不触 CUDA 上下文）。

用 0.32.1rc1 生产 venv 里的**真实类**构造最小合法对象，走 update_from_output
真函数体，确认 dsh_stream_rt 的搭车数据与 dsh_vllm_logger 期望的行字段一致。
"""
import json

import vllm.v1.metrics.stats as S
from vllm.v1.engine import EngineCoreOutput

assert getattr(S.IterationStats, "_dsh_stream_patched", False), "钩子未装载！"

# 1) 首 token 步（is_prefilling=True）
it = S.IterationStats()
it.iteration_timestamp = 1000.0
rs = S.RequestStateStats()
rs.arrival_time = 999.0
out = EngineCoreOutput(request_id="verify-rid", new_token_ids=[10, 11, 12])
it.update_from_output(out, 1000.0, True, rs, None, None)
first = getattr(it, "_dsh_reqs", None)
print("prefill-step _dsh_reqs:", first)

# 2) 后续 decode 步（同一 rid，累计 gen 增长到 4）
it2 = S.IterationStats()
it2.iteration_timestamp = 1001.0
rs2 = S.RequestStateStats()
rs2.arrival_time = 999.0
rs2.num_generation_tokens = 3
rs2.last_token_ts = 1000.0
rs2.first_token_ts = 1000.0
out2 = EngineCoreOutput(request_id="verify-rid", new_token_ids=[20])
it2.update_from_output(out2, 1001.0, False, rs2, None, None)
second = getattr(it2, "_dsh_reqs", None)
print("decode-step _dsh_reqs:", second)

# 3) 与 logger._write_stream 的行格式对齐（进度行）
d = second or {}
rid, ent = next(iter(d.items()))
line = {"t": it2.iteration_timestamp, "rid": rid, "g": ent[0],
        "a": round(ent[1], 3), "pf": ent[2], "n": ent[3]}
print("stream progress line:", json.dumps(line))

ok = bool(first) and bool(second) and ent[0] == 4 and ent[1] == 999.0
print("VERIFY:", "PASS" if ok else "FAIL")
raise SystemExit(0 if ok else 1)
