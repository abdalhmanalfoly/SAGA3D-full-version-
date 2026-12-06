"""Offline validation of the Phase 2 calibration pipeline on a PUBLIC checkerboard dataset.

This module does NOT invent a new calibration system: detection, intrinsics, shared-frame extrinsics,
rig cross-check, schema validation and triangulation all call the existing ``calibration_tool`` /
``calibration_store`` / ``geometry`` services used by ``scripts/calibrate.py``. Only dataset I/O,
left/right pairing, stereo cross-check/rectification and the offline report are added here.

Dataset: OpenCV 4.x ``samples/data/left01..14.jpg`` / ``right01..14.jpg`` (no 10), 9x6 inner corners.
The images do NOT document a physical square size. ``SQUARE_ASSUMED_M = 0.025`` is a test-only
assumption inherited from the public reference project; ALL metric scale results are conditional on it.
Output is written under a caller-selected offline directory, NEVER into the operator's ``calibration/``.
"""
from __future__ import annotations

import hashlib
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from ..config import CANONICAL_RIG_ID, CalibrationQualityCfg
from . import calibration_tool as T
from . import geometry as G
from .calibration_schema import CalibrationArtifact
from .calibration_store import CalibrationStore, camera_model

DATASET_ID = "opencv_pinhole_9x6"
SCHEMA_VERSION = "1.0"
SOURCE_URL = "https://raw.githubusercontent.com/opencv/opencv/4.x/samples/data/{side}{index:02d}.jpg"
REFERENCE = "https://github.com/haiha-ux/camera-calibration-report"
SOURCE_LICENSE = "Apache-2.0 (OpenCV samples/data, https://github.com/opencv/opencv/blob/4.x/LICENSE)"
DATASET_NAME = "OpenCV 4.x samples/data stereo checkerboard images (left01..14 / right01..14, no 10)"
INSTITUTION = ("OpenCV project sample-data repository (documented upstream source). No contributing research "
               "institution or laboratory is documented with these image files.")
INDICES = tuple([*range(1, 10), *range(11, 15)])
PATTERN = (9, 6)
SQUARE_ASSUMED_M = 0.025          # ASSUMPTION from the reference project, not documented with the images
RIG_ID = "offline_opencv_pinhole"
CAMERA_IDS = ("offline_left", "offline_right")

# The ONE canonical calibration rig. The historical directory name is kept so the existing (unchanged)
# numerical artifacts and provenance remain valid; there is no second/alternative rig.
RESEARCH_RIG_ID = CANONICAL_RIG_ID
RESEARCH_CAMERA_IDS = ("dataset_left", "dataset_right")
RESEARCH_WORLD_FRAME_ID = "board_frame"
CALIBRATION_METHOD = ("OpenCV calibrateCamera (monocular) + solvePnP IPPE on one static reference board "
                      "for the shared world frame; existing host.app.spatial.calibration_tool services")


class OfflineCalibrationError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


# --------------------------------------------------------------------------------------------- dataset I/O
def dataset_dir(root: Path | str) -> Path:
    return Path(root) / DATASET_ID


def image_pairs(root: Path | str) -> list[tuple[str, Path, Path]]:
    """Expected synchronized pairs: 01..09, 11..14 (index 10 does not exist upstream)."""
    d = dataset_dir(root)
    return [(f"{i:02d}", d / f"left{i:02d}.jpg", d / f"right{i:02d}.jpg") for i in INDICES]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_image(path: Path) -> tuple[tuple[int, int] | None, str | None]:
    try:
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    except cv2.error as exc:
        return None, str(exc).splitlines()[0][:200]
    if img is None:
        return None, "unreadable or not an image"
    return (int(img.shape[1]), int(img.shape[0])), None


def build_manifest(root: Path | str, *, download: bool = True, timeout: float = 60.0) -> dict:
    """Download/verify the public images and write a deterministic manifest. Never overwrites existing files.

    Existing files are verified against the manifest when one is present; a corrupt/mismatched file is reported
    and left untouched (the operator decides what to do). Use a fresh ``--root`` to start over.
    """
    d = dataset_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    old_manifest = {}
    mf_path = d / "manifest.json"
    if mf_path.exists():
        try:
            old = json.loads(mf_path.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                old_manifest = {p["file"]["name"]: p["file"]["sha256"] for p in old.get("pairs", [])
                                for side, p in (("left", p.get("left")), ("right", p.get("right"))) if p}
        except (ValueError, KeyError, TypeError):
            pass
    pairs, missing, corrupt = [], [], []
    for name, lp, rp in image_pairs(root):
        entry: dict = {"name": name}
        for side, path in (("left", lp), ("right", rp)):
            if not path.exists():
                if not download:
                    missing.append(path.name)
                    entry[side] = None
                    continue
                url = SOURCE_URL.format(side=side, index=int(name))
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "SAGA3D-offline-calibration/1.0"})
                    payload = urllib.request.urlopen(req, timeout=timeout).read()
                except Exception as exc:                      # network/DNS/HTTP - caller sees it in the report
                    missing.append(f"{path.name} (download failed: {type(exc).__name__}: {str(exc)[:120]})")
                    entry[side] = None
                    continue
                path.write_bytes(payload)                      # new file only; existing files are never replaced
            size, err = _read_image(path)
            digest = sha256_file(path) if path.exists() else None
            expected = old_manifest.get(path.name)
            if err or (expected and digest != expected):
                corrupt.append(f"{path.name}: {err or 'sha256 changed (file left untouched)'}")
                entry[side] = {"file": path.name, "sha256": digest, "error": err or "sha256 changed"}
                continue
            entry[side] = {"file": path.name, "sha256": digest, "width": size[0], "height": size[1]}
        if entry.get("left") and entry.get("right") and not entry["left"].get("error") and not entry["right"].get("error"):
            pairs.append(entry)
    sizes = {(p["left"]["width"], p["left"]["height"]) for p in pairs if "width" in p["left"]}
    sizes |= {(p["right"]["width"], p["right"]["height"]) for p in pairs if "width" in p["right"]}
    manifest = {
        "schema_version": SCHEMA_VERSION, "dataset_id": DATASET_ID, "pattern_inner_corners": list(PATTERN),
        "source": SOURCE_URL, "reference_project": REFERENCE, "license": SOURCE_LICENSE,
        "square_size_documented": False, "square_size_assumed_m_for_testing": SQUARE_ASSUMED_M,
        "square_size_note": "The images do not state a physical square size. 25 mm is a test-only assumption; baseline and all metric scale are conditional on it.",
        "image_size": sorted(sizes)[0] if len(sizes) == 1 else None, "pairing": "leftNN.jpg + rightNN.jpg (same NN index, 10 absent upstream)",
        "pairs": pairs, "missing": missing, "corrupt": corrupt, "ok": bool(pairs) and not missing and not corrupt,
    }
    mf_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def load_manifest(root: Path | str) -> dict:
    p = dataset_dir(root) / "manifest.json"
    if not p.is_file():
        raise OfflineCalibrationError("MANIFEST_MISSING", f"no manifest at {p} (run the prepare command)")
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise OfflineCalibrationError("MANIFEST_CORRUPT", f"{p}: {exc}") from None
    if not isinstance(m, dict):
        raise OfflineCalibrationError("MANIFEST_CORRUPT", "top-level JSON value must be an object")
    return m


