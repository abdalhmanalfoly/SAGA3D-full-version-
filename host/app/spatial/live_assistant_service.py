"""Host adapter for the Sensor-page live stereo assistant.

Reads observations that were already accepted and buffered by the EXISTING WebSocket ingestion /
``ObservationSynchronizer``. It adds no camera connection, no image transport and no second protocol:
the Sensor page polls this session-scoped status while landmarks continue to arrive over the existing
WebSocket. Geometry is available only when the operator's real calibration artifacts are valid.
"""
from __future__ import annotations

from typing import Any, Sequence

from ..config import CALIBRATION_SOURCE_PHYSICAL, Settings
from .calibration_store import CalibrationRegistry
from .stereo_assistant import (GuidanceEngine, Observation, StereoAssessment, WorkingVolume, assess,
                               calibration_state, relative_geometry, camera_model)
from .synchronizer import ObservationSynchronizer, ObsRef


class LiveAssistantService:
    def __init__(self, session_id: str, settings: Settings, clock, registry: CalibrationRegistry,
                 sync: ObservationSynchronizer, *, calibration_source: str = CALIBRATION_SOURCE_PHYSICAL):
        self.session_id, self.settings, self.clock = session_id, settings, clock
        self.registry, self.sync = registry, sync
        self.calibration_source = calibration_source
        self.volume = WorkingVolume.from_dict(settings.assistant.workspace.model_dump())
        self.guidance = GuidanceEngine(settings.assistant)
        self._last_key: tuple | None = None
        self._last_payload: dict | None = None

    # ------------------------------------------------------------------ observation extraction
    def _newest_tracked(self, sid: str, now_ms: float) -> ObsRef | None:
        buf = self.sync.buffers.get(sid)
        if not buf:
            return None
        newest = buf[-1]
        if newest.status != "tracked":
            return None
        if now_ms - newest.effective_ms > self.settings.assistant.sync.max_age_ms:
            return None
        return newest

    def _observations(self, sensor_ids: Sequence[str], now_ms: float,
                      statuses: dict[str, dict[str, Any]]) -> list[Observation]:
        out: list[Observation] = []
        for sid in sorted(set(self.sync.buffers) | set(sensor_ids)):
            o = self._newest_tracked(sid, now_ms)
            if o is None:
                continue
            st = statuses.get(sid, {})
            connected = st.get("connected")
            connection = "offline" if connected is False else "online"
            out.append(Observation(
                sensor_id=sid, camera_id=self.registry.camera_for(sid), effective_ms=o.effective_ms,
                received_ms=o.received_at_ms, width=o.image_width, height=o.image_height,
                hand=o.hand, landmarks=dict(o.landmarks), status=o.status,
                ambiguous=False, multi_hand_count=1, connection=connection,
            ))
        return out

    # ------------------------------------------------------------------ public snapshot
    def snapshot(self, sensor_ids: Sequence[str], sensor_statuses: Sequence[dict] | None = None) -> dict:
        now = self.clock.now_ms()
        statuses = {s.get("sensor_id"): s for s in (sensor_statuses or []) if s.get("sensor_id")}
        connected = [sid for sid, st in statuses.items() if st.get("connected")]
        observations = self._observations(sensor_ids, now, statuses)
        assessment = assess(observations, self.registry, self.volume,
                            assistant_cfg=self.settings.assistant,
                            triangulation_cfg=self.settings.fusion.triangulation,
                            now_ms=now, connected_sensor_ids=connected)
        key = (self.registry.generation, tuple(connected),
               tuple((o.sensor_id, round(o.effective_ms, 3)) for o in observations))
        if key != self._last_key or self._last_payload is None:
            guidance = self.guidance.update(assessment, now)
            self._last_key = key
            self._last_payload = guidance
        else:
            guidance = dict(self._last_payload, held=True, cached=True)

        state = assessment.metrics.get("calibration") or calibration_state(self.registry, observations)
        valid_geometry = state.get("state") == "STEREO_CALIBRATION_VALID"
        mode = "tracking" if valid_geometry else "calibration"
        physical_ready = bool(
            self.calibration_source == CALIBRATION_SOURCE_PHYSICAL
            and valid_geometry
            and assessment.metrics.get("green_light", {}).get("ready") is True
        )
        geom = assessment.metrics.get("geometry")
        if geom is None and valid_geometry:
            ids = sorted(self.registry.compatible_ids(list(sensor_ids))[0])
            if len(ids) >= 2:
                geom = relative_geometry(self.registry.artifacts[ids[0]], self.registry.artifacts[ids[1]])

        return {
            "session_id": self.session_id,
            "generated_at_ms": now,
            "mode": mode,
            "calibration_source": self.calibration_source,
            "rig_id": self.registry.store.rig_id,
            "physical_device_ready": physical_ready,
            "calibration_validity": state,
            "geometry": geom,
            "assessment": assessment.to_dict(),
            "guidance": guidance,
            "connected_sensors": connected,
            "unit": "m",
            "note": ("Live landmark observations only; no video/images are sent. Geometry is unavailable unless the "
                     "operator's real stereo calibration is valid. physical_device_ready is only ever true for the "
                     "physical source, never for the research dataset."),
        }

    def calibration_status(self, sensor_ids: Sequence[str]) -> dict:
        return self.registry.status(sorted(set(sensor_ids) | set(self.registry.bindings)))
