#!/usr/bin/env bash
# Run on YOUR LAPTOP before you stop the instance. Copies the run folder
# (adapter, metrics, compare results; ~20-70 MB) into ./artifacts/.
#   bash scripts/pull_from_gpu.sh [run-name]     (default: sft-qwen3-0.6b)
set -euo pipefail
: "${FORGE_GPU_HOST:?set FORGE_GPU_HOST}"; : "${FORGE_GPU_PORT:?set FORGE_GPU_PORT}"
RUN="${1:-sft-qwen3-0.6b}"
REMOTE_DIR="${FORGE_REMOTE_DIR:-/workspace/forge}"
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p "$HERE/artifacts"
rsync -avz -e "ssh -p $FORGE_GPU_PORT" --exclude trainer_state \
  "root@$FORGE_GPU_HOST:$REMOTE_DIR/trainer/outputs/$RUN" "$HERE/artifacts/"
echo "Saved to $HERE/artifacts/$RUN"