def validate_manifest(m: dict) -> list[str]:
    """Structural validation of a manifest dict; returns a list of problems (empty = valid)."""
    errs = []
    required = ("schema_version", "dataset_id", "pattern_inner_corners", "source", "license", "pairs", "ok")
    for k in required:
        if k not in m:
            errs.append(f"missing field: {k}")
    if m.get("schema_version") != SCHEMA_VERSION:
        errs.append("unsupported schema_version")
    if m.get("dataset_id") != DATASET_ID:
        errs.append("wrong dataset_id")
    if list(m.get("pattern_inner_corners", [])) != list(PATTERN):
        errs.append("pattern must be [9, 6]")
    if not isinstance(m.get("pairs"), list) or len(m["pairs"]) != len(INDICES):
        errs.append(f"expected {len(INDICES)} pairs")
    else:
        names = {p.get("name") for p in m["pairs"]}
        if names != {f"{i:02d}" for i in INDICES}:
            errs.append("pair names do not match the expected indices")
        for p in m["pairs"]:
            for side in ("left", "right"):
                s = p.get(side) or {}
                if not (s.get("file") and s.get("sha256") and s.get("width") and s.get("height")):
                    errs.append(f"pair {p.get('name')} {side}: incomplete file record")
    return errs


def validate_dataset(root: Path | str, *, detect: bool = True) -> dict:
    """Verify manifest, files/hashes, left/right pairing, sizes and (optionally) checkerboard detection."""
    m = load_manifest(root)
    problems = validate_manifest(m)
    pairs = []
    size = m.get("image_size")
    base = dataset_dir(root).resolve()
    for p in m.get("pairs", []):
        rec = {"name": p.get("name"), "left_ok": False, "right_ok": False, "detected": False}
        for side in ("left", "right"):
            s = p.get(side) or {}
            path = base / s.get("file", "")
            if not path.is_file() or base not in path.resolve().parents:
                problems.append(f"pair {p['name']} {side}: file missing or outside dataset directory")
                continue
            actual = sha256_file(path)
            if actual != s.get("sha256"):
                problems.append(f"pair {p['name']} {side}: sha256 mismatch")
                continue
            img_size, err = _read_image(path)
            if err:
                problems.append(f"pair {p['name']} {side}: {err}")
                continue
            if img_size != (s.get("width"), s.get("height")) or (size and img_size != tuple(size)):
                problems.append(f"pair {p['name']} {side}: size {img_size} != manifest {s.get('width')}x{s.get('height')}")
                continue
            rec[f"{side}_ok"] = True
            if detect:
                gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
                c = T.detect_corners(gray, *PATTERN)
                rec[f"{side}_corners"] = None if c is None else c.tolist()
                if c is None:
                    problems.append(f"pair {p['name']} {side}: checkerboard not found")
        rec["detected"] = rec["left_ok"] and rec["right_ok"] and (not detect or (rec.get("left_corners") is not None and rec.get("right_corners") is not None))
        pairs.append(rec)
    detected = [p["name"] for p in pairs if p["detected"]]
    if len(detected) < CalibrationQualityCfg().min_samples:
        problems.append(f"only {len(detected)} fully detected pairs; need >= {CalibrationQualityCfg().min_samples}")
    return {"ok": not problems, "manifest_ok": not validate_manifest(m), "image_size": size,
            "pairs": pairs, "detected_pairs": detected, "missing": list(m.get("missing", [])),
            "corrupt": list(m.get("corrupt", [])), "problems": problems}


def detected_samples(root: Path | str, validation: dict | None = None) -> dict[str, tuple[T.Sample, T.Sample]]:
    """Load detected corners as the existing pipeline's Sample objects; skips pairs with any detection failure."""
    v = validation or validate_dataset(root, detect=True)
    d = dataset_dir(root)
    out = {}
    for rec in v["pairs"]:
        if rec["detected"]:
            l = T.Sample(f"left{rec['name']}.jpg", np.array(rec["left_corners"], float), tuple(v["image_size"]))
            r = T.Sample(f"right{rec['name']}.jpg", np.array(rec["right_corners"], float), tuple(v["image_size"]))
            out[rec["name"]] = (l, r)
    return out


# --------------------------------------------------------------------------------------------- geometry helpers
def rig_to_stereo(left_art, right_art) -> tuple[np.ndarray, np.ndarray]:
    """Relative right<-left rotation/translation derived from the SAGA world->camera rig extrinsics."""
    ml, mr = camera_model(left_art), camera_model(right_art)
    R = mr.R @ ml.R.T
    t = mr.t - R @ ml.t
    return R, t.reshape(3)


