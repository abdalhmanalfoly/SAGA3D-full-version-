# Phase 4 / Prompt 2 — Bridge Integration & Coordinate Verification

**Date:** 2026-12-05
**Repo:** `D:\collega active\phases\saga-3d-phase-4` (branch `main`, base commit `de3c476`)
**Stage:** Phase 4, Prompt 2 only (runtime path, handshake, event handling, single transform,
confirmed defect fixes, two-point verification preparation).
**Status:** Code and automated tests complete. **Godot runtime validation is NOT RUN** — Godot
4.3 is not installed on this machine. **Physical sensor/calibration and the two-reference-point
measurement are PENDING.** No engine or hardware result is claimed anywhere in this report.

---

## 1. Scope and constraints honoured

This stage traced the complete runtime path and fixed only defects confirmed by source
inspection or by a failing/reproducible check. The following were **not** changed:

* Phase 1–3 code, contracts, event names or acknowledgement semantics.
* Validation strength (the handshake check was **added**, not weakened).
* Queue sizes, the one-client-per-session rule, batching/collapse behaviour.
* Reconnect/backoff behaviour beyond the two confirmed `world_client.gd` lifecycle bugs.
* `config/world.yaml` — no measured discrepancy exists, so no transform value was changed.

---

## 2. Actual integration path (verified by reading the code)

```
Phase 1–3 host (host/app/*)
  └─ FusionEngine.publish(FusionResult)
       └─ attach.py wrapped_create(): SessionWorld created per session and
          session.fusion.engine.subscribe(world.on_fusion_result)
            └─ SessionWorld.on_fusion_result()
                 ├─ _ingest_meta(r)                 # status/quality/world_frame_id
                 ├─ _hand_sample(r)                 # validates + rig→Godot transform (once)
                 ├─ GestureAgent.update(...)        # REAL Phase 3 agent (contract untouched)
                 ├─ _emit_gesture_out(out)          # discrete events + moves (transformed once)
                 └─ _update_status()                # derived HOST_STATUS
                      └─ WorldConnection queues (control / events / move slot / pose slot)
                           └─ server.WorldSocketSession._writer → WebSocket `/ws/world`
                                └─ godot/scripts/world_client.gd (validate + signals)
                                     └─ godot/scripts/main.gd → marker / cube / status UI
```

Key wiring facts:

* `adapter/saga4_world/attach.py` mounts `/ws/world` on the **same FastAPI app/port** as the
  Phase 1–3 host and wraps `SessionManager.create_session` / `stop_session` to attach a
  `SessionWorld` and a `SessionCoordination` per live session.
* The socket route rejects unknown/inactive sessions before registration, then runs
  `WorldSocketSession(ws, world, cfg, sid).run()`.
* `world_client.gd` is always the client; the host never dials out.
* `main.gd` is a pure consumer of validated signals. It never converts coordinates.

---

## 3. Handshake verification

### 3.1 `WORLD_HELLO` (Godot → host)

Actual required shape (Godot `_objects_state()` and `protocol.py` agree):

```json
{"protocol_version":"1.0","message_type":"WORLD_HELLO","session_id":"sess_x",
 "sequence_number":0,"timestamp_ms":1730000000000,"client_id":"godot_1",
 "objects":[{"object_id":"cube_1","position":[0.0,0.04,-1.6],"grabbable":true}]}
```

Verified:

* **First frame must be `WORLD_HELLO`.** This was **not** enforced before (defect 1 below).
  `server._handshake` now parses the frame, requires `message_type == WORLD_HELLO`, and raises
  fatal `HELLO_REQUIRED` otherwise. `HELLO_TIMEOUT` (5 s) is unchanged.
* Host validates protocol version, session id, sequence, client id pattern and objects
  (`object_id` pattern/unique, `position` = 3 finite numbers, max 16 objects).
* Declared object positions are Godot-space; `register_client` converts them **once** with the
  inverse transform and rejects non-finite/outside-volume objects.
