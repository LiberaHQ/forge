#!/usr/bin/env bash
# Run on YOUR LAPTOP. Makes the GPU box's port 8000 appear at localhost:8000.
set -euo pipefail
: "${FORGE_GPU_HOST:?set FORGE_GPU_HOST}"; : "${FORGE_GPU_PORT:?set FORGE_GPU_PORT}"
echo "Tunnel open: http://localhost:8000  (Ctrl-C to close)"
ssh -p "$FORGE_GPU_PORT" -N -L 8000:localhost:8000 "root@$FORGE_GPU_HOST"
