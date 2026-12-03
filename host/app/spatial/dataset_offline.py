"""Offline Live-Stereo-Assistant replay on the REAL public research dataset.

This module NEVER invents observations: landmarks are the checkerboard corners detected in the actual
downloaded left/right JPG pairs, and the geometry comes from the ``research_dataset_rig`` artifacts
generated from those same images. It reuses the existing assessment, epipolar, triangulation,
reprojection and guidance services. Physical-device readiness is always false here.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np

from ..config import AssistantCfg, Settings, TriangulationCfg
from . import geometry as G
from . import offline_calibration as O
from .calibration_store import CalibrationRegistry, CalibrationStore, camera_model
from .stereo_assistant import (GuidanceEngine, Observation, StereoAssessment, WorkingVolume, assess, green_light,
                               triangulate_correspondence)


class DatasetOfflineError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def load_profile(calibration_root: Path | str) -> dict:
    p = Path(calibration_root) / O.RESEARCH_RIG_ID / "provenance" / "dataset_profile.json"
    if not p.is_file():
        raise DatasetOfflineError("PROFILE_MISSING",
                                  f"no research dataset profile at {p}; run 'offline_calibration.py research-profile'")
    try:
        profile = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise DatasetOfflineError("PROFILE_CORRUPT", f"{p}: {exc}") from None
    if profile.get("source_kind") != "research_dataset" or profile.get("synthetic") is not False:
        raise DatasetOfflineError("PROFILE_INVALID", "profile is not a non-synthetic research dataset profile")
    return profile


def research_registry(calibration_root: Path | str) -> CalibrationRegistry:
    """Dataset-only registry. allow_synthetic stays False and physical rigs are never consulted."""
    store = CalibrationStore(Path(calibration_root), O.RESEARCH_RIG_ID)
    reg = CalibrationRegistry(store, allow_synthetic=False)
    for cid in O.RESEARCH_CAMERA_IDS:
        art = reg.artifacts.get(cid)
        if art is None:
            raise DatasetOfflineError("ARTIFACT_MISSING", f"no dataset calibration artifact for '{cid}' in {store.rig_dir}")
        if art.synthetic or art.provenance is None or art.provenance.source_kind != "research_dataset":
            raise DatasetOfflineError("ARTIFACT_NOT_RESEARCH", f"'{cid}' is not a real research-dataset artifact")
    return reg


def _observations_for_pair(root: Path | str, pair_name: str, image_size: tuple[int, int],
                           subtract_half_pixel: bool) -> tuple[list[Observation], np.ndarray]:
    v = O.validate_dataset(root, detect=True)
    if not v["ok"]:
        raise DatasetOfflineError("DATASET_INVALID", "; ".join(v["problems"][:6]))
    samples = O.detected_samples(root, v)
    if pair_name not in samples:
        raise DatasetOfflineError("PAIR_UNAVAILABLE",
                                  f"pair '{pair_name}' has no detected observations; available: {', '.join(samples)}")
    aligned, _flipped = O.align_right_corners(samples)
    left_pts, right_pts = aligned[pair_name]
    if left_pts.shape != right_pts.shape:
        raise DatasetOfflineError("CORRESPONDENCE_MISMATCH", "left/right corner counts differ")
    # The existing Observation format uses Phase-1 edge-origin pixels. Detected corners are OpenCV
    # centre-origin, so shift them by +0.5 only when the configured conversion subtracts 0.5.
    offset = 0.5 if subtract_half_pixel else 0.0
    logical_ms = float(int(pair_name))          # pair INDEX only; NOT a hardware timestamp
    observations = []
    for cid, pts in zip(O.RESEARCH_CAMERA_IDS, (left_pts, right_pts)):
        landmarks = {f"corner_{i:02d}": (float(p[0] + offset), float(p[1] + offset), None)
                     for i, p in enumerate(pts)}
        observations.append(Observation(
            sensor_id=cid, camera_id=cid, effective_ms=logical_ms, received_ms=logical_ms,
            width=image_size[0], height=image_size[1], hand="board", landmarks=landmarks,
            status="tracked", ambiguous=False, multi_hand_count=1, connection="dataset",
        ))
    return observations, np.stack([left_pts, right_pts])


def _volume_from_reconstruction(registry: CalibrationRegistry, pts: np.ndarray,
                                tri_cfg: TriangulationCfg) -> WorkingVolume:
    """Derive the sampled working volume from ACTUAL triangulated board corners (never a guessed layout)."""
    cams = [camera_model(registry.artifacts[cid]) for cid in O.RESEARCH_CAMERA_IDS]
    xyz = []
    for i in range(pts.shape[1]):
        r = triangulate_correspondence(cams, pts[:, i, :], tri_cfg)
        if r["valid"]:
            xyz.append(r["xyz_m"])
    if len(xyz) < 3:
        raise DatasetOfflineError("NO_RECONSTRUCTION",
                                  "no reliable 3D board corners; cannot evaluate a dataset working volume")
    a = np.asarray(xyz, float)
    lo, hi = a.min(0), a.max(0)
    span = np.maximum(hi - lo, 0.02)
    margin = np.maximum(0.1 * span, 0.01)
    return WorkingVolume.from_dict({"min_m": (lo - margin).tolist(), "max_m": (hi + margin).tolist()})


def run_dataset_assistant(root: Path | str, calibration_root: Path | str, *, pair_name: str | None = None,
                          settings: Settings | None = None) -> dict:
    """Run the existing Live Stereo Assistant geometry path on one real synchronized dataset pair."""
    root = Path(root)
    profile = load_profile(calibration_root)
    reg = research_registry(calibration_root)
    assistant_cfg: AssistantCfg = (settings.assistant.model_copy(deep=True) if settings else AssistantCfg())
    tri_cfg = settings.fusion.triangulation if settings else TriangulationCfg()
    size = tuple(profile["dataset"]["image_size"])
    pair = pair_name or (profile.get("validation_metrics", {}).get("triangulation", {}).get("pair") or O.INDICES[-1])
    observations, pts = _observations_for_pair(root, str(pair), size, assistant_cfg.sync.subtract_half_pixel)
    volume = _volume_from_reconstruction(reg, pts, tri_cfg)
    now_ms = observations[0].effective_ms
    connected = list(O.RESEARCH_CAMERA_IDS)
    result = assess(observations, reg, volume, assistant_cfg, tri_cfg, now_ms=now_ms,
                    connected_sensor_ids=connected)
    metrics = copy.deepcopy(result.metrics)

    geom = dict(metrics.get("geometry") or {})
    geom.update({
        "source": "research_dataset",
        "dataset_id": profile["dataset"]["id"],
        "rig_id": O.RESEARCH_RIG_ID,
        "world_frame_id": profile["world_frame_id"],
        "unit": "m",
        "physical_device": False,
        "baseline_scale_note": "Metric scale follows the ASSUMED square size; not a physical ground-truth baseline.",
    })
    metrics["geometry"] = geom

    visibility = dict(metrics.get("common_visibility") or {})
    visibility["landmark_convention"] = "checkerboard inner corners detected in the real dataset images (NOT hand landmarks)"
    visibility["note"] = "Same-corner visibility, NOT exact 3D hand overlap."
    metrics["common_visibility"] = visibility

    # The dataset pairs by filename index; there are no per-frame timestamps. Report the structural
    # pairing and refuse to claim that temporal skew or staleness was measured.
    metrics["synchronization"] = {
        "basis": "synchronized_pair_index",
        "dataset_pair": str(pair),
        "hardware_timestamps_available": False,
        "skew_ms": None,
        "age_ms": None,
        "quality": "UNVERIFIED",
        "note": ("Images are a synchronized pair by identical filename index. No capture timestamps are provided, "
                 "so temporal skew/age cannot be calculated from this dataset."),
    }
    vol = dict(metrics.get("common_3d_volume") or {})
    vol["volume_basis"] = "bounding box of the actually triangulated dataset board corners (expanded 10%)"
    vol["note"] = "Sampled visibility of the reconstructed dataset board region; NOT the operator's hand workspace."
    metrics["common_3d_volume"] = vol

    reasons = list(result.reasons) + ["no hardware timestamps: temporal synchronization cannot be measured from this dataset"]
    assessment = StereoAssessment(False, reasons, metrics)
    state = metrics.get("calibration", {})
    metrics["green_light"] = green_light(reasons, state, connected, metrics)

    guidance_cfg = assistant_cfg.model_copy(deep=True)
    guidance_cfg.guidance.confirm_frames = 1
    guidance_cfg.guidance.cooldown_ms = 0
    guidance = GuidanceEngine(guidance_cfg).update(assessment, now_ms)
    guidance.update({"applies_to": O.RESEARCH_RIG_ID, "physical_action_allowed": False})

    return {
        "session_id": "offline_research_dataset",
        "session_state": "active",              # lets the existing assistant panel render this payload
        "generated_at_ms": now_ms,
        "mode": "dataset_offline",
        "calibration_source": "research_dataset",
        "physical_device_ready": False,
        "pair": str(pair),
        "dataset": profile["dataset"],
        "provenance": profile["provenance"],
        "calibration_validity": state,
        "geometry": geom,
        "assessment": assessment.to_dict(),
        "guidance": guidance,
        "connected_sensors": connected,
        "validation_metrics": profile.get("validation_metrics"),
        "missing_inputs": list(profile.get("missing_inputs", [])),
        "unit": "m",
        "note": ("Offline replay of REAL research-dataset images using research_dataset_rig calibration. "
                 "This is NOT physical-device calibration or readiness; no hand landmarks or hardware timestamps "
                 "are present in the dataset."),
    }