* Exactly one client per session: a second `register_client` returns `None`, the socket gets
  fatal `WORLD_CLIENT_EXISTS` and closes.

### 3.2 `WORLD_READY` (host → Godot)

Now emits the documented top-level identity **and** the richer diagnostic block (additive, so
the existing Godot client, which reads only `host_version`, cannot break):

```json
{"protocol_version":"1.0","message_type":"WORLD_READY","session_id":"sess_x",
 "sequence_number":1,"timestamp_ms":...,
 "host_version":"saga4-world-1.0",
 "world_protocol_version":"1.0",
 "transform_fingerprint":"<fingerprint>",
 "world_frame_id":"...",
 "transform":{"source_frame":"rig","target_frame":"godot","scale":1.0,
              "fingerprint":"<same fingerprint>","translation_m":[0.0,0.0,-1.6]},
 "accepted_objects":["cube_1"]}
```

Verified:

* `transform_fingerprint` equals `transform.fingerprint` equals `WorldTransform.fingerprint()`
  (`tests/test_bridge.py::test_world_ready_carries_documented_transform_fingerprint`).
* A `HOST_STATUS` snapshot is queued immediately after `WORLD_READY` on the same control
  stream (monotonic sequence), so Godot has current state before the first pose/event.
* The fingerprint is also logged at attach (`world_session_attached`) and exposed by
  `GET /api/sessions/{id}/world-status`.

### 3.3 Session identity and status

* `parse_common` requires `session_id == bound session`; mismatch is fatal `SESSION_MISMATCH`.
* Godot independently checks `session_id` on every inbound frame and drops the whole frame on
  mismatch (`SESSION_MISMATCH`, counted, never applied).
* `HOST_STATUS` is derived by the pure `status.derive()` function, sent at most once per second
  unless a state change forces it, and always sent as the connect snapshot.
* `WORLD_STOP` is emitted on session stop; Godot surfaces `STOPPED`, releases a held object
  (`connected_changed(false)`), and enters `CLOSED` without a retry storm.

---

## 4. Event handling verification

| Case | Host behaviour | Godot behaviour | Automated evidence |
|---|---|---|---|
| Valid pose | finite + inside volume → transformed Godot `position`; raw rig value kept in `world_position_m` | `pose_valid` → marker target (lerp only) | `test_valid_pose_is_transformed_and_forwarded` |
| Invalid pose | `valid:false`, `position:null`, reason; no stale coordinate | `pose_invalid` → marker freezes/dims | `test_invalid_fusion_never_publishes_a_position` |
| Outside volume | forwarded + `POSITION_OUTSIDE_VOLUME` warning (or dropped if configured to reject) | `pose_invalid(POSITION_OUTSIDE_VOLUME)`; never trust as normal tracking | transform + bridge tests |
| Hover enter/exit | Phase 3 `HOVER_ENTER`/`HOVER_EXIT`, exactly once per transition | highlight on/off | `test_exactly_one_hover_and_one_grab` |
| Grab request | `GRAB_REQUEST` with transformed target, requires Godot ACK | accepts only if object exists, is grabbable and not held; ACK accepted/reason | `test_grab_requires_godot_ack`, real-uvicorn E2E |
| ACK rejected | host cancels: `GRAB_CANCELLED` with reason | releases locally, ACKs cancel | `test_ack_rejection_cancels_grab` |
| Grab confirmed | `GRAB_CONFIRMED` after host processes ACK | cube confirms attach | real-uvicorn E2E |
| Move | `MOVE_TARGET` only while grabbed; transformed once; collapsed newest-wins; ≤30 Hz | cube kinematic follow with local jump sanity limit | `test_move_target_only_while_grabbed`, `test_move_target_continues_the_same_event_sequence` |
| Release | `RELEASE`, exact-once; no implicit release from silence | detach with no impulse, ACK, re-declare objects | `test_release_exact_once` |
| Tracking loss | `TRACKING_LOST`; no position carried; freezes then cancels | marker lost; held object released/frozen | `test_tracking_loss_freezes_then_cancels` |
| Calibration invalid | interaction inhibited; `HOST_STATUS` not `TRACKING` | UI shows state; no fake tracking | `test_calibration_invalid_blocks_interaction` |
| Host error | `ERROR(error_code, detail, fatal)`; fatal closes 1008 | shows error; fatal stops retrying | E2E second-client / stale-sequence tests |
| Status change | `HOST_STATUS` state + detail + counters | status panel + `send_object_state()` on state change | `test_end_to_end_grab_release`, `test_world_status_exposes_gesture_state_for_operator` |
| Duplicate/discrete ordering | per-connection event stream strictly increasing | `event_id` exact-once cache (bounded 512) + per-stream sequence | `test_discrete_events_carry_monotonic_per_connection_sequence`, `test_event_sequence_is_independent_of_the_pose_stream` |

