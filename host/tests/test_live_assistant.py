"""Live stereo assistant: real geometry-only metrics, explicit rejection, stable guidance, WS/API integration."""
from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from host.app.config import AssistantCfg, TriangulationCfg
from host.app.main import create_app
from host.app.spatial import geometry as G
from host.app.spatial import synthetic as S
from host.app.spatial.calibration_store import CalibrationRegistry, CalibrationStore
from host.app.spatial.stereo_assistant import (GuidanceEngine, Observation, StereoAssessment, WorkingVolume,
                                               assess, calibration_state, common_volume_metrics, epipolar_distance_px)
from .conftest import register, send

CAMS = S.rig_cameras(dist=np.zeros(5))
X = np.array([0.22, 0.05, 0.25])
WORK = {"min_m": [0.12, -0.05, 0.05], "max_m": [0.32, 0.15, 0.45]}
IDS = ("wrist", "thumb_tip", "index_tip", "index_mcp", "pinky_mcp")


def _registry(tmp_path, *, synthetic=True, rig_ids=None):
    st = CalibrationStore(tmp_path, "default_rig")
    for i, (cid, cam) in enumerate(CAMS.items()):
        st.save_camera(S.artifact_from_camera(cam, rig_calibration_id=(rig_ids or {}).get(cid, "rig-live"),
                                               calibration_id=f"{cid}-live"))
    return CalibrationRegistry(st, allow_synthetic=synthetic)


def _points():
    return {"wrist": X, "thumb_tip": X + [0.02, -0.01, 0.0], "index_tip": X + [0.03, -0.02, 0.01],
            "index_mcp": X + [0.01, 0.02, 0.0], "pinky_mcp": X + [-0.02, 0.03, 0.0]}


def _obs(cam_id, cam, *, sensor_id=None, t=1000.0, hand="right", ambiguous=False, shift=None):
    lm = {}
    for name, point in _points().items():
        uv = G.project(cam, point)[0] + 0.5
        if shift and name == "index_tip":
            uv = uv + np.asarray(shift, float)
        lm[name] = (float(uv[0]), float(uv[1]), None)
    return Observation(sensor_id or cam_id, cam_id, t, t + 4, cam.width, cam.height, hand, lm,
                       ambiguous=ambiguous, multi_hand_count=2 if ambiguous else 1)


def _assess(reg, observations, **kw):
    return assess(observations, reg, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(),
                  now_ms=kw.pop("now_ms", 1010.0), connected_sensor_ids=kw.pop("connected", [o.sensor_id for o in observations]))


# ------------------------------------------------------------------------------ five primary metrics
def test_valid_calibration_computes_five_variables_and_green_only_when_all_pass(tmp_path):
    reg = _registry(tmp_path)
    a = assess([_obs("phone_left", CAMS["phone_left"]), _obs("phone_right", CAMS["phone_right"])], reg,
               WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(), now_ms=1010,
               connected_sensor_ids=["phone_left", "phone_right"])
    assert a.ok, a.reasons
    m = a.metrics
    assert m["calibration"]["state"] == "STEREO_CALIBRATION_VALID"
    assert m["common_visibility"]["common_landmark_count"] == 5
    assert m["synchronization"]["skew_ms"] == 0.0
    assert m["epipolar"]["mean_error_px"] < 1e-6 and m["epipolar"]["quality"] == "OK"
    assert m["reconstruction"]["valid_landmark_count"] == 5 and m["reconstruction"]["reproj_mean_px"] < 1e-6
    assert m["common_3d_volume"]["common_visible_fraction"] == 1.0
    assert m["green_light"]["ready"] and not m["green_light"]["missing"]
    assert m["reconstruction"]["landmarks"][0]["left_xy_px"].__len__() == 2
    assert abs(m["geometry"]["baseline_m"] - 1.3) < 1e-9   # synthetic rig baseline only, never a physical target


