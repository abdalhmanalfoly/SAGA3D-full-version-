# Phase 4 — Final Acceptance Report

**Date:** 2026-12-05
**Repo:** `D:\collega active\phases\saga-3d-phase-4` (branch `main`, base commit `de3c476`)
**Stage:** Phase 4 / Prompt 3 — full interaction, recovery, latency evidence, runbook, final acceptance.
**Nature of this report:** an honest classification of *every* Phase 4 acceptance item. It separates
**code + synthetic-socket evidence** (which exists and is green) from **real Godot / real hardware
evidence** (which does not exist on this machine).

---

## 0. Verdict

> ## `IMPLEMENTATION COMPLETE — PHYSICAL ACCEPTANCE PENDING`

**Why not `COMPLETE AND VERIFIED`:** every acceptance item that the Phase 4 gate defines as a *real,
observable demonstration* is **BLOCKED** by two absent prerequisites — a Godot 4.3 executable and a
calibrated physical camera rig. The gate explicitly says no box may be ticked on synthetic evidence
alone (`PHASE4_FINAL_ACCEPTANCE_CHECKLIST.md`, "Verdict rule"). Ticking any of them would be false.

**Why not `INCOMPLETE — BLOCKING DEFECTS REMAIN`:** the software path is complete and green. During
Prompt 3 one **real reconnect defect** was found and fixed (a reconnecting Godot client could receive
`MOVE_TARGET` without ever confirming a grab, and stale objects survived a reconnect). That defect is
now closed and covered by regression tests. Full Python suite: **503 passed**; JavaScript:
**28 passed**. No known code defect blocks physical acceptance — only missing hardware/engine.

No Godot runtime result, no physical gesture result and no physical latency number is claimed
anywhere in this report.

---

## 1. What was actually executed (this stage)

| Check | Command | Result |
|---|---|---|
| Full Python suite | `.venv\Scripts\python.exe -m pytest --timeout=180` | **503 passed**, 1 warning, **62.17 s** |
| JavaScript suite | `node --test sensor-client/tests/*.test.mjs` | **28 passed**, 0 failed |
| Godot harness | `.venv\Scripts\python scripts/check_godot.py` | **exit 2 — Godot executable not found** (not a test failure; missing prerequisite) |
| Bridge + server E2E subset | `pytest tests/test_bridge.py tests/test_server_e2e.py` | **33 passed**, 12.02 s |
| Recovery subset | `pytest tests/test_bridge.py -k "camera_loss or tracking_loss or reconnect"` | **4 passed** |

Baseline before this stage was **499 Python / 28 JS**. Prompt 3 added **4 Python tests** (3 bridge,
1 real-uvicorn E2E) and did not modify any JavaScript. **All regression tests are preserved.**

`scripts/check_godot.py` prints install instructions and exits `2` because no standard Godot 4.3
executable is present (`SAGA_GODOT_EXE` is empty and `godot` is not on `PATH`). This is the same
missing-prerequisite condition recorded in the Prompt 1 and Prompt 2 reports.

---

## 2. Defect found and fixed in Prompt 3 (real, not cosmetic)

While auditing the recovery path against the documented behaviour, one real defect was reproduced
with a synthetic bridge scenario and then fixed.

**Symptom (before fix):** after a Godot socket closed mid-grab, the per-session bridge stayed in the
`GRABBED` gesture state (a socket close is *not* a session stop). When a new Godot connection sent
`WORLD_HELLO`, it received `WORLD_READY` and then could receive `MOVE_TARGET` events even though it
had never received `GRAB_REQUEST`/`GRAB_CONFIRMED` itself. Objects declared by the earlier connection
also survived unless the new hello happened to redeclare them.

**Fix (`adapter/saga4_world/bridge.py`):**

1. `register_client(...)` now treats a new connection as a new interaction epoch. If the gesture state
   is not `IDLE`, it calls `gesture.reset(now, "world_client_reconnected")` *before* the new client's
   `WORLD_READY`, and increments `world_stale_interaction_reset`. A fresh hover/grab can then start
   normally; a reconnecting client can never inherit a grab it did not confirm.
2. `on_client_disconnect(...)` now clears `self.objects` after counting `world_object_orphaned`. Every
   `WORLD_HELLO` re-declares the scene, so keeping old objects would let a later hello silently
   inherit objects it never declared.

**Regression tests added:**

