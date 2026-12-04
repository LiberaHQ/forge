#!/usr/bin/env bash
# Run from any directory on the GPU machine: bash /path/to/trainer/scripts/setup_gpu.sh
set -euo pipefail
trap 'status=$?; echo "ERROR: GPU setup failed near line ${LINENO} (exit ${status})." >&2; exit "$status"' ERR

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."
PYTHON="${PYTHON:-python}"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "ERROR: Python executable '$PYTHON' is unavailable." >&2
  exit 1
fi
if ! command -v nvidia-smi >/dev/null 2>&1; then
  echo "ERROR: nvidia-smi is unavailable; this server has no usable NVIDIA GPU driver." >&2
  exit 1
fi

echo "== GPU =="; nvidia-smi --query-gpu=name,memory.total,compute_cap,driver_version --format=csv
echo "== Disk =="; df -h . | tail -1
echo "== Python =="; "$PYTHON" --version

# Keep the model cache next to the code on the big volume, not in a tiny /root.
export HF_HOME="${HF_HOME:-$PWD/../hf_cache}"
grep -q "HF_HOME" ~/.bashrc 2>/dev/null || echo "export HF_HOME=\"$HF_HOME\"" >> ~/.bashrc
echo "HF_HOME=$HF_HOME"

"$PYTHON" -m ancore_trainer.gpu_setup

# Pin the validated torch so pip can't pull a second multi-GB CUDA build.
TORCH_VER=$("$PYTHON" -c "import torch; print(torch.__version__.split('+')[0])")
echo "torch==${TORCH_VER}" > /tmp/ancore-constraints.txt
echo "Keeping torch ${TORCH_VER}"

"$PYTHON" -m pip install --no-cache-dir -c /tmp/ancore-constraints.txt -r requirements-gpu.txt
"$PYTHON" -m ancore_trainer.check_env
