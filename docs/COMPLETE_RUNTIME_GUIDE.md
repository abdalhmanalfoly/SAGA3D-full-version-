# SAGA 3D Complete Runtime Guide (One Command)

This guide starts the full SAGA 3D runtime on a Windows host and connects two physical phones as sensor clients, then (optionally) opens Godot 4.3 for live 3D interaction.

**Pipeline (actual runtime):** two sensor clients (browser/WebSocket) → host (`/ws/sensor`, REST) → canonical stereo calibration (`calibration/research_dataset_rig`) → live fusion → gesture assistant → world bridge (`/ws/world`) → Godot 4.3.

The retired physical checkerboard workflow is **not** used. The canonical calibration is the only production calibration source and is auto-loaded.

## Prerequisites

- Windows PC (host) and two Android phones on the same Wi-Fi/LAN.
- Python 3.12 + repo venv at `.venv\` with `requirements.txt` installed.
- Node is **not required** for runtime (only for sensor-client JS tests).
- MediaPipe browser assets present under `sensor-client/vendor/` (fetched once by `scripts/fetch_assets.sh`; `run_all.ps1`/`run_all.sh` checks this).
- Godot **4.3 standard** build (NOT .NET/Mono) for the 3D view. The backend runs without Godot.

## One-time setup

```powershell
cd "D:\collega active\phases\saga-3d-phase-4"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` for phone access:

```env
SAGA_HOST=0.0.0.0          # required for phones on LAN (127.0.0.1 is local-only)
SAGA_PORT=8765
# Optional but recommended for real phones (mobile browsers block camera on insecure HTTP):
# SAGA_TLS_CERT=certs/dev.crt
# SAGA_TLS_KEY=certs/dev.key
```

Generate a local dev certificate (for HTTPS/WSS camera access on phones):

```bash
bash scripts/make_dev_cert.sh <YOUR-LAN-IP>
# then set SAGA_TLS_CERT/SAGA_TLS_KEY in .env
```

Trust the printed mkcert root CA on each phone (or accept the self-signed warning; some mobile browsers still refuse camera on untrusted certs).

## One-command start

```powershell
.\run_all.ps1
```

Options:

```powershell
.\run_all.ps1 -Session demo1           # default session
.\run_all.ps1 -NoGodot                 # backend + sensor pages only
.\run_all.ps1 -StatusOnly              # print live status from APIs and exit
.\run_all.ps1 -GodotExe "C:\Tools\Godot_v4.3-stable_win64.exe"
```

Equivalent (Git Bash / cross-platform):

```bash
bash run_all.sh
bash run_all.sh --no-godot
bash run_all.sh --status-only
```

Stop with **Ctrl+C** in the launcher terminal (stops only launcher-owned processes). Or:

```powershell
.\stop_all.ps1
```

## What the launcher does

1. Resolves repo root and loads `.env` (without overriding existing env vars).
2. Verifies canonical calibration files exist (`calibration/research_dataset_rig`).
3. Detects LAN IPv4 and computes the phone sensor URL (never prints localhost for phones).
4. Detects port conflicts; reuses an already-healthy SAGA host instead of starting a duplicate.
5. Starts host: `scripts/run_host.py --host ... --port ... --session ...` (includes `/ws/sensor`, `/ws/world`, REST, static sensor client).
6. Waits for `/api/health`.
7. Verifies canonical calibration is active via `/api/calibration` (`rig_id=research_dataset_rig`, `can_triangulate=true`).
8. Verifies the session exists.
9. Locates Godot 4.3 (`SAGA_GODOT_EXE` → PATH → common locations) and launches it with `--session --host --port --ws_scheme --ws_path=/ws/world`. If missing, backend keeps running and Godot is reported as BLOCKED.
10. Prints a runtime dashboard and keeps running until Ctrl+C.

## URLs / ports (from actual config)

- Bind host: `SAGA_HOST` / `config/app.yaml` / `config/world.yaml` (default in `.env.example`: `0.0.0.0`).
- Port: `SAGA_PORT` (default `8765`).
- Sensor page (phones): `http(s)://<LAN-IP>:8765/client/`
- Operator page (PC): `http(s)://127.0.0.1:8765/client/operator.html`
- Health: `/api/health`
- Canonical calibration: `/api/calibration`
- Session: `/api/sessions/{session_id}`
- Session calibration/bindings: `/api/sessions/{session_id}/calibration`
- Stereo assistant: `/api/sessions/{session_id}/stereo-assistant`
- World status: `/api/sessions/{session_id}/world-status`
- Sensor WS: `/ws/sensor` (ws/wss)
- World WS: `/ws/world?session=<id>` (ws/wss)

