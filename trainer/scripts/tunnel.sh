#!/usr/bin/env bash
# Run on YOUR LAPTOP. Makes the GPU box's port 8000 appear at localhost:8000.
set -euo pipefail
: "${ANCORE_GPU_HOST:?set ANCORE_GPU_HOST}"; : "${ANCORE_GPU_PORT:?set ANCORE_GPU_PORT}"
echo "Tunnel open: http://localhost:8000  (Ctrl-C to close)"
ssh -p "$ANCORE_GPU_PORT" -N -L 8000:localhost:8000 "root@$ANCORE_GPU_HOST"
