"""Canonical calibration regression tests.

There is exactly ONE official calibration (``calibration/research_dataset_rig``). These tests prove that:

* the host starts and loads it automatically, with no physical artifacts and no startup blocker;
* two live sensors bind to the canonical cameras and the live pipeline (fusion + assistant) uses its
  intrinsics/extrinsics;
* the retired checkerboard / physical / source-selection workflow is unreachable over the API.

They use the real downloaded dataset artifacts already present in the repository. They never regenerate
or modify the numbers; the copy into ``tmp_path`` is byte-identical.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from host.app.config import CANONICAL_RIG_ID, RESEARCH_DATASET_CAMERA_IDS, load_settings
from host.app.main import create_app
from host.app.spatial import geometry as G
from host.app.spatial import synthetic as S
from host.app.spatial.calibration_store import CalibrationStore, camera_model

ROOT = Path(__file__).resolve().parents[2]
CANONICAL_SRC = ROOT / "calibration" / CANONICAL_RIG_ID


def _canonical_available() -> bool:
    return CANONICAL_SRC.is_dir() and all((CANONICAL_SRC / f"{cid}.json").is_file()
                                         for cid in RESEARCH_DATASET_CAMERA_IDS)


pytestmark = pytest.mark.skipif(not _canonical_available(),
                                reason="canonical calibration artifacts are not present in this checkout")


@pytest.fixture
def canonical(tmp_path):
    """A byte-identical copy of the canonical rig in a clean calibration root (no physical rig at all)."""
    cal_root = tmp_path / "calibration"
    shutil.copytree(CANONICAL_SRC, cal_root / CANONICAL_RIG_ID,
                    ignore=shutil.ignore_patterns("history"))
    settings = load_settings(env={"SAGA_LOG_DIR": str(tmp_path / "logs")})
    settings.fusion.spatial.calibration_dir = str(cal_root)
    settings.fusion.spatial.rig_id = CANONICAL_RIG_ID
    settings.fusion.spatial.allow_synthetic_calibration = False
    settings.fusion.smoothing.enabled = False
    settings.sweeper_enabled = False
    return settings, cal_root


def _client(settings):
    return TestClient(create_app(settings, console_log=False))


def _cameras(settings) -> dict:
    store = CalibrationStore(settings.calibration_root, settings.fusion.spatial.rig_id)
    return {cid: camera_model(store.load_camera(cid)) for cid in RESEARCH_DATASET_CAMERA_IDS}


def _triangulated_point(cams) -> np.ndarray:
    """A world point seen near the image centre by both canonical cameras (guaranteed visible)."""
    left, right = cams["dataset_left"], cams["dataset_right"]
    pts = np.array([[left.width / 2.0, left.height / 2.0], [right.width / 2.0, right.height / 2.0]])
    result = G.triangulate_dlt([left, right], pts)
    assert result.ok, "canonical cameras must triangulate a central correspondence"
    return np.asarray(result.point, float)


def _wire(session_id, sensor_id, cam, point, seq, t):
    e = S.observation_entry(sensor_id, cam, point, seq, t, t)
    for k in ("received_at_ms", "estimated_age_ms"):
        e.pop(k)
    e["session_id"] = session_id
    return e


def test_host_starts_and_auto_loads_the_one_canonical_calibration(canonical):
    settings, cal_root = canonical
    assert not (cal_root / "default_rig").exists()          # no physical rig is required or present
    with _client(settings) as c:
        body = c.get("/api/calibration").json()
    assert body["source"] == "canonical"
    assert body["rig_id"] == CANONICAL_RIG_ID
    assert body["camera_ids"] == sorted(RESEARCH_DATASET_CAMERA_IDS)
    assert body["loaded"] == len(RESEARCH_DATASET_CAMERA_IDS)
    assert body["load_errors"] == {}
    assert body["report"]["can_triangulate"] is True
    assert body["report"]["summary"].startswith("READY")
    for cid in RESEARCH_DATASET_CAMERA_IDS:
        art = body["artifacts"][cid]
        assert art["source_kind"] == "research_dataset"
        assert art["synthetic"] is False
        assert art["image_size"] == {"width": 640, "height": 480}


def test_two_live_sensors_auto_bind_and_the_live_pipeline_uses_canonical_geometry(canonical):
    settings, _ = canonical
    cams = _cameras(settings)
    point = _triangulated_point(cams)
    with _client(settings) as c:
        sid = c.post("/api/sessions").json()["session_id"]
        # No calibration API call: registration alone must bind the live sensors deterministically.
        with c.websocket_connect("/ws/sensor") as a, c.websocket_connect("/ws/sensor") as b:
            a.send_json(_hello(sid, "client_aaaaaaaa", "phone_left"))
            reg_a = a.receive_json()
            assert reg_a["message_type"] == "REGISTERED"
            b.send_json(_hello(sid, "client_bbbbbbbb", "phone_right"))
            reg_b = b.receive_json()
            assert reg_b["message_type"] == "REGISTERED"
            sa, sb = reg_a["sensor_id"], reg_b["sensor_id"]

            cal = c.get(f"/api/sessions/{sid}/calibration").json()
            assert cal["rig_id"] == CANONICAL_RIG_ID
            assert cal["bindings"] == {sa: "dataset_left", sb: "dataset_right"}
            assert cal["report"]["can_triangulate"] is True

            for i in range(3):
                t = 1_791_735_600_000 + i * 66
                a.send_json(_wire(sid, sa, cams["dataset_left"], point, i, t))
                b.send_json(_wire(sid, sb, cams["dataset_right"], point, i, t))

            assistant = c.get(f"/api/sessions/{sid}/stereo-assistant")
            assert assistant.status_code == 200, assistant.text
            body = assistant.json()
            assert body["calibration_validity"]["state"] == "STEREO_CALIBRATION_VALID"
            assert body["geometry"]["source"] == "canonical_calibration"
            assert body["geometry"]["left_camera_id"] == "dataset_left"
            assert body["geometry"]["right_camera_id"] == "dataset_right"
            assert 0.05 < body["geometry"]["baseline_m"] < 0.12
            assert body["assessment"]["common_visibility"]["common_landmark_count"] == 1
            assert "calibration_source" not in body
            assert "physical_device_ready" not in body
            assert "calibration_source_status" not in body


def test_a_fresh_session_is_calibrated_not_not_calibrated(canonical):
    settings, _ = canonical
    with _client(settings) as c:
        sid = c.post("/api/sessions").json()["session_id"]
        body = c.get(f"/api/sessions/{sid}/stereo-assistant").json()
    state = body["calibration_validity"]["state"]
    assert state != "NOT_CALIBRATED"
    assert state == "CALIBRATED_NO_OBSERVATIONS"
    assert body["assessment"]["green_light"]["ready"] is False   # no invented green without live data


def test_retired_physical_and_source_workflow_is_unreachable(canonical):
    settings, _ = canonical
    with _client(settings) as c:
        sid = c.post("/api/sessions").json()["session_id"]
        for path in ("/api/calibration/sources",
                     f"/api/sessions/{sid}/calibration/source",
                     f"/api/sessions/{sid}/physical-calibration"):
            assert c.get(path).status_code == 404, path
        for path in (f"/api/sessions/{sid}/calibration/source",
                     f"/api/sessions/{sid}/calibration/capture-mark",
                     f"/api/sessions/{sid}/physical-calibration/auto-bind",
                     f"/api/sessions/{sid}/physical-calibration/upload-intrinsic-frame",
                     f"/api/sessions/{sid}/physical-calibration/calibrate-intrinsics",
                     f"/api/sessions/{sid}/physical-calibration/upload-stereo-frame",
                     f"/api/sessions/{sid}/physical-calibration/calibrate-stereo"):
            assert c.post(path, json={}).status_code == 404, path

        # The documented diagnostic endpoints survive but carry no source/physical-readiness fields.
        ds = c.get("/api/dataset/calibration")
        assert ds.status_code == 200
        assert "physical_device_ready" not in ds.json()
        replay = c.get("/api/dataset/stereo-assistant?pair=14")
        assert replay.status_code == 200
        assert "calibration_source" not in replay.json()
        assert "physical_device_ready" not in replay.json()

        client_cfg = c.get("/api/client-config").json()
        assert client_cfg["calibration"] == {"rig_id": CANONICAL_RIG_ID,
                                             "camera_ids": list(RESEARCH_DATASET_CAMERA_IDS)}
        assert "default_source" not in client_cfg["calibration"]


def _hello(sid, client_id, requested):
    return {
        "protocol_version": "1.0", "message_type": "HELLO", "session_id": sid,
        "client_id": client_id, "requested_sensor_id": requested,
        "client_version": "test/1.0", "model_version": "test-model", "client_time_ms": 1_791_735_600_000,
        "capabilities": {
            "landmarks": ["wrist", "thumb_tip", "index_tip"], "max_update_hz": 30, "inference": "on_device",
            "camera": {"facing": "environment" if "right" in requested else "user",
                       "width": 640, "height": 480, "profile_key": None, "label": requested},
            "user_agent": "pytest",
        },
    }
