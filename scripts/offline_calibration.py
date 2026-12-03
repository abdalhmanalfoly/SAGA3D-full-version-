#!/usr/bin/env python3
"""Phase 2 OFFLINE validation on a public checkerboard dataset (no cameras, no real calibration).

  prepare   download/verify the public OpenCV pinhole stereo images + write a manifest (never overwrites)
  validate  validate the dataset manifest, files, pairing, sizes and checkerboard detection
  calibrate run the EXISTING Phase 2 calibration services on the prepared images; write results/artifacts/visuals
  check     independent pass/fail gate on results.json and regenerate the Markdown report
  research-profile install genuine research_dataset_rig artifacts + provenance from this dataset
  dataset-mode     replay the Live Stereo Assistant over REAL detected dataset observations

Examples (from the repo root, using the project venv):
  .venv\\Scripts\\python.exe scripts/offline_calibration.py prepare --root data/offline_calibration
  .venv\\Scripts\\python.exe scripts/offline_calibration.py validate --root data/offline_calibration
  .venv\\Scripts\\python.exe scripts/offline_calibration.py calibrate --root data/offline_calibration --out data/offline_calibration/outputs
  .venv\\Scripts\\python.exe scripts/offline_calibration.py check --out data/offline_calibration/outputs

The images are NOT the operator's cameras and the assumed 25 mm square size is NOT physical ground truth.
Nothing is ever written to the real ``calibration/`` directory.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from host.app.config import CalibrationQualityCfg, load_settings  # noqa: E402
from host.app.spatial import dataset_offline as D  # noqa: E402
from host.app.spatial import offline_calibration as O  # noqa: E402


def _json(obj) -> str:
    return json.dumps(obj, indent=2, default=str)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--root", default=str(ROOT / "data" / "offline_calibration"))
    p.add_argument("--no-download", action="store_true", help="validate existing files only; never fetch")
    p.add_argument("--timeout", type=float, default=60.0)
    p.set_defaults(fn=cmd_prepare)
    p = sub.add_parser("validate")
    p.add_argument("--root", default=str(ROOT / "data" / "offline_calibration"))
    p.add_argument("--no-detect", action="store_true", help="file/hash check only (faster; skips checkerboard detection)")
    p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("calibrate")
    p.add_argument("--root", default=str(ROOT / "data" / "offline_calibration"))
    p.add_argument("--out", default=str(ROOT / "data" / "offline_calibration" / "outputs"))
    p.add_argument("--square-size-m", type=float, default=O.SQUARE_ASSUMED_M,
                   help="TEST-ONLY assumed square size; physical size is NOT documented for this dataset")
    p.set_defaults(fn=cmd_calibrate)
    p = sub.add_parser("check")
    p.add_argument("--out", default=str(ROOT / "data" / "offline_calibration" / "outputs"))
    p.add_argument("--report", default=str(ROOT / "docs" / "SAGA3D_PHASE2_OFFLINE_CALIBRATION_REPORT.md"))
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("research-profile", help="install research_dataset_rig artifacts from the real dataset")
    p.add_argument("--root", default=str(ROOT / "data" / "offline_calibration"))
    p.add_argument("--out", default=str(ROOT / "data" / "offline_calibration" / "outputs"))
    p.add_argument("--calibration-dir", default=str(ROOT / "calibration"))
    p.add_argument("--square-size-m", type=float, default=O.SQUARE_ASSUMED_M,
                   help="TEST-ONLY assumed square size; physical size is NOT documented for this dataset")
    p.set_defaults(fn=cmd_research_profile)
    p = sub.add_parser("dataset-mode", help="replay the Live Stereo Assistant over real dataset observations")
    p.add_argument("--root", default=str(ROOT / "data" / "offline_calibration"))
    p.add_argument("--calibration-dir", default=str(ROOT / "calibration"))
    p.add_argument("--pair", default=None, help="dataset pair index, e.g. 14 (default: profile validation pair)")
    p.add_argument("--config-dir", default=None, help="optional config directory for assistant thresholds")
    p.set_defaults(fn=cmd_dataset_mode)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (O.OfflineCalibrationError, D.DatasetOfflineError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2


def cmd_prepare(a) -> int:
    m = O.build_manifest(a.root, download=not a.no_download, timeout=a.timeout)
    print(_json({"dataset": O.DATASET_ID, "manifest": str(O.dataset_dir(a.root) / "manifest.json"),
                 "pairs": len(m["pairs"]), "missing": m["missing"], "corrupt": m["corrupt"], "ok": m["ok"]}))
    return 0 if m["ok"] else 2


def cmd_validate(a) -> int:
    v = O.validate_dataset(a.root, detect=not a.no_detect)
    print(_json({k: val for k, val in v.items() if k != "pairs"}))
    print(f"pairs: {len(v['detected_pairs'])} detected / {len(v['pairs'])} expected")
    return 0 if v["ok"] else 2


def cmd_calibrate(a) -> int:
    res = O.calibrate_dataset(a.root, a.out, square_m=a.square_size_m, qcfg=CalibrationQualityCfg(), repo_root=ROOT)
    res["commands"] = [
        f".venv\\Scripts\\python.exe scripts/offline_calibration.py prepare --root {a.root}",
        f".venv\\Scripts\\python.exe scripts/offline_calibration.py validate --root {a.root}",
        f".venv\\Scripts\\python.exe scripts/offline_calibration.py calibrate --root {a.root} --out {a.out} --square-size-m {a.square_size_m}",
        f".venv\\Scripts\\python.exe scripts/offline_calibration.py check --out {a.out}",
    ]
    (Path(a.out) / "results.json").write_text(_json(res) + "\n", encoding="utf-8")
    validation = O.validate_results(res)
    O.write_markdown_report(ROOT / "docs" / "SAGA3D_PHASE2_OFFLINE_CALIBRATION_REPORT.md", res, validation)
    print(_json({"results": str(Path(a.out) / "results.json"), "validation": validation,
                 "monocular_rms": {c: m["intrinsic_rms_px"] for c, m in res["monocular"].items()},
                 "rig_rms": {c: m["extrinsic_rms_px"] for c, m in res["rig"].items()},
                 "epipolar": res["rectification"]["Pair_01_vs_last"], "triangulation": res["triangulation"]}))
    return 0 if validation["ok"] else 2


def cmd_check(a) -> int:
    p = Path(a.out) / "results.json"
    if not p.is_file():
        print(f"ERROR missing {p}", file=sys.stderr)
        return 2
    res = json.loads(p.read_text(encoding="utf-8"))
    validation = O.validate_results(res)
    O.write_markdown_report(a.report, res, validation)
    print(_json(validation))
    return 0 if validation["ok"] else 2


def cmd_research_profile(a) -> int:
    profile = O.install_research_profile(a.root, a.calibration_dir, out=a.out, square_m=a.square_size_m,
                                         qcfg=CalibrationQualityCfg(), repo_root=ROOT)
    print(_json({
        "source_kind": profile["source_kind"], "synthetic": profile["synthetic"],
        "rig_id": profile["rig_id"], "profile_path": profile["profile_path"],
        "artifact_paths": profile["artifact_paths"], "camera_ids": sorted(profile["camera_geometry"]),
        "relative_geometry": profile["relative_geometry"],
        "validation_metrics": {k: v for k, v in profile["validation_metrics"].items() if k != "software_gate"},
        "software_gate": profile["validation_metrics"]["software_gate"],
        "missing_inputs": profile["missing_inputs"],
    }))
    return 0


def cmd_dataset_mode(a) -> int:
    settings = load_settings(a.config_dir)
    settings.fusion.spatial.research_dataset_dir = str(a.root)
    settings.fusion.spatial.calibration_dir = str(a.calibration_dir)
    payload = D.run_dataset_assistant(a.root, a.calibration_dir, pair_name=a.pair, settings=settings)
    print(_json({
        "mode": payload["mode"], "calibration_source": payload["calibration_source"],
        "physical_device_ready": payload["physical_device_ready"], "pair": payload["pair"],
        "dataset": payload["dataset"], "calibration_validity": payload["calibration_validity"],
        "geometry": payload["geometry"], "assessment": payload["assessment"],
        "guidance": payload["guidance"], "missing_inputs": payload["missing_inputs"],
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
