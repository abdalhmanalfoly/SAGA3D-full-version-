# SAGA3D Physical Calibration Workflow (DEPRECATED / REMOVED)

> **Status: retired.** This document describes the former checkerboard / physical-calibration workflow.
> That workflow is **not** part of SAGA 3D any more.
>
> - There is **one official calibration**: the canonical rig at `calibration/research_dataset_rig/`
>   (real public OpenCV stereo dataset provenance). It is auto-loaded by the host at startup.
> - The host never asks for checkerboard captures, never blocks on "not calibrated", and never offers a
>   source-selection or physical-calibration UI/API.
> - The endpoints/modules described below (`/physical-calibration*`, capture-mark, `PhysicalCalibrationManager`,
>   `capture_pairs`) have been removed.
>
> Use these current references instead:
> - `docs/CANONICAL_CALIBRATION_MIGRATION.md` — what changed and why.
> - `docs/CANONICAL_CALIBRATION_VERIFICATION.md` — verification evidence.
> - `docs/spatial.md` — current live operator procedure (no checkerboard step).
> - `calibration/research_dataset_rig/provenance/dataset_profile.json` — provenance (numbers unchanged).

The original content is retained below only as historical record of the removed design; it must not be used
as the current operator procedure.

---
## Historical content (removed design)

The sections below described a guided physical checkerboard workflow that no longer exists in code. Key
removed surfaces: `PhysicalCalibrationManager`, `/api/sessions/{id}/physical-calibration*`,
`/api/sessions/{id}/calibration/capture-mark`, the sensor-page physical workflow UI, and the
`scripts/calibrate.py` capture/intrinsics/rig subcommands. The canonical calibration is now fixed and
auto-loaded; physical accuracy is validated by measurement against known points, not by this workflow.

# SAGA3D Physical Calibration Workflow

## Scope

This report documents the implemented physical-camera calibration workflow for SAGA 3D Phase 4. It covers the phone-open flow, what is automatic versus guided, how a shared 3D coordinate system is established, profile storage/reuse, readiness criteria/UI, automated validation, and remaining physical-device testing.

**No real physical Android camera calibration was performed in this environment.** No real physical camera observations were used to claim physical calibration success. Automated tests that exercise the physical workflow use real public OpenCV checkerboard images only as software workflow inputs; they validate pipeline behavior, not physical-device calibration.

## What Was Implemented

### 1. Physical camera identity (automatic, not geometric calibration)

- `CameraInfo` in `host/app/schemas/messages.py` now accepts optional `profile_key` and `label` fields. Phase 1 compatibility is preserved: fields are optional, schema remains `extra="forbid"`, unknown required fields are still rejected.
- `sensor-client/src/protocol.js` mirrors the optional fields and accepts missing `profile_key`/`label` for backward compatibility.
- `sensor-client/src/app.js` generates/persists a stable profile key per camera facing in `localStorage` (`saga_camera_profile_<facing>`), derives a human-readable label, and sends identity in HELLO capabilities. It updates capabilities after camera start with actual resolution.
- `host/app/sensor_registry.py` stores `camera_profile_key`, `camera_label`, `camera_facing` on `SensorRecord`, captures them during HELLO registration/resume, and exposes them in sensor snapshots. Snapshot image falls back to HELLO capability camera dimensions when no observation image has been received yet.
- `host/app/spatial/service.py` auto-binds a physical sensor to its `profile_key` camera identity when the sensor reports it (`auto_bind_sensor`), and auto-binds on observation ingest. `host/app/websocket_handler.py` also auto-binds after registration.

**Important:** profile key/camera identity is stream/profile identification only. It does not create or imply geometric calibration.

### 2. Guided physical calibration backend

New module: `host/app/spatial/physical_calibration.py` (`PhysicalCalibrationManager`).

It provides:

