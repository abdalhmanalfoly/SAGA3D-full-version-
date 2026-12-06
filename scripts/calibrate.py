#!/usr/bin/env python3
"""SAGA 3D calibration CLI (inspection / validation utility).

The host uses ONE official calibration that it loads automatically; this CLI does not create or select
calibration sources. Run with the project venv:  .venv/bin/python scripts/calibrate.py <command> ...

  inspect      are the canonical cameras loaded, valid and mutually compatible?  (exit 0 only if >= 2 usable)
  accuracy     error statistics of a fusion log against a physically measured point
  selftest     run the whole pipeline on synthetic rendered boards and print the measured errors (no hardware)
  example      write a clearly-marked SYNTHETIC example rig into calibration/example_synthetic/
See docs/spatial.md and docs/CANONICAL_CALIBRATION_MIGRATION.md.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from host.app.config import load_settings  # noqa: E402
from host.app.spatial import calibration_tool as T  # noqa: E402
from host.app.spatial.calibration_store import CalibrationLoadError, CalibrationStore, check_rig  # noqa: E402


def _store(a, settings):
    d = Path(a.calibration_dir) if a.calibration_dir else settings.calibration_root
    return CalibrationStore(d, a.rig_id or settings.fusion.spatial.rig_id)


def cmd_inspect(a, settings):
    store = _store(a, settings)
    rep = store.load_all()
    out = check_rig(rep.artifacts, settings.fusion.spatial.allow_synthetic_calibration)
    print(f"Rig '{store.rig_id}' in {store.root}")
    for cid, v in out["cameras"].items():
        flag = "OK " if not v["problems"] else "BAD"
        print(f" [{flag}] {cid}: {v['image']} calib={v['calibration_id']} rig_session={v['rig_calibration_id']} intrinsic_rms={v['intrinsic_rms_px']} extrinsic_rms={v['extrinsic_rms_px']}")
        for p in v["problems"] + v["warnings"]: print("        -", p)
    for name, err in rep.errors.items(): print(f" [ERR] {name}: {err}")
    print(out["summary"])
    return 0 if out["can_triangulate"] and not rep.errors else 1


def cmd_accuracy(a, settings):
    xyz = [float(v) for v in a.truth.split(",")]
    print(json.dumps(T.accuracy_report(a.fusion_log, xyz, a.target), indent=2))


def _selftest_report():
    from host.app.spatial import geometry as G
    from host.app.spatial import synthetic as S
    from host.app.spatial.calibration_store import camera_model
    arts, truth = S.calibrate_synthetic_rig(noise=1.0, seed=0)
    for cid, art in arts.items():
        m, tr = camera_model(art), truth[cid]
        print(f"{cid}: intrinsic RMS {art.quality.intrinsic_rms_px:.3f}px, extrinsic RMS {art.quality.extrinsic_rms_px:.3f}px, "
              f"focal {m.K[0, 0]:.1f} (true {tr.K[0, 0]:.0f}), rotation error {G.rotation_angle_deg(m.R, tr.R):.3f} deg, "
              f"camera-centre error {np.linalg.norm(m.center - tr.center) * 1000:.2f} mm")
    return arts, truth


def cmd_selftest(a, settings):
    from host.app.spatial import synthetic as S
    print("SYNTHETIC self-test (rendered boards; proves the pipeline, NOT physical accuracy)")
    arts, truth = _selftest_report()
    print("\nEnd-to-end triangulation error with the CALIBRATED cameras (300 random points per row; 640x480, f=600 px, ~60 deg rig):")
    print(f"{'pixel noise':>12} {'depth from cams':>16} | {'mean':>8} {'p95':>8} {'max':>8}   (mm)")
    for r in S.accuracy_table(arts, truth):
        print(f"{r['noise_px']:>9.1f} px {r['mean_depth_from_cameras_m']:>13.2f} m | {r['mean_mm']:>8.2f} {r['p95_mm']:>8.2f} {r['max_mm']:>8.2f}")


def cmd_example(a, settings):
    arts, _ = _selftest_report()
    store = CalibrationStore(Path(a.out), settings.fusion.spatial.rig_id)
    for art in arts.values(): print("wrote", store.save_camera(art))
    print("These files are flagged synthetic=true and are REFUSED by fusion unless spatial.allow_synthetic_calibration is set.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect"); p.add_argument("--calibration-dir", default=None); p.add_argument("--rig-id", default=None); p.set_defaults(fn=cmd_inspect)
    p = sub.add_parser("accuracy"); p.add_argument("--fusion-log", required=True); p.add_argument("--truth", required=True, help="x,y,z in metres (world frame)")
    p.add_argument("--target", default="wrist"); p.set_defaults(fn=cmd_accuracy)
    p = sub.add_parser("selftest"); p.set_defaults(fn=cmd_selftest)
    p = sub.add_parser("example"); p.add_argument("--out", default=str(ROOT / "calibration" / "example_synthetic")); p.set_defaults(fn=cmd_example)
    a = ap.parse_args(argv)
    try:
        return a.fn(a, load_settings()) or 0
    except (T.CalibrationError, CalibrationLoadError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
