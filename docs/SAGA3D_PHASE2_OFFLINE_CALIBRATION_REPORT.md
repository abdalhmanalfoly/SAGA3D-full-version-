# SAGA 3D — Phase 2 Offline Calibration Validation Report

**Generated (UTC):** 2026-12-03T00:32:47+00:00
**Overall validation:** PASS — software validation on public images only; **NOT real-camera validation**.

## 1. Dataset

- **Source:** <https://raw.githubusercontent.com/opencv/opencv/4.x/samples/data/{side}{index:02d}.jpg> (OpenCV 4.x samples/data)
- **Reference project:** <https://github.com/haiha-ux/camera-calibration-report> (MIT code; dataset itself is OpenCV-sourced, Apache-2.0)
- **License:** Apache-2.0 (OpenCV samples/data, https://github.com/opencv/opencv/blob/4.x/LICENSE)
- **Structure:** 13 synchronized left/right JPG pairs: indices 01..09, 11..14 (index 10 absent upstream), 640×480 px.
- **Pattern:** 9×6 inner corners (checkerboard).
- **Physical square size documented:** **NO.** The report uses an ASSUMED value of **25.0 mm** (test-only assumption from the reference project). All metric scale (baseline, XYZ, mm) is conditional on that assumption and is **not physical ground truth**.
- **Detected usable pairs:** 13 / 13.
- **Right-corner detection order reversed for stereo correspondence:** ['01', '05'] (deterministic row-mismatch rule; the two cameras see the board in opposite corner order).

## 2. Commands executed

- `.venv\Scripts\python.exe scripts/offline_calibration.py prepare --root data/offline_calibration`
- `.venv\Scripts\python.exe scripts/offline_calibration.py validate --root data/offline_calibration`
- `.venv\Scripts\python.exe scripts/offline_calibration.py calibrate --root data/offline_calibration --out data/offline_calibration/outputs --square-size-m 0.025`
- `.venv\Scripts\python.exe scripts/offline_calibration.py check --out data/offline_calibration/outputs`

## 3. Actual results

### Dataset validation
- ok = True; manifest_ok = True; problems = none

### Monocular calibration (existing `calibrate_intrinsics` service)
| camera | RMS (px) | samples used | coverage | tilt spread (deg) | fx, fy | cx, cy | dist k1,k2,p1,p2,k3 |
|---|---:|---:|---:|---:|---:|---:|---|
| offline_left | 0.2403 | 13 | 0.439 | 25.80 | 532.47, 532.49 | 341.61, 232.69 | -0.30527, 0.14240, 0.00076, 0.00046, 0.00000 |
| offline_right | 0.2708 | 13 | 0.436 | 25.95 | 535.60, 535.29 | 325.40, 247.43 | -0.29324, 0.10168, -0.00069, -0.00067, 0.00000 |

### Shared-frame rig calibration (existing `calibrate_rig` / solvePnP service)
| camera | extrinsic RMS (px) | camera center world (m, assumed scale) | warnings |
|---|---:|---:|---|
| offline_left | 0.1960 | [0.0152, 0.0848, -0.3732] | none |
| offline_right | 0.4617 | [-0.0605, 0.0818, -0.3520] | none |

### Rig cross-check (existing geometry.triangulate_dlt on reference board)

- **offline_left+offline_right**: mean = 1.145 mm, max = 12.879 mm, ray angle = 11.70° (54 corners)

### Stereo cross-check (OpenCV stereoCalibrate, intrinsics fixed; independent of rig PnP)
- RMS: **0.2790 px**
- Rotation vs rig-derived R: **0.7544°**
- Baseline (rig-derived, assumed scale): **78.658 mm**
- Baseline (stereoCalibrate, assumed scale): **82.871 mm** (difference 4.213 mm)
- Essential/Fundamental rank: 2 / 2

### Comparison with the public reference project (same images, independent implementation)
| quantity | reference split 0 | this run (all pairs) |
|---|---:|---:|
| baseline (rig-derived, 25 mm assumed) | 83.65 mm | 78.66 mm |
| baseline (stereoCalibrate, 25 mm assumed) | 83.65 mm | 82.87 mm |
| inter-camera rotation | 0.27° | 0.75° |
| stereo RMS | 0.290 px | 0.279 px |
| held-out epipolar mean |dy| | 0.135 px | 0.918 px |
- Note: Reference figures are from the public project's split 0 / 20-split summary on the SAME images; this run uses all 13 pairs once. Comparison is cross-implementation consistency, NOT physical ground truth (square size assumed 25 mm in both).

### Rectification and epipolar alignment
- Method: cv2.stereoRectify(alpha=0, CALIB_ZERO_DISPARITY) on rig-derived R,t; epipolar measured on rectified detected corners (order-aligned)
- Pair 01: mean |dy| = **0.1263 px**, RMS dy = 0.1604 px, p95 = 0.3156 px, max = 0.3877 px, matched corners = 54
- Pair 14: mean |dy| = **0.9177 px**, RMS dy = 1.0707 px, p95 = 1.9150 px, max = 2.2759 px, matched corners = 54
- Visualization: `visualizations\rectified_01.png`
- Visualization: `visualizations\rectified_14.png`

### Triangulation / 3D reconstruction validation (existing geometry.triangulate_dlt + project)
- Held-out pair: 14, corners triangulated: 54
- Reprojection RMS: mean = 0.4465 px, p95 = 0.8987 px, max = 1.0768 px
- Square-edge relative error (scale-conditional): mean = 0.0091, max = 0.0391
- Note: Metric scale follows the ASSUMED square size; no physical ground truth exists for these images.

## 4. Validation gate

| check | ok | detail |
|---|:---:|---|
| dataset | PASS | 13 detected pairs, manifest_ok=True |
| monocular_rms | PASS | {'offline_left': 0.24034429986252412, 'offline_right': 0.27080852617145207} |
| extrinsic_rms | PASS | {'offline_left': 0.19597071092404825, 'offline_right': 0.461712011736929} |
| rig_triangulation_check | PASS | {'offline_left+offline_right': 1.145} |
| stereo_agreement | PASS | {'rms_px': 0.2789820428315663, 'rotation_vs_rig_deg': 0.7543538225533586, 'baseline_rig_m': 0.07865840189231735, 'baseline_stereo_m': 0.08287143979280871, 'baseline_difference_m':  |
| epipolar_alignment | PASS | [{'mean': 0.126, 'max': 0.388}, {'mean': 0.918, 'max': 2.276}] |
| triangulation | PASS | {'pair': '14', 'corners_triangulated': 54, 'reproj_mean_px': 0.44651969658226465, 'reproj_p95_px': 0.8986857988822559, 'reproj_max_px': 1.0767683040642304, 'square_edge_relative_er |

**Overall:** PASS. PASS validates the software on public images only - NOT the operator's real cameras.

## 5. Limitations

- Public images, NOT the operator's phones/cameras: this validates the software, not the user's rig.
- Square size is undocumented; 25 mm is an assumption from the reference project. All metric scale (baseline, XYZ) depends on it.
- Two cameras only; the Phase 2 shared-frame/fusion pipeline supports N cameras and is covered by synthetic tests.
- No hardware sync, no temperature variation, no physical ground-truth point measured.

## 6. What this proves / does NOT prove

**Proves (software, public images):** the existing Phase 2 services can detect checkerboards, compute intrinsics, establish a shared rig frame via board PnP, pass the rig cross-check, produce rectified stereo pairs with low vertical epipolar error, and triangulate held-out corners with low reprojection error. The calibration/artifact schema is exercised end-to-end.

**Does NOT prove:** any physical accuracy for the user's cameras/phones; any metric baseline in the real world (square size unknown); any real camera sync/timing behaviour; any Phase 3 gesture quality; any Godot/Phase 4 runtime. The user's physical calibration (printed board, measured square, mounted cameras) remains mandatory before claiming real-world accuracy.

## 7. Artifacts

- `D:\collega active\phases\saga-3d-phase-4\data\offline_calibration\outputs\artifacts\intrinsics\offline_left__640x480.json`
- `D:\collega active\phases\saga-3d-phase-4\data\offline_calibration\outputs\artifacts\intrinsics\offline_right__640x480.json`
- `D:\collega active\phases\saga-3d-phase-4\data\offline_calibration\outputs\artifacts\offline_opencv_pinhole\offline_left.json`
- `D:\collega active\phases\saga-3d-phase-4\data\offline_calibration\outputs\artifacts\offline_opencv_pinhole\offline_right.json`

- `results.json` (machine-readable, same directory)

## 8. Output directory structure (all generated data is Git-ignored)

```text
D:\collega active\phases\saga-3d-phase-4\data\offline_calibration\outputs/
  results.json                         # all metrics, commands, limitations
  artifacts/intrinsics/<camera>__640x480.json   # existing IntrinsicsArtifact schema
  artifacts/offline_opencv_pinhole/<camera>.json # existing CalibrationArtifact schema (rig)
  artifacts/offline_opencv_pinhole/history/      # replaced artifacts (store behaviour)
  visualizations/corners_left.png, corners_right.png
  visualizations/rectified_01.png, rectified_14.png   # horizontal guide lines + matched corners
data/offline_calibration/opencv_pinhole_9x6/
  manifest.json  left01..left14.jpg  right01..right14.jpg  (13 pairs, index 10 absent)
```
