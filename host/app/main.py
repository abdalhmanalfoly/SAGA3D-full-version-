"""FastAPI application factory. Run with: ``uvicorn host.app.main:app`` (see scripts/run_host.sh)."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import mimetypes
import re
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import (CALIBRATION_SOURCE_PHYSICAL, CALIBRATION_SOURCE_RESEARCH_DATASET, CALIBRATION_SOURCES, HOST_VERSION,
                     Settings, load_settings)
from .schemas.messages import PROTOCOL_VERSION
from .services.clock import SystemClock
from .services.logging_service import EventLogger
from .session_manager import SessionLimitError, SessionManager
from .spatial.calibration_store import CalibrationLoadError
from .spatial.capture_pairs import CapturePairError
from .spatial.dataset_offline import DatasetOfflineError, load_profile, research_registry, run_dataset_assistant
from .spatial.physical_calibration import PhysicalCalibrationError
from .websocket_handler import handle_sensor_socket

mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")
_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


class BindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sensor_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    camera_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,32}$")     # null = unbind


class InvalidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,32}$")
    sensor_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,32}$")
    reason: str = Field(default="camera moved or replaced", min_length=1, max_length=200)


class CaptureMarkRequest(BaseModel):
    """One local calibration-frame reference; two marks under one token commit an atomic pair."""
    model_config = ConfigDict(extra="forbid")
    pair_token: str = Field(pattern=r"^[A-Za-z0-9_-]{4,64}$")
    sensor_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    filename: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")
    image_width: int = Field(gt=0, le=10000)
    image_height: int = Field(gt=0, le=10000)
    captured_at_ms: int = Field(gt=0)


class CalibrationSourceRequest(BaseModel):
    """Session-local source selection; switching must not leak bindings or observations between rigs."""
    model_config = ConfigDict(extra="forbid")
    source: Literal["physical", "research_dataset"]


class PhysicalFrameUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_key: str = Field(pattern=r"^[A-Za-z0-9_-]{4,64}$")
    filename: str = Field(default="frame.png", min_length=1, max_length=160)
    image_base64: str = Field(min_length=16, max_length=12_000_000)


class PhysicalIntrinsicCalibrateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_key: str = Field(pattern=r"^[A-Za-z0-9_-]{4,64}$")
    square_m: float = Field(default=0.025, gt=0.001, lt=1.0)


class PhysicalStereoFrameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pair_token: str = Field(pattern=r"^[A-Za-z0-9_-]{4,64}$")
    role: Literal["left", "right"]
    profile_key: str = Field(pattern=r"^[A-Za-z0-9_-]{4,64}$")
    filename: str = Field(default="frame.png", min_length=1, max_length=160)
    image_base64: str = Field(min_length=16, max_length=12_000_000)


class PhysicalStereoCalibrateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pair_token: str = Field(pattern=r"^[A-Za-z0-9_-]{4,64}$")
    square_m: float = Field(default=0.025, gt=0.001, lt=1.0)


def _require_dataset_ready(settings: Settings) -> dict:
    """Fail with an explicit, actionable error instead of pretending dataset calibration exists."""
    try:
        profile = load_profile(settings.calibration_root)
        research_registry(settings.calibration_root)
    except DatasetOfflineError as exc:
        raise HTTPException(409, f"{exc.code}: {exc.message}") from None
    return profile


def create_app(settings: Settings | None = None, clock=None, console_log: bool = True) -> FastAPI:
    settings = settings or load_settings()
    clock = clock or SystemClock()
    events = EventLogger(settings.log_dir, clock, settings.logging.recent_events_buffer, console=console_log)
    manager = SessionManager(settings, clock, events)

    async def sweeper() -> None:
        while True:
            await asyncio.sleep(settings.session.sweep_interval_s)
            try:
                manager.sweep()
            except Exception as exc:                       # never let the sweeper die silently
                events.log("sweeper_error", severity="error", reason=type(exc).__name__)

    async def fusion_ticker() -> None:
        while True:
            await asyncio.sleep(settings.fusion.spatial.tick_ms / 1000.0)
            manager.fusion_tick()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(sweeper()) if settings.sweeper_enabled else None
        ftask = asyncio.create_task(fusion_ticker()) if settings.sweeper_enabled and settings.fusion.spatial.enabled else None
        events.log("host_started", reason=f"v{HOST_VERSION} protocol {PROTOCOL_VERSION}")
        yield
        for t in (task, ftask):
            if t:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        await manager.shutdown()
        events.log("host_stopped")
        events.close()

    app = FastAPI(title="SAGA 3D host", version=HOST_VERSION, lifespan=lifespan)
    app.state.settings, app.state.manager, app.state.events, app.state.clock = settings, manager, events, clock

    def check_origin(request: Request) -> None:
        allowed = settings.server.allowed_origins
        origin = request.headers.get("origin")
        if allowed and origin is not None and origin not in allowed:
            events.log("http_origin_rejected", severity="warning", reason="origin_not_allowed", origin=origin)
            raise HTTPException(403, "origin not allowed")

    def must_get(session_id: str):
        if not _SESSION_RE.match(session_id) or manager.get(session_id) is None:
            raise HTTPException(404, "unknown session")
        return manager.get(session_id)

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "host_version": HOST_VERSION, "protocol_version": PROTOCOL_VERSION,
                "time_ms": clock.now_ms(),
                "sessions_active": sum(1 for s in manager.sessions.values() if s.state == "active")}

    @app.get("/api/client-config")
    async def client_config():
        return settings.client_config()

    @app.get("/api/calibration/sources")
    async def calibration_sources():
        """Available calibration identities; this never starts or changes a session by itself."""
        return {
            "default_source": settings.calibration_source,
            "available_sources": list(CALIBRATION_SOURCES),
            "sources": {
                CALIBRATION_SOURCE_PHYSICAL: {
                    "label": "Physical Device Calibration",
                    "rig_id": settings.fusion.spatial.rig_id,
                    "dataset": False,
                    "physical_device_readiness_possible": True,
                },
                CALIBRATION_SOURCE_RESEARCH_DATASET: {
                    "label": "Research Dataset Calibration",
                    "rig_id": "research_dataset_rig",
                    "dataset": True,
                    "dataset_id": "opencv_pinhole_9x6",
                    "dataset_dir": str(settings.research_dataset_root),
                    "physical_device_readiness_possible": False,
                },
            },
            "note": ("Research dataset artifacts are real public images, not the operator's phones; they never make a "
                     "physical rig ready."),
        }

    @app.get("/api/dataset/calibration")
    async def dataset_calibration():
        """Read-only provenance/profile/artifact summary for the first-class research dataset rig."""
        try:
            profile = load_profile(settings.calibration_root)
            registry = research_registry(settings.calibration_root)
        except DatasetOfflineError as exc:
            raise HTTPException(409, f"{exc.code}: {exc.message}") from None
        return {
            "source_kind": profile.get("source_kind"),
            "synthetic": profile.get("synthetic"),
            "rig_id": profile.get("rig_id"),
            "dataset": profile.get("dataset"),
            "provenance": profile.get("provenance"),
            "camera_ids": sorted(registry.artifacts),
            "artifact_paths": profile.get("artifact_paths"),
            "validation_metrics": profile.get("validation_metrics"),
            "missing_inputs": profile.get("missing_inputs"),
            "physical_device_ready": False,
        }

    @app.get("/api/dataset/stereo-assistant")
    async def dataset_stereo_assistant(pair: str | None = None):
        """Replay the existing Live Stereo Assistant logic on one REAL detected dataset pair.

        This endpoint is deliberately sessionless and returns ``physical_device_ready=false``. It is an
        offline evidence view, not a replacement for the physical WebSocket calibration workflow.
        """
        try:
            return run_dataset_assistant(settings.research_dataset_root, settings.calibration_root,
                                         pair_name=pair, settings=settings)
        except DatasetOfflineError as exc:
            raise HTTPException(409, f"{exc.code}: {exc.message}") from None

    @app.post("/api/sessions", status_code=201)
    async def create_session(request: Request):
        check_origin(request)
        try:
            s = manager.create_session()
        except SessionLimitError as exc:
            return JSONResponse({"error": "SESSION_LIMIT", "detail": str(exc)}, status_code=429)
        return {"session_id": s.session_id, "state": s.state, "created_at_ms": s.created_at_ms,
                "join_path": f"/client/?session={s.session_id}", "ws_path": "/ws/sensor"}

    @app.get("/api/sessions")
    async def list_sessions():
        return {"sessions": manager.list_status()}

    @app.get("/api/sessions/{session_id}")
    async def session_status(session_id: str):
        return must_get(session_id).status()

    @app.post("/api/sessions/{session_id}/stop")
    async def stop_session(session_id: str, request: Request):
        check_origin(request)
        must_get(session_id)
        session = await manager.stop_session(session_id, "operator_request")
        return session.status()

    def fusion_of(session_id: str):
        session = must_get(session_id)
        if session.fusion is None:
            raise HTTPException(404, "spatial fusion is disabled")
        return session, session.fusion

    @app.get("/api/sessions/{session_id}/fusion")
    async def session_fusion(session_id: str, recent: int = 20):
        session, fusion = fusion_of(session_id)
        return fusion.details(list(session.registry.records), recent=max(0, min(recent, 200)))

    @app.get("/api/sessions/{session_id}/calibration")
    async def session_calibration(session_id: str):
        session, fusion = fusion_of(session_id)
        return fusion.calibration_status(list(session.registry.records))

    @app.get("/api/sessions/{session_id}/calibration/source")
    async def session_calibration_source(session_id: str):
        _, fusion = fusion_of(session_id)
        return fusion.source_status()

    @app.post("/api/sessions/{session_id}/calibration/source")
    async def change_session_calibration_source(session_id: str, body: CalibrationSourceRequest, request: Request):
        """Switch THIS session between physical and research-dataset calibration without cross-rig leakage."""
        check_origin(request)
        _, fusion = fusion_of(session_id)
        if body.source == CALIBRATION_SOURCE_RESEARCH_DATASET:
            _require_dataset_ready(settings)
        try:
            return fusion.set_calibration_source(body.source)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/sessions/{session_id}/stereo-assistant")
    async def session_stereo_assistant(session_id: str, pair: str | None = None):
        """Five live stereo variables + evidence-based guidance for the existing Sensor page.

        Observation data arrives over the existing ``/ws/sensor`` LANDMARK_OBSERVATION messages; this
        endpoint only reads the already-bounded synchronizer buffers. In research_dataset source it
        re-reads the real dataset pair instead of pretending physical sensors produced it.
        """
        session, fusion = fusion_of(session_id)
        status = session.status()
        try:
            payload = fusion.assistant_status(list(session.registry.records), status["sensors"], pair=pair)
        except DatasetOfflineError as exc:
            raise HTTPException(409, f"{exc.code}: {exc.message}") from None
        return {**payload, "sensors": status["sensors"], "session_state": session.state,
                "messages_rejected": status["messages_rejected"], "recent_errors": status["recent_errors"],
                "calibration_source_status": fusion.source_status()}

    @app.post("/api/sessions/{session_id}/calibration/bindings")
    async def bind_sensor(session_id: str, body: BindRequest, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        if body.sensor_id not in session.registry.records:
            raise HTTPException(404, "unknown sensor in this session")
        try:
            fusion.bind(body.sensor_id, body.camera_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return fusion.calibration_status(list(session.registry.records))

    @app.post("/api/sessions/{session_id}/calibration/invalidate")
    async def invalidate_calibration(session_id: str, body: InvalidateRequest, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        camera_id = body.camera_id or (fusion.registry.camera_for(body.sensor_id) if body.sensor_id else None)
        if camera_id is None:
            raise HTTPException(422, "give camera_id, or a sensor_id that is bound to a camera")
        try:
            fusion.invalidate(camera_id, body.reason)
        except CalibrationLoadError as exc:
            raise HTTPException(404, f"cannot invalidate: {exc.code}") from None
        return fusion.calibration_status(list(session.registry.records))

    @app.post("/api/sessions/{session_id}/calibration/reload")
    async def reload_calibration(session_id: str, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        fusion.reload()
        return fusion.calibration_status(list(session.registry.records))

    @app.post("/api/sessions/{session_id}/calibration/capture-mark")
    async def capture_mark(session_id: str, body: CaptureMarkRequest, request: Request):
        """Register a LOCAL filename for one camera; never upload image bytes or overwrite a pair."""
        check_origin(request)
        session, fusion = fusion_of(session_id)
        if session.state != "active":
            raise HTTPException(409, "session is not active")
        if body.sensor_id not in session.registry.records:
            raise HTTPException(404, "unknown sensor in this session")
        try:
            return fusion.capture_mark(
                pair_token=body.pair_token, session_id=session_id, sensor_id=body.sensor_id,
                filename=body.filename, image_width=body.image_width, image_height=body.image_height,
                captured_at_ms=body.captured_at_ms, received_at_ms=clock.now_ms(),
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except CapturePairError as exc:
            status = 409 if exc.code in {"CAPTURE_PAIR_EXISTS", "CAPTURE_MARK_EXISTS", "CAPTURE_PAIR_FULL",
                                         "CAPTURE_PAIR_SESSION_MISMATCH", "CAPTURE_PAIR_DUPLICATE_SENSOR"} else 422
            raise HTTPException(status, f"{exc.code}: {exc.message}") from None

    def _decode_image_b64(raw: str) -> bytes:
        value = raw.strip()
        if value.startswith("data:"):
            value = value.split(",", 1)[1] if "," in value else ""
        try:
            data = base64.b64decode(value, validate=True)
        except Exception as exc:
            raise HTTPException(422, "INVALID_IMAGE_BASE64: image_base64 must be valid base64") from exc
        if len(data) > 8_000_000:
            raise HTTPException(422, "IMAGE_TOO_LARGE: calibration frame exceeds 8 MB")
        return data

    @app.get("/api/sessions/{session_id}/physical-calibration")
    async def physical_calibration_status(session_id: str):
        session, fusion = fusion_of(session_id)
        if fusion.calibration_source != CALIBRATION_SOURCE_PHYSICAL:
            return {
                "state": "ERROR",
                "next_action": "Switch to physical calibration source to use the physical workflow.",
                "rig_id": fusion.active_rig_id,
                "can_triangulate": False,
                "compatible_cameras": [],
                "sensors": [],
                "physical_calibration_used": False,
                "dataset_calibration_used": True,
                "note": "Physical workflow is unavailable in research dataset replay mode.",
                "calibration": fusion.calibration_status(list(session.registry.records)),
                "session_state": session.state,
            }
        status = session.status()
        cal = fusion.calibration_status(list(session.registry.records))
        # Auto-bind any connected sensors that already have matching profiles.
        for rec in session.registry.records.values():
            try:
                fusion.auto_bind_sensor(rec)
            except Exception:
                pass
        cal = fusion.calibration_status(list(session.registry.records))
        wf = fusion.physical_calibration.workflow_status(status["sensors"], cal)
        if wf.get("state") == "VALIDATING":
            try:
                assistant = fusion.assistant_status(list(session.registry.records), status["sensors"])
                green = bool(((assistant.get("assessment") or {}).get("green_light") or {}).get("ready"))
                if green and assistant.get("physical_device_ready"):
                    wf["state"] = "READY"
                    wf["next_action"] = "Stereo system is calibrated and live green-light checks pass."
                else:
                    reasons = ((assistant.get("assessment") or {}).get("green_light") or {}).get("reasons") or []
                    if reasons:
                        wf["next_action"] = "Calibration artifacts exist. Resolve live checks: " + "; ".join(reasons[:3])
            except Exception:
                pass
        return {**wf, "calibration": cal, "session_state": session.state}

    @app.post("/api/sessions/{session_id}/physical-calibration/auto-bind")
    async def physical_calibration_auto_bind(session_id: str, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        if fusion.calibration_source != CALIBRATION_SOURCE_PHYSICAL:
            raise HTTPException(409, "physical calibration workflow is only available in physical calibration source")
        bound = []
        for rec in session.registry.records.values():
            if fusion.auto_bind_sensor(rec):
                bound.append({"sensor_id": rec.sensor_id, "camera_id": rec.camera_profile_key})
        return {"ok": True, "bound": bound, "calibration": fusion.calibration_status(list(session.registry.records))}

    @app.post("/api/sessions/{session_id}/physical-calibration/upload-intrinsic-frame")
    async def physical_calibration_upload_intrinsic(session_id: str, body: PhysicalFrameUploadRequest, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        if fusion.calibration_source != CALIBRATION_SOURCE_PHYSICAL:
            raise HTTPException(409, "physical calibration workflow is only available in physical calibration source")
        data = _decode_image_b64(body.image_base64)
        try:
            return fusion.physical_calibration.save_intrinsic_frame(body.profile_key, body.filename, data)
        except PhysicalCalibrationError as exc:
            raise HTTPException(422, f"{exc.code}: {exc.message}") from None

    @app.post("/api/sessions/{session_id}/physical-calibration/calibrate-intrinsics")
    async def physical_calibration_calibrate_intrinsics(session_id: str, body: PhysicalIntrinsicCalibrateRequest, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        if fusion.calibration_source != CALIBRATION_SOURCE_PHYSICAL:
            raise HTTPException(409, "physical calibration workflow is only available in physical calibration source")
        try:
            result = fusion.physical_calibration.calibrate_intrinsics(body.profile_key, square_m=body.square_m)
            fusion.reload()
            return result
        except PhysicalCalibrationError as exc:
            status = 409 if exc.code in {"TOO_FEW_SAMPLES", "NO_FRAMES"} else 422
            raise HTTPException(status, {"code": exc.code, "message": exc.message, "detail": exc.detail}) from None

    @app.post("/api/sessions/{session_id}/physical-calibration/upload-stereo-frame")
    async def physical_calibration_upload_stereo(session_id: str, body: PhysicalStereoFrameRequest, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        if fusion.calibration_source != CALIBRATION_SOURCE_PHYSICAL:
            raise HTTPException(409, "physical calibration workflow is only available in physical calibration source")
        data = _decode_image_b64(body.image_base64)
        try:
            return fusion.physical_calibration.save_stereo_frame(body.pair_token, body.role, body.profile_key, body.filename, data)
        except PhysicalCalibrationError as exc:
            raise HTTPException(422, f"{exc.code}: {exc.message}") from None

    @app.post("/api/sessions/{session_id}/physical-calibration/calibrate-stereo")
    async def physical_calibration_calibrate_stereo(session_id: str, body: PhysicalStereoCalibrateRequest, request: Request):
        check_origin(request)
        session, fusion = fusion_of(session_id)
        if fusion.calibration_source != CALIBRATION_SOURCE_PHYSICAL:
            raise HTTPException(409, "physical calibration workflow is only available in physical calibration source")
        try:
            result = fusion.physical_calibration.calibrate_stereo(body.pair_token, square_m=body.square_m)
            fusion.reload()
            # Auto-bind after successful stereo calibration
            for rec in session.registry.records.values():
                try:
                    fusion.auto_bind_sensor(rec)
                except Exception:
                    pass
            return result
        except PhysicalCalibrationError as exc:
            status = 409 if exc.code in {"PAIR_INCOMPLETE", "MISSING_INTRINSICS"} else 422
            raise HTTPException(status, {"code": exc.code, "message": exc.message, "detail": exc.detail}) from None

    @app.websocket("/ws/sensor")
    async def sensor_ws(ws: WebSocket):
        await handle_sensor_socket(ws, manager)

    @app.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse("/client/")

    app.mount("/client", StaticFiles(directory=settings.client_dir, html=True), name="client")
    return app


app = create_app()
