"""Guided physical calibration workflow tests.

Uses real checkerboard images from the public OpenCV dataset as upload inputs to exercise the
physical calibration pipeline. This validates the software workflow, not real Android camera hardware.
"""
from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from host.app.main import create_app
from host.app.config import RESEARCH_DATASET_RIG_ID
from .conftest import register

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "data" / "offline_calibration" / "opencv_pinhole_9x6"


def _has_dataset() -> bool:
    return (DATASET / "left01.jpg").is_file() and (DATASET / "right01.jpg").is_file()


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _hello(ws, sid, client_id, requested, profile_key, facing="user", w=640, h=480):
    ws.send_json({
        "protocol_version": "1.0",
        "message_type": "HELLO",
        "session_id": sid,
        "client_id": client_id,
        "requested_sensor_id": requested,
        "client_version": "test/1.0",
        "model_version": "test-model",
        "client_time_ms": 1791735600000,
        "capabilities": {
            "landmarks": ["wrist", "thumb_tip", "index_tip"],
            "max_update_hz": 30,
            "inference": "on_device",
            "camera": {"facing": facing, "width": w, "height": h, "profile_key": profile_key, "label": f"test {facing}"},
            "user_agent": "pytest",
        },
    })
    return ws.receive_json()


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SAGA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("SAGA_CALIBRATION_DIR", str(tmp_path / "calibration"))
    monkeypatch.setenv("SAGA_CALIBRATION_SOURCE", "physical")
    monkeypatch.setenv("SAGA_RIG_ID", "default_rig")
    settings = __import__("host.app.config", fromlist=["load_settings"]).load_settings()
    settings.sweeper_enabled = False
    app = create_app(settings, console_log=False)
    with TestClient(app) as c:
        yield c


def test_one_physical_phone_detected_and_needs_intrinsics(app_client):
    c = app_client
    sid = c.post("/api/sessions").json()["session_id"]
    with c.websocket_connect("/ws/sensor") as ws:
        reg = _hello(ws, sid, "client_aaaaaaaa", "sensor_01", "cam_leftphone01", facing="user")
        assert reg["message_type"] == "REGISTERED"
        wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        assert wf["state"] in {"NEEDS_INTRINSICS", "NEEDS_STEREO_CALIBRATION", "DETECTING", "VALIDATING", "ERROR"}
        assert wf["physical_calibration_used"] is True
        assert wf["dataset_calibration_used"] is False
        sensors = wf["sensors"]
        assert len(sensors) >= 1
        me = next(s for s in sensors if s["sensor_id"] == "sensor_01")
        assert me["camera_profile_key"] == "cam_leftphone01"
        assert me["intrinsic_status"] in {"missing", "frames_captured", "intrinsics_only", "valid", "resolution_mismatch", "invalid", "error"}
        assert "next_action" in wf and wf["next_action"]


