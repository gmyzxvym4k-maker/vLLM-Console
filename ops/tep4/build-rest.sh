#!/usr/bin/env bash
set -euo pipefail
V=/opt/assembly/engine/vllm
export PYTHON=/opt/venv/bin/python3 CUDA_HOME=/usr/local/cuda MAX_JOBS=20
export NVCC_APPEND_FLAGS=--std=c++20
cd /root
cp /tmp/mxfp8/_dsv41_dense_mxfp8.so "$V/_dsv41_dense_mxfp8.so"
echo "[5/7] swa"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_swa/build.sh "$V"
test -f "$V/_dsv41_swa_C.abi3.so"
echo "[6/7] r2"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_r2/build.sh "$V"
test -f "$V/_dsv41_r2_C.abi3.so"
echo "[7/7] engram_cpu"
bash /media/ll/data/tep4/repo/models/deepseek-v4.1-flash/native/dsv41_engram_cpu/build.sh "$V/models/deepseek_v41/common"
test -f "$V/models/deepseek_v41/common/_dsv41_engram_cpu.so"
/opt/venv/bin/python3 -m compileall -f -q "$V" || true
echo BUILD_ALL_DONE
