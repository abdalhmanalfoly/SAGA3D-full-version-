# PHASE 3 â€” COMPLETION AUDIT: Gesture Recognition & Agent Coordination

**Date:** 2026-11-12 Â· **Repo:** `saga-3d-phase-4` @ `bd01443` Â· read-only audit

**Date (original audit):** 2026-11-12  |  **Updated (this continuation):** 2026-12-04  |  **Repo:** SAGA3D-full-version- (main)

**Phase gate status: IN PROGRESS (software implementation complete; physical/human/Godot validation NOT RUN).**  
This continuation preserved prior uncommitted work, fixed/verified the P0 Godot event-sequencing bug, hardened gesture evidence/stats, verified runtime config + operator observability surfaces, and reran automated tests. Real camera/human/Godot acceptance remains pending.

---

## 1. Phase ownership

| Component | Path | Role |
|---|---|---|
| Gesture agent | `host/app/gesture/agent.py` | `GestureAgent` FSM `IDLEâ†’HOVERâ†’GRABBEDâ†’RELEASEDâ†’IDLE`, `HandSample` (+`from_fusion_result`), `InteractionObject`, `GestureOutput`, `acknowledge()` |
| Events | `host/app/gesture/events.py` | `INTERACTION_EVENT` v1.0, `EventDeduper`, event ids/types |
| Pinch | `host/app/gesture/pinch.py` | scale-aware pinch ratio (thumb-tipâ†”index-tip / palm length, same view), multi-view combination |
| Gesture config | `host/app/gesture/config.py` + `config/gesture.yaml` | all thresholds (documented starting points), hysteresis validation |
| Coordination core | `host/app/coordination/{coordinator,sensor_agent,scoring,set_selection,messages,audit,simulation}.py` | multi-sensor negotiation, lease, adaptation, audit |
| Host adapter | `host/app/coordination/host_adapter.py` | `SessionCoordination` â€” consumes live fusion into the coordinator |
| Config | `config/coordination.yaml` | scoring weights, timeouts |
| Demo | `scripts/demo_coordination.py` | 9 synthetic scenarios (passes 9/9) |
| Tests | `test_gesture_machine.py`(29), `test_gesture_pinch.py`(14), `test_coord_*.py`(~50), `test_coord_engine_integration.py` | all pass |

**Consumes from Phase 2:** fused wrist `world_xyz_m` + validity/quality/status + calibration validity + pinch-relevant landmark confidences (via `SessionCoordination`/`GestureAgent.update(HandSample,â€¦)`).
**Provides to Phase 4:** `INTERACTION_EVENT` 1.0 stream â€” `GRAB_REQUEST`/`MOVE_TARGET`/`RELEASE`/`GRAB_CANCELLED`/hover events + ack discipline (`acknowledge()`), consumed by the Phase 4 bridge (`adapter/saga4_world/`).

## 2. Implementation audit

**IMPLEMENTED (inspection + 93+ passing tests + synthetic demos):**
- Deterministic FSM, at most one transition per call; bounded loss handling (hover timeout; grabbed freezes then safely cancels `GRAB_CANCELLED` after `grab_loss_timeout_ms` â‰¤ 5000); stale coordinates never replayed â€” `agent.py` docstring matches implementation.
- Scale-aware pinch with hysteresis (`enter 0.25 < exit`), `confirm_ms` evidence window, multi-view ratio combination; confidence gates (`min_confidence`, `exit_confidence`, `min_landmark_confidence`); reach hysteresis (enter < exit, metres).
- Object selection: nearest grabbable object within reach; `InteractionObject(position, grabbable)`; hover enter/exit.
- Acks: GRAB_REQUEST and RELEASE wait for adapter ack (`config/world.yaml require_adapter_ack: true`, 500 ms timeout â†’ safe default no-grab); dedup via `EventDeduper`; move rate cap 30 Hz (`move_max_hz`).
- Coordination: sensor scoring, set selection, leases, adaptation, occlusion/delay/disconnect scenarios (demo 1â€“6b), fusion-failure handling, audit log.
- Integration: `SessionCoordination` consumes real `FusionService` output; `test_coord_engine_integration.py` covers the seam; Phase 4's `attach.py` wires it per session.

