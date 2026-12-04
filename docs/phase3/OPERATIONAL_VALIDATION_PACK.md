# Phase 3 — Operational Validation Pack (P3-1 … P3-12)

**Status: SOFTWARE READY — PHYSICAL VALIDATION NOT RUN.**

This pack is the executable procedure for the remaining Phase 3 work: exercising the gesture
agent and multi-sensor coordination with **real cameras and a real human hand**, then recording the
evidence needed for Phase 3 sign-off and the Phase 4 handover.

It does **not** claim that any physical step has been performed. Every result field below is
deliberately blank. Fill them in only from actual runs.

| Item | State on 2026-12-04 |
|---|---|
| Software implementation (FSM, pinch, coordination, event contract, bridge) | complete |
| Automated suites (adapter + host + browser client) | passing — see §2 |
| Offline software readiness (`scripts/phase3_readiness.py`) | **PASS** |
| Synthetic tabletop gesture path (real `GestureAgent`, Python `InteractionObject`) | **PASS** |
| Real-camera / real-hand campaign P3-1 … P3-11 | **NOT RUN** |
| Joint Godot validation P3-12 | **NOT RUN** (may be deferred to Phase 4 acceptance) |
| Demo D3 (real human hand) | **NOT RUN** |

The honest gate is therefore: `IMPLEMENTATION COMPLETE — NOT OPERATIONALLY VERIFIED`.

---

## 1. What must be physically present

* The calibrated Phase 2 rig: two cameras, loaded physical calibration, fusion reaching
  `TRACKING_MULTI_VIEW` for a real hand. No new hardware and no extra service.
* A Windows PC with this repository and its `.venv`.
* Optional for P3-12: Godot 4.3 project under `godot/`.

Prerequisite gate: **Phase 2 handover accepted**. If fusion is not stable on real data, fix
coverage/lighting/calibration first; gesture evidence from an unstable track is not meaningful.

---

## 2. Pre-flight (run before touching the cameras)

Run these from the repository root. All must pass before starting the campaign.

```powershell
cd "<repo>"          # the folder containing host/, adapter/, scripts/, docs/

# 1) Offline Phase 3 software readiness (config, contract split, synthetic FSM, loss safety)
.\.venv\Scripts\python.exe scripts\phase3_readiness.py

# 2) Full automated suite (adapter + consolidated host)
.\.venv\Scripts\python.exe -m pytest -q

# 3) Synthetic coordination demo, 9 scenarios
.\.venv\Scripts\python.exe scripts\demo_coordination.py

# 4) Synthetic gesture trace (hover -> grab -> move -> tracking-loss cancel)
.\.venv\Scripts\python.exe scripts\demo_coordination.py --gesture

# 5) Browser sensor-client unit tests (Node >= 20)
cd sensor-client
node --test tests/*.test.mjs
cd ..
```

Record the exact counts printed by step 2 in the campaign log. Do not edit or delete failing
tests to make this pass.

**Evidence to archive:** terminal transcript of steps 1–4 (`docs/phase3/evidence/preflight.txt`).

---

## 3. Evidence conventions

Use one session id for the whole campaign, e.g. `demo1`.

```powershell
.\.venv\Scripts\python.exe scripts\run_host.py --session demo1
```

The host creates exactly that id (validated `^[A-Za-z0-9_-]{4,64}$`) and prints it. Keep the
window open; press `Ctrl+C` to stop.

Open these surfaces:

| Surface | URL |
|---|---|
| Operator/debug page | `http://127.0.0.1:8765/client/operator.html?session=demo1` |
| Camera clients | `http://<host-LAN-IP>:8765/client/?session=demo1` (one per camera) |
| Host health | `http://127.0.0.1:8765/api/health` |
| World status (gesture state) | `http://127.0.0.1:8765/api/sessions/demo1/world-status` |
| Gesture config snapshot | `http://127.0.0.1:8765/api/sessions/demo1/gesture-config` |

The operator page now shows **Gesture (Phase 3)**: state (`IDLE`/`HOVER`/`GRABBED`/`RELEASED`),
world-client connection, last fusion status and config revision. It also offers live threshold
tuning (see §10).

