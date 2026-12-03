# SAGA 3D Phase 2 live calibration runbook (Sensor page)

Scope: calibrate **real cameras** for the live stereo assistant using the existing Phase 2 services.
This runbook does **not** use the public OpenCV dataset or the synthetic example rig as physical
ground truth. Those are software-validation inputs only; see
`docs/SAGA3D_PHASE2_OFFLINE_CALIBRATION_REPORT.md` for the evidence they actually support.

Status: the workflow is implemented and tested with synthetic/fake observations. No real camera,
printed board, measured square size or physical hand observation exists in this workspace. A physical
run by the operator is still required before the assistant's geometry, confidence or readiness may be
trusted.

## 0. Principles

* The browser sends **numeric landmarks only** over the unchanged `/ws/sensor` protocol. No image or
  video is uploaded by the sensor page.
* Calibration frames are downloaded to the **local device** only. The host only receives a small
  numeric manifest when the operator explicitly marks a saved frame.
* The assistant reads landmarks already buffered by the host. Geometry comes only from valid
  `CalibrationArtifact` files. Missing, invalid, synthetic, size-mismatched or incompatible-rig
  artifacts produce an unavailable/recalibration state, never a fabricated baseline or green light.
* A physical camera move cannot be inferred from image content. Invalidate manually and recalibrate
  the whole rig.
* The capture-pair manifest is **bookkeeping**, not a calibration artifact and not proof that the
  images contain a valid board.

## 1. Setup

1. Use one host process with the project venv. On Windows/Git Bash:

   ```bash
   scripts/run_host.sh
   ```

   The script serves `/client/`, REST and `/ws/sensor` on port 8765 by default. Phones require HTTPS;
   set `SAGA_TLS_CERT` and `SAGA_TLS_KEY` (see `docs/setup.md`). `http://localhost:8765/client/` is
   acceptable for a local desktop browser.

2. Open the operator page (`/client/operator.html`) and create a session. Note the session code.

3. Open `/client/` on **two devices/tabs**, enter the same session code and press **Start**. Two tabs
   on one machine usually cannot share one webcam; use two physical cameras/devices. Expect two
   different sensor ids and both sensors `online`.

4. Fix the cameras on tripods in their final positions. Do not change zoom, focus, orientation or
   stream resolution after calibration begins. Lock exposure/focus where the device allows it.

5. Print a flat, rigid **odd × even** checkerboard (default 9 × 6 inner corners), measure the square
   edge with calipers, and record it in metres. The CLI default of `0.040` m is only a default; pass
   the **measured** value with `--square-size-m`. A 1 % square error becomes a 1 % scale error.

6. Confirm the active rig and calibration directory. Defaults are `calibration/` and rig id
   `default_rig`, so artifacts live under `calibration/default_rig/`. Override with
   `SAGA_CALIBRATION_DIR`, `SAGA_RIG_ID`, or the CLI `--calibration-dir` / `--rig-id` flags. Keep
   `SAGA_ALLOW_SYNTHETIC_CALIBRATION=0` for a real run.

## 2. Capture local frames and atomic numeric pair marks

### 2.1 Intrinsic frames (per camera, not paired)

On each sensor page, with the camera running, show the board at varied positions, distances and tilts
(±15–40°), covering image corners and edges. Press **Save calibration frame** at least 15 times per
camera. Each click downloads `<sensor_id>_<W>x<H>_<time>.png` to that device; the browser network tab
shows no image upload. Do not use the phone's photo app: its crop, resolution and field of view can
differ from the stream. USB webcams can alternatively use
`.venv\Scripts\python.exe scripts\calibrate.py capture --device 0 --out <DIR> ...` (untested here).

Copy the intrinsic PNGs for each camera into separate local folders for the CLI, for example
`captures/phone_left/intrinsics/` and `captures/phone_right/intrinsics/`. The host never copies them
for you.

### 2.2 Shared-board reference frames and the pair token

For the rig step, at least 2–5 stills per camera must show the **same static board** in the intended
shared workspace. To coordinate one left/right reference pair:

1. On the first sensor page, type a shared token (or copy the generated one), e.g. `pair_rig_ref_01`.
   On the second page, type the **same** token. Tokens accept 4–64 letters, digits, `_` or `-`.
