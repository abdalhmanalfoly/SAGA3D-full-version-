# SAGA 3D live calibration assistant

Status: **implemented and synthetic-test verified; physical validation is still required.** No public
dataset, synthetic rig or example calibration is ever treated as the operator's physical geometry.

## What it adds

The existing Sensor page now shows a live stereo assessment and a guidance panel while landmarks
continue to arrive over the existing `/ws/sensor` protocol. It reuses the Phase 1 ingestion path and
the Phase 2 calibration/geometry services. It does **not** add a second camera connection, a new
WebSocket message, raw-image upload, or a disconnected demo path.

```
browser camera + MediaPipe
  -> existing LANDMARK_OBSERVATION (numeric landmarks only)
  -> existing SensorRegistry / ObservationSynchronizer buffers
  -> LiveAssistantService.snapshot()
  -> GET /api/sessions/{session_id}/stereo-assistant
  -> Sensor page assistant panel (polled, bounded, non-blocking)
```

The geometry is read from the operator's real `CalibrationArtifact` files. If those files are absent,
invalid, synthetic-refused, size-mismatched or from different rig sessions, the assistant reports an
unavailable/recalibration state instead of inventing a baseline, camera placement or volume.

## Sensor page contents

| Area | Displayed data |
|---|---|
| Existing local sensor | Live local preview, overlay landmarks, permission/camera/model/link state, send rate, drops, RTT, errors |
| Camera cards | Per-session sensor id, connection/state, frame rate, image size, latest observation age, hand/status, accepted/rejected counts, sequence gaps, reconnects, landmark ids, last error |
| Five primary metrics | Calibration validity, common hand visibility, synchronization, calibrated epipolar consistency, reconstruction quality |
| Geometry | Baseline, relative rotation, rig id, world frame id, source (`operator_calibration`) |
| Common volume | Sampled visibility of the configured workspace; sample count, common fraction, common bbox, target centre, method/limitation |
| Guidance | Code, sensor id, direction, magnitude, confidence, reason, evidence, expected improvement and hold/cooldown/confirmation state |
| Validity/recovery | Failed conditions, calibration movement note, recent rejected messages |

Remote camera images are not shown because the project deliberately transmits numeric landmarks, not
video. A remote camera card is therefore numeric status only; the live preview belongs to the local
browser tab.

## Five primary metrics

1. **Calibration validity** — `CalibrationRegistry.resolve()` plus the rig compatibility report.
   States are `NOT_CALIBRATED`, `INTRINSICS_ONLY_OR_INCOMPATIBLE_RIG`, `STEREO_CALIBRATION_VALID`,
   or `RECALIBRATION_REQUIRED`.
2. **Common hand visibility** — same-hand, same-landmark correspondence between the selected camera
   pair. Multi-hand ambiguity, `no_hand`, missing landmarks and hand-label disagreement are explicit
   failures, not silently averaged.
3. **Synchronization** — capture-time skew from the existing per-sensor clock-offset timeline plus
   observation age. It never uses host receive time as if it were capture time.
4. **Epipolar correspondence** — point-to-epipolar-line distance in the second image after
   undistortion, using the calibrated relative pose. It is not a comparison of raw pixel coordinates.
5. **Reconstruction quality** — the existing triangulation gates (positive/depth range, minimum ray
   angle, homogeneous ratio, reprojection RMS/per-view error). No 3D point is published when a gate
   fails.

The **common 3D volume** is a separate, explicit sampled estimate: the configured workspace is sampled
on a grid and each point is projected through each calibrated camera. It is not an exact swept volume,
not an object-mask overlap, and not a percentage inferred from an image.

## Calibration states and invalidation

| State | Meaning | Allowed guidance |
|---|---|---|
| `NOT_CALIBRATED` | No usable stereo artifacts exist | Recalibrate; no geometry |
| `INTRINSICS_ONLY_OR_INCOMPATIBLE_RIG` | Not enough usable compatible cameras | Recalibrate/bind; no geometry |
| `STEREO_CALIBRATION_VALID` | At least two compatible, valid artifacts resolve for the observations | Full live metrics |
| `RECALIBRATION_REQUIRED` | Invalidated, missing, synthetic-refused, size-mismatched or incompatible-rig artifact | Recalibrate; no geometry |