Runtime files (defaults; `SAGA_LOG_DIR` can relocate the root):

| File | Contents |
|---|---|
| `logs/host-events.jsonl` (+ `.1`, `.2`, `.3`) | every audit event, including `GESTURE_TRANSITION`, `GESTURE_EVIDENCE`, `INTERACTION_EVENT` |
| `logs/sessions/demo1/fusion.jsonl` | per-frame fusion status/validity/quality (numbers only) |
| `logs/sessions/demo1/observations.jsonl` | accepted landmark observations (numbers only) |
| `logs/demo/*.jsonl` | synthetic demo traces |

Evidence naming used below:

* `docs/phase3/evidence/p3-04-attempts.csv` — one row per attempt.
* `docs/phase3/evidence/p3-08-hover-loss.txt` — log excerpt.
* `docs/phase3/evidence/p3-09-grab-loss.txt` — log excerpt.
* `docs/phase3/evidence/p3-12-event-flow.txt` — event flow excerpt.
* `docs/phase3/evidence/tuned-gesture.yaml` — final thresholds (copy of `config/gesture.yaml`).
* `docs/phase3/evidence/gesture_stats.json` — `gesture_stats.py --json` output.

Quick log filters (PowerShell):

```powershell
Select-String -Path logs\host-events.jsonl -Pattern 'GESTURE_TRANSITION|GESTURE_EVIDENCE|INTERACTION_EVENT'
Get-Content logs\host-events.jsonl -Tail 80
```

Never record imagery or landmark coordinates in the evidence pack. The host logs only numbers,
ids and reason codes; keep it that way.

---

## 4. P3-1 — Start a session with the calibrated rig

**Objective:** prove the consolidated host, Phase 3 agents and world adapter start together.

**Steps**

1. Start the host with the fixed session id (above).
2. Confirm `session_created` for `demo1` in `logs/host-events.jsonl`.
3. Open the operator page with `?session=demo1`.

**Expected:** host prints the bound URL; `/api/health` returns `status:"ok"`; operator page shows
the session active; no traceback.

**Pass criteria:** host starts, session id is exactly `demo1`, operator page loads.

**Failure / troubleshooting**

* `already exists` → choose another id or restart after the old process exits.
* `invalid session_id` → use 4–64 chars from `A-Z a-z 0-9 _ -`.
* port in use → stop the other host or change `SAGA_PORT` and `config/world.yaml endpoint.port`
  together.

**Result:** `Status: NOT RUN` · Date: ______ · Operator: ______ · Evidence: ______

---

## 5. P3-2 — Open the observation surfaces

**Objective:** have independent views of the same run (operator UI + JSONL logs).

**Steps**

1. Open `/client/operator.html?session=demo1`.
2. In a second window, tail `logs/host-events.jsonl`.
3. Confirm the operator page shows the **Gesture (Phase 3)** section and the sensor/fusion panels.

**Expected:** gesture state is visible without Godot; fusion status and sensor rows update once
per second; join link points at `/client/?session=demo1`.

**Pass criteria:** both surfaces update; no browser console errors.

**Failure / troubleshooting:** page shows `world adapter unavailable` → the session was not
created through the Phase 4 app; restart with `scripts/run_host.py`. Page 404 → wrong session id.

**Result:** `Status: NOT RUN` · Date: ______ · Operator: ______ · Evidence: ______

---

## 6. P3-3 — Warm-up: stable fusion first

**Objective:** establish that gesture data is worth interpreting.

**Steps**

1. Connect both cameras and show your hand.
2. Move naturally for 60 s.
3. Watch fusion status and `fusion.jsonl`.

**Expected:** fusion stays predominantly `TRACKING_MULTI_VIEW`, qualitatively small reprojection
error, no repeated `CALIBRATION_REQUIRED`.

**Pass criteria:** a stable multi-view track for the majority of the warm-up, with no churn that
would make gesture results ambiguous.

**Failure / troubleshooting:** `TARGET_LOST`/`SINGLE_VIEW_FALLBACK` churn → improve coverage,
lighting and camera sync, re-check Phase 2 calibration. Do not proceed to P3-4 on a broken track.