def rectify_maps(K1, D1, K2, D2, size, R, t, *, zero_disparity: bool = True):
    flags = cv2.CALIB_ZERO_DISPARITY if zero_disparity else 0
    R1, R2, P1, P2, Q, roi1, roi2 = cv2.stereoRectify(np.asarray(K1, float), np.asarray(D1, float),
                                                      np.asarray(K2, float), np.asarray(D2, float),
                                                      tuple(size), np.asarray(R, float), np.asarray(t, float).reshape(3, 1),
                                                      flags=flags, alpha=0.0)
    m1x, m1y = cv2.initUndistortRectifyMap(np.asarray(K1, float), np.asarray(D1, float), R1, P1, tuple(size), cv2.CV_32FC1)
    m2x, m2y = cv2.initUndistortRectifyMap(np.asarray(K2, float), np.asarray(D2, float), R2, P2, tuple(size), cv2.CV_32FC1)
    return (m1x, m1y), (m2x, m2y), {"R1": R1, "R2": R2, "P1": P1, "P2": P2, "Q": Q, "roi1": list(roi1), "roi2": list(roi2)}


def align_right_corners(samples: dict[str, tuple[T.Sample, T.Sample]]) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], list[str]]:
    """Make left/right corner ORDER correspond (OpenCV's stereo samples detect the two views in opposite order).

    Deterministic rule from the public reference project: reverse the right corners only when that lowers the mean
    row mismatch (the cameras are near-parallel). 9x6 is odd x even, so a 180-degree board rotation is not expected;
    the reversal here is purely a detection-order artifact, recorded explicitly in the results.
    """
    aligned, flipped = {}, []
    for name, (l, r) in samples.items():
        a, b = l.corners, r.corners
        if np.mean(np.abs(a[:, 1] - b[::-1, 1])) < np.mean(np.abs(a[:, 1] - b[:, 1])):
            b = b[::-1].copy()
            flipped.append(name)
        aligned[name] = (a, b)
    return aligned, flipped


def rectify_points(pts: np.ndarray, K, D, R, P) -> np.ndarray:
    """Undistort+rectify already-detected corners into the rectified image pixel coordinates."""
    return cv2.undistortPoints(np.asarray(pts, float).reshape(-1, 1, 2), np.asarray(K, float), np.asarray(D, float),
                               R=np.asarray(R, float), P=np.asarray(P, float)).reshape(-1, 2)


def vertical_epipolar_error_points(a_rect: np.ndarray, b_rect: np.ndarray) -> dict | None:
    """Mean/RMS/p95/max |dy| between matched corners after rectification (None if shapes disagree)."""
    a, b = np.asarray(a_rect, float), np.asarray(b_rect, float)
    if a.ndim != 2 or a.shape != b.shape or not len(a):
        return None
    dy = np.abs(a[:, 1] - b[:, 1])
    dx = np.abs(a[:, 0] - b[:, 0])
    return {"matched_corners": int(len(dy)), "mean_abs_dy_px": float(dy.mean()), "rms_dy_px": float(np.sqrt(np.mean(dy ** 2))),
            "p95_abs_dy_px": float(np.percentile(dy, 95)), "max_abs_dy_px": float(dy.max()), "mean_abs_dx_px": float(dx.mean())}


def _draw_corners(img: np.ndarray, corners: np.ndarray) -> np.ndarray:
    out = img.copy()
    c = np.asarray(corners, float).reshape(-1, 1, 2).astype(np.float32)
    cv2.drawChessboardCorners(out, PATTERN, c, True)
    return out


