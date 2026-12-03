# SAGA 3D guided camera positioning

Status: **implemented, evidence-based, software-tested; not physically validated.** This document describes
the assistant's *recommendation logic*, not a claim that any camera should be moved to a particular pose.

The assistant never says "move the camera" because one image looks wrong. It only derives a qualitative
direction from the operator's calibrated cameras, the configured working volume and the landmarks already
ingested through the existing `/ws/sensor` stream. It does not move hardware, upload images, or invent
geometry.

## Data path

```
existing LANDMARK_OBSERVATION (numeric only)
  -> SensorRegistry + ObservationSynchronizer buffers (bounded)
  -> LiveAssistantService.snapshot()
  -> assess()                  five metrics + calibrated geometry + volume sample
  -> GuidanceEngine.update()   candidate -> confirmation -> hysteresis -> cooldown
  -> GET /api/sessions/{id}/stereo-assistant -> Sensor page "Guidance" panel
```

The engine state is per session and advances only when the snapshot key changes (calibration registry
generation, connected-sensor set, or a sensor's newest effective observation timestamp). Repeated UI
polls with unchanged data return the last guidance marked `held` and `cached`; polling does not itself
advance confirmation or cooldown counters.

## Decision precedence

The first matching rule wins. This ordering prefers fixing measurement validity over changing the rig.

| # | Condition | Code | Direction / movement type | Confidence | Evidence |
|---|---|---|---|---:|---|
| 1 | Calibration is not `STEREO_CALIBRATION_VALID` | `RECALIBRATE` | recalibrate stereo geometry · **calibration** | 1.00 | `state` |
| 2 | Synchronization is `DEGRADED` (skew or staleness) | `FIX_SYNC` | check clock/network, not camera position · **none** | 0.90 | `skew_ms`, `stale` |
| 3 | Epipolar quality is `LOW` with a measured mean error | `RECALIBRATE` | recalibrate stereo geometry · **calibration** | 0.85 | `mean_epipolar_px` |
| 4 | Common-hand visibility is not `OK` (missing, ambiguous, `no_hand`, label disagreement) | `IMPROVE_DETECTION` | improve lighting / reduce motion blur · **detection** | 0.80 | `common_count`, `ambiguous` |
| 5 | Working-volume validity is `LOW` and a camera-specific direction is supported | `MOVE_FOR_VOLUME` | see "Direction derivation" · **physical_move** or **rotation** | 0.70 | per-camera fractions, workspace bounds, target centre, camera centre, camera-axis direction vector |
| 5b | Working-volume validity is `LOW` but no camera-specific direction is supported | `ADJUST_WORKSPACE` | review or enlarge the configured working volume · **target** | 0.55 | `common_fraction` |
| 6 | `assessment.ok` is true (all gates pass) | `KEEP_POSITION` | keep current camera position · **none** | 0.95 | `reproj_mean_px`, `skew_ms` |
| 7 | Nothing else is supported by the measurements | `INSPECT_METRICS` | review detailed metrics · **none** | 0.30 | `reasons` |

Important consequences:

* A calibration problem, timing problem or detection problem is **never** reported as a physical camera
  adjustment. Epipolar mismatch means "verify/recalibrate geometry", not "move camera until it looks right".
* `FIX_SYNC` and `IMPROVE_DETECTION` do not suggest a camera move: a camera move would not repair a clock
  offset, missing landmarks or multi-hand ambiguity.
* `KEEP_POSITION` is not a green light by itself. It requires `assessment.ok`, which includes calibration,
  sync, visibility, epipolar, reconstruction and volume gates.
* `movement_type` distinguishes `physical_move`, `rotation`, `target`, `calibration`, `detection` and `none`
  so an operator can tell whether advice concerns the rig, the board, the workspace, or detection.

## Direction derivation (`MOVE_FOR_VOLUME`)

The direction comes from the **calibrated projection of the configured workspace**, not from a single
camera image:

1. `assess()` samples `workspace.min_m..max_m` on a grid and counts points visible in each calibrated
   camera (`per_camera_visible_fraction`). The common volume is `LOW` when it is below
   `quality.min_common_volume_fraction` (default 0.50).
2. The camera with the **lowest** visible fraction is selected. Its `sensor_id` is reported, so the
   operator knows which physical camera to adjust.
3. The calibrated camera centre `C_world` and `world_to_camera` rotation `R` are read from the valid
   `CalibrationArtifact`. The target is the sampled workspace centre `T_world`.
4. The vector is transformed into camera axes: `d_cam = R · (T_world − C_world)`, where camera +x is
   image right, +y is image down and +z is forward.
5. A dominant depth component (`|dz| > 1.5 · max(|dx|, |dy|)`) produces
   **"move closer to the target workspace"** (`dz > 0`) or **"move farther from the target workspace"**
   (`dz < 0`), with a suggested `guidance.depth_step_m` step (default 0.15 m).
6. Otherwise the larger lateral component produces **"move the sensor to the right"** (`dx > 0`) or
   **"move the sensor to the left"** (`dx < 0`), with `guidance.lateral_step_m` (default 0.10 m).
7. If the vertical component dominates, the advice is **"tilt downward"** (`dy > 0`) or
   **"tilt upward"** (`dy < 0`); no metre magnitude is fabricated for a rotation.

The vector, selected fractions, workspace bounds and camera centre are returned in `evidence`. The step
sizes are **qualitative starting suggestions**, not measured required displacements and not a promise
that the new geometry will be valid.

If the worst camera cannot be mapped to a valid artifact/camera centre, the engine returns
`ADJUST_WORKSPACE` with confidence 0.55 instead of guessing a direction.

## Confidence

`confidence` is a deterministic priority/stability weight used by hysteresis and confirmation. It is
**not** a probability, a calibration RMS, or a detector confidence. The hand model supplies no
per-landmark confidence; the engine never invents one. Where landmark confidences are present from
another source, they are only averaged for reconstruction records, not used as the guidance score.

A candidate below `guidance.min_confidence` (default 0.60) is not shown. The only code below that
threshold is the 0.30 `INSPECT_METRICS` fallback; it is intentionally held back unless the last
instruction is absent or has been superseded by a stale-`KEEP_POSITION` transition.

## Confirmation, hysteresis and cooldown

`GuidanceEngine.update()` applies these rules in order to avoid flapping:

1. **Same code as the last instruction:** return the last decision as `held`; do not restart
   confirmation or cooldown.
2. **Low-confidence candidate:** keep the last decision as `held` with `blocked: "low confidence"`.
3. **Hysteresis:** a different candidate must beat the current confidence by
   `guidance.hysteresis` (default 0.10). Otherwise keep the last decision as `held` with
   `pending: <candidate code>` and `blocked: "hysteresis"`.
   *Exception:* a `KEEP_POSITION` instruction is not protected by hysteresis once `assessment.ok`
   becomes false. A stale "keep" cannot suppress a real failure.
4. **Consecutive confirmation:** the same candidate must be seen `guidance.confirm_frames` times
   (default 3). Until then return the last decision as `held` with `pending`.
5. **Cooldown:** for a previous non-`KEEP_POSITION` instruction, a new different decision within
   `guidance.cooldown_ms` (default 2000 ms) is held with `cooling: true`. `KEEP_POSITION` is exempt
   so a return to a valid state is not delayed.
6. Otherwise publish the candidate as current (`held: false`).

UI fields `held`, `cached`, `pending`, `cooling` and `blocked` expose this state. An operator should act
on a **current** instruction; a `held`/`pending` instruction means the host is still confirming a change.

## After acting on a physical move

The assistant cannot infer camera motion from image content. After any manual move, zoom, focus change,
rotation, resolution/orientation change, or camera replacement:

1. press **Invalidate this camera** on the Sensor page (or use the existing invalidate API/CLI);
2. recalibrate the **whole rig** against the same reference board session;
3. press **Reload calibration** and confirm `calibration_validity.state == "STEREO_CALIBRATION_VALID"`
   and that `geometry.source == "operator_calibration"`;
4. only then trust new guidance. A camera calibrated in a different reference-board session is rejected
   as `INCOMPATIBLE_RIG` / `RECALIBRATION_REQUIRED`.

See `docs/SAGA3D_PHASE2_LIVE_CALIBRATION_RUNBOOK.md` for the operator sequence and
`docs/SAGA3D_LIVE_CALIBRATION_ASSISTANT.md` for the metric and green-light contract.

## Limitations

* No automatic camera control and no physical target geometry are supplied. The workspace is
  operator-defined in `config/live_assistant.yaml`; it is not a universal "ideal" rig.
* The sampled volume is a projection-based visibility estimate on a grid, not an exact swept volume,
  object mask or image-derived confidence.
* Two cameras cannot resolve errors along the epipolar line; epipolar/reprojection agreement does not
  prove absolute metric accuracy.
* Metric scale remains conditional on the measured checkerboard square size. The public OpenCV dataset
  used for offline software validation has an assumed square size and is not a physical target.
* A physical move is never inferred from image content; explicit invalidation and full recalibration
  are required.
* The current browser detector selects one hand and the unchanged protocol has no multi-hand count.
  Explicit ambiguous/multi-hand observations and hand-label disagreement are rejected, but a second
  visible hand cannot be detected on the live path.
* Guidance never overrides failed gates and never turns a partial result green.
