"""Per-session glue between the Phase 1 host and the spatial subsystem (calibration registry + fusion engine).

There is exactly ONE official calibration: the canonical rig directory configured by
``fusion.spatial.rig_id``. It is loaded automatically when the session starts. This module never offers a
second calibration source and never requires checkerboard captures from the operator. Live sensors are
bound deterministically to the canonical camera ids: an identity hint (``left``/``right`` in the sensor's
profile key, label or id) wins, otherwise stable registration order is used. The operator can always
override or clear a binding through the existing binding API.
"""
from __future__ import annotations

from ..config import Settings
from ..services.observation_recorder import ObservationRecorder
from .calibration_store import CalibrationArtifact, CalibrationRegistry, CalibrationStore, check_rig
from .fusion import FusionEngine
from .live_assistant_service import LiveAssistantService
from .results import FusionResult


def _artifact_summary(art: CalibrationArtifact) -> dict:
    return {
        "calibration_id": art.calibration_id,
        "rig_calibration_id": art.rig_calibration_id,
        "image_size": {"width": art.image_width, "height": art.image_height},
        "world_frame_id": art.world_frame_id,
        "unit": art.unit,
        "synthetic": art.synthetic,
        "source_kind": art.provenance.source_kind if art.provenance is not None else None,
        "validity": art.validity.status,
        "validity_reason": art.validity.reason,
        "intrinsic_rms_px": art.quality.intrinsic_rms_px,
        "extrinsic_rms_px": art.quality.extrinsic_rms_px,
    }


def calibration_info(registry: CalibrationRegistry) -> dict:
    """Read-only summary of the ONE canonical calibration loaded by a registry."""
    arts = registry.artifacts
    return {
        "source": "canonical",
        "rig_id": registry.store.rig_id,
        "camera_ids": sorted(arts),
        "loaded": len(arts),
        "load_errors": dict(registry.load_errors),
        "artifacts": {cid: _artifact_summary(a) for cid, a in sorted(arts.items())},
        "report": check_rig(arts, registry.allow_synthetic),
    }


def host_calibration_info(settings: Settings) -> dict:
    """Canonical calibration summary for the host itself (no session required)."""
    store = CalibrationStore(settings.calibration_root, settings.fusion.spatial.rig_id)
    registry = CalibrationRegistry(store, allow_synthetic=settings.fusion.spatial.allow_synthetic_calibration)
    return calibration_info(registry)


