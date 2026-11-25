#!/usr/bin/env bash
set -euo pipefail
SRC=/media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native
VLLM=/opt/assembly/engine/vllm
PY=/opt/venv/bin/python3
export PYTHON=$PY CUDA_HOME=/usr/local/cuda
export MAX_JOBS=20
echo "[1/7] overlay python source"
cd /
(cd /src && tar cf - --exclude="*.so" --exclude="_version.py" ./vllm) | (cd /opt/assembly/engine && tar xf -)
echo "[2/7] dsv4_moe"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv4_moe/build.sh "$VLLM"
test -f "$VLLM/_dsv4_moe_C.abi3.so"
echo "[3/7] dsv41_indexer"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_indexer/build.sh "$VLLM"
test -f "$VLLM/_dsv41_indexer_C.abi3.so"
echo "[4/7] dsv41_dense_mxfp8"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_dense_mxfp8/build.sh /tmp/mxfp8 --name _dsv41_dense_mxfp8 /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_dense_mxfp8/dense_mxfp8.cu
cp /tmp/mxfp8/_dsv41_dense_mxfp8.so "$VLLM/_dsv41_dense_mxfp8.so"
echo "[5/7] dsv41_swa"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_swa/build.sh "$VLLM"
test -f "$VLLM/_dsv41_swa_C.abi3.so"
echo "[6/7] dsv41_r2"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_r2/build.sh "$VLLM"
test -f "$VLLM/_dsv41_r2_C.abi3.so"
echo "[7/7] dsv41_engram_cpu"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_engram_cpu/build.sh "$VLLM/models/deepseek_v41/common"
test -f "$VLLM/models/deepseek_v41/common/_dsv41_engram_cpu.so"
$PY -m compileall -f -q "$VLLM" || true
echo BUILD_DONE
