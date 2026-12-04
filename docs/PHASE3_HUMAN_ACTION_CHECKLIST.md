# PHASE 3 - HUMAN ACTION CHECKLIST (hardware + validation, no new installs)

Phase 3 code is complete in-repo and automated tests pass; this checklist covers the **physical** work still required. **No new hardware, no new service.** All real-camera/human/Godot steps are **NOT RUN** until you execute them and capture evidence.

Updated: 2026-12-04. See `docs/phase3/OPERATIONAL_VALIDATION_PACK.md` for the full P3-1..P3-12 procedure (commands, evidence fields, troubleshooting).

## A. Pre-flight (software, local)
- [ ] ` .\.venv\Scripts\python.exe scripts\phase3_readiness.py --json` => `software_ready: true`
- [ ] ` .\.venv\Scripts\python.exe -m pytest --timeout=120 -q` (record exact counts)
- [ ] `cd sensor-client; node --test tests/*.test.mjs` (record exact counts)
- [ ] ` .\.venv\Scripts\python.exe scripts/demo_coordination.py` (PASS assertions)
- [ ] Confirm operator shows Gesture panel (`/client/operator.html?session=demo1`) and world-status/config endpoints respond.

## B. Real-hand validation
- [ ] **P3-1. Start a session with the calibrated rig.**
- [ ] **P3-2. Start host + sensors** (same as Phase 2 run) and open the operator page.
- [ ] **P3-3. Warm-up pass.** Show your hand to both cameras; confirm fusion stays `TRACKING_MULTI_VIEW` while you move naturally.
- [ ] **P3-4. Pinch-repetition campaign** (�%�10 deliberate pinches, a few short sessions): note for each attempt - did grab trigger? did it move? did it release cleanly?
- [ ] **P3-5. False-positive / false-negative tally.** Count: unintended grabs (FP) and missed intended pinches (FN); record conditions (distance, lighting, hand orientation).
- [ ] **P3-6. Robustness sweep.** Vary distance to cameras, hand orientation, speed, and lighting (still within the Phase 1/2 operating envelope) - note where behaviour degrades.
- [ ] **P3-7. Hover/reach behaviour.** Move hand toward and away from an interaction object (or the coordinate region the agent treats as the target) - confirm `HOVER_ENTER`/exit at sensible distances.
- [ ] **P3-8. Tracking-loss during hover** (cover one/both cameras briefly) - confirm bounded exit, no stuck hover.
- [ ] **P3-9. Tracking-loss during grab.** Start a grab, then cover cameras - confirm the object **freezes then releases** (`GRAB_CANCELLED` / tracking-loss path), never flies off on stale data. Note the observed timing.

## C. Tuning and evidence
- [ ] **P3-10. Adjust `config/gesture.yaml`** if needed (one variable at a time). Re-run relevant steps.
- [ ] **P3-11. Record final tuned values** and capture `gesture_stats.py --json` output.
- [ ] **P3-12. With Godot client connected:** perform one full hover->pinch->move->open cycle on the cube. Confirm the Phase 4 bridge shows the expected event flow and no duplicate/stale events.

## D. Evidence / acceptance notes
- [ ] Attach `docs/phase3/evidence/*` (preflight, attempts CSV, hover/grab loss excerpts, event-flow excerpt, gesture_stats.json, tuned config if changed).
- [ ] Do **not** mark Phase 3 as fully accepted until P3-1..P3-11 (and P3-12 when required) are actually executed with evidence.
- [ ] P3-12 may be deferred only to a coordinated Phase 4 acceptance session; D3 real-hand campaign itself is still mandatory.
