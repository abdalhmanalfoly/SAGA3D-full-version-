#!/usr/bin/env python3
"""SAGA 3D Phase 4 launcher: consolidated host (Phases 1-3) + world adapter + /ws/world for Godot.

Usage:
    .venv/Scripts/python scripts/run_host.py [--host HOST] [--port PORT]
                                             [--session SESSION_ID]
                                             [--skip-generate-session]

Environment (see .env.example):
    SAGA_HOST / SAGA_PORT bind address (defaults: config/app.yaml + config/world.yaml endpoint)
    SAGA_LOG_DIR        runtime log output (default: <repo>/logs)
    SAGA_CALIBRATION_DIR calibration files (default: <repo>/calibration)
    SAGA_TLS_CERT / SAGA_TLS_KEY optional TLS cert/key (enables HTTPS/WSS)

The whole implementation (sensor client, host, fusion, gesture, world adapter) lives in THIS
repository; no external repository or SAGA3_ROOT is referenced.

After startup:
    * REST   http(s)://127.0.0.1:8765/api/health, /api/sessions, ...
    * WS     ws(s)://127.0.0.1:8765/ws/sensor  (sensor protocol, unchanged)
    * WS     ws(s)://127.0.0.1:8765/ws/world   (Godot: WORLD_HELLO -> events, see docs/world_protocol.md)
Godot is started separately (see docs/setup.md); it connects as a world client per session.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description="SAGA 3D Phase 4 world host")
    parser.add_argument("--host", default=None, help="bind address (default: config/world.yaml endpoint.host)")
    parser.add_argument("--port", type=int, default=None, help="bind port (default: config/world.yaml endpoint.port)")
    parser.add_argument("--session", default="", help="create this session id at startup (^[A-Za-z0-9_-]{4,64}$), e.g. demo1")
    parser.add_argument("--skip-generate-session", action="store_true",
                        help="do NOT auto-create any session; sessions are made via POST /api/sessions")
    parser.add_argument("--ssl-certfile", default=None, help="TLS certificate file (or SAGA_TLS_CERT)")
    parser.add_argument("--ssl-keyfile", default=None, help="TLS private key file (or SAGA_TLS_KEY)")
    args = parser.parse_args()

    # REPO_ROOT makes the consolidated host package (host/) importable; adapter/ makes saga4_world importable.
    for p in (str(REPO_ROOT), str(REPO_ROOT / "adapter")):
        if p not in sys.path:
            sys.path.insert(0, p)
    from saga4_world.attach import create_phase4_app     # noqa: E402 (path set above)
    from saga4_world.config import load_world_config     # noqa: E402

    cfg = load_world_config()
    host = args.host or os.environ.get("SAGA_HOST") or cfg.endpoint.get("host", "127.0.0.1")
    port = args.port or int(os.environ.get("SAGA_PORT") or cfg.endpoint.get("port", 8765))
    ssl_certfile = args.ssl_certfile or os.environ.get("SAGA_TLS_CERT") or None
    ssl_keyfile = args.ssl_keyfile or os.environ.get("SAGA_TLS_KEY") or None
    if ssl_certfile and not Path(ssl_certfile).is_file():
        print(f"[saga4] ERROR: TLS cert not found: {ssl_certfile}", file=sys.stderr)
        return 2
    if ssl_keyfile and not Path(ssl_keyfile).is_file():
        print(f"[saga4] ERROR: TLS key not found: {ssl_keyfile}", file=sys.stderr)
        return 2
    if bool(ssl_certfile) != bool(ssl_keyfile):
        print("[saga4] ERROR: set both --ssl-certfile and --ssl-keyfile (or SAGA_TLS_CERT/SAGA_TLS_KEY)", file=sys.stderr)
        return 2

    app = create_phase4_app()

    if args.session:
        session = app.state.manager.create_session(args.session)
        print(f"[saga4] created session {session.session_id}")

    import uvicorn                                       # noqa: E402 (after env defaults are applied inside create_phase4_app)
    scheme = "https" if ssl_certfile else "http"
    ws_scheme = "wss" if ssl_certfile else "ws"
    print(f"[saga4] host+world adapter on {scheme}://{host}:{port}  (ws: /ws/sensor, /ws/world; ws_scheme={ws_scheme})")
    if not args.session and not args.skip_generate_session:
        print("[saga4] no --session given: create one with POST /api/sessions or rerun with --session <id>")
    uvicorn.run(app, host=host, port=port, log_level="info",
                ssl_certfile=ssl_certfile, ssl_keyfile=ssl_keyfile)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