- **Intrinsic frame upload** (`save_intrinsic_frame`): accepts base64-uploaded image bytes, decodes image, runs OpenCV checkerboard detection via existing `calibration_tool.detect_corners`, stores frame under `calibration/physical_work/<rig_id>/<profile_key>/intrinsic_frames/`.
- **Intrinsic calibration** (`calibrate_intrinsics`): loads detected samples through existing `calibration_tool.load_samples`/`calibrate_intrinsics`, enforces existing quality thresholds (`CalibrationQualityCfg`), saves reusable intrinsics via existing `CalibrationStore.save_intrinsics`, writes result metadata. Uses real OpenCV calibration; no fabricated intrinsics.
- **Stereo frame upload** (`save_stereo_frame`): stores left/right checkerboard frames for a pair token with detected corners.
- **Stereo calibration** (`calibrate_stereo`): loads matching intrinsics for both cameras at the pair resolution, runs existing `calibration_tool.calibrate_rig` (shared board/world frame via PnP, rig cross-check/quality validation), saves rig camera artifacts through existing `CalibrationStore.save_camera`. Establishes real extrinsics in a shared rig frame.
- **Workflow status** (`workflow_status`/`camera_status`): reports per-camera identity, resolution, intrinsic/extrinsic status, compatibility, quality, missing requirements, and next action. States: `DETECTING`, `NEEDS_INTRINSICS`, `NEEDS_STEREO_CALIBRATION`, `VALIDATING`, `READY`, `ERROR`.

Storage layout (under configured calibration root):

- `physical_work/<rig_id>/<profile_key>/intrinsic_frames/*.png`
- `physical_work/<rig_id>/<profile_key>/intrinsic_result.json`
- `physical_work/<rig_id>/stereo_pairs/<pair_token>/{left,right}.json` + images
- `physical_work/<rig_id>/stereo_pairs/last_stereo_result.json`
- Reusable intrinsics: `intrinsics/<camera_id>__<WxH>.json` (existing store)
- Rig camera artifacts: `<rig_id>/<camera_id>.json` (existing store)

### 3. REST API (no WS protocol change)

Added to `host/app/main.py`:

- `GET /api/sessions/{session_id}/physical-calibration` - workflow status. Auto-binds matching profile keys. Escalates `VALIDATING` to `READY` only when live assistant reports `physical_device_ready` and green-light ready.
- `POST /api/sessions/{session_id}/physical-calibration/auto-bind`
- `POST /api/sessions/{session_id}/physical-calibration/upload-intrinsic-frame`
- `POST /api/sessions/{session_id}/physical-calibration/calibrate-intrinsics`
- `POST /api/sessions/{session_id}/physical-calibration/upload-stereo-frame`
- `POST /api/sessions/{session_id}/physical-calibration/calibrate-stereo`

Guards:

- Physical calibration endpoints are refused in `research_dataset` calibration source mode (`409`), preventing dataset/physical mixing.
- Physical workflow status in dataset mode returns `ERROR` with `dataset_calibration_used=true`, `physical_calibration_used=false`.
- Image uploads are base64 JSON payloads (no multipart dependency), size-limited.

### 4. Sensor page guided workflow UI

Updated `sensor-client/index.html`, `sensor-client/src/app.js`, `sensor-client/styles.css`:

- Physical calibration workflow panel shows workflow state, camera identity, resolution, intrinsic/extrinsic status, stereo compatibility, calibration quality, missing requirements, and next action.
- Actions: capture intrinsic frame, calibrate intrinsics, capture stereo pair frame (left/right role), calibrate stereo. Uses current camera frame captured locally in browser and uploads base64 for calibration.
- Polls `/physical-calibration` while in physical mode; hidden in research dataset mode.
- Displays clear states: `DETECTING`, `NEEDS_INTRINSICS`, `NEEDS_STEREO_CALIBRATION`, `VALIDATING`, `READY`, `ERROR`.

## Phone-Open Flow (Current Behavior)

1. **Phone opens sensor page** (`/client`): client loads config, creates/restores stable `client_id` (sessionStorage) and camera `profile_key` per facing (localStorage).
2. **User starts camera/session**: client requests camera permission, starts MediaPipe inference, opens WebSocket, sends HELLO with capabilities including camera facing/resolution/profile key/label.
3. **Host registers sensor**: `SensorRegistry` registers/resumes sensor record, stores camera identity hints, returns REGISTERED. WebSocket handler auto-binds profile key; fusion service can auto-bind on observation ingest.
4. **Workflow detects camera**: UI polls `/physical-calibration`; status reports camera identity, resolution, binding, intrinsic/extrinsic status, missing requirements, next action.
5. **Needs intrinsics**: user captures checkerboard frames from the live camera (guided button). Each upload runs checkerboard detection and reports accept/reject. User runs intrinsic calibration when enough good frames exist; server computes real intrinsics via OpenCV and saves reusable intrinsic artifact.
6. **Needs stereo calibration**: with two cameras connected and intrinsic-ready, user captures synchronized checkerboard pair frames (same pair token, left/right roles from each phone) and runs stereo calibration. Server computes shared-frame extrinsics via existing `calibrate_rig` and saves rig artifacts.
7. **Validating/Ready**: workflow becomes `VALIDATING` when calibration can triangulate. It becomes `READY` only when live assistant reports `physical_device_ready` and green-light checks pass. Live landmark observations continue over existing WS; no second protocol.