* `tests/test_bridge.py::test_reconnect_after_disconnect_resets_stale_grab` — reconnects mid-grab,
  asserts `IDLE`, asserts the reset counter, and asserts **no `MOVE_TARGET`** is emitted to the new
  connection.
* `tests/test_bridge.py::test_reconnect_discards_objects_not_redeclared` — a second object disappears
  after reconnect and `WORLD_READY.accepted_objects` reflects only the re-declared set.
* `tests/test_bridge.py::test_camera_loss_fallback_freezes_then_cancels` — `SINGLE_VIEW_FALLBACK`
  publishes no pose, emits one `TRACKING_LOST`, then one `GRAB_CANCELLED` with
  `TRACKING_LOST_TIMEOUT`, and no `MOVE_TARGET`.
* `tests/test_server_e2e.py::test_godot_reconnect_releases_lock_and_rehandshakes` — real uvicorn +
  real WebSocket: first client's close frees the one-client lock; the next hello is a clean
  re-handshake with the same transform fingerprint and a fresh object set.

This is the **only** runtime-code change this stage. No Phase 1–3 contract, event name,
acknowledgement semantic, queue size, or transform value was changed.

---

## 3. Acceptance item classification

Legend: **PASS** = real evidence · **FAIL** = attempted and failed · **BLOCKED** = missing
prerequisite · **NOT TESTED** = not attempted. A synthetic test passing does **not** upgrade a
real-demonstration item to PASS; it is recorded as supporting evidence only.

### Prerequisites

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-0.1 | Phase 1 handover accepted (two real cameras streaming stably) | **BLOCKED** | Phase 1 gate is `IMPLEMENTATION COMPLETE — NOT OPERATIONALLY VERIFIED`; real-camera 10-min stability evidence absent. Only `docs/evidence/phase1/*.pdf` exist. |
| A-0.2 | Phase 2 handover accepted (real calibration, `inspect` READY, live `TRACKING_MULTI_VIEW`) | **BLOCKED** | Phase 2 audit: physical calibration **not started**; `inspect` correctly reports `NOT READY (have 0)`. |
| A-0.3 | Phase 3 handover accepted (real-gesture campaign, FP/FN baseline, loss safety, thresholds) | **BLOCKED** | Phase 3 audit: **"NOT READY for acceptance sign-off"**; real camera/human/Godot validation pending. |

### 1. Environment

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-1.1 | Godot 4.3 installed (`--version` prints 4.3.x) | **BLOCKED** | No executable; `check_godot.py` exit `2`. Never installed on this machine. |
| A-1.2 | Headless project check passes (`--headless --check-only`) | **BLOCKED** | Requires A-1.1. Harness exists (`scripts/check_godot.py`); it has only been tested with a faked executable, never a real engine. |

### 2. Connectivity

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-2.1 | Cold start per runbook Steps 1–7 (host up, calibration loaded, sensors streaming) | **BLOCKED** | No real sensors/calibration available. Host process itself starts in tests, but the acceptance item is the physical cold start. |
| A-2.2 | Godot connects → `WORLD_READY` + fingerprint; second client rejected with `WORLD_CLIENT_EXISTS` | **BLOCKED** | Real Godot absent. *Supporting only:* real-uvicorn E2E verifies `WORLD_READY`, fingerprint and second-client rejection over an actual WebSocket — this is a simulated client, not Godot. |

### 3. Coordinate correctness

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-3.1 | Two-reference-point verification (fusion vs Godot within a few cm) | **BLOCKED** | Needs a calibrated rig + Godot marker; neither exists. Procedure is documented in `docs/coordinates.md`. |
| A-3.2 | Final transform recorded in `config/world.yaml`; fingerprint matches runtime log | **BLOCKED** | No measurement exists, so `config/world.yaml` is intentionally unchanged (defaults). *Supporting only:* fingerprint equality is unit-tested (`WORLD_READY.transform_fingerprint`). |

### 4. Interaction (the project's purpose)

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-4.1 | Hover: real hand → cube highlights | **BLOCKED** | No rig, no Godot. *Supporting only:* hover/`HOVER_ENTER`/`HOVER_EXIT` exactly-once is bridge-tested. |
| A-4.2 | Grab: pinch → `GRAB_REQUEST` → ack → `GRAB_CONFIRMED` → cube attaches | **BLOCKED** | Real hand/engine absent. *Supporting only:* no-grab-without-ack and ack-rejection cancel are unit + E2E tested. |
| A-4.3 | Move: hand motion → cube follows at ≤30 Hz without jumps | **BLOCKED** | Real hand/engine absent. *Supporting only:* `MOVE_TARGET` only while grabbed, collapsed newest-wins, per-stream ordering tested. |
| A-4.4 | Release: pinch opens → cube stays put | **BLOCKED** | Real hand/engine absent. *Supporting only:* exact-once `RELEASE` tested. |
| A-4.5 | Repeatability: full cycle ≥3 consecutive times | **BLOCKED** | Requires A-4.1…A-4.4 on real hardware. Not attempted. |