**Result:** `Status: NOT RUN` · Date: ______ · Stable %: ______ · Evidence: ______

---

## 7. P3-4 — Real-pinch campaign (≥ 10 attempts)

**Objective:** demonstrate the FSM on real human landmarks.

**Protocol per attempt:** open hand in the interaction volume → move into reach → pinch
(thumb–index) → hold ≈ 1 s → open hand → leave/re-enter.

**Steps**

1. Perform 10 deliberate attempts, then 10 more in a second block if time allows.
2. For each attempt record: did `HOVER_ENTER` occur? did any pinch evidence appear? did
   `GRAB_REQUEST` occur (only possible with an object in reach)? any spurious transition?
3. If no `InteractionObject` exists (no Godot client), report HOVER/pinch-evidence outcomes only;
   do **not** claim a full grab. The Python-side synthetic tabletop path is already covered by
   `scripts/phase3_readiness.py`, but it is not real-hand evidence.

**Expected:** with a stable track, an open hand in reach produces `IDLE → HOVER`; a confirmed pinch
over a declared grabbable object produces `GRAB_REQUEST`; opening produces `RELEASE`.

**Pass criteria (pre-tuning baseline):** correct hover/pinch behaviour on **≥ 80 %** of deliberate
attempts, with every miss explainable from the log. Record the actual number; 80 % is the stated
baseline, not a number to invent.

**Evidence:** `p3-04-attempts.csv` with columns:
`attempt, block, hover_enter(0/1), pinch_evidence(0/1), grab_request(0/1), false_positive(0/1), notes`.
Log excerpt with `GESTURE_TRANSITION`/`GESTURE_EVIDENCE`.

**Failure / troubleshooting:** pinched but no confirmation → check median ratio vs
`pinch_enter_ratio`, sample rate, `confirm_ms`, `min_pinch_samples`; grabbing without pinching →
inspect smoothed ratio and confidence history; NOT_ARMED rejects are expected if you pinch before
opening the hand in reach.

**Result:** `Status: NOT RUN` · Attempts: ______ · Correct: ______ (____ %) · Evidence: ______

---

## 8. P3-5 — False-positive / false-negative tally

**Objective:** quantify the error modes before changing thresholds.

**Definitions**

* **False positive:** a grab/pinch state transition while the operator did *not* pinch.
* **False negative:** the operator pinched, but no pinch confirmation / no grab within the protocol
  window.

**Steps**

1. From the same attempt set, classify every miss and every spurious transition.
2. Cross-check the reason codes in `GESTURE_EVIDENCE` (`GRAB_REJECTED`, `HOVER_EXIT`,
   `TRACKING_LOSS`, `CANCEL`) and the ratio/confirm metrics.
3. If a miss is caused by upstream fusion loss, record it separately; it is not a pinch-detector
   error.

**Pass criteria:** every observed error classified; raw counts recorded; no unexplained transition.

**Evidence:** `p3-05-fp-fn.csv` with columns:
`attempt, class(FP/FN/UPSTREAM/OK), event, reason_code, suspected_threshold`.

**Result:** `Status: NOT RUN` · FP: ______ · FN: ______ · Upstream: ______ · Evidence: ______

---

## 9. P3-6 — Vary conditions

**Objective:** find the operating envelope and feed tuning.

**Steps (at least one block each):**

* fast pinch vs slow pinch;
* hand near the centre vs near the edge of the volume;
* hand closer/farther from the cameras;
* rotated hand (palm toward camera, then sideways);
* brief versus sustained hold.

**Expected:** the FSM remains safe (no grab without pinch, no stuck GRABBED); recognition may
degrade at the envelope.

**Pass criteria:** no unsafe transition; each degradation condition documented with its reason code.

**Evidence:** `p3-06-conditions.csv` with `condition, attempts, correct, dominant_reason, notes`.

**Result:** `Status: NOT RUN` · Worst condition: ______ · Evidence: ______

---

## 10. P3-7 — Hover / reach hysteresis check

