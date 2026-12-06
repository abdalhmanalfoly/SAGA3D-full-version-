from __future__ import annotations

import json
from pathlib import Path

from scripts import runtime_launcher as rl


def test_runtime_urls_use_lan_ip_and_not_localhost_for_phone():
    urls = rl.runtime_urls(bind_host="0.0.0.0", port=8765, scheme="http", lan_ip="192.168.1.50")
    assert urls["sensor_page_lan"] == "http://192.168.1.50:8765/client/"
    assert urls["ws_world_lan"] == "ws://192.168.1.50:8765/ws/world"
    assert "localhost" not in urls["sensor_page_lan"]


def test_runtime_urls_https_uses_wss():
    urls = rl.runtime_urls(bind_host="0.0.0.0", port=8765, scheme="https", lan_ip="192.168.1.50")
    assert urls["sensor_page_lan"].startswith("https://")
    assert urls["ws_world_lan"].startswith("wss://")


def test_check_canonical_calibration_files_reports_missing(tmp_path: Path):
    cal = tmp_path / "calibration"
    (cal / "research_dataset_rig" / "provenance").mkdir(parents=True)
    (cal / "research_dataset_rig" / "dataset_left.json").write_text("{}", encoding="utf-8")
    res = rl.check_canonical_calibration_files(cal)
    assert res["ok"] is False
    assert "right" in res["missing"]
    assert "provenance" in res["missing"]


def test_check_canonical_calibration_files_ok(tmp_path: Path):
    cal = tmp_path / "calibration"
    rig = cal / "research_dataset_rig"
    (rig / "provenance").mkdir(parents=True)
    (rig / "dataset_left.json").write_text("{}", encoding="utf-8")
    (rig / "dataset_right.json").write_text("{}", encoding="utf-8")
    (rig / "provenance" / "dataset_profile.json").write_text("{}", encoding="utf-8")
    res = rl.check_canonical_calibration_files(cal)
    assert res["ok"] is True
    assert res["missing"] == []


def test_runtime_state_round_trip(tmp_path: Path, monkeypatch):
    state_file = tmp_path / ".saga_runtime" / "run_all.state.json"
    monkeypatch.setattr(rl, "RUNTIME_DIR", state_file.parent)
    monkeypatch.setattr(rl, "STATE_FILE", state_file)
    rl.write_runtime_state({"session_id": "demo1", "host": {"pid": 123}})
    loaded = rl.read_runtime_state()
    assert loaded["session_id"] == "demo1"
    rl.remove_runtime_state()
    assert rl.read_runtime_state() is None


def test_summarize_status_reports_actual_evidence():
    session = {"sensors": [{"connected": True}, {"connected": False}]}
    world = {"status": {"last_fusion_valid": True, "world_connected": True}}
    calibration = {"report": {"can_triangulate": True}}
    assistant = {"state": "READY_FOR_GREEN"}
    states = rl.summarize_status(session, world, calibration, assistant)
    assert states["STARTED"] == "YES"
    assert states["CONNECTED"].startswith("YES")
    assert states["CALIBRATED"] == "YES"
    assert states["FUSION_VALID"] == "YES"
    assert states["INTERACTION_READY"] == "YES"
