"""Live stereo geometry assessment + guided positioning for the Sensor page.

Pure host-side logic: it consumes the EXISTING calibration artifacts, ``CameraModel`` and
observation format. It never invents geometry from a public dataset and never publishes an invalid
reconstruction. The host API is a thin adapter over these functions; the browser sends landmarks over
the EXISTING WebSocket protocol (no image/video transport is added).

Conventions are exactly those of :mod:`host.app.spatial.geometry`:
  * world = metres, right-handed reference-board frame;
  * extrinsics are world -> camera (``X_cam = R X_world + t``);
  * observation pixels are Phase-1 edge-origin pixels; ``u_cv = x_px - 0.5`` unless configured otherwise.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from . import geometry as G
from .calibration_schema import CalibrationArtifact
from .calibration_store import CalibrationRegistry, camera_model, check_rig
from ..config import AssistantCfg, TriangulationCfg

LANDMARK_CONVENTION = "Phase-1 ids: wrist, thumb_tip, index_tip, index_mcp, pinky_mcp"


# --------------------------------------------------------------------------------------------- data
@dataclass(frozen=True)
class WorkingVolume:
    """Operator-defined target workspace in the rig/world frame (metres)."""

    min_m: tuple[float, float, float]
    max_m: tuple[float, float, float]

    @property
    def center(self) -> np.ndarray:
        return (np.asarray(self.min_m) + np.asarray(self.max_m)) / 2.0

    def sample_points(self, n: int = 5) -> np.ndarray:
        if n < 2:
            raise ValueError("sample grid must be >= 2 per axis")
        xs = np.linspace(self.min_m[0], self.max_m[0], n)
        ys = np.linspace(self.min_m[1], self.max_m[1], n)
        zs = np.linspace(self.min_m[2], self.max_m[2], n)
        return np.array([[x, y, z] for x in xs for y in ys for z in zs], float)

    @classmethod
    def from_dict(cls, d: dict) -> "WorkingVolume":
        lo, hi = np.asarray(d["min_m"], float), np.asarray(d["max_m"], float)
        if lo.shape != (3,) or hi.shape != (3,) or not np.all(np.isfinite(lo)) or not np.all(np.isfinite(hi)) or np.any(hi <= lo):
            raise ValueError("workspace min_m/max_m must be finite 3-vectors with max > min")
        return cls(tuple(lo.tolist()), tuple(hi.tolist()))


@dataclass
class Observation:
    """One sensor observation as accepted by the existing WebSocket ingestion path.

    ``landmarks`` maps the Project-1 landmark id to ``(x_px, y_px, confidence|None)`` with raw
    Phase-1 edge-origin pixels; conversion to OpenCV centre-origin is done by :func:`assess`.
    """

    sensor_id: str
    camera_id: str | None
    effective_ms: float
    received_ms: float
    width: int
    height: int
    hand: str
    landmarks: dict[str, tuple[float, float, float | None]]
    status: str = "tracked"
    ambiguous: bool = False
    multi_hand_count: int = 1
    connection: str = "online"

    @property
    def tracked(self) -> bool:
        return self.status == "tracked" and bool(self.landmarks) and not self.ambiguous and self.multi_hand_count <= 1


@dataclass
class StereoAssessment:
    ok: bool
    reasons: list[str]
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"available": self.ok, "reasons": list(self.reasons), **self.metrics}


# --------------------------------------------------------------------------------------------- calibration / geometry
def calibration_state(registry: CalibrationRegistry, observations: Sequence[Observation]) -> dict:
    """Explicit, honest validity state; image-content changes alone NEVER prove camera movement."""
    rep = check_rig(registry.artifacts, registry.allow_synthetic)
    resolved = []
    for o in observations:
        r = registry.resolve(o.sensor_id, o.width, o.height)
        resolved.append({"sensor_id": o.sensor_id, "camera_id": r.camera_id, "problem": r.problem,
                         "detail": r.detail, "calibration_id": r.artifact.calibration_id if r.artifact else None})
    bad = {"INVALIDATED", "NOT_FOUND", "SYNTHETIC_REFUSED", "DIMENSION_MISMATCH", "LOAD_ERROR", "NOT_BOUND"}
    sids = [o.sensor_id for o in observations]
    compat, incompatible = registry.compatible_ids(sids)
    usable_cameras = [cid for cid, v in rep["cameras"].items() if not v["problems"]]
    rig_mismatch = incompatible or any("INCOMPATIBLE_RIG" in v["problems"] for v in rep["cameras"].values())
    artifact_problem = any(v["problems"] for v in rep["cameras"].values())
    if rep["can_triangulate"] and not resolved:
        # Calibration files exist, but there is no observation evidence yet. Do not call this a live
        # stereo measurement: this also prevents a dataset rig from looking 'ready' with zero data.
        state = "CALIBRATED_NO_OBSERVATIONS"
    elif rep["can_triangulate"] and len(compat) >= 2 and all(r["problem"] is None for r in resolved):
        state = "STEREO_CALIBRATION_VALID"
    elif not rep["cameras"]:
        state = "NOT_CALIBRATED"
    elif (any(r["problem"] in bad or r["problem"] == "INCOMPATIBLE_RIG" for r in resolved)
          or artifact_problem or rig_mismatch):
        state = "RECALIBRATION_REQUIRED"
    elif len(observations) >= 2 and len(usable_cameras) >= 2 and len(compat) < 2:
        state = "RECALIBRATION_REQUIRED"
    else:
        state = "INTRINSICS_ONLY_OR_INCOMPATIBLE_RIG"
    return {
        "state": state,
        "summary": rep["summary"],
        "cameras": rep["cameras"],
        "compatible_sensors": sorted(compat),
        "resolved": resolved,
        "movement_note": ("Camera movement cannot be inferred from image content alone. If a camera was physically moved, "
                          "invalidate it explicitly and reload the canonical calibration artifacts."),
    }


def relative_geometry(left: CalibrationArtifact, right: CalibrationArtifact) -> dict:
    """Stereo relationship derived ONLY from the canonical calibration artifacts (extrinsics are resolution independent)."""
    ml, mr = camera_model(left), camera_model(right)
    R = mr.R @ ml.R.T
    t = (mr.t - R @ ml.t).reshape(3)
    return {
        "left_camera_id": ml.camera_id, "right_camera_id": mr.camera_id,
        "left_center_world_m": ml.center.tolist(), "right_center_world_m": mr.center.tolist(),
        "relative_rotation": R.tolist(), "relative_rotation_deg": float(G.rotation_angle_deg(R, np.eye(3))),
        "relative_translation_m": t.tolist(), "baseline_m": float(np.linalg.norm(t)),
        "left_view_direction_world": (ml.R.T @ np.array([0.0, 0.0, 1.0])).tolist(),
        "right_view_direction_world": (mr.R.T @ np.array([0.0, 0.0, 1.0])).tolist(),
        "left_camera_rotation_world_to_camera": ml.R.tolist(),
        "right_camera_rotation_world_to_camera": mr.R.tolist(),
        "world_frame_id": left.world_frame_id, "rig_calibration_id": left.rig_calibration_id,
        "unit": "m", "source": "canonical_calibration",
    }


def in_view(cam: G.CameraModel, point_world: np.ndarray) -> bool:
    X = np.asarray(point_world, float).reshape(1, 3)
    if G.depth(cam, X)[0] <= 0:
        return False
    uv = G.project(cam, X)[0]
    return bool(np.all(np.isfinite(uv)) and 0 <= uv[0] < cam.width and 0 <= uv[1] < cam.height)


def common_volume_metrics(cams: Sequence[G.CameraModel], volume: WorkingVolume, n: int = 5) -> dict:
    """Sample the CONFIGURED workspace; report measured visibility, never a fabricated volume percentage."""
    pts = volume.sample_points(n)
    per = {c.camera_id: np.array([in_view(c, p) for p in pts]) for c in cams}
    both = np.logical_and.reduce(list(per.values())) if per else np.zeros(len(pts), bool)
    common = pts[both]
    bbox = {"min_m": common.min(0).tolist(), "max_m": common.max(0).tolist()} if len(common) else None
    return {
        "workspace_min_m": list(volume.min_m), "workspace_max_m": list(volume.max_m), "grid": [n, n, n],
        "sample_count": int(len(pts)), "per_camera_visible_fraction": {k: float(v.mean()) for k, v in per.items()},
        "common_visible_fraction": float(both.mean()), "common_sample_count": int(both.sum()),
        "common_bbox_m": bbox, "target_center_world_m": volume.center.tolist(),
        "method": f"{n}x{n}x{n} grid of the configured workspace projected with calibrated K,R,t (image bounds + positive depth)",
        "note": "Sampled visibility estimate, NOT an exact swept 3D volume; invalid without valid calibration.",
    }


def epipolar_distance_px(cam_l: G.CameraModel, cam_r: G.CameraModel, p_l: Sequence[float], p_r: Sequence[float]) -> float:
    """Point-to-epipolar-line distance in the RIGHT image, measured in normalized units and scaled by focal length.

    Uses undistorted normalized coordinates and the calibrated relative pose (not raw image coordinates).
    """
    n_l = G.undistort_to_normalized(cam_l, np.asarray(p_l, float).reshape(1, 2))[0]
    n_r = G.undistort_to_normalized(cam_r, np.asarray(p_r, float).reshape(1, 2))[0]
    if not (np.all(np.isfinite(n_l)) and np.all(np.isfinite(n_r))):
        return float("inf")
    R = cam_r.R @ cam_l.R.T
    t = (cam_r.t - R @ cam_l.t).reshape(3)
    line = np.cross(t, R @ np.array([n_l[0], n_l[1], 1.0]))
    denom = float(np.hypot(line[0], line[1]))
    if denom <= 1e-12:
        return float("inf")
    return float(abs(float(line @ np.array([n_r[0], n_r[1], 1.0]))) / denom * cam_r.focal_px)


def triangulate_correspondence(cams: Sequence[G.CameraModel], pts_cv_px: np.ndarray,
                               cfg: TriangulationCfg | None = None) -> dict:
    """Use the EXISTING geometry service; return NO point when any validation gate fails."""
    cfg = cfg or TriangulationCfg()
    r = G.triangulate_dlt(list(cams), np.asarray(pts_cv_px), cfg.min_homogeneous_w)
    if not r.ok or r.point is None:
        return {"valid": False, "reason": r.reason or "TRIANGULATION_FAILED"}
    X = r.point
    if cfg.refine_iterations:
        Xr = G.refine_gauss_newton(list(cams), pts_cv_px, X, cfg.refine_iterations)
        if np.all(np.isfinite(Xr)):
            X = Xr
    ok_depth, depths, why = G.check_depths(list(cams), X, cfg.min_depth_m, cfg.max_depth_m)
    if not ok_depth:
        return {"valid": False, "reason": why or "BAD_DEPTH", "depths_m": depths}
    angle = float(G.max_ray_angle_deg(list(cams), X))
    if angle < cfg.min_ray_angle_deg:
        return {"valid": False, "reason": "BASELINE_TOO_SMALL", "ray_angle_deg": angle, "depths_m": depths}
    errors = G.reprojection_errors(list(cams), X, pts_cv_px)
    rms = float(np.sqrt(np.mean(np.square(errors))))
    if rms > cfg.max_reprojection_error_px or float(errors.max()) > cfg.max_view_reprojection_px:
        return {"valid": False, "reason": "FUSION_OUTLIER", "reproj_rms_px": rms,
                "per_view_px": [float(e) for e in errors], "ray_angle_deg": angle, "depths_m": depths}
    return {"valid": True, "xyz_m": np.asarray(X).tolist(), "reproj_rms_px": rms,
            "per_view_px": [float(e) for e in errors], "ray_angle_deg": angle, "depths_m": depths,
            "homogeneous_ratio": r.homogeneous_ratio}


# --------------------------------------------------------------------------------------------- pair selection
def _select_pair(observations: Sequence[Observation], registry: CalibrationRegistry) -> tuple[Observation, Observation] | None:
    by_sensor: dict[str, Observation] = {}
    for o in observations:
        if not o.tracked or o.hand in ("unknown", "no_hand"):
            continue
        if o.sensor_id not in by_sensor or o.effective_ms > by_sensor[o.sensor_id].effective_ms:
            by_sensor[o.sensor_id] = o
    compat, _ = registry.compatible_ids(list(by_sensor))
    usable = []
    for sid, o in by_sensor.items():
        if sid not in compat:
            continue
        r = registry.resolve(sid, o.width, o.height)
        if r.problem is None and r.camera_id is not None:
            usable.append(o)
    by_cam: dict[str, Observation] = {}
    for o in usable:
        cid = registry.camera_for(o.sensor_id)
        if cid not in by_cam or o.effective_ms > by_cam[cid].effective_ms:
            by_cam[cid] = o
    if len(by_cam) < 2:
        return None
    pairs = []
    cids = sorted(by_cam)
    for i, c1 in enumerate(cids):
        for c2 in cids[i + 1:]:
            pairs.append((abs(by_cam[c1].effective_ms - by_cam[c2].effective_ms), by_cam[c1], by_cam[c2]))
    _, a, b = min(pairs, key=lambda x: x[0])
    return a, b


# --------------------------------------------------------------------------------------------- assessment
def assess(observations: Sequence[Observation], registry: CalibrationRegistry, volume: WorkingVolume,
           assistant_cfg: AssistantCfg | dict | None = None, triangulation_cfg: TriangulationCfg | None = None,
           now_ms: float | None = None, connected_sensor_ids: Sequence[str] | None = None) -> StereoAssessment:
    """Compute the five primary live variables from real observations + calibrated geometry only."""
    cfg = assistant_cfg if isinstance(assistant_cfg, AssistantCfg) else AssistantCfg.model_validate(assistant_cfg or {})
    tri_cfg = triangulation_cfg or TriangulationCfg()
    state = calibration_state(registry, observations)
    if state["state"] != "STEREO_CALIBRATION_VALID":
        return StereoAssessment(False, ["calibration invalid: " + state["summary"]],
                                {"calibration": state, "green_light": green_light([], state, connected_sensor_ids)})

    pair = _select_pair(observations, registry)
    if pair is None:
        # Report WHY no pair can be used instead of silently showing an empty/no-data page.
        calibrated, ambiguous, labels = [], [], set()
        for o in observations:
            if registry.resolve(o.sensor_id, o.width, o.height).problem is not None:
                continue
            calibrated.append(o.sensor_id)
            labels.add(o.hand)
            if o.ambiguous or o.multi_hand_count > 1 or o.hand in ("unknown", "no_hand") or not o.landmarks:
                ambiguous.append(o.sensor_id)
        pair_reasons = []
        if ambiguous:
            pair_reasons.append(f"multi-hand ambiguity or missing landmarks on sensor(s): {', '.join(ambiguous)}")
        if len(labels) > 1:
            pair_reasons.append("hand-label disagreement across cameras")
        if len(calibrated) < 2:
            pair_reasons.append("fewer than two calibrated sensors have current observations")
        if not pair_reasons:
            pair_reasons.append("no valid tracked observation pair from two compatible calibrated cameras")
        visibility = {
            "visibility_status": "LOW" if calibrated else "NO_DATA",
            "available_sensor_ids": calibrated, "ambiguous_sensor_ids": ambiguous,
            "ambiguous": bool(ambiguous), "hand_labels": sorted(labels),
            "common_landmark_ids": [], "common_landmark_count": 0,
            "note": "Macro visibility only; no epipolar/reconstruction claims without a valid pair.",
        }
        return StereoAssessment(False, pair_reasons,
                                {"calibration": state, "common_visibility": visibility,
                                 "green_light": green_light(pair_reasons, state, connected_sensor_ids)})
    a, b = pair
    ra = registry.resolve(a.sensor_id, a.width, a.height)
    rb = registry.resolve(b.sensor_id, b.width, b.height)
    cid_a, cid_b = ra.camera_id, rb.camera_id
    arts = {cid_a: ra.artifact, cid_b: rb.artifact}
    cams = {cid_a: ra.model, cid_b: rb.model}       # resolution-resolved (same-aspect scaling applied)
    geom = relative_geometry(arts[cid_a], arts[cid_b])
    vol = common_volume_metrics([cams[cid_a], cams[cid_b]], volume)
    reasons: list[str] = []

    # --- common hand visibility (NOT exact 3D overlap)
    if a.hand != b.hand:
        reasons.append("hand label disagreement between cameras (not the same physical hand)")
    ids = sorted(set(a.landmarks) & set(b.landmarks))
    union = sorted(set(a.landmarks) | set(b.landmarks))
    fraction = len(ids) / max(1, len(union))
    visibility = {
        "left_sensor_id": a.sensor_id, "right_sensor_id": b.sensor_id,
        "left_landmark_ids": sorted(a.landmarks), "right_landmark_ids": sorted(b.landmarks),
        "common_landmark_ids": ids, "common_landmark_count": len(ids),
        "common_landmark_percentage": 100.0 * fraction, "missing_landmark_count": len(union) - len(ids),
        "ambiguous": a.ambiguous or b.ambiguous, "hand_label": a.hand if a.hand == b.hand else None,
        "visibility_status": "OK" if ids and fraction >= cfg.quality.min_common_landmark_fraction and a.hand == b.hand else "LOW",
        "note": "same-hand landmark visibility, NOT exact 3D overlap",
    }
    if visibility["visibility_status"] != "OK":
        reasons.append("insufficient common landmarks / multi-hand ambiguity / hand disagreement")

    # --- frame synchronization (existing clock-offset timeline)
    skew = abs(a.effective_ms - b.effective_ms)
    now = now_ms if now_ms is not None else max(a.received_ms, b.received_ms)
    age = max(now - a.effective_ms, now - b.effective_ms)
    sync = {"left_timestamp_ms": a.effective_ms, "right_timestamp_ms": b.effective_ms, "skew_ms": skew,
            "max_skew_ms": cfg.sync.max_skew_ms, "age_ms": age, "max_age_ms": cfg.sync.max_age_ms,
            "stale": age > cfg.sync.max_age_ms, "quality": "OK" if skew <= cfg.sync.max_skew_ms and age <= cfg.sync.max_age_ms else "DEGRADED"}
    if sync["quality"] != "OK":
        reasons.append("frame synchronization degraded or stale")

    # --- epipolar consistency + triangulation (calibrated geometry, no raw-coordinate comparison)
    h = cfg.sync.subtract_half_pixel
    ep_errors, recon = [], []
    for lid in ids:
        pl = G.to_cv_pixels(np.asarray(a.landmarks[lid][:2], float), h)[0]
        pr = G.to_cv_pixels(np.asarray(b.landmarks[lid][:2], float), h)[0]
        d = epipolar_distance_px(cams[cid_a], cams[cid_b], pl, pr)
        ep_errors.append(d)
        if d > cfg.quality.max_epipolar_max_px:
            continue
        r = triangulate_correspondence([cams[cid_a], cams[cid_b]], np.stack([pl, pr]), tri_cfg)
        if r["valid"]:
            conf_a, conf_b = a.landmarks[lid][2], b.landmarks[lid][2]
            conf = float(np.mean([c for c in (conf_a, conf_b) if c is not None])) if any(
                c is not None for c in (conf_a, conf_b)) else None
            recon.append({"landmark_id": lid, "left_xy_px": pl.tolist(), "right_xy_px": pr.tolist(),
                          "xyz_m": r["xyz_m"], "reproj_rms_px": r["reproj_rms_px"],
                          "per_view_px": r["per_view_px"], "ray_angle_deg": r["ray_angle_deg"],
                          "confidence": conf, "valid": True})
    ep = {"mean_error_px": float(np.mean(ep_errors)) if ep_errors else None,
          "max_error_px": float(np.max(ep_errors)) if ep_errors else None,
          "valid_correspondence_percentage": 100.0 * len(recon) / max(1, len(ids)),
          "quality": "OK" if ep_errors and np.mean(ep_errors) <= cfg.quality.max_epipolar_mean_px and np.max(ep_errors) <= cfg.quality.max_epipolar_max_px else "LOW",
          "unit": "px"}
    if ep["quality"] != "OK":
        reasons.append("epipolar consistency below threshold (verify calibration before moving cameras)")
    reproj = [r["reproj_rms_px"] for r in recon]
    reconstruction = {
        "valid_landmark_count": len(recon), "landmarks": recon,
        "reproj_mean_px": float(np.mean(reproj)) if reproj else None,
        "reproj_max_px": float(np.max(reproj)) if reproj else None,
        "validity_percentage": 100.0 * len(recon) / max(1, len(ids)),
        "validity_status": "OK" if len(recon) >= 2 and reproj and np.mean(reproj) <= cfg.quality.max_reproj_mean_px else "LOW",
        "unit": "px", "world_frame_id": geom["world_frame_id"],
    }
    if reconstruction["validity_status"] != "OK":
        reasons.append("insufficient valid triangulated landmarks")
    vol["validity"] = "OK" if vol["common_visible_fraction"] >= cfg.quality.min_common_volume_fraction else "LOW"
    if vol["validity"] != "OK":
        reasons.append("configured working volume not sufficiently visible in both cameras")

    metrics = {
        "calibration": state, "geometry": geom, "common_visibility": visibility, "synchronization": sync,
        "epipolar": ep, "reconstruction": reconstruction, "common_3d_volume": vol,
        "sensor_ids": [a.sensor_id, b.sensor_id], "camera_ids": [cid_a, cid_b], "hand": a.hand,
        "landmark_convention": LANDMARK_CONVENTION,
    }
    metrics["green_light"] = green_light(reasons, state, connected_sensor_ids, metrics)
    return StereoAssessment(not reasons, reasons, metrics)


def green_light(reasons: Sequence[str], state: dict, connected_sensor_ids: Sequence[str] | None,
                metrics: dict | None = None) -> dict:
    """No green status unless EVERY required condition is known to pass."""
    required = [
        ("both_cameras_connected", bool(connected_sensor_ids) and len(set(connected_sensor_ids)) >= 2),
        ("streams_valid", bool(metrics) and metrics.get("common_visibility", {}).get("visibility_status") == "OK"),
        ("stereo_calibration_valid", state.get("state") == "STEREO_CALIBRATION_VALID"),
        ("working_volume_observed", bool(metrics) and metrics.get("common_3d_volume", {}).get("validity") == "OK"),
        ("corresponding_landmarks_reliable", bool(metrics) and metrics.get("reconstruction", {}).get("validity_status") == "OK"),
        ("synchronization_within_limits", bool(metrics) and metrics.get("synchronization", {}).get("quality") == "OK"),
        ("epipolar_consistency_ok", bool(metrics) and metrics.get("epipolar", {}).get("quality") == "OK"),
        ("reconstruction_quality_ok", bool(metrics) and metrics.get("reconstruction", {}).get("validity_status") == "OK"),
        ("common_volume_suitable", bool(metrics) and metrics.get("common_3d_volume", {}).get("validity") == "OK"),
    ]
    missing = [name for name, ok in required if not ok]
    return {"ready": not missing and not reasons, "missing": missing, "conditions": dict(required)}


# --------------------------------------------------------------------------------------------- guidance
@dataclass
class GuidanceDecision:
    code: str
    sensor_id: str | None
    direction: str
    magnitude_m: float | None
    reason: str
    evidence: dict
    confidence: float
    expected_improvement: str
    movement_type: str = "none"      # physical_move | rotation | target | calibration | detection | none


class GuidanceEngine:
    """Stable, evidence-based recommendations; no direction is guessed from a single image."""

    def __init__(self, cfg: AssistantCfg | dict | None = None):
        self.cfg = (cfg if isinstance(cfg, AssistantCfg) else AssistantCfg.model_validate(cfg or {})).guidance
        self._candidate: GuidanceDecision | None = None
        self._confirmed = 0
        self._last: GuidanceDecision | None = None
        self._last_ms = -float("inf")

    def _decide(self, assessment: StereoAssessment, now_ms: float) -> GuidanceDecision:
        m = assessment.metrics
        if m.get("calibration", {}).get("state") != "STEREO_CALIBRATION_VALID":
            return GuidanceDecision("RECALIBRATE", None, "recalibrate stereo geometry", None,
                                    "geometry is not valid; old extrinsics must not be used",
                                    {"state": m.get("calibration", {}).get("state")}, 1.0,
                                    "restores trustworthy 3D geometry", "calibration")
        if m.get("synchronization", {}).get("quality") == "UNVERIFIED":
            return GuidanceDecision("VERIFY_SYNC", None, "verify synchronization source before positioning", None,
                                    "dataset pairing has no hardware timestamps; temporal skew is not measured",
                                    {"basis": m["synchronization"].get("basis"),
                                     "hardware_timestamps_available": m["synchronization"].get("hardware_timestamps_available")},
                                    0.9, "evidence-based timing assessment", "none")
        if m.get("synchronization", {}).get("quality") == "DEGRADED":
            return GuidanceDecision("FIX_SYNC", None, "check clock/network, not camera position", None,
                                    "capture-time skew prevents reliable stereo correspondence",
                                    {"skew_ms": m["synchronization"].get("skew_ms"), "stale": m["synchronization"].get("stale")},
                                    0.9, "valid correspondences", "none")
        if m.get("epipolar", {}).get("quality") == "LOW" and m.get("epipolar", {}).get("mean_error_px") is not None:
            return GuidanceDecision("RECALIBRATE", None, "recalibrate stereo geometry", None,
                                    "calibrated epipolar geometry does not match current observations",
                                    {"mean_epipolar_px": m["epipolar"]["mean_error_px"]}, 0.85,
                                    "restores epipolar alignment", "calibration")
        if m.get("common_visibility", {}).get("visibility_status") != "OK":
            return GuidanceDecision("IMPROVE_DETECTION", None, "improve lighting / reduce motion blur", None,
                                    "landmarks are missing or ambiguous; moving a camera would not fix detection",
                                    {"common_count": m["common_visibility"].get("common_landmark_count"),
                                     "ambiguous": m["common_visibility"].get("ambiguous")}, 0.8,
                                    "more reliable landmarks", "detection")
        vol = m.get("common_3d_volume", {})
        if vol.get("validity") == "LOW":
            move = self._volume_guidance(m, vol)
            if move is not None:
                return move
            return GuidanceDecision("ADJUST_WORKSPACE", None, "review or enlarge the configured working volume", None,
                                    "no calibrated camera-specific direction is supported by the current samples",
                                    {"common_fraction": vol.get("common_visible_fraction")}, 0.55,
                                    "honest geometry-aware choice", "target")
        if assessment.ok:
            return GuidanceDecision("KEEP_POSITION", None, "keep current camera position", None,
                                    "all calibrated geometry, sync, visibility and reconstruction gates pass",
                                    {"reproj_mean_px": m["reconstruction"].get("reproj_mean_px"),
                                     "skew_ms": m["synchronization"].get("skew_ms")}, 0.95,
                                    "stable tracking", "none")
        return GuidanceDecision("INSPECT_METRICS", None, "review detailed metrics", None,
                                "no single camera adjustment is supported by the measurements",
                                {"reasons": assessment.reasons}, 0.3, "avoid an unsupported movement", "none")

    def _volume_guidance(self, m: dict, vol: dict) -> GuidanceDecision | None:
        """Derive a direction from CALIBRATED projection of the workspace, never from one image alone."""
        geom = m.get("geometry", {})
        center = np.asarray(vol.get("target_center_world_m"), float)
        ids, camera_ids = m.get("sensor_ids", []), m.get("camera_ids", [])
        per = vol.get("per_camera_visible_fraction", {})
        if not per or len(ids) < 2 or len(camera_ids) < 2 or center.shape != (3,):
            return None
        worst_cam = min(per, key=per.get)
        if worst_cam not in camera_ids:
            return None
        sid = ids[camera_ids.index(worst_cam)]
        if worst_cam == geom.get("left_camera_id"):
            c_world, R = geom.get("left_center_world_m"), geom.get("left_camera_rotation_world_to_camera")
        elif worst_cam == geom.get("right_camera_id"):
            c_world, R = geom.get("right_center_world_m"), geom.get("right_camera_rotation_world_to_camera")
        else:
            return None
        if c_world is None or R is None:
            return None
        # Direction in camera axes: camera x = image right, camera y = image down, camera z = forward.
        d_cam = np.asarray(R, float) @ (center - np.asarray(c_world, float))
        dx, dy, dz = (float(v) for v in d_cam)
        if abs(dz) > max(abs(dx), abs(dy)) * 1.5:
            direction = "move closer to the target workspace" if dz > 0 else "move farther from the target workspace"
            magnitude = self.cfg.depth_step_m
            movement = "physical_move"
        elif abs(dx) >= abs(dy):
            direction = "move the sensor to the right" if dx > 0 else "move the sensor to the left"
            magnitude = self.cfg.lateral_step_m
            movement = "physical_move"
        else:
            direction = "tilt downward" if dy > 0 else "tilt upward"
            magnitude = None
            movement = "rotation"
        return GuidanceDecision(
            "MOVE_FOR_VOLUME", sid, direction, magnitude,
            f"workspace visibility {vol.get('common_visible_fraction', 0):.1%} is below target; worst camera {worst_cam} sees {per[worst_cam]:.1%}",
            {"per_camera_visible_fraction": per, "workspace_min_m": vol.get("workspace_min_m"),
             "workspace_max_m": vol.get("workspace_max_m"), "target_center_world_m": center.tolist(),
             "camera_center_world_m": list(c_world), "direction_vector_camera_m": [dx, dy, dz]},
            0.7, "larger common 3D observation region", movement)

    def update(self, assessment: StereoAssessment, now_ms: float) -> dict:
        """Consecutive-frame confirmation + hysteresis + cooldown; keeps previous advice until stable."""
        cand = self._decide(assessment, now_ms)
        if self._last and cand.code == self._last.code:
            self._candidate, self._confirmed = None, 0
            return self._as_dict(self._last, held=True)
        # Hysteresis protects a still-valid instruction; it must never keep a stale
        # "keep position" after the measured conditions have stopped being valid.
        stale_keep = self._last is not None and self._last.code == "KEEP_POSITION" and not assessment.ok
        if cand.confidence < self.cfg.min_confidence and not stale_keep:
            self._candidate, self._confirmed = None, 0
            return self._as_dict(self._last, held=True, blocked="low confidence")
        if self._last and not stale_keep and cand.confidence < self._last.confidence + self.cfg.hysteresis:
            return self._as_dict(self._last, held=True, pending=cand.code, blocked="hysteresis")
        if self._candidate and self._candidate.code == cand.code:
            self._confirmed += 1
        else:
            self._candidate, self._confirmed = cand, 1
        if self._confirmed < self.cfg.confirm_frames:
            return self._as_dict(self._last, held=True, pending=cand.code)
        if now_ms - self._last_ms < self.cfg.cooldown_ms and self._last and self._last.code != "KEEP_POSITION":
            return self._as_dict(self._last, held=True, cooling=True)
        self._last, self._last_ms, self._candidate, self._confirmed = cand, now_ms, None, 0
        return self._as_dict(cand, held=False)

    @staticmethod
    def _as_dict(d: GuidanceDecision | None, *, held: bool, **extra) -> dict:
        if d is None:
            return {"code": "AWAITING_DATA", "held": held, **extra}
        return {"code": d.code, "sensor_id": d.sensor_id, "direction": d.direction,
                "magnitude_m": d.magnitude_m, "movement_type": d.movement_type, "reason": d.reason,
                "evidence": d.evidence, "confidence": d.confidence,
                "expected_improvement": d.expected_improvement, "held": held, **extra}