### 5. Stability & recovery

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-5.1 | Godot restart mid-session → bounded reconnect, objects re-declared, interaction resumes | **BLOCKED** | Real Godot absent. *Supporting only:* reconnect reset + object discard + real-uvicorn re-handshake now tested (the Prompt 3 defect fix). |
| A-5.2 | Camera covered mid-grab → bounded freeze → safe `GRAB_CANCELLED`; no stale motion | **BLOCKED** | No camera. *Supporting only:* `SINGLE_VIEW_FALLBACK` freeze → `TRACKING_LOST` → `GRAB_CANCELLED(TRACKING_LOST_TIMEOUT)` tested at bridge level. |
| A-5.3 | Host restart → clean re-handshake; no orphaned one-client locks | **BLOCKED** | Real restart cycle not run against Godot. *Supporting only:* socket close frees the lock and the next hello re-handshakes (E2E). |
| A-5.4 | 15-minute continuous session: no reconnect storms, stalls, or unbounded memory growth | **BLOCKED** | No real host+Godot+rig session can run. Not attempted; no soak result is claimed. |

### 6. Performance evidence

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-6.1 | End-to-end feel: motion-to-marker latency smooth, note stutters | **BLOCKED** | No interactive demo exists to observe. |
| A-6.2 | (Optional) instrumented p95 latency vs 150 ms budget (P4-D2) | **NOT TESTED** | P4-D2 is explicitly gated on a working real interactive demo. That demo does not exist, so instrumentation was **deliberately not implemented** and **no p50/p95 is reported**. Synthetic loopback timing would not be physical latency and is not presented as such. |

### 7. Shutdown & hand-back

| ID | Item | Class | Evidence / reason |
|---|---|---|---|
| A-7.1 | Full 15-step runbook executed from a cold machine, all steps ticked | **BLOCKED** | `docs/SAGA3D_REAL_WORLD_RUNBOOK.md` **exists** (15 steps) but has **never been executed on a cold machine**. It was not replaced and is not claimed as executed. |
| A-7.2 | Clean shutdown: host Ctrl-C orderly logs, Godot closes cleanly | **BLOCKED** | Real Godot shutdown not run. *Supporting only:* E2E observed orderly `session_stopped`/`COORDINATOR_STOPPED` on the server side. |
| A-7.3 | Evidence pack archived (versions, headless output, fingerprint, two-point readings, ×3 recordings, recovery notes, runbook) | **NOT TESTED** | Structure prepared (see §6) but contains **no Phase 4 artifacts**, because none could be produced. Only Phase 1 PDFs exist under `docs/evidence/phase1/`. |

**Tally:** 0 PASS · 0 FAIL · 21 BLOCKED · 2 NOT TESTED. No item is marked PASS without real evidence.

---

## 4. Interaction flow — what the synthetic evidence does and does not prove

The required physical flow is:

```
open hand → hover → pinch → GRAB_REQUEST → host ack → GRAB_CONFIRMED → move → MOVE_TARGET → open → RELEASE
```

**What is proven (code/socket level, not physical):**

* A grab cannot be confirmed without a Godot ACK; a rejected ACK cancels the grab (`GRAB_CANCELLED`).
* `MOVE_TARGET` is emitted only while `GRABBED`, is transformed once in the host, is collapsed
  newest-wins, and is rate-bounded toward ≤30 Hz.
* `RELEASE` is exact-once; release does not depend on silence; no impulse is applied.
* A reconnecting client cannot inherit a stale grab or stale objects (Prompt 3 fix).
* `SINGLE_VIEW_FALLBACK` never publishes a stale pose and leads to a bounded safe cancel.
* Every discrete event carries a monotonic per-connection sequence and an `event_id` that the Godot
  client deduplicates.

**What is NOT proven (and is therefore BLOCKED):**

