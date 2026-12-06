#!/usr/bin/env python
"""Stop SAGA 3D processes started by run_all launcher.

Only stops PIDs recorded in .saga_runtime/run_all.state.json.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from runtime_launcher import pid_alive, read_runtime_state, remove_runtime_state, stop_pid  # noqa: E402


def main() -> int:
    state = read_runtime_state()
    if not state:
        print("[saga3d] No launcher state found (.saga_runtime/run_all.state.json). Nothing to stop.")
        return 0
    stopped_any = False
    for name in ("godot", "host"):
        meta = state.get(name) or {}
        pid = meta.get("pid")
        started = meta.get("started_by_launcher", name == "godot")
        if not isinstance(pid, int):
            continue
        if name == "host" and not started:
            print(f"[saga3d] Host pid={pid} was not started by launcher; leaving it running.")
            continue
        if pid_alive(pid):
            ok, msg = stop_pid(pid)
            print(f"[saga3d] {name} pid={pid}: {msg}")
            stopped_any = True
        else:
            print(f"[saga3d] {name} pid={pid}: not running")
    remove_runtime_state()
    if not stopped_any:
        print("[saga3d] No launcher-owned running processes found. State file removed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