@pytest.mark.skipif(not _has_dataset(), reason="real offline dataset images not present")
def test_two_physical_phones_guided_intrinsic_and_stereo_calibration(app_client):
    c = app_client
    sid = c.post("/api/sessions").json()["session_id"]
    left_key = "cam_leftphone01"
    right_key = "cam_rightphone02"
    with c.websocket_connect("/ws/sensor") as ws1, c.websocket_connect("/ws/sensor") as ws2:
        r1 = _hello(ws1, sid, "client_aaaaaaaa", "sensor_01", left_key, facing="user")
        r2 = _hello(ws2, sid, "client_bbbbbbbb", "sensor_02", right_key, facing="environment")
        assert r1["message_type"] == "REGISTERED"
        assert r2["message_type"] == "REGISTERED"

        # Upload intrinsic frames from real checkerboard images (workflow validation, not physical hardware proof).
        for i in [1,2,3,4,5,6,7,8,9,11,12]:
            for key, side in [(left_key, "left"), (right_key, "right")]:
                img_path = DATASET / f"{side}{i:02d}.jpg"
                if not img_path.exists():
                    continue
                res = c.post(f"/api/sessions/{sid}/physical-calibration/upload-intrinsic-frame", json={
                    "profile_key": key, "filename": img_path.name, "image_base64": _b64(img_path)
                })
                assert res.status_code == 200, res.text
                body = res.json()
                assert body["profile_key"] == key

        cal_l = c.post(f"/api/sessions/{sid}/physical-calibration/calibrate-intrinsics", json={"profile_key": left_key, "square_m": 0.025})
        cal_r = c.post(f"/api/sessions/{sid}/physical-calibration/calibrate-intrinsics", json={"profile_key": right_key, "square_m": 0.025})
        assert cal_l.status_code == 200, cal_l.text
        assert cal_r.status_code == 200, cal_r.text
        assert cal_l.json()["ok"] is True
        assert cal_r.json()["ok"] is True

        # Stereo pair upload using the same real checkerboard pair.
        pair_token = "pair_test001"
        up_l = c.post(f"/api/sessions/{sid}/physical-calibration/upload-stereo-frame", json={
            "pair_token": pair_token, "role": "left", "profile_key": left_key, "filename": "left01.jpg", "image_base64": _b64(DATASET / "left01.jpg")
        })
        up_r = c.post(f"/api/sessions/{sid}/physical-calibration/upload-stereo-frame", json={
            "pair_token": pair_token, "role": "right", "profile_key": right_key, "filename": "right01.jpg", "image_base64": _b64(DATASET / "right01.jpg")
        })
        assert up_l.status_code == 200, up_l.text
        assert up_r.status_code == 200, up_r.text

        stereo = c.post(f"/api/sessions/{sid}/physical-calibration/calibrate-stereo", json={"pair_token": pair_token, "square_m": 0.025})
        assert stereo.status_code == 200, stereo.text
        sb = stereo.json()
        assert sb["ok"] is True
        assert left_key in sb["cameras"]
        assert right_key in sb["cameras"]

        wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        assert wf["physical_calibration_used"] is True
        assert wf["dataset_calibration_used"] is False
        assert wf["can_triangulate"] is True
        assert wf["state"] in {"VALIDATING", "READY", "NEEDS_STEREO_CALIBRATION", "ERROR", "NEEDS_INTRINSICS"}
        # Dataset rig must never satisfy physical readiness.
        assert wf["physical_calibration_used"] is True
        assert wf["dataset_calibration_used"] is False


def test_physical_workflow_rejects_dataset_mode(app_client, monkeypatch, tmp_path):
    c = app_client
    sid = c.post("/api/sessions").json()["session_id"]
    r = c.post(f"/api/sessions/{sid}/calibration/source", json={"source": "research_dataset"})
    if r.status_code == 200:
        wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        assert wf["dataset_calibration_used"] is True
        assert wf["physical_calibration_used"] is False
        assert wf["state"] == "ERROR"
        # Physical calibration actions must be refused in dataset mode
        up = c.post(f"/api/sessions/{sid}/physical-calibration/upload-intrinsic-frame", json={
            "profile_key": "cam_test0001", "filename": "x.png", "image_base64": "aGVsbG8=" * 4
        })
        assert up.status_code == 409
    else:
        # Dataset may not be installed in this environment; endpoint should still report physical workflow.
        wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        assert wf["physical_calibration_used"] is True


def test_resolution_mismatch_reported(app_client, tmp_path):
    c = app_client
    sid = c.post("/api/sessions").json()["session_id"]
    with c.websocket_connect("/ws/sensor") as ws:
        _hello(ws, sid, "client_aaaaaaaa", "sensor_01", "cam_res01", facing="user", w=1280, h=720)
        wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        s = next(x for x in wf["sensors"] if x["sensor_id"] == "sensor_01")
        assert s["reported_resolution"] == {"width": 1280, "height": 720}
        assert s["intrinsic_status"] in {"missing", "frames_captured"}


def test_camera_identification_exposed_in_workflow(app_client):
    c = app_client
    sid = c.post("/api/sessions").json()["session_id"]
    with c.websocket_connect("/ws/sensor") as ws:
        reg = _hello(ws, sid, "client_camid0001", "sensor_01", "cam_identity01", facing="environment", w=640, h=480)
        assert reg["message_type"] == "REGISTERED"
        wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        s = next(x for x in wf["sensors"] if x["sensor_id"] == "sensor_01")
        assert s["camera_profile_key"] == "cam_identity01"
        assert s["camera_facing"] == "environment"
        assert s["camera_label"] == "test environment"
        assert s["reported_resolution"] == {"width": 640, "height": 480}
        # auto-bind uses profile key as camera identity
        assert s["bound_camera_id"] == "cam_identity01"


