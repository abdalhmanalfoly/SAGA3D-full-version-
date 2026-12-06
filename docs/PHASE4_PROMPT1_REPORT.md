# Phase 4 / Prompt 1 — Godot Setup & Compatibility Report

**Date:** 2026-12-05
**Repo:** `D:\collega active\phases\saga-3d-phase-4` (branch `main`, base commit `de3c476`)
**Stage:** Phase 4, Prompt 1 only (setup, compatibility, P4-D1 harness, optional DEV-P4-4 smoke).
**Status:** Code-level work complete. **Godot runtime validation is NOT RUN** — Godot 4.3 is
not installed on this machine. No engine execution result is claimed anywhere in this report.

---

## 1. Objective and scope

Complete Phase 4 / Prompt 1 without changing Phases 1–3 or the Phase 4 runtime architecture:

1. Inspect the existing Godot 4.3 project (scripts, scene, resources, project config) and the
   bridge integration it talks to.
2. Verify compatibility with the **standard Godot 4.3 build** (NOT .NET/Mono).
3. Implement the optional headless validation harness **P4-D1** (`scripts/check_godot.py`):
   locate Godot via `SAGA_GODOT_EXE`, report the version, run the headless project check,
   return a meaningful exit code.
4. Fix only confirmed import / parsing / configuration / compatibility defects.
5. Add the optional scene smoke test **DEV-P4-4** if it can be done without changing runtime
   behaviour.
6. Preserve every existing regression test.

Explicitly out of scope and untouched: Godot architecture, Phase 1 WebSocket protocol, Phase 2
calibration, Phase 3 gesture logic/event contracts, bridge protocol/queues/ack discipline, and
the transform module.

---

## 2. Files inspected

| Area | Files |
|---|---|
| Godot project | `godot/project.godot`, `godot/scenes/main.tscn` |
| Godot runtime scripts | `godot/scripts/world_client.gd`, `main.gd`, `hand_marker.gd`, `grabbable_cube.gd`, `status_ui.gd` |
| Wire contract | `adapter/saga4_world/protocol.py`, `server.py`, `bridge.py`, `attach.py` |
| Config | `config/world.yaml` |
| Docs | `docs/world_protocol.md`, `docs/setup.md`, `docs/testing.md`, `docs/PHASE4_DEVELOPMENT_CHECKLIST.md`, `docs/PHASE4_COMPLETION_AUDIT.md`, `PHASE4_IMPLEMENTATION_REPORT.md`, `docs/PHASE3_DEVELOPER_GUIDE.md` |
| Tests / tooling | `tests/conftest.py`, `tests/test_bridge.py`, `tests/test_protocol.py`, `tests/test_server_e2e.py`, `scripts/phase3_readiness.py`, `.gitignore` |

Environment check confirmed Godot is absent: `SAGA_GODOT_EXE` unset, `godot` not on `PATH`,
and no executable in `Program Files`, `LOCALAPPDATA\Programs`, `Downloads`, or `C:\Godot`.

---

## 3. Godot compatibility findings

* `godot/project.godot` uses `config_version=5` and
  `config/features=PackedStringArray("4.3", "Forward Plus")` — a normal **Godot 4.3** project.
* All five runtime scripts are **GDScript 2** (`class_name`, typed signals, `@export`,
  `Time.get_unix_time_from_system`, `WebSocketPeer` 4.x API). There are no C# sources, no
  `.csproj`/`.sln`, and no `[dotnet]` project section. **Standard 4.3 is the correct target;
  the Mono/.NET build is neither needed nor desired.**
* The CLI usage in the repo is correct for 4.3: `--headless`, `--import`, and
  `--check-only --script <file>` (in 4.3, `--check-only` is a modifier for `--script`).
* `.gitignore` excludes `.godot/` and `*.import`, so the import cache is intentionally not
  committed; a first headless `--import` is required after checkout. This is expected, not a
  defect.
* `world_client.gd` previously contained **two confirmed protocol/lifecycle defects** (fixed in
  §4). Everything else in the Godot tree is internally consistent with `docs/world_protocol.md`
  and `adapter/saga4_world/protocol.py`.
* Because Godot is not installed, the version / import / parse / smoke checks could not be
  executed. These are recorded as **NOT RUN**, not as passing.

---

## 4. Defects fixed (confirmed by code inspection)

Scope: only the Godot client, and only behavioural fixes required for the documented protocol.
No router, transform, queue, ack-discipline, or Phase 1–3 logic was touched.

### 4.1 The client never started the `WORLD_HELLO` handshake (critical)

In `godot/scripts/world_client.gd`, the poll loop entered `STATE_OPEN` but never advanced the
connection: `_open` stayed `false`, the regime never became `CONNECTED`, and `send_hello()`
was never called. The host requires `WORLD_HELLO` within its hello timeout (`server.py`,
5 s), so a real session could never reach `WORLD_READY`.