2. On each page, hold the board in the shared workspace, press **Save calibration frame**, then press
   **Mark saved frame in pair**. The mark sends only `pair_token`, `session_id`, `sensor_id`, the
   local filename, image dimensions and `captured_at_ms` to
   `POST /api/sessions/{session_id}/calibration/capture-mark`.
3. After the second mark, the page reports `complete`. One immutable
   `calibration/<rig_id>/capture_pairs/<pair_token>/pair.json` is committed atomically. It lists both
   local filename references and `images_uploaded: false`.

Properties of the manifest:

* Two **distinct registered sensors in the same active session** are required.
* A token cannot be reused for another session; a conflicting mark or existing pair returns HTTP 409.
  Use a new token for a new pair instead of overwriting.
* No image bytes, video or landmarks are stored in the pair directory. No calibration artifact or
  `history/` entry is touched.
* `pair.json` is not consumed by `scripts/calibrate.py` and does not prove board quality or
  simultaneity. Use it to identify the two local PNGs you then copy into
  `captures/phone_left/reference/` and `captures/phone_right/reference/`.

## 3. Run the existing calibration services

All commands run from the repository root with the project venv.

```powershell
.venv\Scripts\python.exe scripts\calibrate.py intrinsics --camera-id phone_left --images captures\phone_left\intrinsics --pattern 9x6 --square-size-m 0.040
.venv\Scripts\python.exe scripts\calibrate.py intrinsics --camera-id phone_right --images captures\phone_right\intrinsics --pattern 9x6 --square-size-m 0.040
```

Check the reported usable/rejected images, RMS, coverage and tilt spread. The service refuses too few
usable images or RMS above the configured quality limit. Fix the captures rather than weakening the
gate.

```powershell
.venv\Scripts\python.exe scripts\calibrate.py rig `
  --camera phone_left=calibration\intrinsics\phone_left__640x480.json:captures\phone_left\reference `
  --camera phone_right=calibration\intrinsics\phone_right__640x480.json:captures\phone_right\reference `
  --world-frame-id board_frame --pattern 9x6 --square-size-m 0.040
```

Use the actual intrinsic filenames (resolution is part of the name) and your **measured** square size.
The reference images must come from the same static board placement; all artifacts from one run share
a `rig_calibration_id`. Inspect the printed rig cross-check (board corners triangulated from camera
pairs vs known board geometry). It is an internal consistency check, not physical ground truth.

```powershell
.venv\Scripts\python.exe scripts\calibrate.py inspect
```

`inspect` exits 0 only when at least two valid, size-matching, mutually compatible cameras exist. If a
camera is synthetic, invalidated or from a different rig session, it is reported by name and excluded.

## 4. Bind sensors, reload and verify the assistant

Session sensor ids are session-local; calibrations belong to physical camera ids. If a sensor id
already equals its camera id the binding is automatic. Otherwise bind it in the operator page or:

```bash
curl -X POST http://localhost:8765/api/sessions/<session_id>/calibration/bindings \
  -H 'content-type: application/json' \
  -d '{"sensor_id":"sensor_01","camera_id":"phone_left"}'