## Is Calibration Genuinely Automatic?

**Partly automatic, partly guided.** It is not a one-click fully automatic physical calibration from arbitrary scenes, because reliable checkerboard observations and physical setup are required.

Automatic:

- Camera/profile identity generation and persistence on client.
- HELLO capability reporting of camera identity/resolution.
- Host-side sensor registration, profile exposure, and auto-binding by profile key.
- Workflow state evaluation, missing-requirement detection, and next-action guidance.
- Calibration artifact loading/reuse by profile key and resolution.
- Dataset/physical source isolation and safety guards.

Guided/user-required:

- User must show a real checkerboard to each camera.
- User must capture intrinsic frames (multiple views) and trigger intrinsic calibration.
- User must capture synchronized/paired checkerboard observations for stereo extrinsic calibration and trigger stereo calibration.
- User must ensure physical setup quality (sharpness, coverage, stable rig, correct resolution/orientation).

Not automatic/fabricated:

- No synthetic intrinsics/extrinsics are generated.
- No dataset artifact is reused as physical readiness.
- No `READY` without real calibration artifacts and passing checks.

## Parameters: Auto-Obtained vs Guided

Auto-obtained from client/runtime:

- Camera facing, live resolution, profile key, label, user agent.
- Session/sensor identity, connection state, observation timestamps/health.

Computed by existing calibration services from user-captured checkerboard observations:

- Intrinsic matrix `K`, distortion coefficients, per-view errors, RMS, coverage, tilt spread.
- Stereo/shared-frame extrinsics (`R`, `t`) via board PnP/rig calibration; baseline and quality metrics.
- Rig compatibility/cross-check report through existing calibration store checks.

User-guided/configured:

- Checkerboard capture timing/coverage/pose diversity.
- Stereo pair capture (same pair token, left/right roles).
- Checkerboard square size (`square_m`, default `0.025 m`) - must match the physical printed board for metric scale.
- Camera placement/resolution/orientation stability.

## Shared 3D Coordinate System

Stereo extrinsics are established by `PhysicalCalibrationManager.calibrate_stereo`, which calls existing `calibration_tool.calibrate_rig`. This uses the existing board-PnP/shared-frame calibration method: both cameras observe the same checkerboard, each camera pose is solved relative to the board/world frame, and artifacts are saved as rig camera calibrations. The resulting rig artifacts are loaded by the existing `CalibrationStore`/`CalibrationRegistry` and consumed by existing geometry/fusion/live assistant services.

The workflow does not invent a second coordinate system; it produces real artifacts for the existing Phase 2/4 spatial pipeline. Metric scale is meaningful only when `square_m` matches the physical board.

## Profile Storage and Reuse

- Intrinsic artifacts are saved through `CalibrationStore.save_intrinsics` under `calibration/intrinsics/<camera_id>__<WxH>.json`.
- Rig/stereo artifacts are saved through `CalibrationStore.save_camera` under `calibration/<rig_id>/<camera_id>.json` with history preservation by existing store behavior.
- Physical workflow metadata is stored under `calibration/physical_work/<rig_id>/...`.
- Camera identity/profile key is persisted client-side per facing in `localStorage`; host stores reported profile key/label/facing on sensor records and exposes in snapshots.
- Auto-bind reuses profile key when matching calibration/profile artifacts exist. Resolution mismatches are reported as `resolution_mismatch`/error; they do not silently pass.

## READY Criteria / UI State

Workflow state is reported by `/api/sessions/{id}/physical-calibration`:

- `DETECTING`: no usable camera/profile state yet.
- `NEEDS_INTRINSICS`: missing/insufficient intrinsic calibration for connected camera(s).
- `NEEDS_STEREO_CALIBRATION`: intrinsics present but stereo extrinsics/compatibility missing.
- `VALIDATING`: calibration artifacts can triangulate; live checks still required.
- `READY`: calibration can triangulate and live assistant reports `physical_device_ready` with green-light ready.
- `ERROR`: invalid artifact, resolution mismatch, dataset-mode physical workflow request, or other blocking issue.

