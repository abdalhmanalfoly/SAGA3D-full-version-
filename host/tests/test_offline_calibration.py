"""Offline public-dataset calibration workflow: path/pairing/manifest regression tests + deterministic geometry checks.

The fixture patches the downloader with SYNTHETIC rendered boards: no network, no private images, no real cameras.
"""
from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from host.app.spatial import geometry as G
from host.app.spatial import offline_calibration as O
from host.app.spatial import synthetic as S


def _jpg_bytes(bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 92])
    assert ok
    return buf.tobytes()


@pytest.fixture(scope="module")
def rendered_pairs():
    """13 deterministic 9x6 board images (one pose per pair; identical for left/right - path tests only)."""
    out = {}
    for i in O.INDICES:
        R, t = S.board_poses(len(O.INDICES), seed=7)[i - 1 if i <= 9 else i - 2]
        img = S.render_board(S.pinhole_K(), R, t, noise=0.3, seed=int(i))
        out[i] = (_jpg_bytes(img), _jpg_bytes(img))
    return out


class _Response:
    def __init__(self, payload: bytes):
        self.payload = payload

    def read(self):
        return self.payload


@pytest.fixture
def prepared_dataset(tmp_path, monkeypatch, rendered_pairs):
    root = tmp_path / "data"

    def fake_urlopen(req, timeout=60):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        side = "left" if "/left" in url else "right"
        idx = int(url.split(side)[1].split(".jpg")[0])
        return _Response(rendered_pairs[idx][0 if side == "left" else 1])

    monkeypatch.setattr(O.urllib.request, "urlopen", fake_urlopen)
    m = O.build_manifest(root, download=True)
    assert len(m["pairs"]) == 13, (m["missing"], m["corrupt"])
    return root


# ------------------------------------------------------------------------------ exact regression: relative-vs-absolute paths
def test_prepare_then_validate_finds_all_13_pairs(prepared_dataset, monkeypatch):
    """Reproduces the failure: prepare ok=true but validate reported every image outside the dataset directory."""
    root = prepared_dataset
    m = O.load_manifest(root)
    assert not O.validate_manifest(m), O.validate_manifest(m)
    base = O.dataset_dir(root).resolve()
    for p in m["pairs"]:
        for side in ("left", "right"):
            rec = p[side]
            path = O.dataset_dir(root) / rec["file"]
            assert path.is_file(), path
            assert base in path.resolve().parents, (base, path.resolve())
            assert not str(rec["file"]).startswith(("/", "\\")) and ".." not in rec["file"]
            assert O.sha256_file(path) == rec["sha256"]
            assert (rec["width"], rec["height"]) == tuple(m["image_size"])
    v = O.validate_dataset(root, detect=True)
    assert v["ok"], v["problems"]
    assert v["manifest_ok"]
    assert len(v["detected_pairs"]) == 13

    # The old bug appeared whenever the caller passed a RELATIVE root: a relative base was compared
    # with an absolute path.resolve(). This must now work too.
    monkeypatch.chdir(root)
    rel = O.validate_dataset(".", detect=True)
    assert rel["ok"], rel["problems"]
    assert len(rel["detected_pairs"]) == 13


def test_manifest_paths_cannot_escape_dataset(tmp_path, rendered_pairs):
    d = O.dataset_dir(tmp_path)
    d.mkdir(parents=True)
    img = rendered_pairs[1][0]
    (tmp_path / "outside.jpg").write_bytes(img)
    m = {"schema_version": O.SCHEMA_VERSION, "dataset_id": O.DATASET_ID, "pattern_inner_corners": [9, 6],
         "source": O.SOURCE_URL, "license": O.SOURCE_LICENSE, "image_size": [640, 480],
         "left": None, "ok": True,
         "pairs": [{"name": f"{i:02d}", "left": {"file": "outside.jpg" if i == 1 else "missing.jpg", "sha256": O.sha256_file(tmp_path / "outside.jpg"), "width": 640, "height": 480},
                    "right": {"file": "missing.jpg", "sha256": "x", "width": 640, "height": 480}} for i in O.INDICES]}
    (d / "manifest.json").write_text(json.dumps(m))
    v = O.validate_dataset(tmp_path, detect=False)
    assert not v["ok"]
    assert any("outside dataset directory" in p for p in v["problems"])


def test_missing_image_is_reported_not_silently_skipped(prepared_dataset):
    (O.dataset_dir(prepared_dataset) / "left07.jpg").unlink()
    v = O.validate_dataset(prepared_dataset, detect=True)
    assert not v["ok"]
    assert any("pair 07 left" in p for p in v["problems"])
    assert len(v["detected_pairs"]) == 12


def test_manifest_schema_validation(prepared_dataset):
    m = O.load_manifest(prepared_dataset)
    assert not O.validate_manifest(m)
    del m["license"]
    assert any("license" in e for e in O.validate_manifest(m))
    m = O.load_manifest(prepared_dataset)
    m["pattern_inner_corners"] = [8, 6]
    assert any("pattern" in e for e in O.validate_manifest(m))


