"""Shared launcher/diagnostic helpers for SAGA 3D one-command runtime.

This module contains only orchestration/inspection logic (no runtime state source of
truth). Live status is always read from the running host APIs.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIR = REPO_ROOT / ".saga_runtime"
STATE_FILE = RUNTIME_DIR / "run_all.state.json"
DEFAULT_SESSION = "demo1"


def repo_root() -> Path:
    return REPO_ROOT


def load_dotenv(path: Path | None = None) -> dict[str, str]:
    """Minimal .env loader (no external dependency). Does not override existing env."""
    path = path or (REPO_ROOT / ".env")
    loaded: dict[str, str] = {}
    if not path.exists():
        return loaded
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip().strip('"').strip("'")
        if key:
            loaded[key] = value
            os.environ.setdefault(key, value)
    return loaded


def python_exe() -> Path:
    candidates = [
        REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        REPO_ROOT / ".venv" / "bin" / "python",
    ]
    for c in candidates:
        if c.exists():
            return c
    return Path(sys.executable)


def lan_ipv4() -> str:
    # UDP "connect" doesn't send packets but reveals the preferred outbound interface.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_json(url: str, timeout: float = 2.0, tls_insecure: bool = False) -> tuple[int | None, Any, str | None]:
    ctx = None
    if url.startswith("https://"):
        import ssl

        ctx = ssl.create_default_context()
        if tls_insecure:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(body), None
            except json.JSONDecodeError:
                return resp.status, body, None
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(body), str(e)
        except Exception:
            return e.code, body, str(e)
    except Exception as e:
        return None, None, str(e)


def wait_for_http_json(url: str, *, timeout_s: float, poll_s: float = 0.5, tls_insecure: bool = False) -> tuple[bool, Any, str | None]:
    deadline = time.time() + timeout_s
    last_err = None
    last_payload = None
    while time.time() < deadline:
        status, payload, err = http_json(url, timeout=min(2.0, poll_s + 0.5), tls_insecure=tls_insecure)
        last_err, last_payload = err, payload
        if status == 200:
            return True, payload, None
        time.sleep(poll_s)
    return False, last_payload, last_err


def canonical_calibration_paths(calibration_dir: Path | None = None) -> dict[str, Path]:
    cal = calibration_dir or (REPO_ROOT / "calibration")
    rig = cal / "research_dataset_rig"
    return {
        "rig_dir": rig,
        "left": rig / "dataset_left.json",
        "right": rig / "dataset_right.json",
        "provenance": rig / "provenance" / "dataset_profile.json",
    }


def check_canonical_calibration_files(calibration_dir: Path | None = None) -> dict[str, Any]:
    paths = canonical_calibration_paths(calibration_dir)
    missing = [name for name, p in paths.items() if name != "rig_dir" and not p.exists()]
    return {
        "ok": len(missing) == 0,
        "missing": missing,
        "paths": {k: str(v) for k, v in paths.items()},
    }


def detect_godot_exe(explicit: str | None = None) -> str | None:
    """Reuse the project's Godot locator logic."""
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        from check_godot import locate_godot  # type: ignore

        return locate_godot(explicit or os.environ.get("SAGA_GODOT_EXE"))
    except Exception:
        exe = explicit or os.environ.get("SAGA_GODOT_EXE")
        if exe and Path(exe).is_file():
            return exe
        return None


def godot_version_report(exe: str) -> dict[str, Any]:
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        from check_godot import classify_version, run_process  # type: ignore

        result = run_process([exe, "--version", "--headless"], timeout=30.0)
        text = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        line, code = classify_version(text)
        return {"exe": exe, "version": line, "exit_code": code, "ok": code == 0, "output": text.strip()[-400:]}
    except Exception as e:
        return {"exe": exe, "version": None, "exit_code": 5, "ok": False, "error": str(e)}


