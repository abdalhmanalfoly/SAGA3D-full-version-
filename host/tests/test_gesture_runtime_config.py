"""P3-D1/P3-D2: gesture evidence, config hot-swap validation and the tuning-statistics script."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from host.app.coordination.simulation import SimClock
from host.app.gesture.agent import GestureAgent, HandSample, InteractionObject
from host.app.gesture.config import CONTRACT_FIELDS, TUNABLE_FIELDS, GestureCfg, GestureConfigError

SID = "sess_runtime01"
OBJ = InteractionObject("cube_1", (0.0, 0.0, 0.0))
NEAR = (0.05, 0.0, 0.0)
REPO = Path(__file__).resolve().parents[2]


class Rig:
    def __init__(self, **over):
        self.clock = SimClock(10_000)
        self.agent = GestureAgent(SID, GestureCfg(**over).validate(), clock=self.clock)
        self.seq = 0

    def step(self, ratio=0.8, xyz=NEAR, conf=0.9, valid=True, **kw):
        self.seq += 1
        self.clock.advance(60)
        sample = HandSample(SID, self.clock.now_ms() - 10, valid, xyz if valid else None,
                            conf if valid else None, ratio, self.seq, "frame", **kw)
        return self.agent.update(sample, (OBJ,), self.clock.now_ms())


def test_with_overrides_accepts_tuning_but_refuses_contract_unknown_and_invalid_hysteresis():
    cfg = GestureCfg().validate()
    tuned = cfg.with_overrides({"confirm_ms": 90.0, "pinch_enter_ratio": 0.22})
    assert tuned.confirm_ms == 90.0 and tuned.pinch_enter_ratio == 0.22
    assert tuned.pinch_exit_ratio == cfg.pinch_exit_ratio                  # untouched fields survive
    for bad in ({"require_adapter_ack": False}, {"release_ack_required": True}, {"ack_timeout_ms": 10.0},
                {"definitely_not_a_field": 1}, {"pinch_enter_ratio": 0.9}):  # 0.9 > exit 0.45
        with pytest.raises(GestureConfigError):
            cfg.with_overrides(bad)
    assert TUNABLE_FIELDS and CONTRACT_FIELDS and not (TUNABLE_FIELDS & CONTRACT_FIELDS)


def test_agent_reconfigure_is_hot_validated_and_preserves_state():
    r = Rig(pinch_enter_ratio=0.25, pinch_exit_ratio=0.45, confirm_ms=300.0, min_pinch_samples=3)
    r.step(ratio=0.9)
    r.step(ratio=0.9)
    r.step(ratio=0.9)
    assert r.agent.state.value == "HOVER"
    old_revision = r.agent.config_revision
    # A candidate is in progress; reconfiguring must not forget it or reset the public state.
    r.step(ratio=0.20); r.step(ratio=0.20); r.step(ratio=0.20)
    assert r.agent.pinch.state == "CANDIDATE"
    new_cfg = r.agent.cfg.with_overrides({"confirm_ms": 0.0, "min_pinch_samples": 1, "smoothing_window": 1})
    r.agent.reconfigure(new_cfg)
    assert r.agent.state.value == "HOVER" and r.agent.pinch.state == "CANDIDATE"
    assert r.agent.cfg.confirm_ms == 0.0 and r.agent.config_revision == old_revision + 1
    r.step(ratio=0.20)                                                   # confirms on this sample now
    assert r.agent.state.value == "GRABBED"
    assert r.agent.counters.get("evidence:GRAB_CONFIRM") == 1
    applied = r.agent.audit.of_type("GESTURE_CONFIG_APPLIED")
    assert applied and applied[-1]["revision"] == r.agent.config_revision


def test_evidence_records_hover_confirm_release_cancel_and_tracking_loss():
    r = Rig()
    r.step(ratio=0.9); r.step(ratio=0.9); r.step(ratio=0.9)             # HOVER_ENTER evidence
    r.step(ratio=0.1); r.step(ratio=0.1); r.step(ratio=0.1); r.step(ratio=0.1)  # GRAB_CONFIRM
    r.step(ratio=0.9); r.step(ratio=0.9); r.step(ratio=0.9)              # RELEASE
    ev = r.agent.audit.of_type("GESTURE_EVIDENCE")
    kinds = [e["kind"] for e in ev]
    assert "HOVER_ENTER" in kinds and "GRAB_CONFIRM" in kinds and "RELEASE" in kinds
    enter = next(e for e in ev if e["kind"] == "HOVER_ENTER")
    assert enter["distance_m"] == pytest.approx(0.05) and enter["reach_enter_m"] == r.agent.cfg.reach_enter_m
    confirm = next(e for e in ev if e["kind"] == "GRAB_CONFIRM")
    assert confirm["measured_confirm_ms"] >= 0 and confirm["smoothed_ratio"] <= r.agent.cfg.pinch_enter_ratio

    r2 = Rig()                                                           # loss evidence in HOVER
    r2.step(ratio=0.9); r2.step(ratio=0.9); r2.step(ratio=0.9)
    r2.step(ratio=0.9, valid=False); r2.step(ratio=0.9, valid=False); r2.step(ratio=0.9, valid=False)
    ev2 = r2.agent.audit.of_type("GESTURE_EVIDENCE")
    loss = next(e for e in ev2 if e["kind"] == "TRACKING_LOSS")
    assert loss["loss_gap_ms"] > 0 and loss["state"] == "HOVER"

    r3 = Rig()                                                           # cancel evidence (calibration)
    r3.step(ratio=0.9); r3.step(ratio=0.9); r3.step(ratio=0.9)
    r3.agent.on_calibration_invalid(r3.clock.now_ms())
    cancel = next(e for e in r3.agent.audit.of_type("GESTURE_EVIDENCE") if e["kind"] == "CANCEL")
    assert cancel["cancel_reason"] == "CALIBRATION_INVALID" and cancel["prior_state"] == "HOVER"


def test_stats_script_aggregates_evidence_and_suggests(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    rows = [
        {"ts_ms": 1000, "event_type": "GESTURE_TRANSITION", "session_id": SID,
         "from_state": "IDLE", "to_state": "HOVER", "reason": "in_reach"},
        {"ts_ms": 1010, "event_type": "GESTURE_EVIDENCE", "session_id": SID, "kind": "HOVER_ENTER",
         "distance_m": 0.11, "reach_enter_m": 0.12},
        {"ts_ms": 1020, "event_type": "GESTURE_EVIDENCE", "session_id": SID, "kind": "GRAB_CONFIRM",
         "measured_confirm_ms": 180.0, "smoothed_ratio": 0.24, "confirm_ms_setting": 120.0},
        {"ts_ms": 1030, "event_type": "GESTURE_EVIDENCE", "session_id": SID, "kind": "RELEASE",
         "smoothed_ratio": 0.47, "held_ms": 900.0},
        {"ts_ms": 1040, "event_type": "GESTURE_EVIDENCE", "session_id": SID, "kind": "GRAB_REJECTED",
         "reason": "NOT_ARMED"},
        {"ts_ms": 1050, "event_type": "GESTURE_EVIDENCE", "session_id": SID, "kind": "CANCEL",
         "cancel_reason": "TRACKING_LOST_TIMEOUT", "loss_gap_ms": 420.0},
    ]
    (log_dir / "host-events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, str(REPO / "scripts" / "gesture_stats.py"),
                           "--log-dir", str(log_dir), "--json"], capture_output=True, text=True, cwd=REPO,
                          timeout=30)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["evidence_count"] == 5
    s = data["sessions"][0]
    assert s["session_id"] == SID
    assert s["metrics"]["confirm_ms"]["count"] == 1 and s["metrics"]["confirm_ms"]["p50"] == 180.0
    assert s["metrics"]["pinch_enter_ratio"]["p50"] == 0.24
    assert s["metrics"]["pinch_exit_ratio"]["p50"] == 0.47
    assert s["metrics"]["reach_enter_m"]["p50"] == 0.11
    assert s["metrics"]["cancel_loss_gap_ms"]["p50"] == 420.0
    assert s["grab_rejected"] == {"NOT_ARMED": 1}
    assert s["suggestions"]                                              # at least one actionable hint


def test_stats_script_require_evidence_exits_2_without_logs(tmp_path):
    proc = subprocess.run([sys.executable, str(REPO / "scripts" / "gesture_stats.py"),
                           "--log-dir", str(tmp_path), "--require-evidence"], capture_output=True, text=True,
                          cwd=REPO, timeout=30)
    assert proc.returncode == 2