def _draw_epipolar_lines(left: np.ndarray, right: np.ndarray, ep: dict,
                        left_pts: np.ndarray | None = None, right_pts: np.ndarray | None = None) -> np.ndarray:
    h, w = left.shape[:2]
    out = np.vstack([left.copy(), right.copy()])
    for y in range(0, h, 40):
        cv2.line(out, (0, y), (w - 1, y), (0, 220, 0), 1)
        cv2.line(out, (0, y + h), (w - 1, y + h), (0, 220, 0), 1)
    for pts, offset, color in ((left_pts, 0, (0, 0, 255)), (right_pts, h, (255, 0, 0))):
        if pts is not None:
            for x, y in np.asarray(pts, float):
                cv2.circle(out, (int(round(x)), int(round(y + offset))), 3, color, -1, cv2.LINE_AA)
    if ep:
        cv2.putText(out, f"mean |dy| = {ep['mean_abs_dy_px']:.3f} px, max = {ep['max_abs_dy_px']:.3f} px",
                    (10, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1, cv2.LINE_AA)
    return out


def _safe_output_dir(out: Path | str, repo_root: Path, data_root: Path | str | None = None) -> Path:
    """Refuse output paths inside the operator's real ``calibration/`` or the downloaded dataset images."""
    p = Path(out).resolve()
    forbidden = [repo_root / "calibration"]
    if data_root is not None:
        forbidden.append(dataset_dir(data_root))
    for f in forbidden:
        f = f.resolve()
        if p == f or f in p.parents:
            raise OfflineCalibrationError("UNSAFE_OUTPUT", f"output must not be inside {f} (real calibration / dataset data)")
    p.mkdir(parents=True, exist_ok=True)
    return p


# --------------------------------------------------------------------------------------------- full pipeline
def calibrate_dataset(root: Path | str, out: Path | str, *, square_m: float = SQUARE_ASSUMED_M,
                      qcfg: CalibrationQualityCfg | None = None, repo_root: Path | None = None) -> dict:
    """Run the existing Phase 2 services on the public images; write results/artifacts/visualizations under ``out``."""
    root = Path(root)
    repo_root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]
    out = _safe_output_dir(out, repo_root, root)
    qcfg = qcfg or CalibrationQualityCfg()
    validation = validate_dataset(root, detect=True)
    if not validation["ok"]:
        raise OfflineCalibrationError("DATASET_INVALID", "; ".join(validation["problems"][:6]))
    samples = detected_samples(root, validation)
    aligned, flipped = align_right_corners(samples)
    size = tuple(validation["image_size"])
    notes = (f"PUBLIC OpenCV sample images via {REFERENCE}; square size ASSUMED {square_m} m, NOT documented. "
             "NOT the operator's cameras - do not copy into calibration/ or use for fusion.")
    intr, rejected = {}, {}
    for cid, side in zip(CAMERA_IDS, ("left", "right")):
        idx = 0 if side == "left" else 1
        smp = [pair[idx] for pair in samples.values()]
        a = T.calibrate_intrinsics(smp, size, *PATTERN, square_m, cid, qcfg, synthetic=False, notes=notes[:500])
        intr[cid], rejected[cid] = a, [r.model_dump() for r in a.quality.samples_rejected]

    # Shared world frame = the board pose in the first synchronized pair, via the EXISTING calibrate_rig service.
    # The reference pair uses ALIGNED corner order: both cameras must refer to the same physical board corners.
    ref_name = next(iter(samples))
    lref, rref = aligned[ref_name]
    ref = (T.Sample(f"left{ref_name}.jpg", lref, size), T.Sample(f"right{ref_name}.jpg", rref, size))
    cams_in = {cid: (intr[cid], [sample]) for cid, sample in zip(CAMERA_IDS, ref)}
    arts = T.calibrate_rig(RIG_ID, cams_in, "board_frame", None, qcfg, synthetic=False, notes=notes[:500])
    ml, mr = camera_model(arts[CAMERA_IDS[0]]), camera_model(arts[CAMERA_IDS[1]])
    R_lr, t_lr = rig_to_stereo(arts[CAMERA_IDS[0]], arts[CAMERA_IDS[1]])

    # Stereo cross-check with OpenCV (intrinsics fixed): independent estimate of the same relative pose.
    obj = T.object_points(*PATTERN, square_m).astype(np.float32)
    oP, lP, rP = [], [], []
    for a, b in aligned.values():
        oP.append(obj)
        lP.append(a.astype(np.float32).reshape(-1, 1, 2))
        rP.append(b.astype(np.float32).reshape(-1, 1, 2))
    stereo_rms, K1, D1, K2, D2, Rs, ts, E, F = cv2.stereoCalibrate(
        oP, lP, rP, ml.K, ml.dist, mr.K, mr.dist, size,
        flags=cv2.CALIB_FIX_INTRINSIC,
        criteria=(cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 200, 1e-9))
    stereo = {"rms_px": float(stereo_rms), "rotation_vs_rig_deg": float(G.rotation_angle_deg(R_lr, Rs)),
              "baseline_rig_m": float(np.linalg.norm(t_lr)), "baseline_stereo_m": float(np.linalg.norm(ts)),
              "baseline_difference_m": float(abs(np.linalg.norm(t_lr) - np.linalg.norm(ts))),
              "essential_rank": int(np.linalg.matrix_rank(E)), "fundamental_rank": int(np.linalg.matrix_rank(F))}

    # Rectification + epipolar alignment on the reference pair and a held-out pair.
    (m1x, m1y), (m2x, m2y), rect_params = rectify_maps(ml.K, ml.dist, mr.K, mr.dist, size, R_lr, t_lr)
    viz_dir = out / "visualizations"
    viz_dir.mkdir(exist_ok=True)
    epipolar, pairs_visualized = {}, []
    d = dataset_dir(root)
    for pair_name in (ref_name, list(samples)[-1]):
        li, ri = cv2.imread(str(d / f"left{pair_name}.jpg")), cv2.imread(str(d / f"right{pair_name}.jpg"))
        lrect = cv2.remap(li, m1x, m1y, cv2.INTER_LINEAR)
        rrect = cv2.remap(ri, m2x, m2y, cv2.INTER_LINEAR)
        a, b = aligned[pair_name]
        ar = rectify_points(a, ml.K, ml.dist, rect_params["R1"], rect_params["P1"])
        br = rectify_points(b, mr.K, mr.dist, rect_params["R2"], rect_params["P2"])
        ep = vertical_epipolar_error_points(ar, br)
        epipolar[pair_name] = ep
        p = viz_dir / f"rectified_{pair_name}.png"
        cv2.imwrite(str(p), _draw_epipolar_lines(lrect, rrect, ep, ar, br))
        pairs_visualized.append(str(p.relative_to(out)))
    for side, sample in zip(("left", "right"), ref):
        img = cv2.imread(str(d / f"{side}{ref_name}.jpg"))
        cv2.imwrite(str(viz_dir / f"corners_{side}.png"), _draw_corners(img, sample.corners))

    # Triangulation validation on the held-out pair using the CALIBRATED models (existing geometry service).
    hold = list(samples)[-1]
    pts = np.stack(aligned[hold])
    tri = []
    for i in range(len(obj)):
        r = G.triangulate_dlt([ml, mr], pts[:, i, :])
        if not r.ok:
            continue
        proj = np.stack([G.project(ml, r.point)[0], G.project(mr, r.point)[0]])
        err = np.sqrt(np.mean(np.sum((proj - pts[:, i, :]) ** 2, axis=1)))
        tri.append({"i": i, "xyz_m": r.point.tolist(), "reproj_rms_px": float(err)})
    tri_err = np.array([t["reproj_rms_px"] for t in tri])
    grid = np.array([t["xyz_m"] for t in tri]).reshape(PATTERN[1], PATTERN[0], 3) if len(tri) == len(obj) else None
    edge_errors = []
    if grid is not None:
        for a, b in ((grid[:, :-1], grid[:, 1:]), (grid[:-1], grid[1:])):
            e = np.linalg.norm(b - a, axis=2).reshape(-1)
            edge_errors.extend((e / square_m - 1.0).tolist())
    triangulation = {"pair": hold, "corners_triangulated": len(tri),
                     "reproj_mean_px": float(tri_err.mean()) if len(tri) else None,
                     "reproj_p95_px": float(np.percentile(tri_err, 95)) if len(tri) else None,
                     "reproj_max_px": float(tri_err.max()) if len(tri) else None,
                     "square_edge_relative_error_mean": float(np.mean(np.abs(edge_errors))) if edge_errors else None,
                     "square_edge_relative_error_max": float(np.max(np.abs(edge_errors))) if edge_errors else None,
                     "note": "Metric scale follows the ASSUMED square size; no physical ground truth exists for these images."}

    # Persist artifacts through the existing store (separate directory, never the operator's calibration/).
    store = CalibrationStore(out / "artifacts", RIG_ID)
    paths = [str(store.save_intrinsics(a)) for a in intr.values()] + [str(store.save_camera(a)) for a in arts.values()]
    rig_check = next(iter(arts.values())).quality.rig_check
    results = {
        "schema_version": SCHEMA_VERSION, "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": {"id": DATASET_ID, "source": SOURCE_URL, "reference": REFERENCE, "license": SOURCE_LICENSE,
                    "pattern": list(PATTERN), "image_size": list(size),
                    "square_size_documented": False, "square_size_assumed_m": square_m,
                    "pairs_expected": len(INDICES), "pairs_detected": len(samples), "right_corners_reversed": flipped},
        "commands": [], "output_dir": str(out), "dataset_validation": {k: v for k, v in validation.items() if k != "pairs"},
        "monocular": {cid: {"intrinsic_rms_px": a.quality.intrinsic_rms_px, "samples_used": a.quality.samples_used,
                            "coverage_fraction": a.quality.coverage_fraction, "tilt_spread_deg": a.quality.tilt_spread_deg,
                            "K": a.camera_matrix, "distortion": a.distortion, "rejected": rejected[cid],
                            "warnings": a.validity.warnings} for cid, a in intr.items()},
        "rig": {cid: {"extrinsic_rms_px": a.quality.extrinsic_rms_px, "camera_center_world_m": a.extrinsics.camera_center_world,
                      "warnings": a.validity.warnings, "calibration_id": a.calibration_id} for cid, a in arts.items()},
        "rig_check": rig_check, "stereo_cross_check": stereo,
        "reference_comparison": {
            "source": REFERENCE,
            "baseline_mm_reference_split0": 83.65, "baseline_mm_reference_20_split_mean": 83.64,
            "baseline_mm_this_run_rig": float(np.linalg.norm(t_lr) * 1000.0),
            "baseline_mm_this_run_stereo": float(np.linalg.norm(ts) * 1000.0),
            "rotation_deg_reference_split0": 0.27, "rotation_deg_this_run": stereo["rotation_vs_rig_deg"],
            "stereo_rms_px_reference_split0": 0.290, "stereo_rms_px_this_run": stereo["rms_px"],
            "epipolar_heldout_mean_px_reference_split0": 0.135,
            "epipolar_heldout_mean_px_this_run": (epipolar.get(list(samples)[-1]) or {}).get("mean_abs_dy_px"),
            "note": "Reference figures are from the public project's split 0 / 20-split summary on the SAME images; this run uses all 13 pairs once. Comparison is cross-implementation consistency, NOT physical ground truth (square size assumed 25 mm in both).",
        },
        "rectification": {"method": "cv2.stereoRectify(alpha=0, CALIB_ZERO_DISPARITY) on rig-derived R,t; epipolar measured on rectified detected corners (order-aligned)",
                          "Pair_01_vs_last": epipolar, "visualizations": pairs_visualized,
                          "R1": rect_params["R1"].tolist(), "R2": rect_params["R2"].tolist()},
        "triangulation": triangulation, "artifact_paths": paths,
        "limitations": ["Public images, NOT the operator's phones/cameras: this validates the software, not the user's rig.",
                        "Square size is undocumented; 25 mm is an assumption from the reference project. All metric scale (baseline, XYZ) depends on it.",
                        "Two cameras only; the Phase 2 shared-frame/fusion pipeline supports N cameras and is covered by synthetic tests.",
                        "No hardware sync, no temperature variation, no physical ground-truth point measured."],
    }
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return results


