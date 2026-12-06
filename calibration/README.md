# calibration/

Calibration artifacts (git-ignored except this file and `example_synthetic/`). Layout:

```
calibration/
  <rig_id>/<camera_id>.json                 CURRENT calibration of a camera inside a rig (what fusion reads)
  <rig_id>/history/                         replaced artifacts (never deleted automatically)
  example_synthetic/default_rig/*.json      SYNTHETIC example (flag synthetic=true; refused unless allowed)
  research_dataset_rig/                     CANONICAL calibration (real public dataset provenance; auto-loaded)
```

The normal live host auto-loads the single canonical rig (`research_dataset_rig`, 640x480). No checkerboard
capture is required for the live workflow. Real calibration images/artifacts describe physical setups (and
may include other people's captures): keep them out of version control.

Notes and provenance: `docs/CANONICAL_CALIBRATION_MIGRATION.md` and `docs/spatial.md`.
Quick check: `.venv/bin/python scripts/calibrate.py inspect`.