`READY` is only reported when all are true:

1. Calibration source is physical (`default_rig` physical workflow, not research dataset).
2. Both required physical cameras have valid intrinsic calibration for the active resolution/configuration.
3. Valid relative extrinsic/stereo calibration exists for the actual connected physical camera profiles.
4. Compatible image dimensions/configurations and rig checks pass (`can_triangulate`).
5. Live assistant green-light/`physical_device_ready` passes.

Dataset replay never reports physical device readiness.

## Actual Phone Testing

**Not performed.** This environment did not run real Android phones against the workflow, and no real physical camera observations were captured. Therefore this report does not claim real physical calibration passed.

## Automated Validation

Executed in this workspace:

- `node --test sensor-client/tests/protocol.test.mjs sensor-client/tests/assistant_panel.test.mjs` - **15 pass, 0 fail**.
- `pytest host/tests/test_physical_calibration_workflow.py -q --timeout=120` - **8 pass, 0 fail**.
- `pytest host/tests -q` - **full host suite passed** (all green; warning only: Starlette httpx2 deprecation).
- `node --test sensor-client/tests/*.test.mjs` - **28 pass, 0 fail**.

New physical workflow tests (`host/tests/test_physical_calibration_workflow.py`) cover:

- one physical phone detected and needs intrinsics;
- two physical phones guided intrinsic + stereo calibration workflow (using real public checkerboard images as software workflow inputs, not physical hardware proof);
- physical workflow rejects dataset mode / reports dataset isolation;
- resolution mismatch reported before calibration;
- camera identification exposed in workflow;
- intrinsic profile loading and resolution mismatch with actual calibrated intrinsics;
- disconnect/reconnect preserves workflow/reporting;
- dataset/physical isolation and no physical readiness from dataset mode.

## Remaining Physical Testing

Still required on real hardware:

1. **Two Android phones, real camera observations**: open sensor pages, verify HELLO/profile identity, capture live checkerboard frames, calibrate intrinsics per phone at actual streaming resolution/orientation.
2. **Real stereo pair capture**: capture synchronized checkerboard pair observations from both phones, run stereo calibration, confirm saved rig artifacts and baseline/quality metrics.
3. **Live green-light readiness**: confirm `VALIDATING` -> `READY` only when live sync, geometry, stability, and reconstruction checks pass on real landmark streams.
4. **Resolution/orientation changes**: change camera resolution/facing/orientation on device; confirm workflow reports mismatch and blocks READY until recalibrated.
5. **Disconnect/reconnect/multi-session behavior**: verify real network drops, phone sleep/backgrounding, browser reloads, and profile reuse.
6. **Physical measurement sanity check**: confirm metric scale by measuring known board square/baseline with correct `square_m`.
7. **UX validation on Android Chrome**: confirm button flow, upload latency, error messages, and status readability on actual phones.

## Files Touched (Primary)

- `host/app/schemas/messages.py` - optional `CameraInfo.profile_key/label`.
- `sensor-client/src/protocol.js` - protocol mirror for optional camera identity fields.
- `sensor-client/src/app.js` - profile key persistence, HELLO camera identity, physical workflow UI/actions/polling.
- `sensor-client/index.html` - physical calibration workflow panel.
- `sensor-client/styles.css` - workflow styling.
- `host/app/sensor_registry.py` - camera identity fields, snapshot exposure/image fallback.
- `host/app/websocket_handler.py` - auto-bind on registration.
- `host/app/spatial/service.py` - auto-bind by profile key, physical calibration manager wiring.
- `host/app/spatial/physical_calibration.py` - guided physical calibration manager.
- `host/app/main.py` - physical calibration REST endpoints, dataset-mode guards, READY escalation.
- `host/tests/test_physical_calibration_workflow.py` - physical workflow automated tests.

## Safety / Isolation Notes

- Research dataset mode remains isolated and never reports physical device readiness.
- Physical calibration endpoints refuse operation in research dataset source mode.
- Existing calibration validation/geometry services are reused; thresholds are not weakened.
- Phase 1 WebSocket protocol remains backward-compatible (optional HELLO fields only).