class FusionService:
    def __init__(self, session_id: str, settings: Settings, clock, events):
        self.session_id, self.settings, self.cfg, self.events = session_id, settings, settings.fusion, events
        self.clock = clock
        self.active_rig_id = self.cfg.spatial.rig_id
        store = CalibrationStore(self.settings.calibration_root, self.active_rig_id)
        self.registry = CalibrationRegistry(store, allow_synthetic=self.cfg.spatial.allow_synthetic_calibration)
        self.engine = FusionEngine(self.session_id, self.cfg, self.registry, self.clock)
        self.assistant = LiveAssistantService(self.session_id, self.settings, self.engine.clock, self.registry,
                                              self.engine.sync)
        # logging.save_landmark_events is the MASTER switch for movement data: derived 3D tracks are only recorded when it is on too.
        self.recorder = ObservationRecorder(settings.log_dir, session_id,
                                            self.cfg.spatial.save_fusion_results and settings.logging.save_landmark_events,
                                            "fusion.jsonl")
        self._last_status: dict[str, str] = {}
        self._explicit_bindings: dict[str, str | None] = {}     # operator decisions that auto-bind must never override
        for name, err in self.registry.load_errors.items():
            events.log("calibration_load_error", session_id=session_id, severity="error", reason=err, camera=name)

    # ---- deterministic sensor binding ---------------------------------------------------------------
    @staticmethod
    def _identity_hint(sensor_record) -> str | None:
        """Use an explicit left/right hint from identity fields; ignore ambiguous values."""
        for value in (getattr(sensor_record, "camera_profile_key", None),
                      getattr(sensor_record, "camera_label", None),
                      getattr(sensor_record, "sensor_id", None)):
            text = str(value or "").lower()
            if not text:
                continue
            has_left, has_right = "left" in text, "right" in text
            if has_left and not has_right:
                return "left"
            if has_right and not has_left:
                return "right"
        return None

    def _camera_for_side(self, side: str) -> str | None:
        matches = [cid for cid in sorted(self.registry.artifacts) if side in cid.lower()]
        return matches[0] if matches else None

    def _next_free_camera(self) -> str | None:
        assigned = set(self.registry.bindings.values())
        for cid in sorted(self.registry.artifacts):
            if cid not in assigned:
                return cid
        return None

    def auto_bind_sensor(self, sensor_record) -> bool:
        """Bind a live sensor to one canonical camera id, deterministically and idempotently."""
        sid = sensor_record.sensor_id
        if sid in self._explicit_bindings:                 # operator overrode or opted out
            return False
        if self.registry.camera_for(sid) in self.registry.artifacts:
            return False                                   # already bound to a loaded camera
        assigned = set(self.registry.bindings.values())
        target = None
        hint = self._identity_hint(sensor_record)
        if hint is not None:
            candidate = self._camera_for_side(hint)
            if candidate is not None and candidate not in assigned:
                target = candidate
        if target is None:
            target = self._next_free_camera()
        if target is None:
            return False
        try:
            self.registry.bind(sid, target)
        except Exception:
            return False
        self.events.log("calibration_auto_bound", session_id=self.session_id, sensor_id=sid,
                        reason=target, severity="info")
        return True

    # ---- called by the WebSocket handler / sweeper -------------------------------------------------
    def on_observation(self, entry: dict, sensor_record) -> list[FusionResult]:
        self.auto_bind_sensor(sensor_record)
        return self._after(self.engine.ingest(entry, sensor_record.offset.offset_ms))

    def tick(self) -> list[FusionResult]:
        return self._after(self.engine.tick())

    def _after(self, results: list[FusionResult]) -> list[FusionResult]:
        for r in results:
            self.recorder.write(r.model_dump(mode="json"))
            prev = self._last_status.get(r.target_landmark)
            if prev != r.status.value:                         # log transitions only (results arrive at ~15 Hz)
                self._last_status[r.target_landmark] = r.status.value
                self.events.log("fusion_status_changed", session_id=self.session_id, reason=r.reason,
                                severity="info" if r.valid else "warning", target=r.target_landmark,
                                from_status=prev, to_status=r.status.value, message=r.message)
        return results

    def set_sensor_filter(self, target: str, sensor_ids) -> None:
        self.engine.set_sensor_filter(target, sensor_ids)
        self.events.log("fusion_sensor_filter", session_id=self.session_id, reason="lease", target=target,
                        sensors=None if sensor_ids is None else sorted(sensor_ids))

    # ---- operator actions ------------------------------------------------------------------------------
    def bind(self, sensor_id: str, camera_id: str | None) -> None:
        """Explicit operator binding; also pins the decision so auto-bind never overwrites it."""
        self._explicit_bindings[sensor_id] = camera_id
        if camera_id is None:
            self.registry.unbind(sensor_id)
        else:
            self.registry.bind(sensor_id, camera_id)
        self.events.log("calibration_binding", session_id=self.session_id, sensor_id=sensor_id, reason=camera_id or "unbound")

    def invalidate(self, camera_id: str, reason: str) -> None:
        self.registry.invalidate(camera_id, reason)
        self.events.log("calibration_invalidated", session_id=self.session_id, reason=reason, severity="warning", camera=camera_id)

    def reload(self) -> None:
        self.registry.reload()
        self.events.log("calibration_reloaded", session_id=self.session_id, reason=f"{len(self.registry.artifacts)} cameras")

    # ---- reporting -------------------------------------------------------------------------------------
    def summary(self, sensor_ids: list[str]) -> dict:
        return {"latest": {t: r.model_dump(mode="json") for t, r in self.engine.latest.items()},
                "counters": dict(self.engine.counters)}

    def details(self, sensor_ids: list[str], recent: int = 20) -> dict:
        return {"latest": {t: r.model_dump(mode="json") for t, r in self.engine.latest.items()},
                "recent": [r.model_dump(mode="json") for r in list(self.engine.history)[-recent:]],
                "counters": dict(self.engine.counters), "sync": self.engine.sync.diagnostics(),
                "smoother_resets": {t: s.resets[-5:] for t, s in self.engine.smoothers.items()},
                "rig_id": self.active_rig_id}

    def calibration_status(self, sensor_ids: list[str]) -> dict:
        status = self.registry.status(sorted(set(sensor_ids) | set(self.registry.bindings)))
        return {**status, "calibration": calibration_info(self.registry)}

    def assistant_status(self, sensor_ids: list[str], sensor_statuses: list[dict] | None = None) -> dict:
        """Live assistant snapshot from the existing WebSocket observation path only."""
        return self.assistant.snapshot(sensor_ids, sensor_statuses)

    def close(self) -> None:
        self.recorder.close()