Godot validates every inbound frame before use: JSON object, protocol version, session,
control/pose/event sequence monotonicity, finite `Vector3`, known event types, non-empty
`event_id`, continuous `MOVE_TARGET` must carry a target. Invalid frames are counted and
reported, never applied.

---

## 5. Coordinate transformation analysis

### 5.1 The one transform

`adapter/saga4_world/transform.py` is the only coordinate code:

```
godot = scale * (R @ rig) + translation_m
rig   = Rᵀ @ ((godot - translation_m) / scale)
```

Defaults in `config/world.yaml` (unchanged):

```
scale = 1.0
R = [[1,0,0],[0,0,1],[0,-1,0]]      # godot = (rig_x, rig_z, -rig_y)
translation_m = [0,0,-1.6]
```

So with defaults `godot = (rig_x, rig_z, -rig_y - 1.6)`.

### 5.2 Exactly once, in the host only

| Direction | Data | Conversion | Site |
|---|---|---|---|
| rig → Godot | hand pose | `rig_to_godot` ×1 | `SessionWorld._hand_sample` |
| rig → Godot | discrete event target | `rig_to_godot` ×1 | `SessionWorld._interaction_message` via `_transform_pos` |
| rig → Godot | continuous `MOVE_TARGET` | `rig_to_godot` ×1 | `SessionWorld._emit_gesture_out` via `_transform_pos` |
| Godot → rig | declared object position | `godot_to_rig` ×1 (inverse) | `SessionWorld._register_object` |
| none | raw rig value for diagnostics | `world_position_m` / `hand_target_world_m` pass through untransformed | protocol builders |
| none | Godot scene | **no conversion** — only `Vector3` construction, lerp and kinematic follow | `world_client.gd`, `main.gd`, `hand_marker.gd`, `grabbable_cube.gd` |

A search of the Godot tree found no scale/axis/offset operation; `hand_marker.gd` only lerps
toward the host position for visual smoothness and never extrapolates.

### 5.3 Fail-closed behaviour

* `WorldTransform` raises `TransformError("NON_FINITE")` for NaN/±inf; the bridge catches it,
  counts `world_pose_reject:NON_FINITE`, and publishes no position.
* Object registration uses the inverse transform and rejects non-finite/outside-volume
  objects (`OBJECT_TRANSFORM_REJECTED` / `OBJECT_OUTSIDE_VOLUME`), so the gesture agent never
  receives a bad object.
* Godot re-checks `Vector3.is_finite()` on every position/target before emitting a signal.
* `reject_outside_volume` remains a config choice; the default forwards the pose with an
  explicit `POSITION_OUTSIDE_VOLUME` warning rather than silently clamping.

### 5.4 Fingerprint change reset