def test_no_calibration_never_fabricates_geometry_or_green(tmp_path):
    st = CalibrationStore(tmp_path, "empty")
    reg = CalibrationRegistry(st, allow_synthetic=True)
    obs = [_obs("phone_left", CAMS["phone_left"]), _obs("phone_right", CAMS["phone_right"])]
    a = assess(obs, reg, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(), now_ms=1010)
    assert not a.ok and a.metrics["calibration"]["state"] == "NOT_CALIBRATED"
    assert a.metrics.get("geometry") is None
    assert not a.metrics["green_light"]["ready"] and "stereo_calibration_valid" in a.metrics["green_light"]["missing"]


def test_invalidated_or_incompatible_calibration_is_explicit(tmp_path):
    reg = _registry(tmp_path)
    reg.invalidate("phone_left", "tripod bumped")
    obs = [_obs("phone_left", CAMS["phone_left"]), _obs("phone_right", CAMS["phone_right"])]
    a = assess(obs, reg, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(), now_ms=1010)
    assert a.metrics["calibration"]["state"] == "RECALIBRATION_REQUIRED"
    assert any(r["problem"] == "INVALIDATED" for r in a.metrics["calibration"]["resolved"])

    reg2 = _registry(tmp_path / "two", rig_ids={"phone_right": "other-rig"})
    a2 = assess(obs, reg2, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(), now_ms=1010)
    assert a2.metrics["calibration"]["state"] == "RECALIBRATION_REQUIRED"


def test_epipolar_inconsistency_rejects_bad_correspondence_before_triangulation(tmp_path):
    reg = _registry(tmp_path)
    good_l = _obs("phone_left", CAMS["phone_left"])
    bad_r = _obs("phone_right", CAMS["phone_right"], shift=(45.0, -20.0))
    a = assess([good_l, bad_r], reg, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(),
               now_ms=1010, connected_sensor_ids=["phone_left", "phone_right"])
    assert not a.ok
    assert a.metrics["epipolar"]["quality"] == "LOW" and a.metrics["epipolar"]["max_error_px"] > 5.0
    assert a.metrics["reconstruction"]["valid_landmark_count"] < 5
    assert not a.metrics["green_light"]["ready"]
    assert any("epipolar" in r for r in a.reasons)
    # The calibrated epipolar distance itself is geometry-based, not a raw image-coordinate comparison.
    pl = G.to_cv_pixels(np.array(good_l.landmarks["index_tip"][:2]))[0]
    pr = G.to_cv_pixels(np.array(bad_r.landmarks["index_tip"][:2]))[0]
    assert epipolar_distance_px(CAMS["phone_left"], CAMS["phone_right"], pl, pr) > 5.0


def test_sync_staleness_and_multi_hand_ambiguity_are_not_silently_accepted(tmp_path):
    reg = _registry(tmp_path)
    a = assess([_obs("phone_left", CAMS["phone_left"], t=1000.0), _obs("phone_right", CAMS["phone_right"], t=1400.0)],
               reg, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(), now_ms=1410,
               connected_sensor_ids=["phone_left", "phone_right"])
    assert a.metrics["synchronization"]["quality"] == "DEGRADED" and not a.ok
    b = assess([_obs("phone_left", CAMS["phone_left"], ambiguous=True), _obs("phone_right", CAMS["phone_right"])],
               reg, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(), now_ms=1010,
               connected_sensor_ids=["phone_left", "phone_right"])
    assert b.metrics["common_visibility"]["visibility_status"] == "LOW"
    assert any("ambiguity" in r for r in b.reasons)


def test_common_volume_uses_configured_workspace_and_reports_sample_method(tmp_path):
    reg = _registry(tmp_path)
    cams = [CAMS["phone_left"], CAMS["phone_right"]]
    vol = WorkingVolume.from_dict({"min_m": [0.1, 0.0, 0.1], "max_m": [0.3, 0.1, 0.3]})
    m = common_volume_metrics(cams, vol, n=3)
    assert m["sample_count"] == 27 and m["common_visible_fraction"] == 1.0
    assert "NOT an exact swept 3D volume" in m["note"] and "projected with calibrated" in m["method"]


