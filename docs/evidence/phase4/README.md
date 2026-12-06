# Phase 4 evidence pack

This directory is the archive required by `docs/PHASE4_FINAL_ACCEPTANCE_CHECKLIST.md` (A-7.3).

**Status: EMPTY OF RESULTS.** No Phase 4 physical or Godot execution has been performed on the
development machine (Godot 4.3 and the calibrated camera rig are absent). These files describe
exactly what must be captured; they must not be filled in before the run that produces each item.

## Layout

| Directory | Acceptance items | Required artifacts |
|---|---|---|
| `environment/` | A-1.1, A-1.2 | Godot `--version` output; `--check-only` / `check_godot.py --smoke` output |
| `connectivity/` | A-2.1, A-2.2 | Cold-start log; `WORLD_READY` screenshot with transform fingerprint; second-client rejection |
| `transform/` | A-3.1, A-3.2 | Two-reference-point readings table; final `config/world.yaml` diff; fingerprint log line |
| `interaction/` | A-4.1–A-4.5 | Hover/grab/move/release recordings or screenshots ×3; event-log excerpts |
| `recovery/` | A-5.1–A-5.4 | Godot reconnect, camera-loss cancel, host restart, 15-minute soak notes/logs |
| `performance/` | A-6.1, A-6.2 | Latency observations; p50/p95 **only if** P4-D2 was implemented on a working demo |
| `shutdown/` | A-7.1, A-7.2 | Completed 15-step runbook; orderly host/Godot shutdown logs |

## Rules

1. Raw terminal output, logs and screenshots are preferred over prose.
2. Every file names the acceptance ID it supports.
3. Two-reference-point readings must record raw rig `world_xyz_m`, expected Godot, and observed
   Godot, per axis.
4. Never present synthetic loopback timing as physical latency.
5. Do not mark any item complete on unit/synthetic evidence alone.
