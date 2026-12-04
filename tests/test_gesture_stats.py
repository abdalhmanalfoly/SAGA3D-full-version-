"""P3-D1: the gesture evidence aggregator (scripts/gesture_stats.py) stays honest about its input."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "gesture_stats.py"


def load_module():
    spec = importlib.util.spec_from_file_location("gesture_stats", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                 # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


def write_jsonl(path: Path, rows) -> None:
    lines = [row if isinstance(row, str) else json.dumps(row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_malformed_lines_are_counted_not_silently_ignored(tmp_path):
    gs = load_module()
    write_jsonl(tmp_path / "host-events.jsonl", [
        {"session_id": "sess_a", "event_type": "GESTURE_EVIDENCE", "kind": "HOVER_ENTER",
         "distance_m": 0.4, "ts_ms": 1000},
        "{not json",
        [1, 2, 3],
        "",
        {"session_id": "sess_a", "event_type": "GESTURE_EVIDENCE", "kind": "RELEASE",
         "smoothed_ratio": 0.9, "held_ms": 500, "ts_ms": 1500},
    ])
    stats, meta = gs.collect(tmp_path, None, False)
    assert meta["entries"] == 2
    assert meta["malformed"] == 2
    assert stats["sess_a"].evidence["HOVER_ENTER"] == 1
    assert stats["sess_a"].evidence["RELEASE"] == 1


def test_no_evidence_exits_2_only_with_require_evidence(tmp_path, capsys):
    gs = load_module()
    write_jsonl(tmp_path / "host-events.jsonl", [
        {"session_id": "sess_a", "event_type": "GESTURE_TRANSITION", "from_state": "IDLE",
         "to_state": "HOVER", "reason": "OBJECT_IN_REACH", "ts_ms": 1000},
    ])
    assert gs.main(["--log-dir", str(tmp_path)]) == 0
    assert gs.main(["--log-dir", str(tmp_path), "--require-evidence"]) == 2
    err = capsys.readouterr().err
    assert "no GESTURE_EVIDENCE" in err


def test_evidence_metrics_are_summarised_and_json_is_machine_readable(tmp_path, capsys):
    gs = load_module()
    write_jsonl(tmp_path / "host-events.jsonl", [
        {"session_id": "sess_a", "event_type": "GESTURE_EVIDENCE", "kind": "GRAB_CONFIRM",
         "measured_confirm_ms": 120.0, "smoothed_ratio": 0.20, "ts_ms": 1000},
        {"session_id": "sess_a", "event_type": "GESTURE_EVIDENCE", "kind": "GRAB_CONFIRM",
         "measured_confirm_ms": 140.0, "smoothed_ratio": 0.22, "ts_ms": 1200},
    ])
    assert gs.main(["--log-dir", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    session = payload["sessions"][0]
    assert payload["evidence_count"] == 2
    assert session["metrics"]["confirm_ms"]["count"] == 2
    assert session["metrics"]["confirm_ms"]["p50"] == pytest.approx(130.0)
    assert payload["meta"]["malformed"] == 0
