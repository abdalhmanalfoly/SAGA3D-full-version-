# Runtime Launcher Implementation Report

## Status

- **IMPLEMENTED** — one-command launcher (`run_all.ps1` / `run_all.sh` / `scripts/run_all.py`) + stop command (`stop_all.ps1` / `scripts/stop_all.py`) + shared helper (`scripts/runtime_launcher.py`).
- **AUTOMATED TEST PASSED** — new launcher unit tests pass (6 passed). Existing full Python + JS suites pass (see below).
- **RUNTIME VERIFIED (local backend, no real phones/Godot)** — launcher started the real host on a test port, waited for health, verified canonical calibration via `/api/calibration`, created session `demo1`, printed LAN sensor URL, and `--status-only` reflected live API state. Godot was correctly reported as blocked when not installed.
- **MANUAL TEST REQUIRED** — two real Android phones over LAN, real camera permission/HTTPS trust, real sensor binding with physical devices, real Godot 4.3 runtime interaction (grab/move/release).
- **BLOCKED (environment)** — Godot 4.3 executable not installed on this machine (`scripts/check_godot.py`/locator returns none). Real phones not available.

## Files created/modified

Created:
- `run_all.ps1` — Windows one-command launcher (calls venv Python `scripts/run_all.py`).
- `stop_all.ps1` — stops launcher-owned processes only.
- `scripts/run_all.py` — main launcher/orchestrator (preflight, health wait, calibration verify, Godot launch, dashboard, Ctrl+C shutdown).
- `scripts/stop_all.py` — stops PIDs from `.saga_runtime/run_all.state.json` (launcher-owned only).
- `scripts/runtime_launcher.py` — shared helpers (dotenv load, LAN IP, URL building, canonical calibration file check, Godot detection/version via `scripts/check_godot.py`, HTTP JSON polling, runtime state read/write, PID liveness/stop).
- `tests/test_runtime_launcher.py` — focused unit tests for launcher helper logic.
- `docs/COMPLETE_RUNTIME_GUIDE.md` — operator guide.
- `docs/RUNTIME_LAUNCHER_IMPLEMENTATION_REPORT.md` — this report.

Modified:
- `run_all.sh` — preserved but upgraded to delegate to `scripts/run_all.py` (keeps asset/venv preflight; now starts full runtime including Godot attempt) instead of only running `scripts/run_host.sh`.
- `scripts/run_host.py` — added `--ssl-certfile/--ssl-keyfile` (and SAGA_TLS_CERT/KEY env fallback) and SAGA_HOST/SAGA_PORT env fallback; prints ws scheme. (Fixes real LAN/HTTPS startup gap; keeps existing args/behavior.)
- `godot/scripts/world_client.gd` — added exported `ws_scheme` and CLI args `--host/--port/--ws_scheme/--ws_path` so launcher can point Godot at the running host without editing project files. URL builder now uses configured scheme (`ws`/`wss`).
- `.gitignore` — ignores `.saga_runtime/` and `logs/run_all.*.log`.

Not changed (by design): sensor WebSocket protocol/schemas, world protocol message types, canonical calibration artifacts/values, Phase 1–3 logic, physical checkerboard workflow (remains removed).

## Startup command(s)

Primary (Windows):
```powershell
.\run_all.ps1
```

Options:
```powershell
.\run_all.ps1 -Session demo1
.\run_all.ps1 -NoGodot
.\run_all.ps1 -StatusOnly
.\run_all.ps1 -GodotExe "C:\Tools\Godot_v4.3-stable_win64.exe"
.\stop_all.ps1
```

Cross-platform/Git Bash:
```bash
bash run_all.sh
bash run_all.sh --no-godot
bash run_all.sh --status-only
```

Direct Python:
```powershell
.\.venv\Scripts\python.exe scripts\run_all.py --session demo1
.\.venv\Scripts\python.exe scripts\run_all.py --status-only
.\.venv\Scripts\python.exe scripts\stop_all.py
```

## URLs / ports (actual implementation)

From config/defaults in this repo (`config/app.yaml`, `config/world.yaml`, `.env`):
- Host bind: `SAGA_HOST` (default 0.0.0.0 in config; local `.env` currently sets `0.0.0.0`) 
- Port: `SAGA_PORT` (default 8765)
- Sensor page (LAN, for phones): `http(s)://<LAN-IP>:8765/client/` (launcher prints detected LAN IP; this machine detected `192.168.8.114`)
- Operator page (local PC): `http(s)://127.0.0.1:8765/client/operator.html`
- Health: `http(s)://127.0.0.1:8765/api/health`
- Calibration (canonical): `http(s)://127.0.0.1:8765/api/calibration`
- Sessions: `http(s)://127.0.0.1:8765/api/sessions`
- Session calibration/bindings: `/api/sessions/{id}/calibration`
- Stereo assistant: `/api/sessions/{id}/stereo-assistant`
- World status: `/api/sessions/{id}/world-status`
- WS sensor: `ws(s)://<host>:8765/ws/sensor`
- WS world: `ws(s)://<host>:8765/ws/world?session=<id>`

