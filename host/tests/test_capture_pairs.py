"""Atomic capture-pair manifests: metadata only, two marks, no overwrite."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from host.app.main import create_app
from host.app.spatial.capture_pairs import CapturePairError, CapturePairStore
from .conftest import register


def _mark(store: CapturePairStore, sensor: str, *, token="pair_alpha", session="sess_test0001", filename=None, t=1000):
    return store.mark(pair_token=token, session_id=session, sensor_id=sensor,
                      filename=filename or f"{sensor}_640x480_{t}.png", image_width=640, image_height=480,
                      captured_at_ms=t, received_at_ms=t + 5)


def test_two_marks_commit_one_pair_without_uploading_images(tmp_path):
    store = CapturePairStore(tmp_path, "default_rig")
    a = _mark(store, "phone_left", t=1000)
    assert a["status"] == "pending" and a["received_sensor_ids"] == ["phone_left"]
    b = _mark(store, "phone_right", t=1010)
    assert b["status"] == "complete" and b["images_uploaded"] is False
    pair_path = Path(b["pair_path"])
    assert pair_path.name == "pair.json" and pair_path.is_file()
    pair = json.loads(pair_path.read_text(encoding="utf-8"))
    assert [s["sensor_id"] for s in pair["sensors"]] == ["phone_left", "phone_right"]
    assert pair["images_uploaded"] is False
    assert not list(pair_path.parent.glob("*.png"))
    # The same pair token cannot be overwritten with different metadata.
    before = pair_path.read_text(encoding="utf-8")
    again = _mark(store, "phone_left", t=1000)
    assert again["status"] == "complete" and again["idempotent"] is True
    assert pair_path.read_text(encoding="utf-8") == before


def test_duplicate_or_conflicting_sensor_mark_is_rejected(tmp_path):
    store = CapturePairStore(tmp_path, "default_rig")
    _mark(store, "phone_left", t=1000)
    assert _mark(store, "phone_left", t=1000)["status"] == "pending"          # idempotent
    with pytest.raises(CapturePairError) as exc:
        _mark(store, "phone_left", t=1001, filename="different.png")
    assert exc.value.code == "CAPTURE_MARK_EXISTS"


def test_pair_token_and_filename_cannot_escape_the_capture_directory(tmp_path):
    store = CapturePairStore(tmp_path, "default_rig")
    with pytest.raises(CapturePairError) as exc:
        _mark(store, "phone_left", token="../escape")
    assert exc.value.code == "INVALID_CAPTURE_MARK"
    with pytest.raises(CapturePairError) as exc:
        _mark(store, "phone_left", filename="../frame.png")
    assert exc.value.code == "INVALID_CAPTURE_MARK"
    assert not (tmp_path / "escape").exists()


def test_pair_marks_from_different_sessions_are_rejected(tmp_path):
    store = CapturePairStore(tmp_path, "default_rig")
    _mark(store, "phone_left", session="sess_aaaaaaaa", t=1000)
    with pytest.raises(CapturePairError) as exc:
        _mark(store, "phone_right", session="sess_bbbbbbbb", t=1010)
    assert exc.value.code == "CAPTURE_PAIR_SESSION_MISMATCH"
    assert not (tmp_path / "default_rig" / "capture_pairs" / "pair_alpha" / "pair.json").exists()


@pytest.fixture
def cap_client(make_settings, tmp_path, clock):
    s = make_settings()
    s.fusion.spatial.calibration_dir = str(tmp_path / "cal")
    with TestClient(create_app(s, clock, console_log=False)) as c:
        yield c, clock


def test_capture_mark_api_requires_registered_sensors_and_is_idempotent(cap_client):
    client, clock = cap_client
    sid = client.post("/api/sessions").json()["session_id"]
    with client.websocket_connect("/ws/sensor") as a, client.websocket_connect("/ws/sensor") as b:
        register(a, sid, client_id="client_aaaaaaaa", requested="phone_left")
        register(b, sid, client_id="client_bbbbbbbb", requested="phone_right")
        first = {"pair_token": "pair_api_01", "sensor_id": "phone_left", "filename": "left_640x480_1.png",
                 "image_width": 640, "image_height": 480, "captured_at_ms": clock.now_ms()}
        r = client.post(f"/api/sessions/{sid}/calibration/capture-mark", json=first)
        assert r.status_code == 200 and r.json()["status"] == "pending"
        assert client.post(f"/api/sessions/{sid}/calibration/capture-mark", json=first).status_code == 200
        second = dict(first, sensor_id="phone_right", filename="right_640x480_1.png")
        r = client.post(f"/api/sessions/{sid}/calibration/capture-mark", json=second)
        assert r.status_code == 200 and r.json()["status"] == "complete"
        assert r.json()["session_id"] == sid and len(r.json()["sensors"]) == 2

        bad = dict(second, sensor_id="not_registered")
        assert client.post(f"/api/sessions/{sid}/calibration/capture-mark", json=bad).status_code == 404
        traversal = dict(first, filename="../frame.png")
        assert client.post(f"/api/sessions/{sid}/calibration/capture-mark", json=traversal).status_code == 422