* That a real open hand actually causes hover on a real cube in a running scene.
* That a real pinch produces `GRAB_REQUEST` at the real thresholds, and that the real cube attaches.
* That the real cube follows the hand smoothly and stays where released.
* That the full cycle repeats ≥3 consecutive times.
* Any real camera-loss, real Godot reconnect, real host restart, or 15-minute soak result.

Unit and synthetic E2E tests are **not** treated as proof of real Godot operation.

---

## 5. Latency evidence (P4-D2) — deliberately not implemented

The Phase 4 guide makes P4-D2 conditional: *implement only if the real interactive demo is working.*
The real demo cannot run (no Godot, no rig), so:

* No latency instrumentation was added.
* No p50/p95 was measured or reported.
* No synthetic loopback timing is presented as physical motion-to-marker latency.
* Existing timestamps (`timestamp_ms`, `sample_timestamp_ms`, `hand_sample`/quality fields) were
  preserved and not repurposed.

When the real demo passes, P4-D2 should stamp a marker-motion time in Godot and compare it with the
inbound `sample_timestamp_ms`, then compute p50/p95 across a recorded session and compare p95 with the
150 ms design budget.

---

## 6. Evidence pack structure

The evidence root is `docs/evidence/`. Phase 4 artifacts go under `docs/evidence/phase4/`, one
sub-directory per acceptance area. Placeholder `README.md` files describe exactly what must be
captured; **they are empty of results until the physical run is performed.**

```
docs/evidence/phase4/
├── README.md                     # index + how to fill this pack
├── environment/
│   └── README.md                 # A-1.1 Godot --version, A-1.2 --check-only output
├── connectivity/
│   └── README.md                 # A-2.1 cold start, A-2.2 WORLD_READY + fingerprint + 2nd-client
├── transform/
│   └── README.md                 # A-3.1 two-point readings table, A-3.2 final config + log line
├── interaction/
│   └── README.md                 # A-4.1..A-4.5; ×3 recordings/screenshots + event log excerpts
├── recovery/
│   └── README.md                 # A-5.1..A-5.4; reconnect, camera loss, host restart, 15-min soak
├── performance/
│   └── README.md                 # A-6.1 notes; A-6.2 p50/p95 (only if P4-D2 implemented)
└── shutdown/
    └── README.md                 # A-7.1 completed runbook, A-7.2 orderly logs, A-7.3 index
```

Rules for the pack: raw outputs and screenshots are preferred over prose; every file names the
acceptance ID it supports; nothing is filled in before the run that produced it.

---

## 7. Final run instructions (cold start)

The authoritative procedure is the existing **`docs/SAGA3D_REAL_WORLD_RUNBOOK.md` (15 steps)**. It
exists and is used as-is; it was **not** executed in this stage. Condensed operator sequence:

1. **Prerequisites:** `.venv` present; `.venv\Scripts\python -m pytest` → expect **503 passed**;
   Godot 4.3 standard (non-Mono) installed; HTTPS cert generated; board calibrated (runbook Steps 1–10).
2. **Godot gate:**
   ```bat
   set SAGA_GODOT_EXE=C:\Tools\Godot_v4.3-stable_win64.exe
   .venv\Scripts\python scripts\check_godot.py --smoke
   ```
   Expect exit `0` and a `SCENE_SMOKE_PASS` line. Record both outputs as evidence.
3. **Start host + session:**
   ```bat
   .venv\Scripts\python scripts\run_host.py --session demo1
   ```
   Expect `host_started …`, `world_adapter_started`, and later `world_session_attached` with a
   transform fingerprint.
4. **Connect cameras:** `https://<PC-LAN-IP>:8765/client/` on each device, session `demo1`, allow
   camera, confirm online/rate > 0 on `operator.html`.
5. **Calibration:** `.venv\Scripts\python scripts\calibrate.py inspect` → READY; wave a hand → fusion
   `TRACKING_MULTI_VIEW`.
6. **Launch Godot:**
   ```bat
   "C:\Tools\Godot_v4.3-stable_win64.exe" --path godot -- --session=demo1
   ```
   Expect status panel → `WORLD_READY`; host log fingerprint matches
   `GET /api/sessions/demo1/world-status`. Start a second instance → `WORLD_CLIENT_EXISTS`, first
   stays connected.
7. **Transform:** two-reference-point check (`docs/coordinates.md`); only edit `config/world.yaml` if
   a measurement demands it, then restart and re-verify.
