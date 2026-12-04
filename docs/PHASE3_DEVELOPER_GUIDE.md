# Phase 3 Developer Guide (Updated Markdown Reference)

**Status:** Phase 3 software implementation is complete in this repository. **Real-camera / human / Godot operational validation is NOT RUN.**  
**Updated:** 2026-12-04 (based on actual repository state and rerun tests).  
**Sources:** original `PHASE3_DEVELOPER_GUIDE.dev.pdf` (not editable in this environment), extracted guide text, current code/tests/docs.

## 1. Scope

Phase 3 hardens the gesture + coordination layer between Phase 2 fused tracking and the Phase 4 Godot/world adapter:
- deterministic gesture FSM (`IDLE -> HOVER -> GRABBED -> RELEASED -> IDLE`)
- pinch detection with hysteresis and confirmation
- bounded, safe tracking-loss handling
- dedup/ack-disciplined interaction events (protocol v1.0)
- multi-sensor coordination (selection/lease/adaptation/audit)
- P3-D1 gesture evidence/log aggregation
- P3-D2 runtime gesture threshold tuning API (safe fields only)

## 2. Verified implementation (current repo)

### Gesture / events
- `host/app/gesture/agent.py`: FSM, event emission, ack handling, safe cancellation, evidence logging, runtime reconfigure.
- `host/app/gesture/pinch.py`: scale-aware pinch ratio, hysteresis/confirm windows, reconfigure.
- `host/app/gesture/config.py`: validated config, `as_dict()`, `with_overrides()`, `TUNABLE_FIELDS`, `CONTRACT_FIELDS`.
- `host/app/gesture/events.py`: `INTERACTION_EVENT` v1.0, dedup IDs.

### Coordination
- `host/app/coordination/*`: scoring/selection/leases/adaptation/audit/simulation.
- `scripts/demo_coordination.py`: synthetic scenarios with assertions (non-zero exit on failure).

### World adapter / runtime control
- `adapter/saga4_world/bridge.py`: per-session bridge, event sequencing fix, runtime gesture config snapshot/apply/reset, world status.
- `adapter/saga4_world/attach.py`: `/ws/world` + REST endpoints for world status and gesture config.
- `adapter/saga4_world/protocol.py`: v1.0 protocol validation/builders.

### Tooling
- `scripts/gesture_stats.py`: P3-D1 evidence aggregation and threshold suggestions.
- `scripts/phase3_readiness.py`: offline software readiness check (synthetic only).
- `docs/phase3/OPERATIONAL_VALIDATION_PACK.md`: P3-1..P3-12 human/hardware validation procedure.

## 3. P3-D1: Gesture evidence and statistics

`GestureAgent` emits `GESTURE_EVIDENCE` audit records (numbers/IDs/reason codes only; no image payloads) for:
- `HOVER_ENTER` (distance/confidence/reach)
- `HOVER_EXIT` (reason/distance)
- `GRAB_CONFIRM` (measured confirm ms, smoothed ratio, config)
- `RELEASE` (held duration, ratio)
- `GRAB_REJECTED` (reason)
- `CANCEL` (reason/prior state/loss gap/held duration)
- `TRACKING_LOSS` (loss gap/state)

`scripts/gesture_stats.py`:
- scans `host-events.jsonl` (+ rotations), session jsonl logs, and optional demo logs
- supports `--log-dir`, `--session`, `--json`, `--include-demo`, `--require-evidence`, `--config`
- exits `2` when `--require-evidence` is set but no `GESTURE_EVIDENCE` records are found
- reports observed metrics/suggestions; **does not fabricate real-hand tuning evidence**

## 4. P3-D2: Runtime gesture configuration

Runtime config is per-session and validated.
- GET `/api/sessions/{session_id}/gesture-config` returns snapshot (`session_id`, `revision`, `source`, `config`, `tunable_fields`, `contract_fields`, `session_active`).
- POST `/api/sessions/{session_id}/gesture-config` body: `{"overrides": {...}}`.
- POST `/api/sessions/{session_id}/gesture-config/reset` restores startup config.
- GET `/api/sessions/{session_id}/world-status` exposes gesture/world status for operator UI.

Safety/validation rules:
- unknown fields rejected
- invalid bounds/hysteresis rejected
- contract/handshake fields are immutable at runtime (`require_adapter_ack`, ack/release-ack contract fields, etc.)
- stopped sessions cannot be reconfigured
- apply/reset only at safe call boundaries; FSM state is not half-mutated

## 5. P0 fix: event sequencing (Godot-facing)

**Issue:** discrete interaction events were observed to carry sequence `0` / be rejected by Godot stale-seq guard (`seq <= _seq_event`), dropping real events.

**Fix (present):**
- `WorldConnection.enqueue_event()` assigns `sequence_number = self._next("event")`.
- MOVE_TARGET uses the same per-connection event sequence (`_next("event")`).
- Pose and event streams remain independent; event sequence is monotonic per connection.

**Regression tests:** `tests/test_bridge.py`
- `test_discrete_events_carry_monotonic_per_connection_sequence`
- `test_event_sequence_is_independent_of_the_pose_stream`
- `test_move_target_continues_the_same_event_sequence`

## 6. Operator observability

`sensor-client/operator.html` + `sensor-client/src/operator.js` provide:
- session/sensor/fusion/calibration status
- Phase 3 gesture panel (state, world connected, last fusion status, config revision/source)
- runtime tuning inputs (confirm/reach) and reset

This is an operator/debug surface. It does not constitute real-camera validation.

## 7. Actual automated test results (rerun 2026-12-04)

Environment: Windows, local Python 3.12 venv recreated in-repo; dependencies installed from pinned project requirements/lock-compatible set.

- Python: `.\.venv\Scripts\python.exe -m pytest --timeout=120 -q`  
  **Result:** `468 passed, 8 skipped, 0 failed` (476 collected)
- Node: `cd sensor-client && node --test tests/*.test.mjs`  
  **Result:** `28 passed, 0 failed`
- Readiness: `.\.venv\Scripts\python.exe scripts/phase3_readiness.py --json`  
  **Result:** `software_ready: true`
- Demo (synthetic, asserted): `.\.venv\Scripts\python.exe scripts/demo_coordination.py`  
  **Result:** PASS

Skipped tests (expected): 8 total in `host/tests/test_dataset_offline.py` and `host/tests/test_physical_calibration_workflow.py` when offline dataset assets are absent.

## 8. D3 / InteractionObject / Godot boundary

- The gesture runtime selects declared `InteractionObject`s (`object_id`, position, grabbable). Godot declares objects over the world protocol.
- Python-side automated checks exist (synthetic InteractionObject flows in tests/demo/readiness) and pass.
- **Not validated in this environment:** real Godot scene interaction, real human hand on calibrated cameras, physical D3 acceptance. These require human + hardware + Godot runtime.

## 9. Operational validation

Follow `docs/phase3/OPERATIONAL_VALIDATION_PACK.md` (P3-1..P3-12).  
All physical/human/Godot steps must be recorded as `NOT RUN` / `PASS` / `FAIL` / `BLOCKED` with evidence; no fabricated PASSes.

## 10. Known limitations

- No real-camera/human validation executed here.
- No Godot runtime integration executed here.
- Tuning values remain starting points until a real campaign produces evidence.
- Offline dataset tests skip when datasets are not present (environment/data limitation, not a Phase 3 code failure).