## Connect two phones

1. Run `.\run_all.ps1`.
2. Confirm the dashboard shows `Host: UP`, `CALIBRATED=YES`, and a LAN sensor URL.
3. On Phone 1 (same Wi-Fi): open the printed sensor URL. Enter session code (`demo1` by default), allow camera, press Start.
4. On Phone 2: open the same URL, enter same session code, Start.
5. Confirm in dashboard / operator page:
   - both sensors `connected=true`
   - bindings show actual `sensor_id -> dataset_left/right` (auto-bind is deterministic; `left`/`right` hints in identity help)
   - assistant moves from `CALIBRATED_NO_OBSERVATIONS` to live state when hands are visible
   - `FUSION_VALID=YES` when live fused pose is valid.

Do **not** trust "connected" alone; check the actual bindings and fusion/assistant state.

## Godot live view

- Godot project: `godot/` (project.godot, main scene `scenes/main.tscn`).
- The launcher passes: `--session=<id> --host=127.0.0.1 --port=<port> --ws_scheme=ws|wss --ws_path=/ws/world`.
- In Godot, the status panel shows connection/host/gesture state. The hand marker moves only from validated poses; grab/move/release follows host interaction events.

Manual Godot run (if needed):

```powershell
$env:SAGA_GODOT_EXE="C:\Tools\Godot_v4.3-stable_win64.exe"
& $env:SAGA_GODOT_EXE --path .\godot -- --session=demo1 --host=127.0.0.1 --port=8765 --ws_scheme=ws --ws_path=/ws/world
```

## Troubleshooting

- **Port in use**: launcher reports conflict. Run `.\stop_all.ps1` or change `SAGA_PORT`.
- **Phone cannot connect**: ensure `SAGA_HOST=0.0.0.0`; confirm same Wi-Fi; use LAN IP (not localhost); check Windows Firewall for inbound TCP port (launcher reports this; it does not change firewall rules).
- **Camera blocked on phone**: use HTTPS (`SAGA_TLS_CERT/KEY`) and trust cert.
- **`CALIBRATION_REQUIRED` / no bindings**: check `/api/calibration` and `/api/sessions/{id}/calibration`; ensure canonical files exist.
- **Godot BLOCKED**: install Godot 4.3 standard and/or set `SAGA_GODOT_EXE`.
- **Godot connects but no movement**: confirm both sensors connected, bindings assigned, assistant/fusion valid; Godot only renders validated poses/events.
- **Stale launcher state**: `.\stop_all.ps1` removes `.saga_runtime/run_all.state.json` and stops owned PIDs.

## Logs / state

- Host events: `logs/host-events.jsonl`
- Launcher stdout/stderr: `logs/run_all.host.*.log`, `logs/run_all.godot.*.log`
- Launcher ownership state: `.saga_runtime/run_all.state.json` (local, git-ignored)

## Real-device acceptance (manual)

Automated tests cannot prove real phone cameras, real LAN, or real Godot interaction in this environment. Validate with two phones:
- both connect and show actual bindings;
- live fusion/assistant becomes valid with real observations;
- Godot shows live marker and grab/move/release works when prerequisites are satisfied.