def validate_results(results: dict) -> dict:
    """Independent pass/fail gate on the generated results (no pipeline bypass, explicit thresholds)."""
    checks = []
    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    det = results.get("dataset_validation", {})
    add("dataset", det.get("ok") and results["dataset"]["pairs_detected"] >= CalibrationQualityCfg().min_samples,
        f"{results['dataset'].get('pairs_detected')} detected pairs, manifest_ok={det.get('manifest_ok')}")
    mon = results.get("monocular", {})
    add("monocular_rms", len(mon) == 2 and all(m["intrinsic_rms_px"] <= CalibrationQualityCfg().max_intrinsic_rms_px for m in mon.values()),
        {c: m["intrinsic_rms_px"] for c, m in mon.items()})
    rig = results.get("rig", {})
    add("extrinsic_rms", len(rig) == 2 and all(a["extrinsic_rms_px"] <= CalibrationQualityCfg().max_extrinsic_rms_px for a in rig.values()),
        {c: a["extrinsic_rms_px"] for c, a in rig.items()})
    chk = results.get("rig_check", {}).get("pairs", {})
    add("rig_triangulation_check", bool(chk) and all(v["mean_mm"] < 20.0 for v in chk.values()),
        {k: round(v["mean_mm"], 3) for k, v in chk.items()})
    st = results.get("stereo_cross_check", {})
    add("stereo_agreement", st.get("rotation_vs_rig_deg", 99) < 1.0 and st.get("baseline_difference_m", 99) < 0.01, st)
    ep = [v for v in results.get("rectification", {}).get("Pair_01_vs_last", {}).values() if v]
    add("epipolar_alignment", len(ep) == 2 and all(v["mean_abs_dy_px"] <= 1.0 and v["max_abs_dy_px"] <= 5.0 for v in ep),
        [{"mean": round(v["mean_abs_dy_px"], 3), "max": round(v["max_abs_dy_px"], 3)} for v in ep])
    tri = results.get("triangulation", {})
    add("triangulation", tri.get("corners_triangulated", 0) == PATTERN[0] * PATTERN[1]
        and (tri.get("reproj_mean_px") or 99) <= 2.0
        and (tri.get("square_edge_relative_error_mean") or 99) <= 0.15, tri)
    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "checks": checks,
            "note": ("PASS" if ok else "FAIL") + " validates the software on public images only - NOT the operator's real cameras."}

