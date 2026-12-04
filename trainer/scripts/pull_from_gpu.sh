#!/usr/bin/env bash
# Run on YOUR LAPTOP before you stop the instance. Copies the run folder
# (adapter, metrics, compare results; ~20-70 MB) into ./artifacts/.
#   bash scripts/pull_from_gpu.sh [run-name]     (default: sft-qwen3-0.6b)
set -euo pipefail
: "${ANCORE_GPU_HOST:?set ANCORE_GPU_HOST}"; : "${ANCORE_GPU_PORT:?set ANCORE_GPU_PORT}"
RUN="${1:-sft-qwen3-0.6b}"
REMOTE_DIR="${ANCORE_REMOTE_DIR:-/workspace/forge}"
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p "$HERE/artifacts"
rsync -avz -e "ssh -p $ANCORE_GPU_PORT" --exclude trainer_state \
  "root@$ANCORE_GPU_HOST:$REMOTE_DIR/trainer/outputs/$RUN" "$HERE/artifacts/"
echo "Saved to $HERE/artifacts/$RUN"
