#!/usr/bin/env bash
# Run on YOUR LAPTOP. Copies trainer/ to the GPU machine over SSH.
#   export ANCORE_GPU_HOST=<ip>  ANCORE_GPU_PORT=<ssh port>   (from Vast's "Connect" box)
#   bash scripts/sync_to_gpu.sh
set -euo pipefail
: "${ANCORE_GPU_HOST:?set ANCORE_GPU_HOST}"; : "${ANCORE_GPU_PORT:?set ANCORE_GPU_PORT}"
REMOTE_DIR="${ANCORE_REMOTE_DIR:-/workspace/forge}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
ssh -p "$ANCORE_GPU_PORT" "root@$ANCORE_GPU_HOST" "mkdir -p $REMOTE_DIR"
rsync -avz -e "ssh -p $ANCORE_GPU_PORT" \
  --exclude outputs --exclude __pycache__ --exclude .venv \
  "$HERE/" "root@$ANCORE_GPU_HOST:$REMOTE_DIR/trainer/"
echo "Synced to $REMOTE_DIR/trainer"
