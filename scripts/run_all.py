#!/usr/bin/env python
r"""One-command SAGA 3D runtime launcher.

Starts the consolidated host (sensor WS + REST + world bridge + /ws/world), verifies
canonical calibration via live API, then (optionally) launches Godot 4.3 pointing at the
same session. It does NOT fabricate sensor/gesture data and does NOT change protocols.

Usage:
  .venv\Scripts\python.exe scripts\run_all.py [--session demo1] [--no-godot] [--status-only]
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from runtime_launcher import (  # noqa: E402
    DEFAULT_SESSION,
    check_canonical_calibration_files,
    detect_godot_exe,
    godot_version_report,
    http_json,
    lan_ipv4,
    load_dotenv,
    pid_alive,
    port_open,
    python_exe,
    read_runtime_state,
    remove_runtime_state,
    runtime_urls,
    stop_pid,
    wait_for_http_json,
    write_runtime_state,
)


def log(msg: str) -> None:
    print(f"[saga3d] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[saga3d] WARN: {msg}", flush=True)


def err(msg: str) -> None:
    print(f"[saga3d] ERROR: {msg}", file=sys.stderr, flush=True)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="SAGA 3D one-command runtime launcher")
    p.add_argument("--session", default=os.environ.get("SAGA_SESSION") or DEFAULT_SESSION,
                   help="Session id to create/use (default: demo1)")
    p.add_argument("--host", default=None, help="Bind host override (default: SAGA_HOST/config)")
    p.add_argument("--port", type=int, default=None, help="Port override (default: SAGA_PORT/config)")
    p.add_argument("--no-godot", action="store_true", help="Do not launch Godot")
    p.add_argument("--godot-exe", default=None, help="Explicit Godot executable path")
    p.add_argument("--status-only", action="store_true", help="Print live status and exit")
    p.add_argument("--tls-insecure-status", action="store_true",
                   help="When checking local HTTPS status, skip cert verification (local probe only)")
    p.add_argument("--non-interactive", action="store_true", help="Do not wait for Enter/Ctrl+C; start and exit")
    return p.parse_args()


def ensure_session_exists(urls: dict[str, str], session_id: str, tls_insecure: bool) -> tuple[bool, str]:
    status, data, e = http_json(urls["sessions"], timeout=2.0, tls_insecure=tls_insecure)
    if status == 200 and isinstance(data, dict):
        for s in data.get("sessions", []):
            if isinstance(s, dict) and s.get("session_id") == session_id:
                return True, f"session '{session_id}' exists (state={s.get('state')})"
    return False, f"session '{session_id}' not found via API ({e or status})"


def fetch_status(urls: dict[str, str], session_id: str, tls_insecure: bool) -> dict:
    out = {}
    for name, url in [
        ("health", urls["health"]),
        ("calibration", urls["calibration"]),
        ("client_config", urls["client_config"]),
        ("sessions", urls["sessions"]),
        ("session", f"{urls['local_base']}/api/sessions/{session_id}"),
        ("world_status", f"{urls['local_base']}/api/sessions/{session_id}/world-status"),
        ("assistant", f"{urls['local_base']}/api/sessions/{session_id}/stereo-assistant"),
        ("session_calibration", f"{urls['local_base']}/api/sessions/{session_id}/calibration"),
    ]:
        status, payload, err_text = http_json(url, timeout=2.0, tls_insecure=tls_insecure)
        out[name] = {"status": status, "data": payload, "error": err_text}
    return out


def print_dashboard(urls: dict[str, str], session_id: str, status: dict, godot: dict, host_proc: dict | None) -> None:
    health = (status.get("health") or {}).get("data") or {}
    cal = (status.get("calibration") or {}).get("data") or {}
    sess = (status.get("session") or {}).get("data") or {}
    world = ((status.get("world_status") or {}).get("data") or {}).get("status") or {}
    assistant = (status.get("assistant") or {}).get("data") or {}
    sensors = sess.get("sensors") or []

    print("")
    print("=" * 78)
    print("SAGA 3D RUNTIME")
    print("=" * 78)
    print(f"Host:           {'UP' if health.get('status') == 'ok' else 'DOWN/UNKNOWN'}  {urls['local_base']}")
    print(f"  health:       {urls['health']}")
    print(f"  protocol:     host={health.get('host_version')} sensor_protocol={health.get('protocol_version')}")
    if host_proc:
        print(f"  process:      pid={host_proc.get('pid')} started_by_launcher={host_proc.get('started_by_launcher')}")
    print(f"Session:        {session_id}  state={sess.get('state','?')}")
    print(f"Calibration:    rig={cal.get('rig_id')} loaded={cal.get('loaded')} cameras={cal.get('camera_ids')}")
    report = cal.get("report") or {}
    print(f"  can_triangulate={report.get('can_triangulate')} load_errors={cal.get('load_errors') or {}}")
    print("Sensor page (open on each phone, SAME Wi-Fi/LAN):")
    print(f"  {urls['sensor_page_lan']}")
    print("Operator page (this PC):")
    print(f"  {urls['operator_page_local']}")
    if urls['scheme'] == 'https':
        print("  TLS: HTTPS enabled. Phones must trust the dev certificate (see docs/setup.md / make_dev_cert.sh).")
    else:
        print("  TLS: HTTP only. Most mobile browsers BLOCK camera on plain HTTP over LAN; configure SAGA_TLS_CERT/SAGA_TLS_KEY for real phones.")
    print(f"World bridge:   ws={urls['ws_world_lan']}  world_connected={world.get('world_connected')}")
    print(f"  state={world.get('state')} detail={world.get('detail')}")
    print(f"Fusion/assist:  assistant_state={assistant.get('state')}  reason={assistant.get('reason')}")
    print(f"  last_fusion_valid={world.get('last_fusion_valid')} last_fusion_status={world.get('last_fusion_status')} gesture={world.get('gesture_state')}")
    print("Sensors:")
    if not sensors:
        print("  (none connected yet)")
    for s in sensors:
        cam = s.get('camera') or {}
        print(f"  - sensor_id={s.get('sensor_id')} state={s.get('state')} connected={s.get('connected')} "
              f"camera={cam.get('facing_mode')} size={cam.get('frame_width')}x{cam.get('frame_height')} "
              f"obs={s.get('observations_accepted')} rej={s.get('observations_rejected')} last={s.get('last_observation_at_ms')}")
    cal_sess = (status.get("session_calibration") or {}).get("data") or {}
    bindings = cal_sess.get("bindings")
    if bindings:
        print(f"Sensor bindings (actual): {bindings}")
    print("Godot:")
    print(f"  status={godot.get('status')} exe={godot.get('exe') or '-'} pid={godot.get('pid') or '-'}")
    if godot.get("message"):
        print(f"  note={godot.get('message')}")
    print("")
    print("Runtime evidence states (actual, not assumed):")
    print(f"  STARTED={'YES' if health.get('status')=='ok' else 'NO'}")
    connected = [s for s in sensors if s.get('connected')]
    print(f"  CONNECTED={'YES' if connected else 'NO'} ({len(connected)}/{len(sensors)})")
    print(f"  CALIBRATED={'YES' if report.get('can_triangulate') else 'NO'}")
    print(f"  OBSERVING={'YES' if assistant.get('state') not in (None,'WAITING_FOR_SENSORS','CALIBRATED_NO_OBSERVATIONS') else 'NO'}")
    print(f"  FUSION_VALID={'YES' if world.get('last_fusion_valid') else 'NO'}")
    print(f"  INTERACTION_READY={'YES' if world.get('last_fusion_valid') and world.get('world_connected') else 'NO'}")
    print("=" * 78)
    print("Ctrl+C stops processes started by this launcher. Logs: logs/host-events.jsonl")
    print("=" * 78)
    print("")


def resolve_runtime(args: argparse.Namespace) -> dict:
    load_dotenv(REPO_ROOT / ".env")
    # bind host/port from args > env > config defaults
    host = args.host or os.environ.get("SAGA_HOST") or "0.0.0.0"
    port = args.port or int(os.environ.get("SAGA_PORT") or "8765")
    cert = os.environ.get("SAGA_TLS_CERT")
    key = os.environ.get("SAGA_TLS_KEY")
    scheme = "https" if cert and key and Path(cert).is_file() and Path(key).is_file() else "http"
    lan = lan_ipv4()
    urls = runtime_urls(bind_host=host, port=port, scheme=scheme, lan_ip=lan)
    return {"host": host, "port": port, "scheme": scheme, "cert": cert, "key": key, "lan": lan, "urls": urls}


def start_host(args: argparse.Namespace, rt: dict) -> tuple[dict | None, dict]:
    urls = rt["urls"]
    host, port = rt["host"], rt["port"]
    # conflict detection
    if port_open("127.0.0.1", port):
        ok, payload, e = wait_for_http_json(urls["health"], timeout_s=2.0, poll_s=0.5, tls_insecure=args.tls_insecure_status)
        if ok and isinstance(payload, dict) and payload.get("status") == "ok":
            log(f"Host already running at {urls['local_base']} (reusing; not starting a duplicate).")
            return None, {"started_by_launcher": False, "pid": None, "reused": True}
        err(f"Port {port} is already in use, but {urls['health']} is not a healthy SAGA host.")
        err("Stop the conflicting process or change SAGA_PORT, then rerun.")
        return None, {"started_by_launcher": False, "pid": None, "reused": False, "conflict": True, "error": e}

    py = python_exe()
    if not py.exists():
        err(f"Python not found: {py}")
        err("Create the venv first: python -m venv .venv && .venv\\Scripts\\python.exe -m pip install -r requirements.txt")
        return None, {"started_by_launcher": False, "pid": None, "error": "python missing"}

    # Ensure runtime output dirs exist
    (REPO_ROOT / "logs").mkdir(parents=True, exist_ok=True)
    (REPO_ROOT / ".saga_runtime").mkdir(parents=True, exist_ok=True)
    stdout_path = REPO_ROOT / "logs" / "run_all.host.stdout.log"
    stderr_path = REPO_ROOT / "logs" / "run_all.host.stderr.log"
    stdout_f = open(stdout_path, "ab", buffering=0)
    stderr_f = open(stderr_path, "ab", buffering=0)

    cmd = [str(py), str(REPO_ROOT / "scripts" / "run_host.py"),
           "--host", host, "--port", str(port), "--session", args.session]
    env = os.environ.copy()
    # make TLS available to run_host.py if configured
    if rt.get("cert") and rt.get("key") and rt["scheme"] == "https":
        env.setdefault("SAGA_TLS_CERT", rt["cert"])
        env.setdefault("SAGA_TLS_KEY", rt["key"])
        cmd += ["--ssl-certfile", rt["cert"], "--ssl-keyfile", rt["key"]]
    log(f"Starting host: {' '.join(cmd)}")
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP  # allows Ctrl+C handling/termination
    proc = subprocess.Popen(cmd, cwd=str(REPO_ROOT), env=env,
                            stdout=stdout_f, stderr=stderr_f,
                            creationflags=creationflags)
    return proc, {"started_by_launcher": True, "pid": proc.pid, "reused": False,
                  "stdout_log": str(stdout_path), "stderr_log": str(stderr_path), "cmd": cmd}


def start_godot(args: argparse.Namespace, rt: dict, session_id: str) -> dict:
    if args.no_godot:
        return {"status": "SKIPPED", "exe": None, "pid": None, "message": "--no-godot"}
    exe = detect_godot_exe(args.godot_exe)
    if not exe:
        return {"status": "BLOCKED", "exe": None, "pid": None,
                "message": "GODOT 4.3 NOT FOUND. Install Godot 4.3 standard (not Mono) or set SAGA_GODOT_EXE."}
    ver = godot_version_report(exe)
    if not ver.get("ok"):
        return {"status": "BLOCKED", "exe": exe, "pid": None,
                "message": f"Godot found but not usable as standard 4.3: version={ver.get('version')} (set SAGA_GODOT_EXE to a standard Godot 4.3 binary)."}
    ws_scheme = "wss" if rt["scheme"] == "https" else "ws"
    # Godot connects to the local host instance.
    godot_host = "127.0.0.1" if rt["host"] in ("0.0.0.0", "::") else rt["host"]
    cmd = [exe, "--path", str(REPO_ROOT / "godot"), "--",
           f"--session={session_id}", f"--host={godot_host}", f"--port={rt['port']}",
           f"--ws_scheme={ws_scheme}", "--ws_path=/ws/world"]
    (REPO_ROOT / "logs").mkdir(parents=True, exist_ok=True)
    stdout_path = REPO_ROOT / "logs" / "run_all.godot.stdout.log"
    stderr_path = REPO_ROOT / "logs" / "run_all.godot.stderr.log"
    stdout_f = open(stdout_path, "ab", buffering=0)
    stderr_f = open(stderr_path, "ab", buffering=0)
    log(f"Starting Godot: {exe}")
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(cmd, cwd=str(REPO_ROOT), env=os.environ.copy(),
                            stdout=stdout_f, stderr=stderr_f, creationflags=creationflags)
    return {"status": "STARTED", "exe": exe, "pid": proc.pid, "version": ver.get("version"),
            "cmd": cmd, "stdout_log": str(stdout_path), "stderr_log": str(stderr_path),
            "message": f"launched ({ver.get('version')})"}


def main() -> int:
    args = parse_args()
    rt = resolve_runtime(args)
    urls = rt["urls"]
    tls_insecure = args.tls_insecure_status

    if args.status_only:
        status = fetch_status(urls, args.session, tls_insecure)
        state = read_runtime_state() or {}
        godot = state.get("godot", {"status": "UNKNOWN", "message": "no launcher state file"})
        host_proc = state.get("host")
        # refresh session calibration bindings into status
        print_dashboard(urls, args.session, status, godot, host_proc)
        return 0 if (status.get("health") or {}).get("status") == 200 else 1

    # Preflight: canonical calibration files (fail safely before starting host)
    cal_check = check_canonical_calibration_files(REPO_ROOT / "calibration")
    if not cal_check["ok"]:
        err("Canonical calibration is missing; refusing to start.")
        for name in cal_check["missing"]:
            err(f"  missing: {cal_check['paths'].get(name)}")
        err("Expected canonical rig: calibration/research_dataset_rig (dataset_left.json, dataset_right.json, provenance/dataset_profile.json)")
        return 2

    # Bind-host safety note for phones
    if rt["host"] in ("127.0.0.1", "localhost", "::1"):
        warn(f"Host bind is {rt['host']} (local only). Phones on LAN will NOT connect. Set SAGA_HOST=0.0.0.0 in .env for phone access.")

    existing_state = read_runtime_state()
    if existing_state:
        # avoid duplicate launcher-owned processes
        old_host = (existing_state.get("host") or {}).get("pid")
        old_godot = (existing_state.get("godot") or {}).get("pid")
        alive = [p for p in [old_host, old_godot] if isinstance(p, int) and pid_alive(p)]
        if alive:
            warn(f"Launcher state exists with live PID(s): {alive}. Use .\\stop_all.ps1 (or scripts/stop_all.py) first, or --status-only.")
            # continue only if host is healthy and we can reuse it; handled below

    host_proc, host_meta = start_host(args, rt)
    if host_meta.get("conflict"):
        return 2
    if host_meta.get("error") and not host_meta.get("reused"):
        return 2

    # Wait for health
    ok, health_payload, health_err = wait_for_http_json(urls["health"], timeout_s=25.0, poll_s=0.5, tls_insecure=tls_insecure)
    if not ok:
        err(f"Host did not become healthy at {urls['health']}: {health_err}")
        if host_proc is not None and host_proc.poll() is not None:
            err(f"Host process exited early with code {host_proc.returncode}. See logs/run_all.host.stderr.log")
        if host_proc is not None:
            stop_pid(host_proc.pid)
        return 3
    log(f"Host healthy: {health_payload}")

    # Verify canonical calibration via actual runtime API
    status, cal_payload, cal_err = http_json(urls["calibration"], timeout=3.0, tls_insecure=tls_insecure)
    if status != 200 or not isinstance(cal_payload, dict):
        err(f"Calibration API not available: {cal_err}")
        if host_proc is not None:
            stop_pid(host_proc.pid)
        return 4
    report = cal_payload.get("report") or {}
    if cal_payload.get("rig_id") != "research_dataset_rig" or not report.get("can_triangulate"):
        err("Canonical calibration is not active/valid according to runtime API.")
        err(f"  rig_id={cal_payload.get('rig_id')} can_triangulate={report.get('can_triangulate')} load_errors={cal_payload.get('load_errors')}")
        if host_proc is not None:
            stop_pid(host_proc.pid)
        return 4
    log(f"Canonical calibration active: rig={cal_payload.get('rig_id')} cameras={cal_payload.get('camera_ids')}")

    # Confirm session exists (run_host.py --session should have created it)
    found, msg = ensure_session_exists(urls, args.session, tls_insecure)
    if not found:
        # As a safe fallback, create a session via REST (will be a random id) is NOT acceptable for "same session".
        err(msg)
        err("The launcher asked run_host.py to create the named session. Check logs/run_all.host.stderr.log.")
        if host_proc is not None:
            stop_pid(host_proc.pid)
        return 5
    log(msg)

    # LAN warning
    if rt["lan"] == "127.0.0.1":
        warn("Could not detect a LAN IPv4 address; sensor URL may not be reachable from phones. Check Wi-Fi connection.")

    godot_meta = start_godot(args, rt, args.session)
    if godot_meta.get("pid"):
        # wait briefly to catch immediate crash
        time.sleep(2.0)
        # Can't access Popen object here; check pid liveness
        if not pid_alive(int(godot_meta["pid"])):
            godot_meta["status"] = "FAILED"
            godot_meta["message"] = "Godot process exited immediately. See logs/run_all.godot.stderr.log"
    if godot_meta["status"] == "BLOCKED":
        warn(godot_meta["message"])
        warn("Backend remains running; you can still connect phones and inspect APIs.")

    # Save launcher state (ownership)
    state = {
        "version": 1,
        "repo_root": str(REPO_ROOT),
        "session_id": args.session,
        "urls": urls,
        "bind_host": rt["host"],
        "port": rt["port"],
        "scheme": rt["scheme"],
        "started_at": time.time(),
        "host": host_meta,
        "godot": godot_meta,
    }
    write_runtime_state(state)

    # Print dashboard
    status = fetch_status(urls, args.session, tls_insecure)
    print_dashboard(urls, args.session, status, godot_meta, host_meta)

    if args.non_interactive:
        log("Non-interactive mode: leaving started processes running. Use .\\stop_all.ps1 to stop them.")
        return 0

    # Wait / handle Ctrl+C
    stop_requested = {"value": False}

    def _handle(_sig, _frame):
        stop_requested["value"] = True
        log("Stop requested (Ctrl+C). Shutting down launcher-owned processes...")

    signal.signal(signal.SIGINT, _handle)
    try:
        signal.signal(signal.SIGTERM, _handle)
    except Exception:
        pass

    try:
        while not stop_requested["value"]:
            # if host died unexpectedly, report
            if host_proc is not None and host_proc.poll() is not None:
                err(f"Host process exited (code {host_proc.returncode}). See logs/run_all.host.stderr.log")
                break
            if godot_meta.get("pid") and isinstance(godot_meta["pid"], int):
                if not pid_alive(godot_meta["pid"]) and godot_meta.get("status") == "STARTED":
                    godot_meta["status"] = "EXITED"
                    godot_meta["message"] = "Godot process exited. Backend still running."
                    warn("Godot exited. Backend still running; phones/API remain available.")
            time.sleep(1.0)
    finally:
        # shutdown only owned processes
        godot_pid = godot_meta.get("pid")
        host_pid = host_meta.get("pid") if host_meta.get("started_by_launcher") else None
        if isinstance(godot_pid, int) and pid_alive(godot_pid):
            ok, msg = stop_pid(godot_pid)
            log(f"Godot stop (pid={godot_pid}): {msg}")
        if isinstance(host_pid, int) and pid_alive(host_pid):
            ok, msg = stop_pid(host_pid)
            log(f"Host stop (pid={host_pid}): {msg}")
        # if we reused host, don't kill it
        if host_meta.get("reused"):
            log("Host was already running before launcher; left it running.")
        remove_runtime_state()
        log("Shutdown complete.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
