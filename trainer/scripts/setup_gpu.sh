#!/usr/bin/env bash
# Run ON the GPU machine, from the trainer/ folder:  bash scripts/setup_gpu.sh
set -euo pipefail

echo "== GPU =="; nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
echo "== Disk =="; df -h . | tail -1
echo "== Python =="; python --version

# Keep the model cache next to the code on the big volume, not in a tiny /root.
export HF_HOME="${HF_HOME:-$PWD/../hf_cache}"
grep -q "HF_HOME" ~/.bashrc 2>/dev/null || echo "export HF_HOME=\"$HF_HOME\"" >> ~/.bashrc
echo "HF_HOME=$HF_HOME"

# Pin the image's torch so pip can't pull a second multi-GB CUDA build.
TORCH_VER=$(python -c "import torch; print(torch.__version__.split('+')[0])")
echo "torch==${TORCH_VER}" > /tmp/forge-constraints.txt
echo "Keeping torch ${TORCH_VER}"

pip install --no-cache-dir -c /tmp/forge-constraints.txt -r requirements-gpu.txt
python -m forge_trainer.check_env