**Fix:** on the first `STATE_OPEN` frame, set `_open = true`, stamp the heartbeat clock, emit
the `CONNECTED` regime, then call `send_hello()` once. Subsequent frames just poll and
heartbeat as before.

### 4.2 `WORLD_STOP` was treated as an unknown message type

`WORLD_STOP` is a documented host→Godot control message (`protocol.py`, emitted by
`bridge.on_session_stop`), but `_handle_frame` matched only `WORLD_READY`, `POSE_UPDATE`,
`INTERACTION_EVENT`, `HOST_STATUS`, `HEARTBEAT_ACK`, and `ERROR`. A real `WORLD_STOP` fell into
`_:` and was rejected as `UNSUPPORTED_MESSAGE_TYPE`, with no stop and no link teardown.

**Fix:** handle `WORLD_STOP` on the control stream (sequence-checked), emit
`host_state_changed("STOPPED", reason, msg)`, and call `set_regime_idle(...)`, which moves to
`CLOSED`, emits `connected_changed(false, …)` (so `main.gd` releases any held object and the UI
shows the stop), and closes the peer — preventing a retry storm against a dead session.

### 4.3 A fatal `ERROR` did not close the peer

On a fatal error the client set the regime to `CLOSED` but left the socket open.

**Fix:** call `_peer.close()` when a fatal error is not retried. This is a small, confirmed
cleanup consistent with the documented fatal-close discipline.

Changes to `godot/scripts/world_client.gd` are **+17 lines, 0 removed** (the existing logic is
preserved).

---

## 5. New tooling

### 5.1 `scripts/check_godot.py` (P4-D1)

A thin, honest harness around the standard Godot 4.3 CLI. It never invents a result.

* **Resolution order:** `--exe` → `SAGA_GODOT_EXE` → `PATH` (`godot`/`godot4`/`Godot`) →
  common install directories. On Windows it prefers a `*_console.exe` sibling when present so
  redirected output is captured.
* **Version / build gate:** runs `--version`, reports the version line, and refuses non-4.3
  versions and Mono/.NET builds by default. `--allow-version-mismatch` and `--allow-mono` are
  explicit operator overrides.
* **Checks:** headless project `--import`, then `--check-only --script` for each of the five
  runtime scripts, and optionally the scene smoke test. A check fails on non-zero exit,
  timeout, launch error, or a fatal marker (`Parse Error`, `SCRIPT ERROR`, etc.).
* **Output:** human-readable by default; `--json` emits a structured report
  (`godot_exe`, `project`, `version`, `version_ok`, `mono`, `checks[]`, `ok`, `exit_code`).
* **Exit codes:** `0` pass, `1` check failed, `2` Godot not found, `3` unsupported version,
  `4` Mono/.NET build, `5` launch/version failure.
* **Missing Godot:** prints exact install instructions (archive URL, `SAGA_GODOT_EXE` for
  PowerShell/cmd/bash, re-run command) and exits `2`.

### 5.2 `godot/tests/scene_smoke.gd` (DEV-P4-4)

A `SceneTree` script that loads and instantiates `res://scenes/main.tscn` **without adding it
to the tree**, so `main.gd._ready()` never runs and `world_client` never opens a socket. It
asserts: the scene loads and instantiates; `WorldClient`, `HandMarker`, `GrabbableCube`,
`StatusUI` exist; the documented `WorldClient` defaults (`host=127.0.0.1`, `port=8765`,
`ws_path=/ws/world`) and key methods/signals exist; the cube, marker, and UI expose their
expected API. Exit `0` = pass, `1` = failure (with `push_error` details). No runtime behaviour
of the game is altered.

### 5.3 `tests/test_check_godot.py`

21 tests that exercise the harness **without Godot**, using a fake process runner. They pin
version parsing/classification (standard, wrong version, Mono, undetectable), executable
resolution precedence, command construction, orchestration (pass, import failure, parse
failure, fatal output with zero exit, Mono refusal/override, version refusal, launch error,
smoke opt-in), and the CLI/JSON contract including the missing-Godot path. These run in the
normal suite and are part of the 497 total.

---

## 6. Tests and exact results

