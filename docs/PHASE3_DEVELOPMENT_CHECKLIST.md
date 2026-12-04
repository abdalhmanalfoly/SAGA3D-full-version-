# PHASE 3 â€” DEVELOPMENT CHECKLIST (code tasks only)

**Honest scope:** the gesture/coordination software is complete and automated tests pass (latest rerun 2026-12-04: 468 passed, 8 skipped; Node 28 passed). There is **no P0 development work**; the critical path is real-hardware validation + possible threshold tuning (human work). Items below are grounded; optional conveniences labelled.

## DEV-P3-1 - Tuning-statistics helper (DONE in code)
- **Status:** Implemented as scripts/gesture_stats.py (+ tests). Aggregates GESTURE_EVIDENCE and related metrics from host/session logs; supports JSON and --require-evidence.
- **Remaining human use:** run on real campaign logs and use output to justify tuning changes.

## DEV-P3-2 - Runtime threshold controls (DONE in code, optional to use)
- **Status:** Implemented: validated per-session runtime config snapshot/apply/reset (GestureCfg.with_overrides, agent reconfigure, bridge/REST endpoints, operator controls).
- **Safety:** contract/ack fields immutable; unknown/invalid/hysteresis-violating values rejected; stopped sessions refused.
- **Remaining human use:** optional during P3-10 tuning; record final values if changed.

## DEV-P3-3 â€” Body-gesture extension (P3, follows Phase 1 pose work)
- **Problem/grounding:** only hand landmarks exist; if Phase 1 adds pose landmarks, gesture concepts beyond pinch (e.g. reach-by-body) become possible.
- **Affected files:** `host/app/gesture/{agent,pinch}.py`, `config/gesture.yaml`, fusion targets.
- **Implementation:** future design task; do not start before Phase 1 pose work exists.
- **Dependencies:** P1-D2.
- **Label:** scope expansion, not a defect.

## Explicitly NOT broken â€” do not rework
- FSM correctness: deterministic, hysteresis-guarded, bounded-loss, safe cancels â€” gesture machine/pinch tests green; design documented in `agent.py`/`docs/gesture.md`.
- Ack/dedup discipline: `require_adapter_ack: true` (500 ms) + `EventDeduper` tested; safe default = no grab without ack.
- Coordination core: 9/9 demo scenarios (negotiation â†’ adaptation â†’ fusion outcome â†’ gesture â†’ safe cancellation) + ~50 unit tests â€” no defects found.
- `SessionCoordination` â†” `FusionService` seam: covered by `test_coord_engine_integration.py`; consumed live in the synthetic e2e â€” the integration exists and is contract-tested; only *real-data* behaviour is outstanding (validation, not development).
- Event protocol v1.0 versioning: matches `config/world.yaml world_protocol_version: "1.0"` â€” consistent, tested.