# --------------------------------------------------------------------------------------------- report
def write_markdown_report(report_path: Path | str, results: dict, validation: dict) -> Path:
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    chk = {c["name"]: c for c in validation.get("checks", [])}
    ds = results["dataset"]
    cmds = results.get("commands", [])
    cmd_block = "\n".join(f"- `{c}`" for c in cmds) or "- (not recorded)"
    lines = [
        "# SAGA 3D — Phase 2 Offline Calibration Validation Report",
        "",
        f"**Generated (UTC):** {results.get('generated_at_utc', 'unknown')}",
        f"**Overall validation:** {'PASS' if validation.get('ok') else 'FAIL'} — software validation on public images only; **NOT real-camera validation**.",
        "",
        "## 1. Dataset",
        "",
        f"- **Source:** <{ds['source']}> (OpenCV 4.x samples/data)",
        f"- **Reference project:** <{ds['reference']}> (MIT code; dataset itself is OpenCV-sourced, Apache-2.0)",
        f"- **License:** {ds['license']}",
        f"- **Structure:** 13 synchronized left/right JPG pairs: indices 01..09, 11..14 (index 10 absent upstream), {ds['image_size'][0]}×{ds['image_size'][1]} px.",
        f"- **Pattern:** {ds['pattern'][0]}×{ds['pattern'][1]} inner corners (checkerboard).",
        f"- **Physical square size documented:** **NO.** The report uses an ASSUMED value of **{ds['square_size_assumed_m']*1000:.1f} mm** (test-only assumption from the reference project). All metric scale (baseline, XYZ, mm) is conditional on that assumption and is **not physical ground truth**.",
        f"- **Detected usable pairs:** {ds['pairs_detected']} / {ds['pairs_expected']}.",
        f"- **Right-corner detection order reversed for stereo correspondence:** {ds.get('right_corners_reversed', [])} (deterministic row-mismatch rule; the two cameras see the board in opposite corner order).",
        "",
        "## 2. Commands executed",
        "",
        cmd_block,
        "",
        "## 3. Actual results",
        "",
        "### Dataset validation",
        f"- ok = {results['dataset_validation']['ok']}; manifest_ok = {results['dataset_validation']['manifest_ok']}; problems = {results['dataset_validation'].get('problems', []) or 'none'}",
        "",
        "### Monocular calibration (existing `calibrate_intrinsics` service)",
        "| camera | RMS (px) | samples used | coverage | tilt spread (deg) | fx, fy | cx, cy | dist k1,k2,p1,p2,k3 |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for cid, m in results["monocular"].items():
        K = m["K"]; d = m["distortion"]
        lines.append(f"| {cid} | {m['intrinsic_rms_px']:.4f} | {m['samples_used']} | {m['coverage_fraction']:.3f} | {m['tilt_spread_deg']:.2f} | {K[0][0]:.2f}, {K[1][1]:.2f} | {K[0][2]:.2f}, {K[1][2]:.2f} | {d[0]:.5f}, {d[1]:.5f}, {d[2]:.5f}, {d[3]:.5f}, {d[4]:.5f} |")
    lines += [
        "",
        "### Shared-frame rig calibration (existing `calibrate_rig` / solvePnP service)",
        "| camera | extrinsic RMS (px) | camera center world (m, assumed scale) | warnings |",
        "|---|---:|---:|---|",
    ]
    for cid, a in results["rig"].items():
        c = a["camera_center_world_m"]
        lines.append(f"| {cid} | {a['extrinsic_rms_px']:.4f} | [{c[0]:.4f}, {c[1]:.4f}, {c[2]:.4f}] | {a['warnings'] or 'none'} |")
    rc = results.get("rig_check", {}).get("pairs", {})
    lines += ["", "### Rig cross-check (existing geometry.triangulate_dlt on reference board)", ""]
    for k, v in rc.items():
        lines.append(f"- **{k}**: mean = {v['mean_mm']:.3f} mm, max = {v['max_mm']:.3f} mm, ray angle = {v['ray_angle_deg']:.2f}° ({v['n_corners']} corners)")
    st = results["stereo_cross_check"]
    lines += [
        "",
        "### Stereo cross-check (OpenCV stereoCalibrate, intrinsics fixed; independent of rig PnP)",
        f"- RMS: **{st['rms_px']:.4f} px**",
        f"- Rotation vs rig-derived R: **{st['rotation_vs_rig_deg']:.4f}°**",
        f"- Baseline (rig-derived, assumed scale): **{st['baseline_rig_m']*1000:.3f} mm**",
        f"- Baseline (stereoCalibrate, assumed scale): **{st['baseline_stereo_m']*1000:.3f} mm** (difference {st['baseline_difference_m']*1000:.3f} mm)",
        f"- Essential/Fundamental rank: {st['essential_rank']} / {st['fundamental_rank']}",
        "",
        "### Comparison with the public reference project (same images, independent implementation)",
    ]
    ref_cmp = results.get("reference_comparison", {})
    if ref_cmp:
        lines += [
            "| quantity | reference split 0 | this run (all pairs) |",
            "|---|---:|---:|",
            f"| baseline (rig-derived, 25 mm assumed) | {ref_cmp['baseline_mm_reference_split0']:.2f} mm | {ref_cmp['baseline_mm_this_run_rig']:.2f} mm |",
            f"| baseline (stereoCalibrate, 25 mm assumed) | {ref_cmp['baseline_mm_reference_split0']:.2f} mm | {ref_cmp['baseline_mm_this_run_stereo']:.2f} mm |",
            f"| inter-camera rotation | {ref_cmp['rotation_deg_reference_split0']:.2f}° | {ref_cmp['rotation_deg_this_run']:.2f}° |",
            f"| stereo RMS | {ref_cmp['stereo_rms_px_reference_split0']:.3f} px | {ref_cmp['stereo_rms_px_this_run']:.3f} px |",
            f"| held-out epipolar mean |dy| | {ref_cmp['epipolar_heldout_mean_px_reference_split0']:.3f} px | {(ref_cmp.get('epipolar_heldout_mean_px_this_run') or float('nan')):.3f} px |",
            f"- Note: {ref_cmp['note']}",
            "",
        ]
    lines += [
        "### Rectification and epipolar alignment",
        f"- Method: {results['rectification']['method']}",
    ]
    for pn, ep in results["rectification"]["Pair_01_vs_last"].items():
        if ep:
            lines.append(f"- Pair {pn}: mean |dy| = **{ep['mean_abs_dy_px']:.4f} px**, RMS dy = {ep['rms_dy_px']:.4f} px, p95 = {ep['p95_abs_dy_px']:.4f} px, max = {ep['max_abs_dy_px']:.4f} px, matched corners = {ep['matched_corners']}")
    for vis in results["rectification"].get("visualizations", []):
        lines.append(f"- Visualization: `{vis}`")
    tri = results["triangulation"]
    lines += [
        "",
        "### Triangulation / 3D reconstruction validation (existing geometry.triangulate_dlt + project)",
        f"- Held-out pair: {tri['pair']}, corners triangulated: {tri['corners_triangulated']}",
        f"- Reprojection RMS: mean = {tri['reproj_mean_px']:.4f} px, p95 = {tri['reproj_p95_px']:.4f} px, max = {tri['reproj_max_px']:.4f} px",
        f"- Square-edge relative error (scale-conditional): mean = {tri['square_edge_relative_error_mean']:.4f}, max = {tri['square_edge_relative_error_max']:.4f}",
        f"- Note: {tri['note']}",
        "",
        "## 4. Validation gate",
        "",
        "| check | ok | detail |",
        "|---|:---:|---|",
    ]
    for c in validation.get("checks", []):
        detail = str(c["detail"]).replace("|", "/").replace("\n", " ")[:180]
        lines.append(f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {detail} |")
    lines += [
        "",
        f"**Overall:** {'PASS' if validation.get('ok') else 'FAIL'}. {validation.get('note','')}",
        "",
        "## 5. Limitations",
        "",
    ]
    for lim in results.get("limitations", []):
        lines.append(f"- {lim}")
    lines += [
        "",
        "## 6. What this proves / does NOT prove",
        "",
        "**Proves (software, public images):** the existing Phase 2 services can detect checkerboards, compute intrinsics, establish a shared rig frame via board PnP, pass the rig cross-check, produce rectified stereo pairs with low vertical epipolar error, and triangulate held-out corners with low reprojection error. The calibration/artifact schema is exercised end-to-end.",
        "",
        "**Does NOT prove:** any physical accuracy for the user's cameras/phones; any metric baseline in the real world (square size unknown); any real camera sync/timing behaviour; any Phase 3 gesture quality; any Godot/Phase 4 runtime. The user's physical calibration (printed board, measured square, mounted cameras) remains mandatory before claiming real-world accuracy.",
        "",
        "## 7. Artifacts",
        "",
    ]
    for p in results.get("artifact_paths", []):
        lines.append(f"- `{p}`")
    lines += ["", f"- `results.json` (machine-readable, same directory)", "", "## 8. Output directory structure (all generated data is Git-ignored)", "", "```text",
              f"{results.get('output_dir', '<out>')}/",
              "  results.json                         # all metrics, commands, limitations",
              "  artifacts/intrinsics/<camera>__640x480.json   # existing IntrinsicsArtifact schema",
              "  artifacts/offline_opencv_pinhole/<camera>.json # existing CalibrationArtifact schema (rig)",
              "  artifacts/offline_opencv_pinhole/history/      # replaced artifacts (store behaviour)",
              "  visualizations/corners_left.png, corners_right.png",
              "  visualizations/rectified_01.png, rectified_14.png   # horizontal guide lines + matched corners",
              "data/offline_calibration/opencv_pinhole_9x6/",
              "  manifest.json  left01..left14.jpg  right01..right14.jpg  (13 pairs, index 10 absent)",
              "```", ""]
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


# --------------------------------------------------------------------------------------------- first-class research profile
def research_provenance(camera_id: str, image_size: tuple[int, int] | list[int]) -> dict:
    """Provenance block stored INSIDE each dataset artifact (never a synthetic/physical claim)."""
    original = "left" if camera_id == RESEARCH_CAMERA_IDS[0] else "right"
    return {
        "source_kind": "research_dataset",
        "dataset_id": DATASET_ID,
        "dataset_name": DATASET_NAME,
        "source_url": SOURCE_URL,
        "reference_project": REFERENCE,
        "license": SOURCE_LICENSE,
        "original_camera_id": original,                 # upstream identifiers are only left/right
        "original_image_prefix": original,
        "image_size": [int(image_size[0]), int(image_size[1])],
        "square_size_documented": False,
        "square_size_assumed_m": SQUARE_ASSUMED_M,
        "synchronization": ("frames paired by identical NN filename index; no per-frame hardware timestamps "
                            "are provided by the dataset"),
        "calibration_method": CALIBRATION_METHOD,
        "notes": ("REAL public research/laboratory sample images, NOT synthetic and NOT the operator's Android "
                  f"phones. Original camera id '{original}' -> SAGA id '{camera_id}'. Metric scale is conditional "
                  f"on the ASSUMED {SQUARE_ASSUMED_M} m square; no physical ground truth is available."),
    }


def install_research_profile(root: Path | str, calibration_root: Path | str, *, out: Path | str | None = None,
                             square_m: float = SQUARE_ASSUMED_M, qcfg: CalibrationQualityCfg | None = None,
                             repo_root: Path | None = None) -> dict:
    """Generate and install genuine ``research_dataset_rig`` artifacts from the real offline dataset.

    The computation reuses the existing calibrate_intrinsics/calibrate_rig services. Only the final
    identity/provenance is changed: camera ids become ``dataset_left``/``dataset_right``, rig becomes the
    canonical ``research_dataset_rig``, and a structured provenance block is attached. Nothing is written
    to the downloaded images.
    """
    if RESEARCH_RIG_ID in ("default_rig", RIG_ID):
        raise OfflineCalibrationError("UNSAFE_RIG", "canonical rig must not collide with intermediate dataset rigs")
    root, calibration_root = Path(root), Path(calibration_root)
    repo_root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]
    out = Path(out) if out is not None else root / "outputs"
    if calibration_root.resolve() == dataset_dir(root).resolve() or dataset_dir(root).resolve() in calibration_root.resolve().parents:
        raise OfflineCalibrationError("UNSAFE_OUTPUT", "calibration root must not be inside the dataset images")
    validation = validate_dataset(root, detect=True)
    if not validation["ok"]:
        raise OfflineCalibrationError("DATASET_INVALID", "; ".join(validation["problems"][:6]))
    results = calibrate_dataset(root, out, square_m=square_m, qcfg=qcfg, repo_root=repo_root)

    src = CalibrationStore(Path(out) / "artifacts", RIG_ID)
    dst = CalibrationStore(calibration_root, RESEARCH_RIG_ID)
    size = tuple(validation["image_size"])
    paths: list[str] = []
    artifacts: list[CalibrationArtifact] = []
    for old, new in zip(CAMERA_IDS, RESEARCH_CAMERA_IDS):
        art = src.load_camera(old)
        stamp = art.calibration_id.rsplit("-", 1)[-1]
        data = art.model_dump()
        data.update({
            "camera_id": new,
            "rig_id": RESEARCH_RIG_ID,
            "calibration_id": f"{new}-research-{stamp}",
            "rig_calibration_id": f"research_{art.rig_calibration_id}",
            "synthetic": False,
            "notes": f"REAL research dataset calibration ({DATASET_ID}); NOT synthetic, NOT a physical phone.",
            "provenance": research_provenance(new, size),
        })
        dataset_art = CalibrationArtifact.model_validate(data)
        if dataset_art.world_frame_id != RESEARCH_WORLD_FRAME_ID:
            raise OfflineCalibrationError("BAD_WORLD_FRAME", "unexpected world frame in dataset calibration")
        paths.append(str(dst.save_camera(dataset_art)))
        artifacts.append(dataset_art)

    R_lr, t_lr = rig_to_stereo(*artifacts)
    profile = {
        "schema_version": SCHEMA_VERSION,
        "rig_id": RESEARCH_RIG_ID,
        "source_kind": "research_dataset",
        "synthetic": False,
        "dataset": results["dataset"],
        "provenance": {cid: a.provenance.model_dump() for cid, a in zip(RESEARCH_CAMERA_IDS, artifacts)},
        "world_frame_id": RESEARCH_WORLD_FRAME_ID,
        "unit": "m",
        "convention": "world_to_camera: X_cam = R @ X_world + t",
        "calibration_method": CALIBRATION_METHOD,
        "validation_metrics": {
            "monocular": {cid: {"intrinsic_rms_px": m["intrinsic_rms_px"], "samples_used": m["samples_used"],
                                "coverage_fraction": m["coverage_fraction"], "tilt_spread_deg": m["tilt_spread_deg"]}
                          for cid, m in results["monocular"].items()},
            "rig": {cid: {"extrinsic_rms_px": m["extrinsic_rms_px"], "camera_center_world_m": m["camera_center_world_m"]}
                    for cid, m in results["rig"].items()},
            "rig_check": results.get("rig_check"), "stereo_cross_check": results.get("stereo_cross_check"),
            "rectification": results.get("rectification", {}).get("Pair_01_vs_last"),
            "triangulation": results.get("triangulation"),
            "software_gate": validate_results(results),
        },
        "camera_geometry": {
            cid: {"camera_matrix": a.camera_matrix, "distortion": a.distortion,
                  "rotation": a.extrinsics.rotation, "translation": a.extrinsics.translation,
                  "projection_matrix": a.projection_matrix,
                  "image_size": [a.image_width, a.image_height],
                  "calibration_id": a.calibration_id, "rig_calibration_id": a.rig_calibration_id}
            for cid, a in zip(RESEARCH_CAMERA_IDS, artifacts)
        },
        "relative_geometry": {
            "rotation": R_lr.tolist(), "translation_m": t_lr.tolist(),
            "baseline_m": float(np.linalg.norm(t_lr)),
            "note": ("Scale follows the ASSUMED square size; it is NOT a physical ground-truth baseline."),
        },
        "missing_inputs": [
            "documented physical square size (25 mm is an assumption)",
            "per-frame hardware timestamps (pairs are matched by filename index only)",
            "operator hand landmarks (the images contain checkerboard corners only)",
            "physical ground-truth point for absolute accuracy validation",
        ],
        "artifact_paths": paths,
    }
    sidecar = dst.rig_dir / "provenance" / "dataset_profile.json"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    return {**profile, "profile_path": str(sidecar), "results_path": str(Path(out) / "results.json")}

