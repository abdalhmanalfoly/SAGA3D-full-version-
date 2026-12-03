# SAGA 3D Research Dataset Calibration

## Scope

This report documents the promotion of the real offline checkerboard dataset to a first-class SAGA 3D calibration source and the offline Live Stereo Assistant replay mode. It does **not** claim physical-device readiness, physical accuracy, or real-camera synchronization.

## Exact dataset provenance

| Field | Value | Provenance |
|---|---|---|
| Dataset ID | `opencv_pinhole_9x6` | Repo manifest / installer constants |
| Dataset name | OpenCV 4.x stereo checkerboard sample images | OpenCV samples/data |
| Source URL template | `https://raw.githubusercontent.com/opencv/opencv/4.x/samples/data/{side}{index:02d}.jpg` | OpenCV 4.x samples/data |
| Reference project | `https://github.com/haiha-ux/camera-calibration-report` | Public reference only; not a SAGA dependency |
| License | Apache-2.0 (OpenCV samples/data) | OpenCV LICENSE |
| Local manifest | `data/offline_calibration/opencv_pinhole_9x6/manifest.json` | Generated/downloaded by `scripts/offline_calibration.py prepare` |
| Images | `left01..left14.jpg`, `right01..right14.jpg`, index `10` absent | 13 real stereo pairs |
| Image size | `640x480` | Detected from actual JPGs |
| Pattern | 9x6 inner corners, checkerboard | OpenCV sample convention |
| Original camera IDs | `left`, `right` image prefixes only | Upstream dataset naming; not physical phones, not `sensor_01`/`sensor_02` |
| SAGA dataset camera IDs | `dataset_left`, `dataset_right` | Assigned by SAGA; isolated from physical IDs |
| Physical square size | **Not documented by dataset** | Missing upstream metadata |
| Assumed square size | `0.025 m` (25 mm) | Explicit assumption from public reference project; **not physical ground truth** |
| Synchronization | Paired by identical filename index `NN` | No per-frame hardware timestamps provided |
| Contributing research institution/laboratory | Not documented in upstream dataset | Do not invent |

## Parameter provenance and calibration method

- Calibration method: `OpenCV calibrateCamera per camera + calibrateCamera ROBUST shared-object-points extrinsics on real checkerboard corners` (existing SAGA Phase 2 services).
- Intrinsics/extrinsics were **computed** from the real downloaded images by the existing calibration pipeline; they were **not** provided by the upstream dataset.
- World frame: `board_frame`, units `m`, convention `X_cam = R @ X_world + t`.
- Stereo cross-check / rectification / triangulation use existing geometry services and real detected corners.
- All metric scale (baseline, translation, XYZ, volume extents) is conditional on the **assumed** 25 mm square size.

## Generated artifacts

Generated under the isolated dataset rig; `calibration/default_rig` was not created or modified.

| Artifact | Path | Notes |
|---|---|---|
| Dataset left calibration | `calibration/research_dataset_rig/dataset_left.json` | Real dataset artifact, `synthetic=false`, provenance attached |
| Dataset right calibration | `calibration/research_dataset_rig/dataset_right.json` | Real dataset artifact, `synthetic=false`, provenance attached |
| Dataset profile sidecar | `calibration/research_dataset_rig/provenance/dataset_profile.json` | Provenance, validation metrics, missing inputs, camera geometry |
| Offline validation outputs | `data/offline_calibration/outputs/results.json`, visuals, report inputs | Gitignored generated outputs |

Artifact identity/provenance fields include: `source_kind=research_dataset`, `synthetic=false`, `rig_id=research_dataset_rig`, original `left/right` IDs, dataset source/license/reference, assumed-square documentation flag, synchronization basis, calibration method, and notes.

## Isolation and safety rules

- Physical rig: `default_rig` (or configured physical rig) remains physical-only. Research dataset uses `research_dataset_rig`.
- `research_dataset_rig` artifacts are refused if synthetic or missing research-dataset provenance.
- Dataset camera IDs (`dataset_left`, `dataset_right`) cannot be bound to physical sensor IDs. Physical sensor bindings cannot use dataset camera IDs.
- Calibration source is session-local and can be switched via API; switching rebuilds registry/engine/assistant state to prevent cross-rig leakage.
- Dataset mode never reports physical-device readiness. `physical_device_ready` is `false` for dataset replay and is only true for physical source when valid calibration and all green-light conditions pass.
- `allow_synthetic_calibration` remains `false` for dataset evidence and is not weakened.
- No Phase 1 WebSocket protocol change was made.

## Validated results (actual runs)

### Research profile installation

Command:

```powershell
.venv\Scripts\python.exe scripts/offline_calibration.py research-profile --root data/offline_calibration --out data/offline_calibration/outputs --calibration-dir calibration
```

Observed:

- Source: `research_dataset`, `synthetic=false`, rig `research_dataset_rig`
- Camera IDs: `dataset_left`, `dataset_right`
- Intrinsic RMS: left `0.2403 px`, right `0.2708 px`
- Extrinsic RMS: left `0.1960 px`, right `0.4617 px`
- Stereo cross-check RMS: `0.2790 px`
- Rig baseline: `78.658 mm` (assumed scale)
- Stereo baseline: `82.871 mm` (assumed scale)
- Software gate: PASS

### Offline dataset assistant replay

Command:

```powershell
.venv\Scripts\python.exe scripts/offline_calibration.py dataset-mode --root data/offline_calibration --calibration-dir calibration --pair 14
```