A physical camera move cannot be detected from image content alone. The operator must press
**Invalidate this camera** on the sensor page or use the existing invalidation API/CLI, then
recalibrate the whole rig. Image-size or orientation changes are detected as `DIMENSION_MISMATCH`.

## Green-light rule

The readiness banner is green **only** when every one of these conditions is true:

- both cameras connected;
- streams valid (common-hand visibility `OK`);
- stereo calibration valid;
- configured working volume observed in both cameras;
- corresponding landmarks reliable;
- synchronization within limits;
- epipolar consistency `OK`;
- reconstruction quality `OK`;
- common volume suitable;
- no assessment reason remains.

Otherwise the banner is gray (unavailable), yellow (degraded) or red (recalibration required). The UI
never upgrades a partial result to green.

## API

`GET /api/sessions/{session_id}/stereo-assistant`

The response is numeric/session metadata only. Main keys:

```json
{
  "session_id": "sess_xxxxxxxx",
  "session_state": "active",
  "mode": "tracking",
  "calibration_validity": {"state": "STEREO_CALIBRATION_VALID", "...": "..."},
  "geometry": {"baseline_m": 0.0, "relative_rotation_deg": 0.0, "source": "operator_calibration"},
  "assessment": {
    "available": true,
    "common_visibility": {}, "synchronization": {}, "epipolar": {},
    "reconstruction": {}, "common_3d_volume": {},
    "green_light": {"ready": false, "missing": []}
  },
  "guidance": {"code": "KEEP_POSITION", "confidence": 0.0, "evidence": {}},
  "sensors": [],
  "recent_errors": [],
  "note": "Live landmark observations only; no video/images are sent."
}
```

The endpoint is absent (HTTP 404) when spatial fusion is disabled. It reads the already-bounded
synchronizer buffers and performs no frame processing, so polling cannot block WebSocket ingestion.

## Configuration

`config/live_assistant.yaml` contains all starting thresholds:

- `workspace.min_m` / `max_m`: the operator's intended hand-tracking region in the calibration/world
  frame. This is **not** an ideal camera layout.
- `sync.max_skew_ms`, `sync.max_age_ms`, `sync.subtract_half_pixel`.
- `quality.max_epipolar_mean_px`, `max_epipolar_max_px`, `max_reproj_mean_px`,
  `min_ray_angle_deg`, `min_common_landmark_fraction`, `min_common_volume_fraction`.
- `guidance.min_confidence`, `confirm_frames`, `cooldown_ms`, `hysteresis`, `lateral_step_m`,
  `depth_step_m`.

These are starting points to be tuned from measured physical runs. The file is loaded by
`Settings.assistant` and exposed through `/api/client-config`.

## Tests

- `host/tests/test_live_assistant.py`: five metrics, missing/invalid calibration, epipolar rejection,
  sync/ambiguity, volume sampling, guidance confirmation/hysteresis/cooldown, recalibration-only
  guidance, real WebSocket → API integration, and disabled-fusion behavior.
- `host/tests/test_capture_pairs.py`: atomic pair manifests, no overwrite, path safety, API behavior.
- `sensor-client/tests/assistant_panel.test.mjs`: green-gate classification and metadata-only actions.
- The existing spatial/WS/JS regression suites remain green.

## Limitations

- Synthetic tests prove the maths and state handling, not physical accuracy.
- No real camera, checkerboard, rig baseline or hand observation exists in this workspace.
- Remote camera video is intentionally unavailable in the UI; only numeric status is shown.
- No authentication is added by this feature; use the existing host/origin/TLS setup.
- The sampled volume percentage is a projection-based visibility estimate, not an exact 3D overlap.
- Physical camera movement still requires explicit invalidation and full rig recalibration.
- The existing browser detector is configured for one hand (`numHands: 1`) and the unchanged protocol has no
  multi-hand count/ambiguity field. The assessment rejects explicit `ambiguous`/`multi_hand_count > 1`
  observations and hand-label disagreement, but the live sensor path cannot detect a second visible hand.
  Do not treat the absence of an ambiguity warning as proof that only one hand is present.