**Objective:** confirm metric reach behaviour on the real rig.

**Steps**

1. Move an open hand slowly toward the object position and then away.
2. Record the transition distances from `GESTURE_EVIDENCE` (`HOVER_ENTER.distance_m`,
   `HOVER_EXIT.distance_m`).

**Expected:** enter occurs within `reach_enter_m` (default 0.12 m); exit occurs only beyond
`reach_exit_m` (default 0.18 m); no flapping between the thresholds.

**Pass criteria:** measured enter ≤ `reach_enter_m` and exit ≥ `reach_exit_m` on a stable track;
no repeated enter/exit churn while the hand is still.

**Failure / troubleshooting:** enter too far/too close → examine `distance_m` vs configured value;
flapping inside hysteresis → check fusion jitter and object registration position.

**Result:** `Status: NOT RUN` · Enter range: ______ · Exit range: ______ · Evidence: ______

---

## 11. P3-8 — Tracking-loss safety: mid-hover

**Objective:** prove bounded loss handling while hovering.

**Steps**

1. Enter HOVER with a real hand.
2. Cover one camera (or withdraw the hand) and keep it lost.
3. Wait past `tracking_lost_report_ms` (100 ms) and `hover_loss_timeout_ms` (250 ms).

**Expected:** exactly one `TRACKING_LOST` announcement, then a single `HOVER_EXIT` with a
tracking-loss reason; no stale position is replayed; state returns to `IDLE`.

**Pass criteria:** bounded exit; one transition per call; no `MOVE_TARGET` after loss.

**Evidence:** `p3-08-hover-loss.txt` — excerpt containing the `TRACKING_LOST` and `HOVER_EXIT`.

**Result:** `Status: NOT RUN` · Observed timing: ______ ms · Evidence: ______

---

## 12. P3-9 — Tracking-loss safety: mid-grab

**Objective:** prove bounded freeze-and-cancel while holding.

**Prerequisite:** an object in reach. With no Godot client this can be shown with the Python-side
fixture in `scripts/phase3_readiness.py` (software evidence only); the real-hand mid-grab check
requires an object, i.e. a Phase 4 client or an equivalent Python harness.

**Steps**

1. Reach `GRABBED` (object grabbable; pinch confirmed; ack accepted if `require_adapter_ack`).
2. Move while holding, then cover the cameras for > `grab_loss_timeout_ms` (400 ms).
3. Restore tracking.

**Expected:** `TRACKING_LOST` announced; no `MOVE_TARGET` during loss; at most
`grab_loss_timeout_ms` later exactly one `GRAB_CANCELLED(TRACKING_LOST_TIMEOUT)`; the object is
released in place; no stale replay on recovery.

**Pass criteria:** freeze duration ≤ configured bound; exactly one cancel; no post-loss move.

**Evidence:** `p3-09-grab-loss.txt` — `TRACKING_LOST` → `GRAB_CANCELLED` excerpt with timestamps.

**Result:** `Status: NOT RUN` · Freeze observed: ______ ms · Evidence: ______

---

## 13. P3-10 — Tune thresholds (only if P3-4…P3-7 show systematic error)

**Objective:** fit the starting thresholds to the real rig without restarting.

Tuning is **not mandatory** if the defaults pass. If you tune, change one variable at a time and
repeat the relevant attempts.

### Option A — operator page (preferred)

Use **Gesture (Phase 3) → Apply tuning**. Enter new `confirm_ms` and/or `reach_enter_m`, apply,
repeat the affected attempts. **Reset tuning** restores this session's startup values.

### Option B — REST (PowerShell)

```powershell
$base = "http://127.0.0.1:8765/api/sessions/demo1/gesture-config"
Invoke-RestMethod $base | ConvertTo-Json -Depth 5          # snapshot + tunable/contract fields

$body = @{ overrides = @{ confirm_ms = 140.0; reach_enter_m = 0.14 } } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri $base -ContentType 'application/json' -Body $body

Invoke-RestMethod -Method Post -Uri "$base/reset"          # restore startup values
```

**Rules enforced by the server**