`SessionWorld._hand_sample` compares the live fingerprint with the connection's stored value.
On change it increments `world_transform_changed` and calls `gesture.reset(now,
"world transform changed")`, which cancels an active grab with `GRAB_CANCELLED` before any new
coordinate is used. Verified by
`tests/test_bridge.py::test_transform_change_resets_interaction`.

In the current build the transform is loaded **once at startup**, so a live change occurs
only after a host/config restart; the detection is a safety net (and is exercised by the
test). No transform value was changed because no physical measurement exists yet.

---

## 6. Defects fixed

### 6.1 `WORLD_HELLO` was not required as the first frame (real validation gap)

`server._handshake` accepted **any** valid client message as the hello. A client that sent
`OBJECT_STATE`, `ACK` or `HEARTBEAT` first was registered with a default `client_id` and
whatever objects happened to be present, then received `WORLD_READY` without ever announcing
itself. A broken/confused client could therefore be treated as connected.

**Fix:** `_handshake` now requires `message_type == WORLD_HELLO`; otherwise it raises the new
fatal `HELLO_REQUIRED`. `HELLO_REQUIRED` was added to `FATAL_CODES`; the client receives
`ERROR(HELLO_REQUIRED, fatal)` and the socket closes (1008). No registration occurs.
**Test:** `tests/test_server_e2e.py::test_first_client_frame_must_be_world_hello` (real uvicorn
+ real WebSocket) asserts the error, the fatal flag, the close, and `worlds[sid].conn is None`.

### 6.2 `WORLD_READY` did not carry the documented top-level handshake fields

`docs/world_protocol.md`/`docs/coordinates.md` documented `world_protocol_version` and
`transform_fingerprint` at the top level; the code only sent a nested
`transform.fingerprint`.

**Fix (additive, client-safe):** `bridge.register_client` now sends both top-level fields and
keeps the nested `transform` details. The Godot client reads only `host_version` here, so
nothing breaks. **Test:**
`tests/test_bridge.py::test_world_ready_carries_documented_transform_fingerprint` asserts the
protocol version, the top-level fingerprint, the nested fingerprint equality, and accepted
objects.

### 6.3 Godot left `_open = true` after `WORLD_STOP` / fatal error

After `set_regime_idle()` (or the fatal-error branch) the peer was closed but `_open` stayed
`true`. A later `set_session(new_sid)` connected successfully, but the first `STATE_OPEN`
frame took the `if not _open` branch as false, so **`WORLD_HELLO` was never sent** and the new
session could never reach `WORLD_READY`.

**Fix:** `set_session()` clears `_open` and closes any non-closed peer before connecting
(Godot 4.3 `connect_to_url()` accepts `STATE_CLOSING` and `_clear()` resets the peer);
`set_regime_idle()` clears `_open`; the fatal-error branch now routes through
`set_regime_idle()` instead of duplicating `CLOSED` + `close()`.

### 6.4 A requested clean close was never flushed

`_process()` returned immediately whenever `_regime == "CLOSED"`, before `_peer.poll()`.
Godot 4.3's `WebSocketPeer.close()` only advances the closing handshake inside `poll()` (the
peer stays `STATE_CLOSING`), so a `WORLD_STOP`/fatal close could never complete cleanly.

**Fix:** the `CLOSED` branch still calls `_peer.poll()` and returns; it does not reconnect.
The empty-session branch (`set_session("")` after a stop) also polls once per frame so the
close it initiated can finish. `STATE_CLOSED` polling is a no-op in the engine, so this is
safe.

### 6.5 Documentation defects corrected

* The `WORLD_HELLO` example listed `seen` and `grabbable_conflict`; the strict
  client→host validator rejects unknown object fields. The example now matches the real
  `{object_id, position, grabbable}` shape.
* `heartbeat_timeout_s` was documented as marking the link degraded. It is **not enforced**
  (no watchdog consumes `last_heartbeat_at`). This is now documented as a known gap instead
  of a false claim; no heartbeat code was rewritten.