**PARTIALLY IMPLEMENTED:** none material.
**MISSING:** body-gesture concepts (would follow Phase 1's pose extension); runtime tuning UI (thresholds are config-file today â€” intentional).
**Present but never operationally verified:** pinch/reach/confirm behaviour on **real human hands** and the tuned values; interaction continuity over long real sessions; real tracking-loss timing.
**Known correctness-by-construction:** transition rules are deterministic and hysteresis-guarded; false-positive/negative behaviour on real hands is *unknown by design until tuned* â€” this is the phase's core remaining validation.
**Hidden dependencies:** Phase 1's handedness labels (`require_hand_agreement: true` in fusion) and Phase 2's metre-scale accuracy (reach distances are metric).

## 3. Real-world operational audit

- **Hardware:** the calibrated Phase 2 rig (no new hardware).
- **Install:** nothing new (Phase 3 code ships in the same process).
- **Configure:** only tuning after observation (`config/gesture.yaml` â€” pinch ratios, `confirm_ms`, reach distances, loss timeouts).
- **Start:** automatic â€” the agent and coordinator attach per session (no separate service).
- **What the human sees when it works:** operator page / logs show gesture state transitions `IDLEâ†’HOVERâ†’GRABBEDâ†’RELEASED`; `GRAB_REQUEST` events with ids; Phase 4 (if connected) confirms/denies via acks.
- **Failure diagnosis:** audit log (`GESTURE_TRANSITION`, reasons), coordinator events (`FUSION_IGNORED`, `NO_ACTIVE_LEASE`, lease/scoring events), `EventDeduper` counters.
- **Recovery:** tracking loss â†’ bounded hold â†’ safe cancel; session stop â†’ coordinator `STOPPED` (seen in real e2e logs).

## 4. Actual verification audit

| Level | Achieved? | Evidence |
|---|---|---|
| 1 Code inspection | âœ” | agent/pinch/coordinator read in full |
| 2 Automated tests | âœ” | ~93 gesture+coordination tests green (in 411) |
| 3 Synthetic execution | âœ” | demo 9/9 scenarios; FSM/pinch sims |
| 4 Real service execution | âœ” (simulated fusion) | synthetic live e2e (gesture path over real wire) |
| 5 Real hardware execution | âœ˜ | no real hand ever classified |
| 6 Operational demo | âœ˜ | â€” |

## 5. Missing-work register (updated)

| ID | Class | Task | Status | Evidence / note |
|---|---|---|---|---|
| P3-H1 | HUMAN | Real-pinch repetition campaign (>=10 pinches, repeat sessions) | NOT RUN | Requires calibrated rig + human operator |
| P3-H2 | HUMAN | False-positive/negative tally | NOT RUN | Use docs/phase3/OPERATIONAL_VALIDATION_PACK.md P3-5 |
| P3-H3 | HUMAN | Reach/hover behaviour check | NOT RUN | P3-7 |
| P3-H4 | HUMAN | Tracking-loss behaviour check (hover/grab) | NOT RUN | P3-8/P3-9 |
| P3-H5 | HUMAN | Tuning session if needed | NOT RUN | P3-10; record final values |
| P3-C1 | CONFIG | Threshold values finalized (post-tuning) | PENDING | Only after real campaign |
| P3-D1 | DEV | Tuning-statistics helper | DONE | scripts/gesture_stats.py + tests |
| P3-D2 | DEV | Runtime threshold controls | DONE | config/agent/bridge/REST/operator + tests |
| P3-D3 | DEV | Body-gesture extension (follows Phase 1 pose work) | DEFERRED | Out of Phase 3 hardening scope |
| P3-V1 | VALIDATION | Ack/dedup behaviour on real events with Phase 4 attached | NOT RUN | Requires real Godot client/session |
| P3-B1 | BLOCKER | Real fused wrist data / physical rig / human campaign | BLOCKED HERE | Environment limitation |

## 6. Definition of Done

Software-side DoD (this environment): **met**.
- P3-D1 and P3-D2 implemented and tested.
- P0 event sequencing fixed and regression-tested.
- Python/Node automated suites reran and passing.
- Docs/validation pack updated to match code and actual counts.

Operational DoD (acceptance): **not met yet** (requires human/hardware/Godot evidence).
- Real camera + human campaign P3-1..P3-11 executed with evidence.
- P3-12 joint Godot event-flow validated (or explicitly deferred only by agreement, but not claimed as PASS).
- Final tuned values recorded if changed.

**Handover to Phase 4: NOT READY for acceptance sign-off** until the physical/human/Godot evidence is captured. Software handoff package is ready.