def runtime_urls(*, bind_host: str, port: int, scheme: str, lan_ip: str) -> dict[str, str]:
    host_for_local = "127.0.0.1" if bind_host in ("0.0.0.0", "::") else bind_host
    local_base = f"{scheme}://{host_for_local}:{port}"
    lan_base = f"{scheme}://{lan_ip}:{port}"
    ws_scheme = "wss" if scheme == "https" else "ws"
    return {
        "bind_host": bind_host,
        "port": str(port),
        "scheme": scheme,
        "local_base": local_base,
        "lan_base": lan_base,
        "health": f"{local_base}/api/health",
        "client_config": f"{local_base}/api/client-config",
        "calibration": f"{local_base}/api/calibration",
        "sessions": f"{local_base}/api/sessions",
        "sensor_page_local": f"{local_base}/client/",
        "sensor_page_lan": f"{lan_base}/client/",
        "operator_page_local": f"{local_base}/client/operator.html",
        "ws_sensor_local": f"{ws_scheme}://{host_for_local}:{port}/ws/sensor",
        "ws_world_local": f"{ws_scheme}://{host_for_local}:{port}/ws/world",
        "ws_sensor_lan": f"{ws_scheme}://{lan_ip}:{port}/ws/sensor",
        "ws_world_lan": f"{ws_scheme}://{lan_ip}:{port}/ws/world",
    }


def read_runtime_state() -> dict[str, Any] | None:
    if not STATE_FILE.exists():
        return None
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_runtime_state(state: dict[str, Any]) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def remove_runtime_state() -> None:
    try:
        if STATE_FILE.exists():
            STATE_FILE.unlink()
    except Exception:
        pass


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # ctypes check avoids noisy tasklist and works without extra deps.
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
        if handle:
            kernel.CloseHandle(handle)
            return True
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop_pid(pid: int, *, force: bool = False) -> tuple[bool, str]:
    if not pid_alive(pid):
        return False, "not running"
    try:
        if os.name == "nt":
            cmd = ["taskkill", "/PID", str(pid), "/T"]
            if force:
                cmd.append("/F")
            r = subprocess.run(cmd, capture_output=True, text=True)
            ok = r.returncode == 0
            msg = (r.stdout or r.stderr or "").strip()
            # Tree may require force; retry once forcefully if graceful stop failed.
            if not ok and not force:
                cmd_f = ["taskkill", "/PID", str(pid), "/T", "/F"]
                r2 = subprocess.run(cmd_f, capture_output=True, text=True)
                ok2 = r2.returncode == 0
                msg2 = (r2.stdout or r2.stderr or "").strip()
                return ok2, msg2 or msg or ("stopped" if ok2 else "taskkill failed")
            return ok, msg or ("stopped" if ok else "taskkill failed")
        else:
            import signal

            os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
            return True, "signaled"
    except Exception as e:
        return False, str(e)


def summarize_status(session: dict[str, Any] | None, world: dict[str, Any] | None,
                     calibration: dict[str, Any] | None, assistant: dict[str, Any] | None) -> dict[str, str]:
    states: dict[str, str] = {}
    states["STARTED"] = "YES" if session is not None else "NO"
    sensors = (session or {}).get("sensors", []) if isinstance(session, dict) else []
    connected = [s for s in sensors if isinstance(s, dict) and s.get("connected")]
    states["CONNECTED"] = f"YES ({len(connected)}/{len(sensors)})" if sensors else "NO (0/0)"
    cal_report = ((calibration or {}).get("report") or {}) if isinstance(calibration, dict) else {}
    states["CALIBRATED"] = "YES" if cal_report.get("can_triangulate") else "NO"
    assistant_state = (assistant or {}).get("state") if isinstance(assistant, dict) else None
    world_body = ((world or {}).get("status") or {}) if isinstance(world, dict) else {}
    fusion_valid = bool(world_body.get("last_fusion_valid")) or assistant_state == "READY_FOR_GREEN"
    states["OBSERVING"] = "YES" if connected and assistant_state not in (None, "WAITING_FOR_SENSORS") else "NO"
    states["FUSION_VALID"] = "YES" if fusion_valid else "NO"
    states["INTERACTION_READY"] = "YES" if fusion_valid and bool(world_body.get("world_connected")) else "NO"
    return states