* The framing note now states the actual asymmetry: unknown client→host fields are rejected;
  Godot ignores unknown host→Godot fields for forward compatibility.
* `INTERACTION_EVENT`/`HOST_STATUS` tables now name the real payload fields (`hand_target`,
  `hand_target_world_m`, `gesture_state`, `interaction_id`, …) and the `STOPPED` state.

All other inspected paths (reconnect backoff, heartbeat send/ACK, queue collapse, one-client
rule, ACK discipline) were internally consistent; they were left untouched.

---

## 7. Exact validation results

| Check | Command | Result |
|---|---|---|
| Python (full, incl. real-uvicorn E2E) | `.venv/Scripts/python.exe -m pytest -q -o addopts="" --timeout=120` | **499 passed**, 1 warning, 52.89 s (baseline 497 + 2 new) |
| Adapter subset (bridge/protocol/E2E) | same pytest on `tests/test_bridge.py tests/test_protocol.py tests/test_server_e2e.py` | **47 passed**, 12.17 s |
| JavaScript | `node --test sensor-client/tests/*.test.mjs` | **28 passed**, 0 failed |
| Godot harness | `.venv/Scripts/python.exe scripts/check_godot.py` | **NOT RUN** — exit `2`, executable not found |

New tests added this stage:

* `tests/test_bridge.py::test_world_ready_carries_documented_transform_fingerprint`
* `tests/test_server_e2e.py::test_first_client_frame_must_be_world_hello`

Godot version/import/parse/smoke and any real Godot connection test remain **NOT RUN**.
No Godot result is claimed. Physical sensors, calibration and the two-point measurement
remain **PENDING**.

---

## 8. Manual verification instructions (for the operator)

### 8.1 Godot availability and smoke check (do this first)

```bat
set SAGA_GODOT_EXE=C:\Tools\Godot_v4.3-stable_win64.exe
.venv\Scripts\python scripts\check_godot.py
.venv\Scripts\python scripts\check_godot.py --smoke
```

Expect exit `0` for both. Record the version line and the `SCENE_SMOKE_PASS` line as evidence.

### 8.2 Start host and session

```bat
.venv\Scripts\python scripts\run_host.py --session demo1
```

Open `http://127.0.0.1:8765/client/`, start the two camera pages, and complete physical
calibration. A session without registered/calibrated sensors correctly stays inhibited.

### 8.3 Connect Godot and verify the handshake

```bat
cd godot
"C:\path\to\Godot_v4.3-stable_win64.exe" --path . -- --session=demo1
```

Expected:

1. Status panel changes from connection attempt to **`WORLD_READY`**.
2. Host log contains `world_session_attached` with `transform=<fingerprint>`.
3. `GET /api/sessions/demo1/world-status` shows `transform_fingerprint` equal to that value.
4. Start a second Godot for the same session → it gets `ERROR(WORLD_CLIENT_EXISTS, fatal)` and
   closes; the first stays connected.

To prove the new handshake guard manually, a client that sends anything other than
`WORLD_HELLO` first now gets `ERROR(HELLO_REQUIRED, fatal)` and the socket closes. (The
automated real-uvicorn test does this with a `HEARTBEAT` first frame.)

### 8.4 Two-reference-point transform verification

Follow `docs/coordinates.md` §“Two-reference-point verification”. In short:

1. Choose two static physical points inside the calibrated volume, **≥ 0.5 m apart and at
   different heights**.
2. For each point, put the tracked hand at the point and record:
   * **raw rig** – `GET /api/sessions/demo1/fusion` → `latest.wrist.world_xyz_m`;
   * **expected Godot** – apply the documented defaults `godot = (x, z, -y - 1.6)`
     (or the formula/`R` in `config/world.yaml`);
   * **observed Godot** – the hand marker's scene position from the editor's Remote scene
     tree (`HandMarker.global_position`) at rest, or the last `POSE_UPDATE.position`.
3. Record the per-axis delta.

