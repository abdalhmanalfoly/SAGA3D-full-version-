# Canonical calibration verification

Date: 2026-12-06 (workspace verification run). Environment: Windows, Python 3.12.4 (`.venv`), Node 22.x.

## What was verified (automated)

| Check | Result | Evidence |
|---|---|---|
| Canonical artifacts present locally (not regenerated) | PASS | `calibration/research_dataset_rig/{dataset_left.json,dataset_right.json,provenance/dataset_profile.json}` exist; 640x480, `synthetic:false`, `source_kind:research_dataset`. |
| Host starts and auto-loads canonical calibration with NO physical rig present | PASS | `host/tests/test_canonical_calibration.py::test_host_starts_and_auto_loads_the_one_canonical_calibration` — builds a clean calibration root containing only a byte-identical copy of the canonical rig; asserts `/api/calibration` reports `source=canonical`, `rig_id=research_dataset_rig`, both cameras loaded, `can_triangulate=true`, no load errors. |
| Live session is not blocked by `NOT_CALIBRATED` before observations | PASS | `test_a_fresh_session_is_calibrated_not_not_calibrated` — fresh session stereo-assistant state is `CALIBRATED_NO_OBSERVATIONS` (never `NOT_CALIBRATED`); green is not fabricated. |
| Two live sensors register/connect and auto-bind deterministically (no checkerboard step) | PASS | `test_two_live_sensors_auto_bind_and_the_live_pipeline_uses_canonical_geometry` — two WebSocket sensors HELLO as `phone_left`/`phone_right`; registration alone binds them to `dataset_left`/`dataset_right`; bindings reported by `/api/sessions/{id}/calibration`. |
| Live pipeline/assistant consumes canonical intrinsics + extrinsics | PASS | Same test streams 3 synthetic landmark observations per sensor (projected through the canonical camera models) over the real WS path; `/stereo-assistant` reports `STEREO_CALIBRATION_VALID`, `geometry.source == "canonical_calibration"`, correct left/right camera ids, baseline 0.05–0.12 m, `common_landmark_count == 1`, and no `calibration_source`/`physical_device_ready` fields. |
| Retired physical/source-selection endpoints unreachable | PASS | `test_retired_physical_and_source_workflow_is_unreachable` — GET/POST to `/api/calibration/sources`, `/calibration/source`, `/physical-calibration*`, `/calibration/capture-mark` all return 404. Diagnostic dataset endpoints respond but carry no `physical_device_ready`/`calibration_source`. `client_config.calibration` is exactly `{rig_id, camera_ids}`. |
| Same-aspect resolution scaling (safe) / non-equivalent aspect rejected | PASS | `host/tests/test_spatial_calibration.py::test_same_aspect_resolution_scales_intrinsics_and_other_ratios_are_rejected` — 320x240 (same 4:3) resolves with K scaled by 0.5 (fx,fy,cx,cy) and R/t/dist unchanged; 1280x720, 720x1280, 480x640 rejected as `DIMENSION_MISMATCH` with an "aspect ratio" reason. |
| Deterministic auto-bind + explicit override preserved | PASS | `host/tests/test_spatial_integration.py::test_unlabelled_sensors_auto_bind_in_registration_order` — two unlabelled sensors bind in registration order to the rig cameras; invalid binding requests rejected; explicit unbind is not auto-overwritten by later observations; explicit rebind works. |
| Existing fusion/coordination/bridge/server contracts still green | PASS | Full Python suite (below) includes `test_spatial_*`, `test_live_assistant`, `test_coord_*`, `test_gesture_*`, `test_bridge.py` (including reconnect/orphan recovery regression), `test_server_e2e.py` (real uvicorn, including post-reconnect re-registration). |
| Sensor-client live-only assistant behavior | PASS | `sensor-client/tests/assistant_panel.test.mjs` rewritten: polls only `/api/sessions/{id}/stereo-assistant`, no dataset/source fallback, no capture-mark call, generic reload/invalidate only. |

## Commands run

```bat
cd "D:\collega active\phases\saga-3d-phase-4"
.venv\Scripts\python.exe -m pytest -q -p no:warnings          -> 495 passed in 62.17s
cd sensor-client && node --test                                 -> 28 passed, 0 failed
```

Notes:
- The pytest run used `-p no:warnings` for a clean count; a separate run showed only the existing
  `StarletteDeprecationWarning` from `fastapi.testclient` (not introduced by this change).
- The canonical-calibration tests skip (not fail) if the canonical artifact files are absent; in this
  checkout they were present and executed.

## Godot / bridge

- No Godot executable is installed in this environment; `scripts/check_godot.py` cannot execute the headless
  harness (it exits with a clear "not installed" message). This is unchanged from the Phase 4 report.
- The WebSocket wire contract (`/ws/world` protocol 1.0), bridge wiring, and server e2e were exercised by the
  passing `tests/test_bridge.py` and `tests/test_server_e2e.py` suites (real uvicorn).

## NOT TESTED (real hardware) — required manual acceptance

The following cannot be proven here and are reported honestly as **NOT TESTED**:

1. **Two real Android phones, live, end-to-end (required).** 
   Steps:
   - On the host PC: `python -m host.app` (or `scripts\run_host.bat`), confirm `GET /api/calibration` shows
     `rig_id=research_dataset_rig`, `loaded=2`, `can_triangulate=true`.
   - On each Android phone (same LAN), open `https://<host>:<port>/sensor` (or the dev HTTP page per
     `docs/setup.md`), enter the session code, grant camera, tap Start. Use a 4:3 camera mode / 640x480.
   - Confirm both register; confirm `GET /api/sessions/{id}/calibration` shows bindings to
     `dataset_left`/`dataset_right` and `report.can_triangulate == true` with no manual capture step.
   - Confirm `/api/sessions/{id}/stereo-assistant` moves from `CALIBRATED_NO_OBSERVATIONS` to a live state and
     (when both views see the hand) reports `geometry.source == canonical_calibration` with real metrics.
   - Confirm the Godot demo receives live state over `/ws/world` and the hand/gesture path responds.
   - Confirm no UI/API ever asks for checkerboard capture or calibration source selection.

2. **Physical metric accuracy of the canonical calibration against these phones.** The canonical numbers are
   from a public dataset (0.025 m square = assumed). A physical accuracy claim would require measuring a
   known point with `scripts/calibrate.py accuracy --fusion-log ... --truth x,y,z` on the real rig.

## Residual risks / honest notes

- The canonical calibration's intrinsics/extrinsics describe the dataset cameras, not the user's phones.
  Geometry is internally consistent and loads/triangulates correctly; absolute metric accuracy on different
  physical lenses is unverified (and the square size is assumed). This is stated in docs and provenance.
- Resolution other than 4:3 is rejected (by design, to avoid invalid K scaling). Phones must stream 4:3.
- `calibration/physical_work/` contains a stale local capture image (untracked, git-ignored) from an earlier
  manual workflow; it is not referenced by code or tests and was left untouched. It can be deleted manually.
- `docs/SAGA3D_*` historical planning/audit documents still mention the old physical workflow; they are
  historical records (see the audit) and are not the operator path. The current operator path is
  `docs/spatial.md` + this migration/verification pair.