# ------------------------------------------------------------------------------ guidance stability / evidence
def _metric_ready(reg):
    a = _assess(reg, [_obs("phone_left", CAMS["phone_left"]), _obs("phone_right", CAMS["phone_right"])])
    assert a.ok
    return a


def test_guidance_requires_confirmation_then_holds_until_cooldown(tmp_path):
    reg = _registry(tmp_path)
    good = _metric_ready(reg)
    engine = GuidanceEngine(AssistantCfg(guidance={"confirm_frames": 3, "cooldown_ms": 2000, "hysteresis": 0.1}))
    assert engine.update(good, 1000)["code"] == "AWAITING_DATA"
    assert engine.update(good, 1010)["code"] == "AWAITING_DATA"
    r = engine.update(good, 1020)
    assert r["code"] == "KEEP_POSITION" and not r["held"]
    assert engine.update(good, 1030)["held"] is True

    bad = _assess(reg, [_obs("phone_left", CAMS["phone_left"], t=1000.0),
                        _obs("phone_right", CAMS["phone_right"], t=1400.0)], now_ms=1410)
    assert engine.update(bad, 1040)["code"] == "KEEP_POSITION"       # held while new evidence is confirmed
    assert engine.update(bad, 1050)["code"] == "KEEP_POSITION"
    r = engine.update(bad, 1060)
    assert r["code"] == "FIX_SYNC" and r["movement_type"] == "none"  # never recommend a camera move for bad sync


def test_stale_keep_position_is_replaced_by_low_confidence_fallback(tmp_path):
    reg = _registry(tmp_path)
    good = _metric_ready(reg)
    m = good.metrics
    m["reconstruction"] = dict(m["reconstruction"], validity_status="LOW")
    bad = StereoAssessment(False, ["insufficient valid triangulated landmarks"], m)
    engine = GuidanceEngine(AssistantCfg(guidance={"confirm_frames": 1, "cooldown_ms": 0}))
    assert engine.update(good, 1000)["code"] == "KEEP_POSITION"
    r = engine.update(bad, 1010)
    assert r["code"] == "INSPECT_METRICS" and r["held"] is False


def test_volume_guidance_direction_comes_from_calibrated_geometry(tmp_path):
    reg = _registry(tmp_path)
    good = _metric_ready(reg)
    m = good.metrics
    m["common_3d_volume"] = dict(m["common_3d_volume"], validity="LOW", common_visible_fraction=0.2,
                                 per_camera_visible_fraction={"phone_left": 1.0, "phone_right": 0.2},
                                 target_center_world_m=[0.9, 0.5, 0.3])
    bad = StereoAssessment(False, ["configured working volume not sufficiently visible in both cameras"], m)
    engine = GuidanceEngine(AssistantCfg(guidance={"confirm_frames": 1, "cooldown_ms": 0}))
    r = engine.update(bad, 1000)
    assert r["code"] == "MOVE_FOR_VOLUME" and r["sensor_id"] == "phone_right"
    assert r["movement_type"] in {"physical_move", "rotation"} and r["direction"]
    assert r["evidence"]["direction_vector_camera_m"] == pytest.approx(m["common_3d_volume"]["target_center_world_m"], abs=1.0)


def test_invalid_calibration_guidance_is_recalibrate_not_move_camera(tmp_path):
    st = CalibrationStore(tmp_path / "empty", "default_rig")
    reg = CalibrationRegistry(st, allow_synthetic=True)
    a = assess([_obs("phone_left", CAMS["phone_left"]), _obs("phone_right", CAMS["phone_right"])],
               reg, WorkingVolume.from_dict(WORK), AssistantCfg(), TriangulationCfg(), now_ms=1010)
    engine = GuidanceEngine(AssistantCfg(guidance={"confirm_frames": 1, "cooldown_ms": 0}))
    r = engine.update(a, 1000)
    assert r["code"] == "RECALIBRATE" and r["movement_type"] == "calibration" and r["sensor_id"] is None