```

Press **Reload calibration** on either sensor page (or call
`POST /api/sessions/{session_id}/calibration/reload`). Then inspect the assistant panel:

| Field | Expected for a usable rig |
|---|---|
| `calibration_validity.state` | `STEREO_CALIBRATION_VALID` |
| `geometry.baseline_m` / `relative_rotation_deg` | Finite values from the artifacts; no fabricated default |
| `geometry.rig` and `world_frame_id` | The ids written by the rig run (e.g. `default_rig`, `board_frame`) |
| `geometry.source` | `operator_calibration` |
| Metric cards 1–5 | `OK` only when their measured gates pass |
| Readiness banner | Green only when every stated green-light condition passes |
| Guidance | `KEEP_POSITION` only when `assessment.ok`; otherwise an evidence-based code |

Check `GET /api/sessions/{session_id}/fusion` and `GET /api/sessions/{session_id}/stereo-assistant`
for the raw numeric detail. Raw rejected-message counts and recent errors are also included in the
assistant response.

## 5. Physical accuracy validation (mandatory)

Software gates do not establish physical accuracy. Perform this before trusting metres or guidance:

1. Mark a real point at a measured world position in the calibration frame (for example a board corner
   `X = col · square_size_m`, `Y = row · square_size_m`, `Z = 0`).
2. Hold the wrist/marker there with both cameras running; record a session. Ensure the
   `logging.save_landmark_events` master switch is enabled so `logs/sessions/<id>/fusion.jsonl` is
   written.
3. Measure statistics against the known point:

   ```powershell
   .venv\Scripts\python.exe scripts\calibrate.py accuracy --fusion-log logs\sessions\<session_id>\fusion.jsonl --truth 0.12,0.08,0 --target wrist
   ```

4. Repeat at **≥ 5 locations × ≥ 30 samples**, with and without one camera occluded. Report mean,
   median, P95, max, repeatability, bias and valid fraction. Also measure actual inter-phone skew with
   a moving hand and re-tune `config/fusion.yaml` and `config/live_assistant.yaml` thresholds from
   those observations. Do not assume a 5 cm error; measure it.

The offline public-image report passes all seven software gates, but its square size is **assumed**
25 mm and its baseline/rotation are not physical targets. It does not replace this step.

## 6. Invalidation and recalibration after a change

If a camera moves, is replaced, zooms, changes focus, or changes image size/orientation:

1. Press **Invalidate this camera** on that sensor page (confirm the reason), or use
   `POST /api/sessions/{session_id}/calibration/invalidate` with `camera_id` or a bound `sensor_id`,
   or `.venv\Scripts\python.exe scripts\calibrate.py invalidate --camera-id <id> --reason "..."`.
2. The artifact is marked invalid on disk and refused after a host restart. Image size/orientation
   changes are detected automatically as `DIMENSION_MISMATCH`. Physical motion is **not** detected
   from images.
3. Recalibrate the **whole rig** (section 3) against the same board setup. Recalibrating one camera
   alone produces a different `rig_calibration_id` and is rejected as `INCOMPATIBLE_RIG`.
4. Press **Reload calibration** and repeat sections 4–5. Previous artifacts remain in
   `calibration/<rig_id>/history/`; nothing is silently overwritten. Use a new `pair_token` for new
   capture marks.

## 7. Troubleshooting

| Observation | Likely cause | Action |
|---|---|---|
| Assistant banner gray, `NOT_CALIBRATED` | No usable artifacts for the rig | Run section 3 and reload |
| `INTRINSICS_ONLY_OR_INCOMPATIBLE_RIG` | Too few usable cameras, or different `rig_calibration_id`s | Recalibrate the whole rig; bind sensors to camera ids |
| `RECALIBRATION_REQUIRED` | Invalidated, corrupt, synthetic-refused, size-mismatched or incompatible artifact | Read `resolved[]`/`summary`; revalidate or recalibrate; reload |
| `DIMENSION_MISMATCH` | Stream W×H/orientation differs from calibration | Restore the exact stream settings or recalibrate |
| Epipolar card `LOW`, guidance `RECALIBRATE` | Geometry does not explain current correspondences | Verify calibration/board/camera motion; do not just move cameras |
| Visibility `LOW`, guidance `IMPROVE_DETECTION` | Missing/ambiguous landmarks, `no_hand`, or hand-label disagreement | Improve lighting/occlusion, ensure one participant, verify handedness config (`flip_handedness`) |
| Sync `DEGRADED`, guidance `FIX_SYNC` | Capture skew or stale observations | Check Wi-Fi/CPU/clock offsets; do not infer a camera move |
| Volume `LOW`, guidance `MOVE_FOR_VOLUME` | Configured workspace not sufficiently visible in one calibrated camera | Follow the evidence-based direction, then invalidate and recalibrate; or revise the operator-defined workspace |
| No green despite good geometry | At least one required gate or `reasons[]` failed | Read the failed condition keys in `assessment.green_light.missing` |
| Capture mark HTTP 409 | Token reused/conflicting or pair already complete | Use a new token; do not overwrite metadata |
| Unknown sensor 404 on capture mark | Sensor not registered in that active session | Start both sensor pages and retry |
| Rejected observations / sequence gaps | Existing ingress rejected stale, out-of-order or rate-limited messages | Inspect `recent_errors` and per-sensor counters; fix transport/detector load |

## 8. Privacy and scope

The manifest contains filenames, dimensions and timestamps only. Do not rename or upload the local
PNGs through this workflow. Keep private captures out of any GitHub publication; the repository's
`.gitignore` excludes capture/image directories. The assistant adds no authentication and no new
WebSocket message; use the existing Origin policy and TLS setup for deployment.
