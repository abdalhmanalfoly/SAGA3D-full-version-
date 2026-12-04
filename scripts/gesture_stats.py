#!/usr/bin/env python
"""P3-D1: aggregate gesture tuning evidence from host logs (read-only; no host code changes).

Sources (all optional, discovered under ``--log-dir``):
  * ``host-events.jsonl`` + rotated ``host-events.jsonl.N`` — audit events, including the
    ``GESTURE_EVIDENCE`` records emitted by ``GestureAgent``.
  * ``sessions/<session_id>/*.jsonl`` — per-session fusion/observation logs (status + quality).
  * ``demo/*.jsonl`` when ``--include-demo`` is given (synthetic coordination demos).

The report deliberately separates *observed* values from *configured* defaults.  It never claims
real-hardware tuning: if no evidence exists it says so and (with ``--require-evidence``) exits 2.

Usage:
  .venv\\Scripts\\python scripts\\gesture_stats.py
  .venv\\Scripts\\python scripts\\gesture_stats.py --session sess_ab12cd34 --json
  .venv\\Scripts\\python scripts\\gesture_stats.py --include-demo --require-evidence
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


# --------------------------------------------------------------------------- stats helpers
def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def summarize(values: Iterable[float | int | None]) -> dict[str, Any]:
    vals = [float(v) for v in values if isinstance(v, (int, float)) and math.isfinite(float(v))]
    if not vals:
        return {"count": 0}
    return {
        "count": len(vals),
        "min": round(min(vals), 4),
        "p50": round(statistics.median(vals), 4),
        "mean": round(statistics.fmean(vals), 4),
        "p90": round(_percentile(vals, 0.90), 4),
        "p95": round(_percentile(vals, 0.95), 4),
        "max": round(max(vals), 4),
    }


# --------------------------------------------------------------------------- aggregation
@dataclass
class SessionStats:
    session_id: str
    events: Counter = field(default_factory=Counter)
    transitions: Counter = field(default_factory=Counter)
    transition_reasons: Counter = field(default_factory=Counter)
    evidence: Counter = field(default_factory=Counter)
    rejected: Counter = field(default_factory=Counter)
    fusion_status: Counter = field(default_factory=Counter)
    fusion_frames: int = 0
    fusion_valid: int = 0
    fusion_quality: list[float] = field(default_factory=list)
    confirm_ms: list[float] = field(default_factory=list)
    enter_ratios: list[float] = field(default_factory=list)
    exit_ratios: list[float] = field(default_factory=list)
    reach_enter_m: list[float] = field(default_factory=list)
    reach_exit_m: list[float] = field(default_factory=list)
    held_ms: list[float] = field(default_factory=list)
    cancel_loss_gap_ms: list[float] = field(default_factory=list)
    tracking_loss_gap_ms: list[float] = field(default_factory=list)
    first_ts_ms: float | None = None
    last_ts_ms: float | None = None


def _session(stats: dict[str, SessionStats], sid: str | None) -> SessionStats | None:
    if not sid:
        return None
    return stats.setdefault(sid, SessionStats(sid))


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _touch(st: SessionStats, entry: dict) -> None:
    ts = _num(entry.get("ts_ms"))
    if ts is None:
        return
    st.first_ts_ms = ts if st.first_ts_ms is None else min(st.first_ts_ms, ts)
    st.last_ts_ms = ts if st.last_ts_ms is None else max(st.last_ts_ms, ts)


def absorb(entry: dict, stats: dict[str, SessionStats]) -> None:
    sid = entry.get("session_id")
    st = _session(stats, sid)
    if st is None:
        return
    _touch(st, entry)

    etype = entry.get("event_type")
    if etype == "GESTURE_EVIDENCE":
        kind = str(entry.get("kind") or "UNKNOWN")
        st.evidence[kind] += 1
        if kind == "HOVER_ENTER":
            _add(st.reach_enter_m, entry.get("distance_m"))
        elif kind == "HOVER_EXIT":
            if entry.get("reason") == "OUT_OF_REACH":
                _add(st.reach_exit_m, entry.get("distance_m"))
        elif kind == "GRAB_CONFIRM":
            _add(st.confirm_ms, entry.get("measured_confirm_ms"))
            _add(st.enter_ratios, entry.get("smoothed_ratio"))
        elif kind == "RELEASE":
            _add(st.exit_ratios, entry.get("smoothed_ratio"))
            _add(st.held_ms, entry.get("held_ms"))
        elif kind == "GRAB_REJECTED":
            st.rejected[str(entry.get("reason") or "UNKNOWN")] += 1
        elif kind == "CANCEL":
            st.events[f"cancel:{entry.get('cancel_reason')}"] += 1
            _add(st.cancel_loss_gap_ms, entry.get("loss_gap_ms"))
        elif kind == "TRACKING_LOSS":
            _add(st.tracking_loss_gap_ms, entry.get("loss_gap_ms"))
        return

    if etype == "GESTURE_TRANSITION":
        a, b = entry.get("from_state"), entry.get("to_state")
        if a and b:
            st.transitions[f"{a}->{b}"] += 1
            reason = entry.get("reason")
            if reason:
                st.transition_reasons[f"{b}:{reason}"] += 1
        return

    if etype == "INTERACTION_EVENT":
        actual = entry.get("interaction_event") or entry.get("event")
        if actual:
            st.events[str(actual)] += 1
        return

    # Fusion records (per-session fusion.jsonl) are the only entries with a fusion status.
    status = entry.get("status")
    if status and entry.get("message_type") == "POSE_UPDATE":
        st.fusion_frames += 1
        st.fusion_status[str(status)] += 1
        if entry.get("valid"):
            st.fusion_valid += 1
        q = entry.get("quality") or {}
        _add(st.fusion_quality, q.get("score") if isinstance(q, dict) else None)


def _add(values: list[float], value: Any) -> None:
    num = _num(value)
    if num is not None:
        values.append(num)


# --------------------------------------------------------------------------- file discovery
def discover(log_dir: Path, include_demo: bool, session: str | None) -> list[Path]:
    files: list[Path] = []
    if log_dir.is_file():
        return [log_dir]
    files.extend(sorted(log_dir.glob("host-events.jsonl*")))
    sessions_dir = log_dir / "sessions"
    if sessions_dir.is_dir():
        pattern = f"{session}/*.jsonl" if session else "*/*.jsonl"
        files.extend(sorted(sessions_dir.glob(pattern)))
    if include_demo:
        files.extend(sorted((log_dir / "demo").glob("*.jsonl")))
    return [p for p in files if p.is_file()]


def iter_entries(paths: list[Path], malformed: list[int] | None = None) -> Iterator[dict]:
    for path in paths:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        if malformed is not None:
                            malformed[0] += 1
                        continue
                    if isinstance(entry, dict):
                        yield entry
                    elif malformed is not None:
                        malformed[0] += 1
        except OSError:
            continue


def collect(log_dir: Path, session: str | None, include_demo: bool) -> tuple[dict[str, SessionStats], dict]:
    paths = discover(log_dir, include_demo, session)
    stats: dict[str, SessionStats] = {}
    malformed = [0]
    total = 0
    for entry in iter_entries(paths, malformed):
        total += 1
        sid = entry.get("session_id")
        if session and sid != session:
            continue
        if not sid and entry.get("status"):                 # session file without explicit id: derive from path is lost here
            continue
        absorb(entry, stats)
    return stats, {"files": [str(p) for p in paths], "entries": total, "malformed": malformed[0]}


# --------------------------------------------------------------------------- suggestions
def _cfg_defaults(config_path: Path | None) -> dict[str, Any]:
    try:
        from host.app.gesture.config import load_gesture_config
        return load_gesture_config(config_path).as_dict()
    except Exception:
        return {}


def suggest(st: SessionStats, cfg: dict[str, Any]) -> list[str]:
    out: list[str] = []
    enter = cfg.get("pinch_enter_ratio")
    exit_ = cfg.get("pinch_exit_ratio")
    confirm = cfg.get("confirm_ms")
    reach_enter = cfg.get("reach_enter_m")
    reach_exit = cfg.get("reach_exit_m")

    ent = summarize(st.enter_ratios)
    if ent["count"] and isinstance(enter, (int, float)):
        if ent["p95"] > enter * 0.95:
            out.append(f"pinch enter: confirmed ratios p95={ent['p95']} is close to enter={enter}; "
                       "lower pinch_enter_ratio for more margin.")
        elif ent["p50"] < enter * 0.60:
            out.append(f"pinch enter: confirmed ratios p50={ent['p50']} is well below enter={enter}; "
                       "raising pinch_enter_ratio may reduce false positives.")
    ext = summarize(st.exit_ratios)
    if ext["count"] and isinstance(exit_, (int, float)):
        if ext["p50"] < exit_ * 1.10:
            out.append(f"pinch exit: released ratios p50={ext['p50']} is close to exit={exit_}; "
                       "raise pinch_exit_ratio or expect late releases.")
        elif ext["p50"] > exit_ * 1.40:
            out.append(f"pinch exit: released ratios p50={ext['p50']} is far above exit={exit_}; "
                       "lowering pinch_exit_ratio could release sooner.")
    con = summarize(st.confirm_ms)
    if con["count"] and isinstance(confirm, (int, float)):
        if con["p50"] > confirm * 1.5:
            out.append(f"confirm: measured p50={con['p50']} ms vs configured {confirm} ms; "
                       "the effective window is sample-rate limited.")
    re_ = summarize(st.reach_enter_m)
    if re_["count"] and isinstance(reach_enter, (int, float)):
        if re_["p90"] > reach_enter * 0.90:
            out.append(f"reach enter: hover distances p90={re_['p90']} m is close to reach_enter_m={reach_enter}; "
                       "lower reach_enter_m if hover triggers too far away.")
        elif re_["p90"] < reach_enter * 0.60:
            out.append(f"reach enter: hover distances p90={re_['p90']} m is well inside reach_enter_m={reach_enter}; "
                       "raising reach_enter_m may make hover easier.")
    rx = summarize(st.reach_exit_m)
    if rx["count"] and isinstance(reach_exit, (int, float)):
        if rx["p50"] < reach_exit * 1.10:
            out.append(f"reach exit: exit distances p50={rx['p50']} m is close to reach_exit_m={reach_exit}; "
                       "raise reach_exit_m to avoid flapping.")
    if st.rejected:
        total = sum(st.rejected.values())
        out.append(f"pinch candidates denied: {total} "
                   f"({', '.join(f'{k}={v}' for k, v in sorted(st.rejected.items()))}); "
                   "inspect NOT_ARMED if users pinch before opening the hand in reach.")
    return out


def _session_report(st: SessionStats, cfg: dict[str, Any]) -> dict:
    duration = None if st.first_ts_ms is None or st.last_ts_ms is None else (st.last_ts_ms - st.first_ts_ms) / 1000.0
    return {
        "session_id": st.session_id,
        "duration_s": None if duration is None else round(duration, 1),
        "events": dict(sorted(st.events.items())),
        "transitions": dict(sorted(st.transitions.items())),
        "transition_reasons": dict(sorted(st.transition_reasons.items())),
        "evidence": dict(sorted(st.evidence.items())),
        "grab_rejected": dict(sorted(st.rejected.items())),
        "fusion": {
            "frames": st.fusion_frames,
            "valid": st.fusion_valid,
            "status": dict(sorted(st.fusion_status.items())),
            "quality": summarize(st.fusion_quality),
        },
        "metrics": {
            "confirm_ms": summarize(st.confirm_ms),
            "pinch_enter_ratio": summarize(st.enter_ratios),
            "pinch_exit_ratio": summarize(st.exit_ratios),
            "reach_enter_m": summarize(st.reach_enter_m),
            "reach_exit_m": summarize(st.reach_exit_m),
            "held_ms": summarize(st.held_ms),
            "cancel_loss_gap_ms": summarize(st.cancel_loss_gap_ms),
            "tracking_loss_gap_ms": summarize(st.tracking_loss_gap_ms),
        },
        "suggestions": suggest(st, cfg),
    }


def _print_table(reports: list[dict], meta: dict, cfg: dict[str, Any]) -> None:
    print("Phase 3 gesture tuning statistics (P3-D1)")
    print(f"  log dir      : {meta.get('log_dir')}")
    print(f"  files        : {len(meta.get('files', []))}")
    print(f"  entries read : {meta.get('entries', 0)}")
    evidence_total = sum(sum(r["evidence"].values()) for r in reports)
    if not reports or not evidence_total:
        print("\nNo GESTURE_EVIDENCE records found. Run a real or synthetic gesture session first")
        print("(scripts/run_host.py --session demo1) and repeat with --log-dir <that log dir>.")
        return
    cfg_show = {k: cfg.get(k) for k in ("pinch_enter_ratio", "pinch_exit_ratio", "confirm_ms", "reach_enter_m",
                                        "reach_exit_m", "grab_loss_timeout_ms") if k in cfg}
    print(f"  configured   : {cfg_show}")
    for r in reports:
        print(f"\n== session {r['session_id']}  ({r['duration_s']} s)")
        print(f"  transitions : {r['transitions']}")
        print(f"  events      : {r['events']}")
        print(f"  evidence    : {r['evidence']}")
        print(f"  fusion      : {r['fusion']['status']}  valid={r['fusion']['valid']}/{r['fusion']['frames']}")
        for name, s in r["metrics"].items():
            if s.get("count"):
                print(f"  {name:22s} n={s['count']:<4} p50={s.get('p50')} p90={s.get('p90')} max={s.get('max')}")
        for s in r["suggestions"]:
            print(f"  suggestion  : {s}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Aggregate Phase 3 gesture tuning evidence from JSONL logs.")
    ap.add_argument("--log-dir", type=Path, default=REPO_ROOT / "logs", help="logs directory (or one JSONL file)")
    ap.add_argument("--session", help="only this session id")
    ap.add_argument("--include-demo", action="store_true", help="include logs/demo/*.jsonl (synthetic demos)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--require-evidence", action="store_true", help="exit 2 when no GESTURE_EVIDENCE exists")
    ap.add_argument("--config", type=Path, default=None, help="gesture.yaml to compare against (default: repo config)")
    args = ap.parse_args(argv)

    cfg = _cfg_defaults(args.config)
    stats, meta = collect(args.log_dir, args.session, args.include_demo)
    reports = [_session_report(stats[sid], cfg) for sid in sorted(stats)]
    meta["log_dir"] = str(args.log_dir)
    payload = {"generated_by": "scripts/gesture_stats.py", "config": cfg, "meta": meta, "sessions": reports,
               "evidence_count": sum(sum(r["evidence"].values()) for r in reports)}

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        _print_table(reports, meta, cfg)

    if args.require_evidence and payload["evidence_count"] == 0:
        print("\nERROR: --require-evidence was given but no GESTURE_EVIDENCE records were found.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