def test_existing_files_are_never_overwritten(prepared_dataset, monkeypatch, rendered_pairs):
    path = O.dataset_dir(prepared_dataset) / "left03.jpg"
    before = path.read_bytes()
    path.write_bytes(b"corrupted by user")
    monkeypatch.setattr(O.urllib.request, "urlopen", lambda *a, **k: pytest.fail("downloader must not replace existing files"))
    m = O.build_manifest(prepared_dataset, download=True)
    assert path.read_bytes() == b"corrupted by user"
    assert any("left03.jpg" in c for c in m["corrupt"])


# ------------------------------------------------------------------------------ detection / results / rectification
def test_right_corner_order_alignment_is_deterministic():
    a = np.column_stack([np.arange(54, dtype=float) * 3, np.linspace(0, 400, 54)])
    l = O.T.Sample("left01.jpg", a, S.SIZE)
    r = O.T.Sample("right01.jpg", a[::-1].copy(), S.SIZE)
    aligned, flipped = O.align_right_corners({"01": (l, r)})
    assert flipped == ["01"]
    np.testing.assert_allclose(aligned["01"][1], a)
    _, none = O.align_right_corners({"01": (l, O.T.Sample("right01.jpg", a.copy(), S.SIZE))})
    assert none == []


def test_checkerboard_detection_on_rendered_board():
    R, t = S.board_poses(1, seed=2)[0]
    img = S.render_board(S.pinhole_K(), R, t, size=S.SIZE, noise=0.2, seed=1)
    c = O.T.detect_corners(img, *O.PATTERN)
    assert c is not None and c.shape == (9 * 6, 2)


def test_result_validation_gate_rejects_bad_epipolar_and_accepts_good():
    res = {"dataset_validation": {"ok": True, "manifest_ok": True}, "dataset": {"pairs_detected": 13},
           "monocular": {c: {"intrinsic_rms_px": 0.3} for c in O.CAMERA_IDS},
           "rig": {c: {"extrinsic_rms_px": 0.3} for c in O.CAMERA_IDS},
           "rig_check": {"pairs": {"l+r": {"mean_mm": 1.0}}},
           "stereo_cross_check": {"rotation_vs_rig_deg": 0.1, "baseline_difference_m": 0.001},
           "rectification": {"Pair_01_vs_last": {"01": {"mean_abs_dy_px": 0.2, "max_abs_dy_px": 1.0},
                                                "14": {"mean_abs_dy_px": 0.2, "max_abs_dy_px": 1.0}}},
           "triangulation": {"corners_triangulated": 54, "reproj_mean_px": 0.3, "square_edge_relative_error_mean": 0.01}}
    assert O.validate_results(res)["ok"]
    bad = json.loads(json.dumps(res))
    bad["rectification"]["Pair_01_vs_last"]["14"]["mean_abs_dy_px"] = 3.0
    assert not O.validate_results(bad)["ok"]


def test_rectification_maps_align_rows_for_known_stereo_geometry():
    K = S.pinhole_K()
    zero = np.zeros(5)
    cams = S.rig_cameras(dist=zero, left=(-0.08, 0.0, -1.0), right=(0.08, 0.0, -1.0), look=(0.0, 0.0, 0.0))
    ml, mr = cams["phone_left"], cams["phone_right"]
    R, t = mr.R @ ml.R.T, mr.t - mr.R @ ml.R.T @ ml.t
    _, _, pars = O.rectify_maps(ml.K, zero, mr.K, zero, S.SIZE, R, t)
    obj = O.T.object_points(9, 6, 0.04)
    Xl = (obj @ ml.R.T + ml.t)
    Xr = (obj @ mr.R.T + mr.t)
    def rows(X, Rr, P):
        Xh = np.c_[X @ Rr.T, np.ones(len(X))]
        h = (P @ Xh.T).T
        return h[:, 1] / h[:, 2]
    dy = np.abs(rows(Xl, pars["R1"], pars["P1"]) - rows(Xr, pars["R2"], pars["P2"]))
    assert dy.mean() < 1e-6 and dy.max() < 1e-5


def test_safe_output_paths_refuse_real_calibration_and_dataset(tmp_path):
    repo = tmp_path
    (repo / "calibration").mkdir()
    with pytest.raises(O.OfflineCalibrationError) as e:
        O._safe_output_dir(repo / "calibration" / "sub", repo, repo / "data")
    assert e.value.code == "UNSAFE_OUTPUT"
    with pytest.raises(O.OfflineCalibrationError):
        O._safe_output_dir(O.dataset_dir(repo / "data"), repo, repo / "data")
    assert O._safe_output_dir(repo / "data" / "offline_outputs", repo, repo / "data").is_dir()