* Only `tunable_fields` are accepted; unknown keys → HTTP 422.
* Contract fields (`require_adapter_ack`, `ack_timeout_ms`, `release_ack_required`,
  `release_ack_timeout_ms`) are **never** runtime-tunable → HTTP 422.
* Invalid hysteresis/bounds → HTTP 422; a stopped session → HTTP 409.
* A successful change increments `revision` and is logged as `world_gesture_config_applied`.
* Changes are per session and last until reset or session end; `config/gesture.yaml` remains the
  authoritative default.

**Important:** a runtime change must **not** be used to disable the ack discipline. If the final
values should survive a restart, write them into `config/gesture.yaml` and restart the host.

**Pass criteria:** the change applies without restart; the next attempts show the expected effect;
all safety rules still hold.

**Evidence:** before/after snapshot (`--json`) + repeated-attempt log.

**Result:** `Status: NOT RUN` · Values changed: ______ · Evidence: ______

---

## 14. P3-11 — Record final tuned values

**Objective:** make the handover self-contained.

**Steps**

1. Copy the final `config/gesture.yaml` to `docs/phase3/evidence/tuned-gesture.yaml`.
2. Record whether values are defaults or tuned, and why.
3. Run the evidence aggregator over the campaign logs.

```powershell
.\.venv\Scripts\python.exe scripts\gesture_stats.py --log-dir logs --session demo1 --json `
  > docs\phase3\evidence\gesture_stats.json

.\.venv\Scripts\python.exe scripts\gesture_stats.py --log-dir logs --session demo1
```

The report summarises `GESTURE_EVIDENCE`: reach distances, pinch ratios, confirm durations, hold
times, loss gaps, rejects and cancels, with threshold suggestions. It never substitutes for the
human tally.

**Pass criteria:** `gesture_stats.json` contains non-zero `evidence_count` for the campaign session;
tuned values are written down; nothing exists only "in someone's head".

**Failure / troubleshooting:** `evidence_count == 0` → wrong `--log-dir`/`--session`, or the
session never emitted gesture evidence (check that fusion was valid and a hand was actually seen).

**Result:** `Status: NOT RUN` · Evidence count: ______ · Values: ______ · Evidence: ______

---

## 15. P3-12 — Joint validation with Godot (may be deferred)

**Objective:** prove the actual Phase 3 → Phase 4 → Godot interaction path.

**Prerequisite:** the Phase 4 Godot client is available and able to connect to
`ws://127.0.0.1:8765/ws/world?session=demo1`.

**Steps**

1. Start Godot with the same session id.
2. Confirm the world handshake and object declaration in `logs/host-events.jsonl`.
3. On the cube, perform one full hover → pinch → move → open cycle.
4. Confirm the ack discipline and the event sequence.

**Expected sequence (bridge/host logs):**
`GRAB_REQUEST(event_id)` → adapter `ACK(accepted=true)` → `GRAB_CONFIRMED` →
`MOVE_TARGET` stream (≤ 30 Hz) → `RELEASE` → release ack.
No duplicate event ids; no grab without an ack; no discrete event dropped by the receiver's
`sequence_number` check.

**Pass criteria:** one complete cycle with the expected sequence and no duplicate ids/errors.

**Deferral rule:** if and only if the Phase 4 client is not yet available, mark P3-12
`DEFERRED TO PHASE 4 ACCEPTANCE` with the reason. D3 (real hand) is still mandatory without
Phase 4; P3-12 is the cross-phase proof.

**Evidence:** `p3-12-event-flow.txt` (filtered host log) + Godot console excerpt.

**Result:** `Status: NOT RUN` · Disposition: RUN / DEFERRED · Evidence: ______

---

## 16. Demo D3 acceptance record

D3 = a real human hand, tracked through the calibrated rig, produces the correct gesture-state
sequence across repeated attempts: HOVER enter/exit by reach; pinch-evidence-driven GRAB_REQUEST
with an object in reach; MOVE_TARGET during movement; RELEASE on opening; safe GRAB_CANCELLED on
real tracking loss; FP/FN baseline recorded; thresholds finalised.