Observed (pair 14, real detected checkerboard corners):

- `calibration_source=research_dataset`, `physical_device_ready=false`
- Calibration state: `STEREO_CALIBRATION_VALID` (dataset rig), geometry available
- Common visibility: 54/54 checkerboard corners, `OK`
- Synchronization: `UNVERIFIED`, basis `synchronized_pair_index`, no hardware timestamps, skew/age `null`
- Epipolar: mean `0.943 px`, max `2.338 px`, quality `OK`
- Reconstruction: 54/54 valid, reprojection mean `0.447 px`, max `1.078 px`, quality `OK`
- Common 3D volume: `90.4%` common visible fraction (sampled from actually triangulated board corners), `OK`
- Green light: `false`; missing `synchronization_within_limits`
- Guidance: `VERIFY_SYNC`, `physical_action_allowed=false`, applies to `research_dataset_rig`

### Offline calibration validation suite

Commands run:

```powershell
.venv\Scripts\python.exe scripts/offline_calibration.py prepare --root data/offline_calibration
.venv\Scripts\python.exe scripts/offline_calibration.py validate --root data/offline_calibration
.venv\Scripts\python.exe scripts/offline_calibration.py calibrate --root data/offline_calibration --out data/offline_calibration/outputs
.venv\Scripts\python.exe scripts/offline_calibration.py check --out data/offline_calibration/outputs
.venv\Scripts\python.exe scripts/offline_calibration.py research-profile --root data/offline_calibration --out data/offline_calibration/outputs --calibration-dir calibration
.venv\Scripts\python.exe scripts/offline_calibration.py dataset-mode --root data/offline_calibration --calibration-dir calibration --pair 14
```

Observed: `prepare` OK (13 pairs), `validate` OK (13/13 detected), `calibrate` completed, `check` PASS (dataset, monocular RMS, extrinsic RMS, rig triangulation check, stereo agreement, epipolar alignment, triangulation all OK). The check report states: "PASS validates the software on public images only - NOT the operator's real cameras."

## Automated regression results

Python focused/new suites:

```powershell
.venv\Scripts\python.exe -m pytest host/tests/test_dataset_offline.py host/tests/test_offline_calibration.py host/tests/test_live_assistant.py -q
```

Result: **28 passed**.

Full Python host suite:

```powershell
.venv\Scripts\python.exe -m pytest host/tests -q
```

Result: **all passed** (full host suite).

JS tests:

```powershell
node --test sensor-client/tests/*.test.mjs
```

Result: **28 passed, 0 failed**.

New/covered regression areas include: provenance schema presence, dataset artifact/profile loading, isolated `research_dataset_rig` installation, refusal of non-research artifacts, dataset replay reconstruction, `physical_device_ready=false`, session source isolation/switching, dataset routes, and refusal of dataset bindings to physical sensor IDs.

## API/UI exposure

- `GET /api/calibration/sources` - reports available physical/dataset sources and isolation metadata.
- `GET /api/dataset/calibration` - read-only dataset profile/provenance/artifact summary.
- `GET /api/dataset/stereo-assistant?pair=NN` - sessionless offline replay on real dataset observations.
- `GET/POST /api/sessions/{session_id}/calibration/source` - session-local source selection.
- `GET /api/sessions/{session_id}/stereo-assistant?pair=NN` - dataset replay when session source is `research_dataset`; physical WebSocket path when `physical`.
- Sensor UI assistant panel now has a calibration-source selector and dataset pair replay control. Physical polling remains the default; research dataset replay is explicitly labeled as not physical device readiness. No WebSocket protocol changes.

## Validated capabilities

- Real dataset can be prepared, validated, calibrated, checked, and installed as a first-class dataset rig.
- Dataset artifacts preserve provenance, camera IDs, matrices, distortion, R/t, projection, baseline, world frame, units, image dimensions, and validation metrics.
- Offline Live Stereo Assistant can replay real detected checkerboard observations through existing geometry/assessment/guidance services.
- Dataset mode exposes synchronization as unverified (no hardware timestamps) and keeps green light false for that reason.
- Physical and dataset calibration identities are isolated.

## Explicitly unavailable / not claimed

- Physical device readiness from dataset calibration.
- Physical ground-truth accuracy (square size undocumented; 25 mm assumed).
- Hardware timestamp synchronization quality.
- Hand landmarks / MediaPipe hand tracking in the dataset images.
- Any claim that dataset cameras are the operator's Android devices.
- Phase 3 gesture quality, Godot/runtime claims, or real-world rig accuracy.

## Startup / reproduction

```powershell
# From repo root
.venv\Scripts\python.exe scripts/offline_calibration.py prepare --root data/offline_calibration
.venv\Scripts\python.exe scripts/offline_calibration.py validate --root data/offline_calibration
.venv\Scripts\python.exe scripts/offline_calibration.py calibrate --root data/offline_calibration --out data/offline_calibration/outputs
.venv\Scripts\python.exe scripts/offline_calibration.py check --out data/offline_calibration/outputs
.venv\Scripts\python.exe scripts/offline_calibration.py research-profile --root data/offline_calibration --out data/offline_calibration/outputs --calibration-dir calibration
.venv\Scripts\python.exe scripts/offline_calibration.py dataset-mode --root data/offline_calibration --calibration-dir calibration --pair 14
```

For the UI, run the host as usual and open the Sensor page. Select **Research dataset calibration (offline replay)** in the Live stereo assistant panel and load a pair. This replay is offline evidence only and never indicates physical device readiness.
