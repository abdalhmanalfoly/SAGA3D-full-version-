# Canonical calibration migration

## Summary

SAGA 3D now uses **one official calibration source**: the downloaded OpenCV stereo dataset calibration
stored as `calibration/research_dataset_rig/` (camera ids `dataset_left`, `dataset_right`). It is
auto-loaded by the normal live host/pipeline. The former physical checkerboard workflow (capture, upload,
intrinsics/stereo calibration, source selection, "physical device ready" gating) was removed end-to-end.

The canonical artifacts were **not regenerated and not numerically modified**. This migration only changes
how they are loaded, named in code, and surfaced to the live system.

## Canonical artifacts (reused as-is)

Location (git-ignored, present locally in this checkout):

- `calibration/research_dataset_rig/dataset_left.json`
- `calibration/research_dataset_rig/dataset_right.json`
- `calibration/research_dataset_rig/provenance/dataset_profile.json`

Key facts (from the artifacts/provenance, not re-measured):

| Field | Value |
|---|---|
| rig_id / rig_calibration_id | `research_dataset_rig` / `research_rig-20261203T003301` |
| image size | 640 x 480 (4:3) |
| unit / world frame | metres / `board_frame` |
| source | `research_dataset` (OpenCV 4.x samples `left/right01-14`, no 10; Apache-2.0) |
| pairs detected | 13 |
| square size | 0.025 m — **ASSUMED** (not documented with the images) |
| synthetic | false |
| right_corners_reversed | `["01","05"]` (recorded provenance) |
| baseline (from extrinsics) | ~0.0787 m |

The numbers above come from the existing artifact/provenance files; no calibration math was rerun.

## What changed

### 1. Single calibration path (no source selection)
- `host/app/config.py`: removed `calibration_source`, `CALIBRATION_SOURCE_*`, `CALIBRATION_SOURCES`,
  `_source_isolation` and the `SAGA_CALIBRATION_SOURCE` / `SAGA_RIG_ID` env overrides. Added
  `CANONICAL_RIG_ID = "research_dataset_rig"` (and `RESEARCH_DATASET_RIG_ID` alias) as the one rig id.
  `SpatialMainCfg.rig_id` defaults to the canonical rig; `client_config.calibration` now exposes
  `{rig_id, camera_ids}` only.
- `host/app/spatial/service.py`: rewritten to one `CalibrationStore`/`CalibrationRegistry`/`FusionEngine`/
  `LiveAssistantService` per session (no source field, no `default_rig` physical session, no
  `physical_device_ready`). Added deterministic `auto_bind_sensor()` (identity hint `left`/`right` in
  profile key / label / sensor id wins; otherwise stable registration order; explicit operator
  bind/unbind is remembered and never auto-overridden). Logs `calibration_auto_bound`.
- `host/app/main.py`: removed `/api/calibration/sources`, `/api/sessions/{id}/calibration/source` (GET/POST),
  the entire `/api/sessions/{id}/physical-calibration*` family, and the capture-mark endpoint; removed
  the `_require_dataset_ready` gate. Added `GET /api/calibration` (canonical rig summary). Session
  stereo-assistant is always the live canonical session snapshot (no `?source=`, no pair switch). Dataset
  endpoints remain as **read-only diagnostics** (no `physical_device_ready` / `calibration_source` fields).
- `config/fusion.yaml`: `rig_id: research_dataset_rig`; removed `calibration_source` and the old comments.

### 2. Compatibility / resolution
- `host/app/spatial/calibration_store.py`: `resolve()` now accepts the exact calibrated size OR a same
  aspect-ratio size by scaling intrinsics (`fx,fy,cx,cy` only; distortion and extrinsics unchanged).
  Different aspect ratios (e.g. 16:9 1280x720, portrait 480x640 vs calibrated 4:3 640x480) are rejected as
  `DIMENSION_MISMATCH` with an explicit "aspect ratio" reason. Per-resolution models are cached.

### 3. Stereo/assistant consume canonical geometry
- `host/app/spatial/stereo_assistant.py`: `relative_geometry()` is labeled `source: "canonical_calibration"`.
  The invalidation note now references "the canonical calibration". No hardcoded physical-reference path.
- `host/app/spatial/live_assistant_service.py`: removed `calibration_source` parameter and the
  `physical_device_ready`/source-status fields; the live note states canonical calibration is auto-loaded.

### 4. Physical workflow removed (code + UI + CLI)
- Deleted modules: `host/app/spatial/physical_calibration.py`, `host/app/spatial/capture_pairs.py`.
- Deleted tests: `host/tests/test_physical_calibration_workflow.py`, `host/tests/test_capture_pairs.py`.
- `sensor-client/index.html`: removed the capture/mark/reload/invalidate buttons, the pair-token/capture UI,
  the dataset/source selector and the whole physical-calibration workflow section; the panel is now a live
  canonical snapshot (geometry/metrics/guidance) with no checkerboard instructions.
- `sensor-client/src/app.js`: removed save-frame, mark-capture, reload/invalidate, source/dataset/physical
  workflow polling and handlers. Start/stop drives the live assistant poller only.
- `sensor-client/src/assistant_panel.js`: polls only
  `GET /api/sessions/{id}/stereo-assistant` (single endpoint). Removed `defaultPairToken`, mark-capture,
  dataset replay fallback, source switching and "operator calibration" wording.
- `sensor-client/styles.css`: removed the `#physical-workflow[hidden]` rule.
- `scripts/calibrate.py`: removed `capture` / `intrinsics` / `rig` / `invalidate` subcommands; kept
  `inspect`, `accuracy` (physical measurement against a known point — still valid), `selftest`, `example`.
- `scripts/offline_calibration.py`: `dataset-mode` no longer prints the removed source/physical-ready fields.

### 5. Offline dataset replay kept as diagnostic/provenance only
- `host/app/spatial/dataset_offline.py`: docstring and payload cleaned of `calibration_source` /
  `physical_device_ready`; it replays a real dataset pair through the same geometry/assistant math for
  inspection and never marks physical readiness.
- `host/app/spatial/offline_calibration.py`: `RESEARCH_RIG_ID` aliases `CANONICAL_RIG_ID`; dataset/profile
  materialisation kept (provenance) with an explicit "does not write canonical rig" safety note.

## What was intentionally NOT changed

- The canonical JSON numbers (intrinsics K/distortion, extrinsics R/t, reprojection metrics, image sizes,
  provenance values) — byte-identical copies are used in tests.
- Phase 1-4 transport/contracts: WebSocket observation schema and error handling, registration/resume,
  sensor identity fields, the fusion/bridge/world message shapes, the Godot world client protocol.
- `CalibrationStore`/`CalibrationRegistry` generic capabilities (load, bind, invalidate, reload) — they are
  not "source selection"; bind/invalidate/reload remain supported.
- The `example_synthetic` rig and synthetic calibration fixtures (still used by tests/selftest; refused for
  live use unless `allow_synthetic_calibration` is explicitly enabled).
- `offline_calibration.py` dataset/profile generation (provenance tooling) and `data/offline_calibration/`
  (git-ignored).

## Honest limitations

- The 0.025 m square size is an assumption recorded in the source profile, not a measurement of this repo's
  phones. Metric scale inherits that assumption.
- The calibration was derived from a public dataset, not from the user's physical phone cameras. It is the
  single official calibration used by this system, but it is not a claim of measured physical-phone accuracy.
- Real two-Android-phone end-to-end acceptance was **not** executed in this environment (see verification doc).