Run on Windows, Python 3.12 venv, 2026-12-05.

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q -o addopts="" --timeout=120` | **497 passed**, 0 failed, 1 non-fatal warning (Starlette/httpx deprecation), 56.34 s |
| `.venv\Scripts\python.exe -m pytest tests/test_check_godot.py -q -o addopts="" --timeout=60` | **21 passed**, 0.89 s |
| `node --test sensor-client/tests/*.test.mjs` | **28 passed**, 0 failed, 0 skipped |
| `.venv\Scripts\python.exe scripts/check_godot.py` | exit **2** (Godot not found) + install instructions — expected |
| `.venv\Scripts\python.exe scripts/check_godot.py --json` | exit **2**, `{"godot_exe": null, "ok": false, "exit_code": 2}` — expected |

Collection split: `tests/` = **91** (70 pre-existing adapter tests + 21 new harness tests);
`host/tests/` = **406**; total **497**. All pre-existing adapter and host tests still pass.

**Godot engine checks — NOT RUN:**

| Check | Status |
|---|---|
| `godot --version` / build classification | NOT RUN (no executable) |
| `--headless --path godot --import` | NOT RUN |
| `--check-only --script` per script | NOT RUN |
| `--script tests/scene_smoke.gd` (scene smoke) | NOT RUN |

No Godot result in this report is fabricated; the only Godot-related executed result is the
harness's honest "not found" exit code above.

---

## 7. Remaining blockers

1. **Godot 4.3 is not installed** on this machine, so the Phase 4 gate item P4-H1 (install) and
   all executed engine evidence remain open. The harness is ready but blocked on the binary.
2. The `world_client.gd` handshake / `WORLD_STOP` / fatal-close fixes are **statically verified
   only** — they parse by inspection and match the protocol, but have not run in a real engine.
3. Physical WebSpace camera / real calibration validation remains out of scope for this prompt
   (unchanged from the Phase 2/3 handover).
4. Existing docs (`PHASE4_IMPLEMENTATION_REPORT.md`, older audit text) claiming the Godot tree
   was "parse-clean" were not backed by an executed run; `docs/testing.md` now states the honest
   NOT RUN status. The historical report was left untouched as a historical artifact.

---

## 8. Exact next commands

### 8.1 Install standard Godot 4.3 (not Mono)

Download the **standard** 4.3-stable editor from:
`https://godotengine.org/download/archive/4.3-stable/`
(e.g. `Godot_v4.3-stable_win64.exe` on Windows). Do **not** use the `_mono` variant.

Then, from the repository root:

**PowerShell**
```powershell
$env:SAGA_GODOT_EXE = 'C:\Tools\Godot_v4.3-stable_win64.exe'
.venv\Scripts\python scripts\check_godot.py --smoke
```

**cmd.exe**
```bat
set SAGA_GODOT_EXE=C:\Tools\Godot_v4.3-stable_win64.exe
.venv\Scripts\python scripts\check_godot.py --smoke
```

**Linux/macOS**
```bash
export SAGA_GODOT_EXE=/path/to/Godot_v4.3-stable_linux.x86_64
.venv/bin/python scripts/check_godot.py --smoke
```

Expected on success: version line ~`4.3.stable.official.<hash>`, all import/parse checks `ok`,
`scene_smoke.gd` prints `SCENE_SMOKE_PASS`, and the harness exits `0`.

### 8.2 Manual equivalent (if you want raw engine output)

```bat
"%SAGA_GODOT_EXE%" --version
"%SAGA_GODOT_EXE%" --headless --path godot --import
"%SAGA_GODOT_EXE%" --headless --path godot --check-only --script godot\scripts\world_client.gd
"%SAGA_GODOT_EXE%" --headless --path godot --check-only --script godot\scripts\main.gd
"%SAGA_GODOT_EXE%" --headless --path godot --check-only --script godot\scripts\hand_marker.gd
"%SAGA_GODOT_EXE%" --headless --path godot --check-only --script godot\scripts\grabbable_cube.gd
"%SAGA_GODOT_EXE%" --headless --path godot --check-only --script godot\scripts\status_ui.gd
"%SAGA_GODOT_EXE%" --headless --path godot --script godot\tests\scene_smoke.gd
```

### 8.3 Then run the live scene (requires the host)

```bat
.venv\Scripts\python scripts\run_host.py --session demo1
```

In another terminal:

```bat
cd godot
"%SAGA_GODOT_EXE%" --path . -- --session=demo1
```

### 8.4 Re-run the regressions

```bat
.venv\Scripts\python -m pytest -q -o addopts="" --timeout=120
node --test sensor-client/tests/*.test.mjs
```

---

## 9. Constraint compliance

* No changes to the Phase 1 WebSocket protocol, Phase 2 calibration, or Phase 3 gesture logic /
  event contracts.
* No changes to `adapter/` bridge protocol, queues, ack discipline, or `transform.py`.
* The only runtime-file change is the minimal `godot/scripts/world_client.gd` fix set in §4.
* All pre-existing tests pass (497 Python total, 28 JavaScript).
* The Godot architecture, scene layout, and public signal/method surface are unchanged.

---

## 10. Changed / created files

| File | Change |
|---|---|
| `scripts/check_godot.py` | **new** — P4-D1 headless validation harness |
| `godot/tests/scene_smoke.gd` | **new** — DEV-P4-4 scene smoke test |
| `tests/test_check_godot.py` | **new** — 21 harness unit tests |
| `godot/scripts/world_client.gd` | **+17 lines** — hello trigger, `WORLD_STOP`, fatal close |
| `docs/setup.md` | harness section, standard-build prerequisite, handshake/stop note |
| `docs/testing.md` | correct test counts, harness usage/exit codes, honest Godot NOT RUN status |
| `docs/PHASE4_PROMPT1_REPORT.md` | **new** — this report |

**STOP:** this completes Phase 4 / Prompt 1. Full integration and hardware/Godot operational
validation are intentionally not started.
