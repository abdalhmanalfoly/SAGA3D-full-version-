#!/usr/bin/env bash
# SAGA 3D — one command to start the full runtime.
#
# Usage (Git Bash / Linux/macOS):
#   bash run_all.sh
#   bash run_all.sh --no-godot
#   bash run_all.sh --status-only
#
# Starts: host (REST + /ws/sensor + /ws/world + canonical calibration + fusion/assistant)
# and, when available, Godot 4.3 pointed at the same session.
# Sensor protocol and calibration are unchanged. Stop with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")"

# --- preflight: venv ----------------------------------------------------------
if [ -x ".venv/Scripts/python.exe" ]; then
  PY=".venv/Scripts/python.exe"
elif [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
else
  echo "[saga3d] ERROR: no virtualenv Python found in .venv" >&2
  echo "[saga3d] One-time setup:" >&2
  echo "  python -m venv .venv" >&2
  echo "  .venv/Scripts/python.exe -m pip install -r requirements.txt   # Windows" >&2
  echo "  .venv/bin/python -m pip install -r requirements.txt             # Linux/macOS" >&2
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
  echo "[saga3d] No .env found: starting with built-in defaults."
  echo "[saga3d] For phones on LAN set SAGA_HOST=0.0.0.0 in .env."
  echo "[saga3d] Phone cameras usually need HTTPS: set SAGA_TLS_CERT/SAGA_TLS_KEY (see docs/setup.md)."
fi

exec "$PY" scripts/run_all.py "$@"