@pytest.mark.skipif(not _has_dataset(), reason="real offline dataset images not present")
def test_intrinsic_profile_loading_and_resolution_mismatch(app_client):
    """Calibrate intrinsics at 640x480, then verify a new session sees the profile and flags resolution mismatch."""
    c = app_client
    left_key = "cam_profile01"
    # Calibrate intrinsics in first session
    sid1 = c.post("/api/sessions").json()["session_id"]
    with c.websocket_connect("/ws/sensor") as ws:
        _hello(ws, sid1, "client_aaaaaaaa", "sensor_01", left_key, facing="user", w=640, h=480)
        for i in [1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12]:
            pth = DATASET / f"left{i:02d}.jpg"
            if not pth.exists():
                continue
            res = c.post(f"/api/sessions/{sid1}/physical-calibration/upload-intrinsic-frame", json={
                "profile_key": left_key, "filename": pth.name, "image_base64": _b64(pth)
            })
            assert res.status_code == 200, res.text
        cal = c.post(f"/api/sessions/{sid1}/physical-calibration/calibrate-intrinsics", json={
            "profile_key": left_key, "square_m": 0.025
        })
        assert cal.status_code == 200, cal.text
        assert cal.json()["ok"] is True

    # New session, same camera profile at calibrated resolution: intrinsics should be loaded/present.
    sid2 = c.post("/api/sessions").json()["session_id"]
    with c.websocket_connect("/ws/sensor") as ws:
        _hello(ws, sid2, "client_bbbbbbbb", "sensor_01", left_key, facing="user", w=640, h=480)
        wf = c.get(f"/api/sessions/{sid2}/physical-calibration").json()
        s = next(x for x in wf["sensors"] if x["sensor_id"] == "sensor_01")
        assert s["intrinsic_status"] in {"intrinsics_only", "valid"}
        assert s["camera_profile_key"] == left_key

    # New session, same profile but different resolution: must report mismatch, not READY.
    sid3 = c.post("/api/sessions").json()["session_id"]
    with c.websocket_connect("/ws/sensor") as ws:
        _hello(ws, sid3, "client_cccccccc", "sensor_01", left_key, facing="user", w=1280, h=720)
        wf = c.get(f"/api/sessions/{sid3}/physical-calibration").json()
        s = next(x for x in wf["sensors"] if x["sensor_id"] == "sensor_01")
        assert s["intrinsic_status"] == "resolution_mismatch"
        assert wf["state"] == "ERROR"
        assert wf["can_triangulate"] is False


@pytest.mark.skipif(not _has_dataset(), reason="real offline dataset images not present")
def test_disconnect_reconnect_preserves_physical_workflow(app_client):
    c = app_client
    sid = c.post("/api/sessions").json()["session_id"]
    left_key = "cam_recon01"
    with c.websocket_connect("/ws/sensor") as ws:
        _hello(ws, sid, "client_aaaaaaaa", "sensor_01", left_key, facing="user", w=640, h=480)
        wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        assert any(s["sensor_id"] == "sensor_01" for s in wf["sensors"])
    # disconnected
    wf2 = c.get(f"/api/sessions/{sid}/physical-calibration").json()
    # sensor record remains in session; workflow should still report it (connected may be false)
    assert any(s["sensor_id"] == "sensor_01" for s in wf2["sensors"])

    # reconnect same client/profile
    with c.websocket_connect("/ws/sensor") as ws:
        reg = _hello(ws, sid, "client_aaaaaaaa", "sensor_01", left_key, facing="user", w=640, h=480)
        assert reg["message_type"] == "REGISTERED"
        wf3 = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        s = next(x for x in wf3["sensors"] if x["sensor_id"] == "sensor_01")
        assert s["camera_profile_key"] == left_key
        assert s["connected"] is True


def test_dataset_physical_isolation_no_physical_readiness(app_client):
    c = app_client
    sid = c.post("/api/sessions").json()["session_id"]
    # Physical source by default
    wf = c.get(f"/api/sessions/{sid}/physical-calibration").json()
    assert wf["physical_calibration_used"] is True
    assert wf["dataset_calibration_used"] is False

    # Switching to dataset source (if installed) must not make physical workflow ready.
    r = c.post(f"/api/sessions/{sid}/calibration/source", json={"source": "research_dataset"})
    if r.status_code == 200:
        wf_ds = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        assert wf_ds["dataset_calibration_used"] is True
        assert wf_ds["physical_calibration_used"] is False
        assert wf_ds["state"] != "READY"
        # Switch back to physical - should not inherit dataset readiness
        back = c.post(f"/api/sessions/{sid}/calibration/source", json={"source": "physical"})
        assert back.status_code == 200
        wf_back = c.get(f"/api/sessions/{sid}/physical-calibration").json()
        assert wf_back["physical_calibration_used"] is True
        assert wf_back["dataset_calibration_used"] is False
        assert wf_back["state"] != "READY"  # no physical calibration artifacts created
    else:
        # Dataset not installed; ensure physical endpoint still refuses dataset readiness claims.
        assert wf["state"] != "READY"