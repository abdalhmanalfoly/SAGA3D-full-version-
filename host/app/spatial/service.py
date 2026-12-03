"""Per-session glue between the Phase 1 host and the spatial subsystem (calibration registry + fusion engine).

The calibration source is a SESSION-LOCAL choice. ``physical`` reads only the operator's ``default_rig``;
``research_dataset`` reads only ``research_dataset_rig`` (real public images, never physical readiness).
Both sources use the same registry/fusion/assistant services; switching rebuilds them so no bindings,
buffers, smoothing state or calibration artifacts can leak between rigs.
"""
from __future__ import annotations

from ..config import (CALIBRATION_SOURCE_PHYSICAL, CALIBRATION_SOURCE_RESEARCH_DATASET, CALIBRATION_SOURCES, Settings)
from ..services.observation_recorder import ObservationRecorder
from . import offline_calibration as O
from .calibration_store import CalibrationRegistry, CalibrationStore
from .capture_pairs import CapturePairStore
from .dataset_offline import run_dataset_assistant
from .fusion import FusionEngine
from .live_assistant_service import LiveAssistantService
from .physical_calibration import PhysicalCalibrationManager
from .results import FusionResult


class FusionService:
    def __init__(self, session_id: str, settings: Settings, clock, events):
        self.session_id, self.settings, self.cfg, self.events = session_id, settings, settings.fusion, events
        self.clock = clock
        self.calibration_source = self.cfg.spatial.calibration_source
        self._install_source(self.calibration_source, initial=True)
        # logging.save_landmark_events is the MASTER switch for movement data: derived 3D tracks are only recorded when it is on too.
        self.recorder = ObservationRecorder(settings.log_dir, session_id,
                                            self.cfg.spatial.save_fusion_results and settings.logging.save_landmark_events,
                                            "fusion.jsonl")
        self._last_status: dict[str, str] = {}
        for name, err in self.registry.load_errors.items():
            events.log("calibration_load_error", session_id=session_id, severity="error", reason=err, camera=name)

    # ------------------------------------------------------------------ calibration source / registries
    def _install_source(self, source: str, *, initial: bool = False) -> None:
        """Build a fresh, isolated registry/engine/assistant pair for one calibration source."""
        if source not in CALIBRATION_SOURCES:
            raise ValueError(f"unknown calibration source '{source}'")
        saved_filters = dict(self.engine.sensor_filter) if not initial else {}
        saved_subscribers = list(self.engine.subscribers) if not initial else []
        if source == CALIBRATION_SOURCE_RESEARCH_DATASET:
            rig_id, allow_synthetic = O.RESEARCH_RIG_ID, False   # never weaken dataset evidence
        else:
            rig_id, allow_synthetic = self.cfg.spatial.rig_id, self.cfg.spatial.allow_synthetic_calibration
        self.active_rig_id = rig_id
        store = CalibrationStore(self.settings.calibration_root, rig_id)
        self.registry = CalibrationRegistry(store, allow_synthetic=allow_synthetic)
        if source == CALIBRATION_SOURCE_RESEARCH_DATASET:
            self._restrict_dataset_registry()
        self.engine = FusionEngine(self.session_id, self.cfg, self.registry, self.clock)
        for target, sensors in saved_filters.items():
            self.engine.set_sensor_filter(target, sensors)
        for fn in saved_subscribers:
            self.engine.subscribe(fn)
        self.assistant = LiveAssistantService(self.session_id, self.settings, self.engine.clock, self.registry,
                                              self.engine.sync, calibration_source=source)
        self.capture_pairs = CapturePairStore(self.settings.calibration_root, rig_id)
        self.physical_calibration = PhysicalCalibrationManager(self.settings)
        self.calibration_source = source

    def _restrict_dataset_registry(self) -> None:
        """Refuse any artifact that is not a genuine dataset artifact in the dataset-only rig."""
        allowed = set(O.RESEARCH_CAMERA_IDS)
        for cid, art in list(self.registry.artifacts.items()):
            problem = None
            if cid not in allowed:
                problem = "UNEXPECTED_DATASET_CAMERA"
            elif art.rig_id != O.RESEARCH_RIG_ID or art.synthetic or art.provenance is None \
                    or art.provenance.source_kind != "research_dataset":
                problem = "NOT_RESEARCH_DATASET_ARTIFACT"
            if problem:
                self.registry.load_errors[cid] = f"{problem}: refused in research_dataset source"
                del self.registry.artifacts[cid]

    def set_calibration_source(self, source: str) -> dict:
        """Switch source for this session only. State is rebuilt to prevent cross-rig leakage."""
        if source not in CALIBRATION_SOURCES:
            raise ValueError(f"unknown calibration source '{source}'")
        if source == self.calibration_source:
            return self.source_status()
        previous = self.calibration_source
        self._install_source(source)
        self._last_status.clear()
        self.events.log("calibration_source_changed", session_id=self.session_id, reason=f"{previous}->{source}",
                        rig_id=self.active_rig_id)
        return self.source_status()

    def source_status(self) -> dict:
        dataset = self.calibration_source == CALIBRATION_SOURCE_RESEARCH_DATASET
        return {
            "source": self.calibration_source,
            "rig_id": self.active_rig_id,
            "physical_rig_id": self.cfg.spatial.rig_id,
            "dataset_rig_id": O.RESEARCH_RIG_ID,
            "physical_calibration_used": not dataset,
            "physical_device_ready": False if dataset else None,
            "camera_ids": list(O.RESEARCH_CAMERA_IDS) if dataset else sorted(self.registry.artifacts),
            "dataset_id": O.DATASET_ID if dataset else None,
            "available_sources": list(CALIBRATION_SOURCES),
            "note": ("Research dataset replay: REAL public images, not the operator's phones and never physical readiness."
                     if dataset else "Physical source: operator calibration only; the research dataset rig is not consulted."),
        }

    # ---- called by the WebSocket handler / sweeper -------------------------------------------------
    def auto_bind_sensor(self, sensor_record) -> bool:
        """Auto-bind physical sensor to its camera profile when a matching calibration exists."""
        if self.calibration_source != CALIBRATION_SOURCE_PHYSICAL:
            return False
        profile_key = getattr(sensor_record, "camera_profile_key", None)
        if not profile_key:
            return False
        if self.registry.camera_for(sensor_record.sensor_id) == profile_key:
            return False
        # Bind physical profile key as camera identity. Missing artifacts are reported as NOT_FOUND by registry.
        try:
            self.registry.bind(sensor_record.sensor_id, profile_key)
            self.events.log("calibration_auto_bound", session_id=self.session_id, sensor_id=sensor_record.sensor_id,
                            reason=profile_key, severity="info")
            return True
        except Exception:
            return False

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
        if camera_id is not None:
            dataset_camera = camera_id in O.RESEARCH_CAMERA_IDS
            if self.calibration_source == CALIBRATION_SOURCE_RESEARCH_DATASET:
                # Only the dataset's own ids are legal here; physical sensor ids are never dataset cameras.
                if not dataset_camera or sensor_id != camera_id:
                    raise ValueError("dataset camera ids may only be used by the dataset's own observations")
            elif dataset_camera:
                raise ValueError("research dataset camera ids cannot be bound to physical sensors")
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
        if self.calibration_source == CALIBRATION_SOURCE_RESEARCH_DATASET:
            self._restrict_dataset_registry()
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
                "calibration_source": self.calibration_source, "rig_id": self.active_rig_id}

    def calibration_status(self, sensor_ids: list[str]) -> dict:
        status = self.registry.status(sorted(set(sensor_ids) | set(self.registry.bindings)))
        return {**status, **self.source_status()}

    def assistant_status(self, sensor_ids: list[str], sensor_statuses: list[dict] | None = None,
                         pair: str | None = None) -> dict:
        """Dataset source replays REAL observations; physical source reads the existing WebSocket path only."""
        if self.calibration_source == CALIBRATION_SOURCE_RESEARCH_DATASET:
            payload = run_dataset_assistant(self.settings.research_dataset_root, self.settings.calibration_root,
                                            pair_name=pair, settings=self.settings)
            return {**payload, "sensors": [], "session_state": "active"}
        return self.assistant.snapshot(sensor_ids, sensor_statuses)

    def capture_mark(self, **kwargs) -> dict:
        """Persist one local-frame metadata mark; the store commits a pair only when both exist."""
        if self.calibration_source == CALIBRATION_SOURCE_RESEARCH_DATASET:
            raise ValueError("capture marks are only available for physical device calibration")
        result = self.capture_pairs.mark(**kwargs)
        if result.get("status") == "complete":
            self.events.log("calibration_capture_pair_complete", session_id=self.session_id,
                            reason=result.get("pair_token"), sensors=sorted(
                                s["sensor_id"] for s in result.get("sensors", [])))
        return result

    def close(self) -> None:
        self.recorder.close()