| Point | rig `world_xyz_m` | expected Godot | observed Godot | delta |
|---|---|---|---|---|
| P1 | | | | |
| P2 | | | | |

Interpretation: one point fixes translation; two confirm rotation/scale. If P2 disagrees by
more than a few centimetres, the likely cause is a camera-mount rotation (often 90° about one
axis). **Only then** edit the `transform.rotation` / `translation_m` in `config/world.yaml`,
restart the host, and repeat both points. Do not patch coordinates in Godot or in the bridge.

**`config/world.yaml` was not modified** in this stage: there is no measured discrepancy yet,
and inventing values would violate the stage constraints.

### 8.5 Event walk-through (after the transform check)

With a real hand and the cube visible:

1. Move the open hand into reach → marker follows; status shows tracking/hover.
2. Pinch → `GRAB_REQUEST`; Godot ACKs; `GRAB_CONFIRMED`; cube attaches.
3. Move while pinched → cube follows within the jump limit.
4. Open the hand / move out of reach → `RELEASE`; cube detaches without impulse.
5. Pull the hand out of the tracked volume → `TRACKING_LOST`; marker freezes and any held
   object is released/cancelled.
6. Override a grab to fail (e.g. point at a non-grabbable object) → `GRAB_CANCELLED` with a
   reason; nothing is left attached.
7. Stop the session → `WORLD_STOP`; Godot shows `STOPPED`, releases, and does not retry.

Record timestamps/log lines/screenshots as the Phase 4 evidence pack requires.

---

## 9. Remaining blockers / not-run items

1. **Godot 4.3 is not installed on this machine.**
   * Version check, import, per-script parse, scene smoke and real WebSocket connection are
     **NOT RUN**. `scripts/check_godot.py` exits `2`.
   * The `world_client.gd` lifecycle fixes are verified against the Godot 4.3 source
     semantics (`connect_to_url` accepts `STATE_CLOSING`; `poll()` drives `close()`), not by
     executing the engine.
2. **No physical sensors, calibration or hand data.** Real fusion, real pose quality, the
   calibration gate, and the two-reference-point measurement are **PENDING**.
3. **Heartbeat watchdog is not implemented.** `heartbeat_timeout_s` is configured but unused;
   a silent Godot link is not marked degraded. Documented as a known gap; not rewritten here.
4. **Transform defaults remain unvalidated on hardware.** `config/world.yaml` is unchanged
   until a real measurement justifies a correction.
5. **No final acceptance campaign started** — this report deliberately stops at Prompt 2.

---

## 10. Files touched in this stage

| File | Change |
|---|---|
| `adapter/saga4_world/server.py` | require `WORLD_HELLO` as first frame; new fatal `HELLO_REQUIRED` |
| `adapter/saga4_world/bridge.py` | `WORLD_READY` top-level `world_protocol_version` + `transform_fingerprint` (nested block retained) |
| `godot/scripts/world_client.gd` | reset `_open` on session change/stop; close stale peer before reconnect; poll `CLOSED` so clean close flushes; fatal path reuses `set_regime_idle()` |
| `docs/world_protocol.md` | corrected hello example, exact ready payload, `HELLO_REQUIRED`, heartbeat gap, field-strictness asymmetry |
| `docs/coordinates.md` | exact fusion/marker read paths, restart note, fingerprint-reset verification note |
| `docs/testing.md` | test count 499, new handshake E2E listed |
| `tests/test_bridge.py` | WORLD_READY payload/fingerprint test |
| `tests/test_server_e2e.py` | non-HELLO first-frame E2E test |
| `docs/PHASE4_PROMPT2_REPORT.md` | this report |

Prompt 1 changes (`scripts/check_godot.py`, `godot/tests/scene_smoke.gd`,
`tests/test_check_godot.py`, `docs/PHASE4_PROMPT1_REPORT.md`, docs/setup/testing) remain part
of the same uncommitted working tree and were not reverted.