8. **Interaction:** hover → pinch → `GRAB_CONFIRMED` → move → release; **repeat 3×**.
9. **Recovery:** close Godot mid-session → relaunch → bounded reconnect; cover a camera mid-grab →
   freeze → `GRAB_CANCELLED`; Ctrl-C host → restart → clean re-handshake, no orphaned lock.
10. **Soak:** leave one session running ≥15 min; watch console + status panel for reconnect storms,
    stalls, or memory growth.
11. **Shutdown:** Ctrl-C host → orderly `session_stopped`, no tracebacks; close Godot cleanly.
12. **Archive:** fill `docs/evidence/phase4/**` and the completed runbook.

> The runbook's Step 1 still says "expect 411 passed". That is a stale count from an earlier phase;
> the current expected count is **503 passed**. Do not treat the mismatch as a failure.

---

## 8. Updated task register (summary)

See `docs/PHASE4_COMPLETION_AUDIT.md` §5 for the full table. Current disposition:

| ID | Task | Status after Prompt 3 |
|---|---|---|
| P4-H1 | Install Godot 4.3 | **BLOCKED** (human) |
| P4-V1 | Headless project check | **BLOCKED** — harness ready, never run on a real engine |
| P4-V2 | Bridge ↔ Godot connect demo | **BLOCKED** — synthetic handshake green, real Godot absent |
| P4-H2 | Marker follows real hand | **BLOCKED** |
| P4-H3 | Two-reference-point verification | **BLOCKED** |
| P4-V3 | Full interaction demo | **BLOCKED** |
| P4-V4 | Disconnect/recovery demo | **BLOCKED** — code path **fixed + tested** this stage |
| P4-V5 | Cold-start runbook | **BLOCKED** — runbook exists, not executed |
| P4-C1 | Transform finalized | **BLOCKED** — no measurement; defaults retained |
| P4-D1 | Godot headless harness | **DONE (code)** — behaves correctly, exits `2` without Godot |
| P4-D2 | Latency instrumentation | **NOT IMPLEMENTED** (correctly gated) |
| P4-D3 | Attach-hooks refactor | **OPTIONAL, not done** — behaviour already covered by tests |
| P4-B1 | Godot executable absent | **OPEN BLOCKER** |
| P4-B2 | Real calibration absent | **OPEN BLOCKER** |

Prompt 3 additions to the register: the reconnect/object-lifecycle defect (now fixed) and the four
regression tests. These were development work, not acceptance evidence.

---

## 9. Remaining blockers

1. **No Godot 4.3 executable** on this machine. Blocks A-1.1, A-1.2, A-2.2 (real), A-4.1–A-4.5,
   A-5.1, A-5.3 (real), A-6.1, A-7.1, A-7.2.
2. **No calibrated physical rig / cameras.** Blocks A-0.1–A-0.3, A-2.1, A-3.1, A-3.2, A-5.2
   (real), A-5.4.
3. **No real interactive demo**, therefore P4-D2 latency is deliberately unimplemented and
   A-6.2 is NOT TESTED.
4. **Known documented gap (not a regression):** `heartbeat_timeout_s` is configured but no watchdog
   consumes `last_heartbeat_at`; a silent Godot link is not marked degraded. Recorded honestly in
   `docs/world_protocol.md`; not rewritten here.
5. **Evidence pack is empty of Phase 4 results** by necessity; structure is ready.

---

## 10. Files changed in this stage

| File | Change |
|---|---|
| `adapter/saga4_world/bridge.py` | reset stale gesture on reconnect; clear objects on disconnect |
| `tests/test_bridge.py` | reconnect reset, object discard, camera-loss freeze/cancel tests |
| `tests/test_server_e2e.py` | real-uvicorn reconnect / lock-release / re-handshake test |
| `docs/PHASE4_FINAL_ACCEPTANCE_REPORT.md` | **this report** |
| `docs/PHASE4_COMPLETION_AUDIT.md` | task register + status updated |
| `docs/testing.md` | counts updated to 503 |
| `docs/evidence/phase4/**` | evidence-pack structure (README placeholders, no results) |

No Phase 1–3 code, contracts, or working components were changed.

---

## Final statement

The SAGA 3D Phase 4 **software is implemented, regression-tested, and the last known recovery defect
is fixed**. The project is **not yet physically accepted** because Godot and the real camera rig are
absent and no real interaction, coordinate, recovery, stability, or latency evidence exists. The
correct verdict is:

> **IMPLEMENTATION COMPLETE — PHYSICAL ACCEPTANCE PENDING.**
