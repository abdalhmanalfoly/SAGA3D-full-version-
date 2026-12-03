"""Research-dataset calibration profile: provenance, artifact isolation, mode switching, and no physical readiness.

These tests use the REAL public OpenCV dataset already present in data/offline_calibration/ when available.
They never write into calibration/default_rig and never mark physical_device_ready true.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from host.app.config import RESEARCH_DATASET_RIG_ID, load_settings
from host.app.main import create_app
from host.app.spatial import offline_calibration as O
from host.app.spatial.calibration_schema import CalibrationArtifact
from host.app.spatial.calibration_store import CalibrationStore
from host.app.spatial.dataset_offline import DatasetOfflineError, load_profile, research_registry, run_dataset_assistant
from .conftest import register

ROOT = Path(__file__).resolve().parents[2]
DATASET_ROOT = ROOT / "data" / "offline_calibration"
REAL_CALIBRATION_ROOT = ROOT / "calibration"


def _dataset_ready() -> bool:
    return (DATASET_ROOT / O.DATASET_ID / "manifest.json").is_file() and any(
        (DATASET_ROOT / O.DATASET_ID / f"left{i:02d}.jpg").is_file() for i in (1, 14))


def _install(tmp_path: Path) -> Path:
    """Copy the already-generated real research profile for speed; fall back to generation if absent."""
    cal_root = tmp_path / "calibration"
    src = REAL_CALIBRATION_ROOT / RESEARCH_DATASET_RIG_ID
    profile = src / "provenance" / "dataset_profile.json"
    if profile.is_file() and all((src / f"{cid}.json").is_file() for cid in O.RESEARCH_CAMERA_IDS):
        shutil.copytree(src, cal_root / RESEARCH_DATASET_RIG_ID)
        return cal_root
    O.install_research_profile(DATASET_ROOT, cal_root, out=tmp_path / "out")
    return cal_root


@pytest.mark.skipif(not _dataset_ready(), reason="real offline dataset not present")
def test_research_profile_artifacts_have_provenance_and_isolated_rig(tmp_path):
    cal_root = _install(tmp_path)
    store = CalibrationStore(cal_root, RESEARCH_DATASET_RIG_ID)
    arts = {cid: store.load_camera(cid) for cid in O.RESEARCH_CAMERA_IDS}
    assert set(arts) == set(O.RESEARCH_CAMERA_IDS)
    for cid, art in arts.items():
        assert isinstance(art, CalibrationArtifact)
        assert art.rig_id == RESEARCH_DATASET_RIG_ID
        assert art.camera_id == cid
        assert art.synthetic is False
        assert art.provenance is not None
        p = art.provenance
        assert p.source_kind == "research_dataset"
        assert p.dataset_id == O.DATASET_ID
        assert p.original_camera_id in {"left", "right"}
        assert p.image_size == [640, 480]
        assert p.square_size_documented is False
        assert p.square_size_assumed_m == O.SQUARE_ASSUMED_M
        assert "filename index" in p.synchronization.lower()
        assert art.extrinsics.convention == "world_to_camera"
        assert len(art.camera_matrix) == 3 and len(art.distortion) == 5
        assert len(art.projection_matrix) == 3
    # Physical default_rig must not be created/touched by dataset installation.
    assert not (cal_root / "default_rig").exists()
    # Sidecar profile is present and loadable.
    profile = load_profile(cal_root)
    assert profile["source_kind"] == "research_dataset"
    assert profile["synthetic"] is False
    assert profile["rig_id"] == RESEARCH_DATASET_RIG_ID
    assert profile["dataset"]["id"] == O.DATASET_ID
    assert profile["missing_inputs"]


@pytest.mark.skipif(not _dataset_ready(), reason="real offline dataset not present")
def test_dataset_registry_refuses_non_research_artifacts(tmp_path):
    cal_root = _install(tmp_path)
    reg = research_registry(cal_root)
    assert set(reg.artifacts) == set(O.RESEARCH_CAMERA_IDS)
    # Corrupt the sidecar provenance by writing a synthetic-looking artifact copy.
    bad = cal_root / RESEARCH_DATASET_RIG_ID / "dataset_left.json"
    data = json.loads(bad.read_text(encoding="utf-8"))
    data["synthetic"] = True
    bad.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DatasetOfflineError) as exc:
        research_registry(cal_root)
    assert exc.value.code in {"ARTIFACT_NOT_RESEARCH", "ARTIFACT_MISSING", "SCHEMA_INVALID", "PROFILE_INVALID"}


@pytest.mark.skipif(not _dataset_ready(), reason="real offline dataset not present")
def test_dataset_assistant_replays_real_observations_and_never_reports_physical_ready(tmp_path):
    cal_root = _install(tmp_path)
    settings = load_settings()
    settings.fusion.spatial.research_dataset_dir = str(DATASET_ROOT)
    settings.fusion.spatial.calibration_dir = str(cal_root)
    payload = run_dataset_assistant(DATASET_ROOT, cal_root, pair_name="14", settings=settings)
    assert payload["calibration_source"] == "research_dataset"
    assert payload["physical_device_ready"] is False
    assert payload["dataset"]["id"] == O.DATASET_ID
    assert payload["pair"] == "14"
    assert payload["calibration_validity"]["state"] in {"STEREO_CALIBRATION_VALID", "READY"}
    # Real detected corners, not hand landmarks.
    vis = payload["assessment"]["common_visibility"]
    assert vis["common_landmark_count"] == 54
    assert "checkerboard inner corners" in vis["landmark_convention"].lower()
    # Synchronization is structurally paired but temporally unverified.
    sync = payload["assessment"]["synchronization"]
    assert sync["basis"] == "synchronized_pair_index"
    assert sync["hardware_timestamps_available"] is False
    assert sync["quality"] == "UNVERIFIED"
    assert sync["skew_ms"] is None
    # Geometry and reconstruction are present and grounded in dataset artifacts.
    geom = payload["geometry"]
    assert geom["left_camera_id"] == "dataset_left"
    assert geom["right_camera_id"] == "dataset_right"
    assert geom["physical_device"] is False
    assert 0.05 < geom["baseline_m"] < 0.12
    epi = payload["assessment"]["epipolar"]
    assert epi["mean_error_px"] is not None and epi["mean_error_px"] < 5.0
    reproj = payload["assessment"]["reconstruction"]
    assert reproj["reproj_mean_px"] is not None and reproj["reproj_mean_px"] < 5.0
    # Green light must be false because sync is unverified.
    assert payload["assessment"]["green_light"]["ready"] is False
    assert any("synchronization" in c for c in payload["assessment"]["green_light"]["conditions"])
    assert payload["guidance"]["physical_action_allowed"] is False
    assert payload["guidance"]["applies_to"] == RESEARCH_DATASET_RIG_ID


@pytest.mark.skipif(not _dataset_ready(), reason="real offline dataset not present")
def test_session_source_switch_is_isolated_and_dataset_never_becomes_physical_ready(tmp_path, monkeypatch):
    cal_root = _install(tmp_path)
    # Physical/default rig intentionally absent.
    monkeypatch.setenv("SAGA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("SAGA_CALIBRATION_DIR", str(cal_root))
    monkeypatch.setenv("SAGA_RESEARCH_DATASET_DIR", str(DATASET_ROOT))
    monkeypatch.setenv("SAGA_CALIBRATION_SOURCE", "physical")
    settings = load_settings()
    settings.sweeper_enabled = False
    app = create_app(settings, console_log=False)
    with TestClient(app) as c:
        sid = c.post("/api/sessions").json()["session_id"]
        # Default physical source reports physical rig, not dataset rig.
        src = c.get(f"/api/sessions/{sid}/calibration/source").json()
        assert src["source"] == "physical"
        assert src["rig_id"] == settings.fusion.spatial.rig_id
        assert src["physical_calibration_used"] is True

        # Switch to research dataset.
        switched = c.post(f"/api/sessions/{sid}/calibration/source", json={"source": "research_dataset"})
        assert switched.status_code == 200
        body = switched.json()
        assert body["source"] == "research_dataset"
        assert body["rig_id"] == RESEARCH_DATASET_RIG_ID
        assert body["physical_calibration_used"] is False
        assert body["physical_device_ready"] is False

        # Assistant payload is dataset replay and explicitly not physical-ready.
        assistant = c.get(f"/api/sessions/{sid}/stereo-assistant?pair=14")
        assert assistant.status_code == 200
        payload = assistant.json()
        assert payload["calibration_source"] == "research_dataset"
        assert payload["physical_device_ready"] is False
        assert payload["assessment"]["green_light"]["ready"] is False
        assert payload["calibration_source_status"]["source"] == "research_dataset"

        # Switching back to physical restores physical source and does not keep dataset readiness.
        back = c.post(f"/api/sessions/{sid}/calibration/source", json={"source": "physical"}).json()
        assert back["source"] == "physical"
        assert back["rig_id"] == settings.fusion.spatial.rig_id
        assert back["physical_calibration_used"] is True


@pytest.mark.skipif(not _dataset_ready(), reason="real offline dataset not present")
def test_dataset_routes_and_binding_guards(tmp_path, monkeypatch):
    cal_root = _install(tmp_path)
    monkeypatch.setenv("SAGA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("SAGA_CALIBRATION_DIR", str(cal_root))
    monkeypatch.setenv("SAGA_RESEARCH_DATASET_DIR", str(DATASET_ROOT))
    settings = load_settings()
    settings.sweeper_enabled = False
    app = create_app(settings, console_log=False)
    with TestClient(app) as c:
        sources = c.get("/api/calibration/sources").json()
        assert "physical" in sources["available_sources"]
        assert "research_dataset" in sources["available_sources"]
        assert sources["sources"]["research_dataset"]["physical_device_readiness_possible"] is False

        ds = c.get("/api/dataset/calibration")
        assert ds.status_code == 200
        ds_body = ds.json()
        assert ds_body["source_kind"] == "research_dataset"
        assert ds_body["synthetic"] is False
        assert ds_body["rig_id"] == RESEARCH_DATASET_RIG_ID
        assert ds_body["physical_device_ready"] is False

        replay = c.get("/api/dataset/stereo-assistant?pair=14")
        assert replay.status_code == 200
        assert replay.json()["physical_device_ready"] is False

        sid = c.post("/api/sessions").json()["session_id"]
        # Register a physical sensor, then refuse dataset camera binding.
        with c.websocket_connect("/ws/sensor") as ws:
            register(ws, sid, client_id="client_aaaaaaaa", requested="sensor_01")
            bad = c.post(f"/api/sessions/{sid}/calibration/bindings",
                         json={"sensor_id": "sensor_01", "camera_id": "dataset_left"})
            assert bad.status_code == 422
            assert "research dataset camera ids" in bad.json()["detail"].lower()

        # In dataset source, binding physical sensor ids to dataset cameras is also refused.
        c.post(f"/api/sessions/{sid}/calibration/source", json={"source": "research_dataset"})
        with c.websocket_connect("/ws/sensor") as ws:
            register(ws, sid, client_id="client_bbbbbbbb", requested="sensor_02")
            bad2 = c.post(f"/api/sessions/{sid}/calibration/bindings",
                          json={"sensor_id": "sensor_02", "camera_id": "dataset_left"})
            assert bad2.status_code == 422
            assert "dataset camera ids" in bad2.json()["detail"].lower()


def test_physical_rig_config_rejects_research_dataset_rig(tmp_path, monkeypatch):
    monkeypatch.setenv("SAGA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("SAGA_CALIBRATION_SOURCE", "physical")
    monkeypatch.setenv("SAGA_RIG_ID", RESEARCH_DATASET_RIG_ID)
    with pytest.raises(Exception):
        load_settings()