# ------------------------------------------------------------------------------ real WS -> API integration
@pytest.fixture
def asettings(make_settings, tmp_path):
    s = make_settings()
    s.fusion.spatial.calibration_dir = str(tmp_path / "assistant_cal")
    s.fusion.spatial.rig_id = "default_rig"            # synthetic store below; matches its artifact rig_id
    s.fusion.spatial.allow_synthetic_calibration = True
    s.fusion.smoothing.enabled = False
    s.assistant.workspace.min_m = WORK["min_m"]
    s.assistant.workspace.max_m = WORK["max_m"]
    s.assistant.guidance.confirm_frames = 1
    st = CalibrationStore(tmp_path / "assistant_cal", "default_rig")
    for c in CAMS.values():
        st.save_camera(S.artifact_from_camera(c))
    return s


@pytest.fixture
def aclient(asettings, clock):
    with TestClient(create_app(asettings, clock, console_log=False)) as c:
        yield c


def _wire(session_id, sensor_id, cam, seq, t, status="tracked", hand="right"):
    e = S.observation_entry(sensor_id, cam, X, seq, t, t, status=status, hand=hand)
    e.pop("received_at_ms"); e.pop("estimated_age_ms")
    e["session_id"] = session_id
    e["landmarks"] = []
    for name, point in _points().items():
        uv = G.project(cam, point)[0] + 0.5
        e["landmarks"].append({"id": name, "x_px": float(uv[0]), "y_px": float(uv[1]), "confidence": None,
                               "x_norm": None, "y_norm": None, "z_model": None})
    return e


def test_sensor_page_assistant_endpoint_uses_real_websocket_observations(aclient, clock):
    sid = aclient.post("/api/sessions").json()["session_id"]
    with aclient.websocket_connect("/ws/sensor") as a, aclient.websocket_connect("/ws/sensor") as b:
        ia = register(a, sid, client_id="client_aaaaaaaa", requested="phone_left")["sensor_id"]
        ib = register(b, sid, client_id="client_bbbbbbbb", requested="phone_right")["sensor_id"]
        for i in range(3):
            t = clock.now_ms()
            send(a, _wire(sid, ia, CAMS["phone_left"], i, t))
            send(b, _wire(sid, ib, CAMS["phone_right"], i, t))
            clock.advance(66)
        p = aclient.get(f"/api/sessions/{sid}/stereo-assistant")
        assert p.status_code == 200, p.text
        body = p.json()
        assert body["mode"] == "tracking"
        assert body["calibration_validity"]["state"] == "STEREO_CALIBRATION_VALID"
        assert body["geometry"]["baseline_m"] > 0 and body["geometry"]["source"] == "canonical_calibration"
        assert body["assessment"]["common_visibility"]["common_landmark_count"] == 5
        assert body["assessment"]["synchronization"]["skew_ms"] == 0
        assert body["assessment"]["epipolar"]["mean_error_px"] < 1.0
        assert body["assessment"]["reconstruction"]["valid_landmark_count"] == 5
        assert body["guidance"]["code"] in {"KEEP_POSITION", "AWAITING_DATA"}
        assert len(body["sensors"]) == 2 and all(s["connected"] for s in body["sensors"])

        r = aclient.post(f"/api/sessions/{sid}/calibration/invalidate", json={"camera_id": "phone_left", "reason": "moved"})
        assert r.status_code == 200
        body = aclient.get(f"/api/sessions/{sid}/stereo-assistant").json()
        assert body["mode"] == "calibration"
        assert body["calibration_validity"]["state"] == "RECALIBRATION_REQUIRED"
        assert body["geometry"] is None
        assert body["assessment"]["green_light"]["ready"] is False


def test_assistant_endpoint_is_absent_when_spatial_fusion_is_disabled(make_settings, clock):
    s = make_settings()
    s.fusion.spatial.enabled = False
    with TestClient(create_app(s, clock, console_log=False)) as c:
        sid = c.post("/api/sessions").json()["session_id"]
        assert c.get(f"/api/sessions/{sid}/stereo-assistant").status_code == 404
