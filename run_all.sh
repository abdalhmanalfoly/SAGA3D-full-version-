#!/usr/bin/env bash
# SAGA 3D — one command to start the server.
#
# Usage (Git Bash):
#   bash run_all.sh
#
# The host serves the frontend, REST API and sensor WebSocket in ONE process.
# There is no separate frontend build/server and no separate sensor process.
# Press Ctrl+C to stop.
set -euo pipefail
cd "$(dirname "$0")"

# --- preflight: the project venv must already be installed (one-time setup) ----
if [ ! -x ".venv/Scripts/python.exe" ] && [ ! -x ".venv/bin/python" ]; then
  echo "[saga3d] ERROR: no virtualenv Python found in .venv" >&2
  echo "[saga3d] One-time setup:" >&2
  echo "  python -m venv .venv" >&2
  echo "  .venv/Scripts/python.exe -m pip install -r requirements.txt" >&2
  exit 1
fi

# --- preflight: MediaPipe browser assets (git-ignored, fetched once) -----------
if [ ! -f "sensor-client/vendor/mediapipe/vision_bundle.mjs" ] || \
   [ ! -f "sensor-client/vendor/models/hand_landmarker.task" ]; then
  echo "[saga3d] MediaPipe assets missing; fetching them once..."
  bash scripts/fetch_assets.sh
fi

# --- configuration hint -------------------------------------------------------
if [ ! -f ".env" ]; then
  echo "[saga3d] No .env found: starting with built-in defaults (0.0.0.0:8765, HTTP)."
  echo "[saga3d] Phone cameras need HTTPS: copy .env.example to .env and set"
  echo "[saga3d] SAGA_HOST=0.0.0.0 plus SAGA_TLS_CERT/SAGA_TLS_KEY (see docs/setup.md)."
fi

# run_host.sh sources .env, picks the venv Python, enables TLS when configured,
# and serves /client/, REST and /ws/sensor on the configured host/port.
exec bash scripts/run_host.sh