| D3 element | Evidence source | Result |
|---|---|---|
| HOVER enter/exit by reach | P3-7 log + `GESTURE_EVIDENCE.distance_m` | NOT RUN |
| GRAB_REQUEST with object in reach | P3-4 log | NOT RUN |
| MOVE_TARGET during movement | P3-9/P3-12 log | NOT RUN |
| RELEASE on opening | P3-4 log | NOT RUN |
| Safe GRAB_CANCELLED on real loss | P3-9 log | NOT RUN |
| FP/FN baseline | P3-5 tally | NOT RUN |
| Thresholds finalised | P3-11 values + stats | NOT RUN |

**D3 overall: NOT RUN.**

---

## 17. Campaign sign-off table

Fill every row from actual evidence. Do not change `Status` to `PASS` without the named artifact.

| Step | Objective | Status | Evidence file | Date | Operator |
|---|---|---|---|---|---|
| P3-1 | Host/session starts with fixed id | NOT RUN | preflight + log | | |
| P3-2 | Observation surfaces live | NOT RUN | screenshot/log | | |
| P3-3 | Stable fusion warm-up | NOT RUN | fusion excerpt | | |
| P3-4 | ≥10 real pinches | NOT RUN | p3-04-attempts.csv | | |
| P3-5 | FP/FN tally | NOT RUN | p3-05-fp-fn.csv | | |
| P3-6 | Condition variation | NOT RUN | p3-06-conditions.csv | | |
| P3-7 | Reach hysteresis | NOT RUN | p3-07-reach.txt | | |
| P3-8 | Mid-hover loss safety | NOT RUN | p3-08-hover-loss.txt | | |
| P3-9 | Mid-grab loss safety | NOT RUN | p3-09-grab-loss.txt | | |
| P3-10 | Tuning (if needed) | NOT RUN | before/after snapshot | | |
| P3-11 | Final values + stats | NOT RUN | tuned-gesture.yaml + gesture_stats.json | | |
| P3-12 | Joint Godot cycle (or documented deferral) | NOT RUN | p3-12-event-flow.txt | | |
| D3 | Real-hand demonstration | NOT RUN | evidence pack | | |

**Phase 3 physical gate:** `NOT RUN` — do not claim Phase 3 accepted until this table is complete.

---

## 18. Failure triage quick reference

| Symptom | First checks |
|---|---|
| No `HOVER_ENTER` at all | fusion valid? hand within `reach_enter_m`? confidence ≥ `min_confidence`? object grabbable and positioned correctly? |
| `HOVER_EXIT(OUT_OF_REACH)` immediately | measured distance vs `reach_exit_m`; object position vs fused wrist |
| Pinches never confirm | ratio distribution vs `pinch_enter_ratio`; `confirm_ms`; `min_pinch_samples`; sample rate; `max_evidence_gap_ms` |
| False grabs | smoothed ratio; confidence history; `pinch_exit_ratio`; NOT_ARMED semantics |
| `GRAB_REQUEST` then `GRAB_CANCELLED(ADAPTER_ACK_TIMEOUT)` | no Godot client or client not acking; `require_adapter_ack` is `true` in `config/world.yaml` |
| No `MOVE_TARGET` while grabbed | grab confirmed? pose fresh/valid? inside transform volume? rate cap reached? |
| Stuck `GRABBED` after loss | check `grab_loss_timeout_ms`, clock/sample timestamps, and that `tick()` is running |
| `world_gesture_config_applied` absent after POST | HTTP status 422/409; unknown/contract field or stopped session |
| `gesture_stats.py` evidence_count 0 | wrong log dir/session; no `GESTURE_EVIDENCE` in `host-events.jsonl*` |

---

## 19. What this pack deliberately does not claim

* It does not claim any real-camera, real-hand or Godot run was performed.
* It does not replace the Phase 2 handover gate.
* It does not treat synthetic/demo output as physical evidence.
* It does not allow ack/dedup discipline, FSM safety rules or hysteresis validation to be weakened
  for convenience.

Software readiness is verifiable today with `scripts/phase3_readiness.py`; physical readiness is
exactly what P3-1 … P3-12 record.