TLS: enabled only when both `SAGA_TLS_CERT` and `SAGA_TLS_KEY` exist; launcher selects `https/wss` accordingly.

## Component startup order

1. Preflight (repo root, `.env`, canonical calibration files, venv python, LAN IP, port conflict check).
2. Start host process (`scripts/run_host.py`) — this is the single backend process containing sensor WS, REST, static client, calibration load, fusion/assistant, world bridge and `/ws/world` (wired by `adapter/saga4_world/attach.py`).
3. Poll `/api/health` until ready.
4. Verify canonical calibration via `/api/calibration` (runtime evidence).
5. Verify named session exists.
6. Launch Godot 4.3 (if found and not `--no-godot`) with explicit session/ws args.
7. Print dashboard; monitor; on Ctrl+C stop launcher-owned Godot then host.

## Tests executed (actual results)

- `.\.venv\Scripts\python.exe -m py_compile scripts/run_all.py scripts/stop_all.py scripts/runtime_launcher.py scripts/run_host.py` — **PASS**.
- `.\.venv\Scripts\python.exe -m pytest -q tests/test_runtime_launcher.py -p no:warnings` — **6 passed**.
- `.\.venv\Scripts\python.exe -m pytest -q -p no:warnings` (full Python suite) — **501 passed, 0 failed, 0 skipped** (74.85s).
- `node --test` in `sensor-client/` — **28 passed, 0 failed**.

## Runtime verification (actual)

Executed locally (no phones, no Godot):
- `.\.venv\Scripts\python.exe scripts/run_all.py --session demo1 --port 8766 --no-godot --non-interactive --host 127.0.0.1` 
  - Host started and became healthy (`/api/health` OK).
  - Canonical calibration confirmed by API: `rig_id=research_dataset_rig`, cameras `[dataset_left,dataset_right]`, `can_triangulate=true`.
  - Session `demo1` existed/active.
  - Dashboard printed LAN sensor URL `https://192.168.8.114:8766/client/` (TLS on because local `.env` has cert/key).
  - Godot marked `SKIPPED` due to `--no-godot`.
- API evidence captured while running: `/api/calibration` loaded=2, `/api/sessions/demo1/calibration` has both cameras on disk/bindings empty before sensors, `/api/sessions/demo1/stereo-assistant` state `CALIBRATED_NO_OBSERVATIONS` (not NOT_CALIBRATED), `/api/sessions/demo1/world-status` reported `CALIBRATION_REQUIRED` detail "no valid compatible calibration..." before sensors (no fabricated ready state).
- `.\.venv\Scripts\python.exe scripts/run_all.py --status-only --session demo1 --port 8765 --tls-insecure-status` printed DOWN/UNKNOWN when no host running (expected).
- Stop command verified; also fixed `stop_pid` to retry with `/T /F` on Windows when graceful taskkill fails.

## Godot availability / launch result

- **BLOCKED — GODOT 4.3 NOT FOUND** on this machine. `detect_godot_exe()`/`scripts/check_godot.py` locator returned no executable. Launcher behavior is to report this clearly and keep backend running.
- Godot project path is `godot/project.godot` (Godot 4.3, main scene `res://scenes/main.tscn`). World client script updated to accept launcher CLI args (`--session/--host/--port/--ws_scheme/--ws_path`) and to use `ws` or `wss`.

## Blocked / not tested

- Real Android phone connection (two devices) — **MANUAL TEST REQUIRED / NOT TESTED**.
- Real camera permission / mobile browser HTTPS trust on phones — **MANUAL TEST REQUIRED**.
- Real sensor-to-camera binding with physical phones — **MANUAL TEST REQUIRED** (API/binding mechanism exists and is covered by automated tests; not exercised on phones here).
- Real Godot 4.3 launch and live grab/move/release interaction — **BLOCKED/MANUAL** (Godot not installed here).
- Windows Firewall inbound rule for port 8765 — **NOT MODIFIED** (launcher warns; no automatic firewall changes).

## Remaining manual acceptance steps

1. Install Godot 4.3 standard (not Mono) and set `SAG
