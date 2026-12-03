"""Guided physical camera calibration workflow.

This module turns browser-captured checkerboard frames into real calibration artifacts using the
existing OpenCV calibration services. It never fabricates geometry, never uses the research dataset,
and never marks physical readiness from dataset artifacts.

Layout under calibration root:
  physical_work/<rig_id>/<profile_key>/intrinsic_frames/*.png
  physical_work/<rig_id>/<profile_key>/intrinsic_result.json
  physical_work/<rig_id>/stereo_pairs/<pair_token>/{left,right}.json + images
  physical_work/<rig_id>/stereo_result.json
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..config import Settings
from . import calibration_tool as T
from .calibration_schema import CalibrationArtifact, IntrinsicsArtifact
from .calibration_store import CalibrationStore, camera_model

_SAFE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}


class PhysicalCalibrationError(Exception):
    def __init__(self, code: str, message: str, *, detail: dict | None = None):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.detail = code, message, detail or {}


def _check_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not _SAFE.match(value):
        raise PhysicalCalibrationError("INVALID_ID", f"{label} must match {_SAFE.pattern}")
    return value


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        finally:
            raise


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _safe_image_name(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(name).name)[:80] or "frame.png"
    if Path(base).suffix.lower() not in _IMAGE_EXTS:
        base += ".png"
    return base


class PhysicalCalibrationManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.calibration_root / "physical_work" / settings.fusion.spatial.rig_id
        self.store = CalibrationStore(settings.calibration_root, settings.fusion.spatial.rig_id)
        self.qcfg = settings.fusion.spatial  # not used directly; quality cfg below
        self.quality = settings.fusion.calibration_quality
        self.pattern = (9, 6)
        self.square_m = 0.025  # default checkerboard square; user can override per request

    def _cam_dir(self, profile_key: str) -> Path:
        return self.root / _check_id(profile_key, "profile_key")

    def _frames_dir(self, profile_key: str) -> Path:
        return self._cam_dir(profile_key) / "intrinsic_frames"

    def _intrinsic_result_path(self, profile_key: str) -> Path:
        return self._cam_dir(profile_key) / "intrinsic_result.json"

    def _stereo_dir(self) -> Path:
        return self.root / "stereo_pairs"

    def camera_status(self, profile_key: str | None, image_size: tuple[int, int] | None = None) -> dict:
        if not profile_key:
            return {
                "profile_key": None, "camera_id": None, "intrinsic_status": "missing",
                "extrinsic_status": "missing", "ready": False,
                "detail": "No camera profile key reported by the sensor client.",
                "next_action": "Open the sensor page on the phone and allow camera access so the client can report a stable camera profile.",
            }
        _check_id(profile_key, "profile_key")
        camera_id = profile_key
        frames_dir = self._frames_dir(profile_key)
        frame_count = len([p for p in frames_dir.glob("*") if p.suffix.lower() in _IMAGE_EXTS]) if frames_dir.exists() else 0
        intrinsic_result = _read_json(self._intrinsic_result_path(profile_key)) or {}
        artifact = None
        load_error = None
        try:
            artifact = self.store.load_camera(camera_id)
        except Exception as exc:
            if (self.store.camera_path(camera_id)).exists():
                load_error = str(exc)

        intrinsic_status = "missing"
        extrinsic_status = "missing"
        detail = "No intrinsic calibration found for this physical camera profile."
        next_action = "Capture checkerboard frames for this camera and run intrinsic calibration."

        if artifact is not None:
            if artifact.validity.status != "valid":
                intrinsic_status = "invalid"
                extrinsic_status = "invalid"
                detail = f"Calibration artifact is invalid: {artifact.validity.reason or 'no reason'}"
                next_action = "Recalibrate this camera or invalidate/reload after fixing the physical setup."
            else:
                intrinsic_status = "valid"
                extrinsic_status = "valid"
                detail = "Calibration artifact exists for this camera profile."
                next_action = "Run stereo calibration with the other connected camera if stereo is not ready."
                if image_size and (image_size[0], image_size[1]) != (artifact.image_width, artifact.image_height):
                    intrinsic_status = "resolution_mismatch"
                    extrinsic_status = "blocked"
                    detail = (f"Live resolution {image_size[0]}x{image_size[1]} does not match calibrated "
                              f"{artifact.image_width}x{artifact.image_height}.")
                    next_action = "Use the calibrated resolution/orientation, or recalibrate this camera at the current resolution."
        elif intrinsic_result.get("ok"):
            iw = intrinsic_result.get("image_width")
            ih = intrinsic_result.get("image_height")
            if image_size and iw and ih and (int(image_size[0]), int(image_size[1])) != (int(iw), int(ih)):
                intrinsic_status = "resolution_mismatch"
                extrinsic_status = "blocked"
                detail = (f"Live resolution {image_size[0]}x{image_size[1]} does not match calibrated intrinsics "
                          f"{iw}x{ih}.")
                next_action = "Use the calibrated resolution/orientation, or recalibrate this camera at the current resolution."
            else:
                intrinsic_status = "intrinsics_only"
                detail = "Intrinsics calibrated; stereo extrinsics for this rig are still missing."
                next_action = "Capture synchronized checkerboard pairs with both cameras and run stereo calibration."
        elif load_error:
            intrinsic_status = "error"
            detail = f"Calibration artifact could not be loaded: {load_error}"
            next_action = "Fix or remove the broken calibration artifact, then recalibrate."
        elif frame_count > 0:
            intrinsic_status = "frames_captured"
            detail = f"{frame_count} intrinsic frame(s) captured; intrinsic calibration not completed."
            next_action = f"Capture at least {self.quality.min_samples} clear checkerboard frames, then run intrinsic calibration."

        return {
            "profile_key": profile_key,
            "camera_id": camera_id,
            "intrinsic_status": intrinsic_status,
            "extrinsic_status": extrinsic_status,
            "ready": intrinsic_status == "valid" and extrinsic_status == "valid",
            "frame_count": frame_count,
            "image_size": None if image_size is None else {"width": image_size[0], "height": image_size[1]},
            "artifact": None if artifact is None else {
                "calibration_id": artifact.calibration_id,
                "rig_id": artifact.rig_id,
                "image_width": artifact.image_width,
                "image_height": artifact.image_height,
                "created_at": artifact.created_at,
                "intrinsic_rms_px": artifact.quality.intrinsic_rms_px,
                "extrinsic_rms_px": artifact.quality.extrinsic_rms_px,
                "validity": artifact.validity.model_dump(mode="json"),
            },
            "intrinsic_result": intrinsic_result or None,
            "detail": detail,
            "next_action": next_action,
        }

    def workflow_status(self, sensor_statuses: list[dict[str, Any]], calibration_status: dict[str, Any]) -> dict:
        sensors = []
        for s in sensor_statuses:
            sid = s.get("sensor_id")
            profile_key = s.get("camera_profile_key")
            img = s.get("image")
            size = (img.get("width"), img.get("height")) if isinstance(img, dict) else None
            cam = self.camera_status(profile_key, size)
            bind = (calibration_status.get("sensors") or {}).get(sid, {})
            sensors.append({
                "sensor_id": sid,
                "connected": bool(s.get("connected")),
                "state": s.get("state"),
                "camera_profile_key": profile_key,
                "camera_label": s.get("camera_label"),
                "camera_facing": s.get("camera_facing"),
                "reported_resolution": img,
                "bound_camera_id": bind.get("camera_id"),
                "binding_problem": bind.get("problem"),
                "binding_detail": bind.get("detail"),
                **cam,
            })

        # Determine overall workflow state
        connected = [s for s in sensors if s.get("connected")]
        ready_count = sum(1 for s in sensors if s.get("ready"))
        has_intrinsic_issue = any(s.get("intrinsic_status") in {"missing", "frames_captured", "resolution_mismatch", "invalid", "error"} for s in sensors)
        has_stereo_issue = any(s.get("extrinsic_status") in {"missing", "blocked", "invalid"} for s in sensors)
        report = calibration_status.get("report") or {}
        can_triangulate = bool(report.get("can_triangulate"))

        if not sensors:
            state = "DETECTING"
            next_action = "Open the sensor page on two Android phones, connect them to the same session, and allow camera access."
        elif any(s.get("intrinsic_status") == "error" for s in sensors):
            state = "ERROR"
            next_action = "Fix the reported calibration/profile error, then recalibrate the affected camera."
        elif any(s.get("intrinsic_status") in {"missing", "frames_captured", "intrinsics_only"} for s in sensors):
            state = "NEEDS_INTRINSICS"
            next_action = "Capture checkerboard frames for each physical camera and run intrinsic calibration."
        elif any(s.get("intrinsic_status") == "resolution_mismatch" for s in sensors):
            state = "ERROR"
            next_action = "A connected camera resolution does not match its calibration. Recalibrate at the current resolution or restore the calibrated resolution."
        elif len(connected) < 2 or not can_triangulate:
            state = "NEEDS_STEREO_CALIBRATION"
            next_action = "Connect two calibrated cameras, capture synchronized checkerboard pairs, and run stereo calibration."
        elif can_triangulate:
            # Final readiness still depends on live assistant green light; this endpoint reports calibration workflow readiness.
            state = "VALIDATING"
            next_action = "Stereo calibration artifacts exist. Verify live synchronization, epipolar alignment, and reconstruction in the Live Stereo Assistant."
        else:
            state = "ERROR"
            next_action = "Review calibration status and recalibrate as needed."

        return {
            "state": state,
            "next_action": next_action,
            "rig_id": self.store.rig_id,
            "can_triangulate": can_triangulate,
            "compatible_cameras": report.get("compatible_cameras", []),
            "sensors": sensors,
            "physical_calibration_used": True,
            "dataset_calibration_used": False,
            "note": "Physical calibration workflow. Research dataset calibration is isolated and never satisfies physical readiness.",
        }

    def save_intrinsic_frame(self, profile_key: str, filename: str, data: bytes) -> dict:
        _check_id(profile_key, "profile_key")
        if not data:
            raise PhysicalCalibrationError("EMPTY_FRAME", "uploaded frame is empty")
        name = _safe_image_name(filename)
        stem = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
        out = self._frames_dir(profile_key) / f"{stem}_{name}"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            out.unlink(missing_ok=True)
            raise PhysicalCalibrationError("INVALID_IMAGE", "uploaded file is not a readable image")
        h, w = img.shape[:2]
        corners = T.detect_corners(img, *self.pattern)
        return {
            "ok": corners is not None,
            "profile_key": profile_key,
            "path": str(out),
            "filename": out.name,
            "image_width": w,
            "image_height": h,
            "checkerboard_detected": corners is not None,
            "corner_count": 0 if corners is None else int(len(corners)),
            "detail": "Checkerboard detected." if corners is not None else "Checkerboard not detected. Retake with the full board visible, sharp, and well lit.",
        }

    def calibrate_intrinsics(self, profile_key: str, *, square_m: float = 0.025) -> dict:
        _check_id(profile_key, "profile_key")
        frames_dir = self._frames_dir(profile_key)
        if not frames_dir.exists():
            raise PhysicalCalibrationError("NO_FRAMES", "no intrinsic frames uploaded for this camera")
        samples, rejected, size = T.load_samples(frames_dir, *self.pattern)
        if size is None:
            raise PhysicalCalibrationError("NO_FRAMES", "no readable calibration images found")
        if len(samples) < self.quality.min_samples:
            raise PhysicalCalibrationError("TOO_FEW_SAMPLES",
                f"only {len(samples)} usable checkerboard frames; need >= {self.quality.min_samples}",
                detail={"samples": [s.name for s in samples], "rejected": [r.model_dump() for r in rejected]})
        try:
            art = T.calibrate_intrinsics(samples, size, *self.pattern, float(square_m), profile_key,
                                         self.quality, rejected=rejected, synthetic=False,
                                         notes="Physical camera intrinsics calibrated from guided browser capture.")
        except T.CalibrationError as exc:
            raise PhysicalCalibrationError(exc.code, exc.message,
                detail={"samples": [s.name for s in samples], "rejected": [r.model_dump() for r in rejected]}) from None
        intr_path = self.store.save_intrinsics(art)
        result = {
            "ok": True,
            "profile_key": profile_key,
            "camera_id": profile_key,
            "intrinsic_path": str(intr_path),
            "image_width": art.image_width,
            "image_height": art.image_height,
            "rms_px": art.quality.intrinsic_rms_px,
            "samples_used": art.quality.samples_used,
            "samples_rejected": [r.model_dump() for r in art.quality.samples_rejected],
            "coverage_fraction": art.quality.coverage_fraction,
            "tilt_spread_deg": art.quality.tilt_spread_deg,
            "warnings": list(art.validity.warnings),
            "created_at": art.created_at,
        }
        _atomic_json(self._intrinsic_result_path(profile_key), result)
        return result

    def save_stereo_frame(self, pair_token: str, role: str, profile_key: str, filename: str, data: bytes) -> dict:
        _check_id(pair_token, "pair_token")
        _check_id(profile_key, "profile_key")
        if role not in {"left", "right"}:
            raise PhysicalCalibrationError("INVALID_ROLE", "role must be 'left' or 'right'")
        if not data:
            raise PhysicalCalibrationError("EMPTY_FRAME", "uploaded frame is empty")
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise PhysicalCalibrationError("INVALID_IMAGE", "uploaded file is not a readable image")
        corners = T.detect_corners(img, *self.pattern)
        if corners is None:
            raise PhysicalCalibrationError("NO_CHECKERBOARD", "checkerboard not detected in stereo frame")
        pair_dir = self._stereo_dir() / pair_token
        pair_dir.mkdir(parents=True, exist_ok=True)
        name = _safe_image_name(filename)
        img_path = pair_dir / f"{role}_{name}"
        img_path.write_bytes(data)
        meta = {
            "pair_token": pair_token, "role": role, "profile_key": profile_key, "camera_id": profile_key,
            "filename": img_path.name, "image_width": int(img.shape[1]), "image_height": int(img.shape[0]),
            "corners": corners.tolist(), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        _atomic_json(pair_dir / f"{role}.json", meta)
        return {"ok": True, **{k: meta[k] for k in ["pair_token", "role", "profile_key", "image_width", "image_height"]}, "corner_count": len(corners)}

    def calibrate_stereo(self, pair_token: str, *, square_m: float = 0.025) -> dict:
        _check_id(pair_token, "pair_token")
        pair_dir = self._stereo_dir() / pair_token
        left = _read_json(pair_dir / "left.json")
        right = _read_json(pair_dir / "right.json")
        if not left or not right:
            raise PhysicalCalibrationError("PAIR_INCOMPLETE", "stereo pair requires both left and right checkerboard frames")
        lcam, rcam = left["profile_key"], right["profile_key"]
        if lcam == rcam:
            raise PhysicalCalibrationError("PAIR_INVALID", "stereo calibration requires two different cameras")

        # Load intrinsics for each camera at the pair resolution.
        size_l = (int(left["image_width"]), int(left["image_height"]))
        size_r = (int(right["image_width"]), int(right["image_height"]))
        intr_l = self._load_intrinsics_for(lcam, size_l)
        intr_r = self._load_intrinsics_for(rcam, size_r)

        samples = {
            lcam: (intr_l, [T.Sample(left["filename"], np.array(left["corners"], float), size_l)]),
            rcam: (intr_r, [T.Sample(right["filename"], np.array(right["corners"], float), size_r)]),
        }
        try:
            arts = T.calibrate_rig(self.store.rig_id, samples, qcfg=self.quality, synthetic=False,
                                   notes=f"Physical stereo calibration from guided pair {pair_token}.")
        except T.CalibrationError as exc:
            raise PhysicalCalibrationError(exc.code, exc.message) from None

        saved = {}
        for cid, art in arts.items():
            path = self.store.save_camera(art)
            saved[cid] = {"path": str(path), "calibration_id": art.calibration_id, "extrinsic_rms_px": art.quality.extrinsic_rms_px}
        result = {
            "ok": True,
            "pair_token": pair_token,
            "rig_id": self.store.rig_id,
            "cameras": saved,
            "baseline_m": float(np.linalg.norm(np.array(arts[rcam].extrinsics.translation) - np.array(arts[lcam].extrinsics.translation))) if lcam in arts and rcam in arts else None,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        _atomic_json(self._stereo_dir() / "last_stereo_result.json", result)
        return result

    def _load_intrinsics_for(self, profile_key: str, size: tuple[int, int]) -> IntrinsicsArtifact:
        # Prefer exact resolution intrinsic file
        intr_path = self.settings.calibration_root / "intrinsics" / f"{profile_key}__{size[0]}x{size[1]}.json"
        if intr_path.exists():
            return T.load_intrinsics_file(intr_path) if hasattr(T, "load_intrinsics_file") else self._load_intrinsics_artifact(intr_path)
        # Fall back to intrinsic result artifact embedded in rig? No - load from intrinsic result
        res = _read_json(self._intrinsic_result_path(profile_key))
        if res and res.get("ok"):
            # Try to find any matching intrinsic file
            cands = sorted((self.settings.calibration_root / "intrinsics").glob(f"{profile_key}__*.json"))
            for c in cands:
                art = self._load_intrinsics_artifact(c)
                if (art.image_width, art.image_height) == size:
                    return art
        raise PhysicalCalibrationError("MISSING_INTRINSICS",
            f"No intrinsics for camera {profile_key} at {size[0]}x{size[1]}. Run intrinsic calibration at this resolution first.")

    @staticmethod
    def _load_intrinsics_artifact(path: Path) -> IntrinsicsArtifact:
        from .calibration_store import load_intrinsics_file
        return load_intrinsics_file(path)
