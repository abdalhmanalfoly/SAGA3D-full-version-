# Testing: what is verified and how to re-run it

All commands run from THIS repository (consolidated; no external checkout involved):

```bat
cd "D:\collega active\phases\saga-3d-phase-4"
.venv\Scripts\python -m pytest --timeout=120            :: adapter tests + host tests (503 passed)
.venv\Scripts\python -m pytest --timeout=120 tests      :: adapter + harness tests only
.venv\Scripts\python -m pytest --timeout=120 host\tests :: host tests only
```

Latest verified rerun (2026-12-06, Windows Python 3.12 venv): **495 passed, 0 failed, 0 skipped**
(`python -m pytest -q -p no:warnings --timeout=120`, 495 collected). This includes the canonical-calibration
migration tests (`host/tests/test_canonical_calibration.py`) and excludes the retired physical-calibration
workflow tests/modules. Sensor-client: **28 passed, 0 failed** (`node --test` in `sensor-client/`).

## Suite layout

| file | level | what it pins down |
|---|---|---|
| `tests/test_transform.py` | unit | the one transform: round-trip, orthonormality validation, volume checks, fingerprint stability |
| `tests/test_protocol.py` | unit | strict envelope both directions, per-type whitelists, extra fields rejected, stale sequence, binary frames, non-UTF-8, size cap |
| `tests/test_status.py` | unit | derived host states (no blind trust) STOPPED/SENSOR_WAITING/CALIBRATION/DEGRADED/ERROR transitions |
| `tests/test_bridge.py` | unit | HandSample validation, pinch evidence across views, gesture events to queues, acks, safe stops, calibrations, one-client, orphan cleanup |
| `tests/test_server_e2e.py` | e2e | a REAL uvicorn server with a real websockets client |

## e2e tests (integration with the real wire)

1. `test_end_to_end_grab_release` — full handshake + HOVER_ENTER (bridge level of the real
   gesture agent) + pinch confirm (`GRAB_REQUEST` on the wire) + Godot-side simulated ACK +
   `GRAB_CONFIRMED` (acknowledge loop at wire level). Patched knobs (documented inline):
   * `world._calibrated_sensor_count = lambda: 2` — no physical sensor/calibration exists
     in a test session; the host CORRECTLY enters CALIBRATION_REQUIRED and inhibits
     interaction otherwise (that path is covered in tests/test_status + test_bridge).
   * `manager.fusion_tick = lambda: None` — the real fusion ticker would consume the
     synthetic ObsRef entries and emit single-view fallback results that fight the test's
     own injections.
   * Synthetic poses are injected with the REAL SystemClock (`clock.now_ms()`): a canned
     timestamp looks stale by the time the agent sees it (250 ms) — that staleness
     detection is part of what makes the agent safe, so the test must honor it.
2. `test_second_world_client_rejected` — a second Godot gets `ERROR(WORLD_CLIENT_EXISTS,
   fatal)` followed by the server close.
3. `test_first_client_frame_must_be_world_hello` — a valid non-`WORLD_HELLO` first frame
   (e.g. `HEARTBEAT`) gets fatal `ERROR(HELLO_REQUIRED)` + close and is never registered as a
   client.
4. `test_stale_sequence_reported_not_fatal` — repeated `sequence_number` yields a
   NON-fatal `STALE_SEQUENCE` ERROR and the link stays usable.
5. `test_unknown_session_refused` — connecting to a nonexistent session yields a fatal
   `ERROR(UNKNOWN_SESSION)` then the close.

## What e2e does NOT cover (be honest in demos)

* No physical WebSpace camera; no real calibration flow (see the report's "not yet
  hardware-validated" section); no Godot transport test. Godot has **never been executed on
  this machine** (no engine installed), so Godot-side correctness is only statically
  inspected plus covered by the simulated protocol mirror and the `scripts/check_godot.py`
  harness. Do not cite Godot runtime results until the harness passes on a machine with Godot 4.3.
* Optimistically live things like reconnect-under-load and 30 Hz MOVE_TARGET saturation
  are unit-covered (protocol/bridge) but not driven experimentally end to end.

## Godot checks (P4-D1 harness)

`scripts/check_godot.py` is the repeatable Godot-side gate. It needs a standard (non-Mono)
Godot 4.3 executable and locates it via `--exe` / `SAGA_GODOT_EXE` / `PATH` / common dirs.

```bat
set SAGA_GODOT_EXE=C:\Tools\Godot_v4.3-stable_win64.exe
.venv\Scripts\python scripts\check_godot.py            :: project import + per-script parse
.venv\Scripts\python scripts\check_godot.py --smoke    :: + main.tscn scene smoke (DEV-P4-4)
.venv\Scripts\python scripts\check_godot.py --json     :: machine-readable report
```

Exit codes: `0` pass, `1` check failed, `2` Godot not found, `3` wrong version, `4` Mono/.NET
build, `5` launch/version failure. The harness tests (`tests/test_check_godot.py`) fake the
process runner, so they run everywhere and are part of the 499-test suite.

> **Current status: NOT RUN.** Godot is not installed on the development machine; the harness
> correctly exits `2` and prints install instructions. Earlier docs that described the Godot
> tree as "parse-clean" were not backed by an executed engine run and are superseded by this
> honest status. Install Godot 4.3 and run the command above to produce real evidence.


## Consolidated host regression (now part of THIS repository)

```bat
.venv\Scripts\python -m pytest host\tests -q
(cd sensor-client && node --test tests/*.test.mjs)    :: browser-logic tests (28)
```

The old phase repositories are no longer referenced at runtime; there is no upstream
working tree to keep byte-identical anymore. Historical references remain untouched at
`..\saga-3d phase 1|2|3`.

