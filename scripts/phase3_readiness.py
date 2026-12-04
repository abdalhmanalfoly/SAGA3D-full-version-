#!/usr/bin/env python
"""Phase 3 readiness pre-flight (offline). Run before the real-camera campaign.

This is NOT a substitute for the human/real-camera validation in
``docs/phase3/OPERATIONAL_VALIDATION_PACK.md``. It proves that the *software* side is ready:

  * gesture config loads and validates; the runtime-tunable / contract split is sane;
  * the world-adapter gesture overrides (ack discipline) are applied;
  * a synthetic tabletop InteractionObject drives the REAL GestureAgent through
    HOVER -> GRAB_REQUEST -> ack -> GRAB_CONFIRMED -> MOVE_TARGET -> RELEASE;
  * event ids deduplicate and a real tracking-loss sequence ends in GRAB_CANCELLED;
  * GESTURE_EVIDENCE records are emitted for the tuning-statistics tool.

Exit code 0 = software ready; 1 = a software precondition failed. Real hardware is still pending.

    .venv\\Scripts\\python scripts\\phase3_readiness.py
    .venv\\Scripts\\python scripts\\phase3_readiness.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "adapter")):
    if p not in sys.path:
        sys.path.insert(0, p)


class _Clock:
    def __init__(self, start: int = 10_000):
        self._now = start

    def now_ms(self) -> int:
        return self._now

    def advance(self, ms: int) -> int:
        self._now += int(ms)
        return self._now


class _Audit:
    """Minimal AuditLog-shaped sink so evidence checks need no host stack."""

    def __init__(self):
        self.entries: list[dict] = []
        self.counters = __import__("collections").Counter()

    def count(self, key: str) -> None:
        self.counters[key] += 1

    def log(self, event_type: str, **fields):
        self.entries.append({"event_type": event_type, **fields})


def _check(results: list[dict], name: str, fn):
    try:
        detail = fn()
        results.append({"check": name, "ok": True, "detail": detail})
    except Exception as exc:                                   # readiness must report, not crash
        results.append({"check": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"})


def _synthetic_tabletop(cfg) -> dict:
    from host.app.gesture.agent import GestureAgent, HandSample, InteractionObject
    from host.app.gesture.events import EventDeduper

    clock, seq = _Clock(), [0]
    audit = _Audit()
    agent = GestureAgent("sess_readiness", cfg, audit=audit, clock=clock)
    obj = [InteractionObject("cube_1", (0.05, 0.0, 0.0))]
    deduper = EventDeduper(1024)
    events: list[str] = []
    duplicates = 0

    def frame(ratio: float, xyz=(0.05, 0.0, 0.0), valid=True):
        clock.advance(60)
        seq[0] += 1
        sample = HandSample("sess_readiness", clock.now_ms() - 10, valid, xyz if valid else None,
                            0.9 if valid else None, ratio, seq[0], "board_frame")
        out = agent.update(sample, obj, clock.now_ms())
        for ev in out.events:
            events.append(ev.event_type.value)
            if not deduper.accept(ev):
                nonlocal duplicates
                duplicates += 1
        return out

    for _ in range(4):
        frame(0.9)
    out = None
    for _ in range(6):
        out = frame(0.1)
        if "GRAB_REQUEST" in [e.event_type.value for e in out.events]:
            break
    request = next((e for e in (out.events if out else []) if e.event_type.value == "GRAB_REQUEST"), None)
    if request is None:
        raise AssertionError("no GRAB_REQUEST from a confirmed pinch over an object in reach")
    ack_out = agent.acknowledge(request.event_id, clock.now_ms(), accepted=True)
    for ev in ack_out.events:
        events.append(ev.event_type.value)
        if not deduper.accept(ev):
            duplicates += 1
    moves = 0
    for i in range(3):
        moves += len(frame(0.1, xyz=(0.05 + 0.01 * i, 0.0, 0.0)).moves)
    for _ in range(3):
        frame(0.9)
    required = ["HOVER_ENTER", "GRAB_REQUEST", "GRAB_CONFIRMED", "RELEASE"]
    missing = [e for e in required if e not in events]
    if missing or moves < 1:
        raise AssertionError(f"missing={missing} move_targets={moves}; events={events}")
    if duplicates:
        raise AssertionError(f"{duplicates} duplicate event ids were not deduplicated")
    evidence = [e for e in audit.entries if e.get("event_type") == "GESTURE_EVIDENCE"]
    kinds = sorted({e.get("kind") for e in evidence})
    if not {"HOVER_ENTER", "GRAB_CONFIRM", "RELEASE"} <= set(kinds):
        raise AssertionError(f"missing evidence kinds: {kinds}")
    return {"events": events, "move_targets": moves, "evidence_kinds": kinds,
            "final_state": agent.state.value}


def _tracking_loss_safety(cfg) -> dict:
    from host.app.gesture.agent import GestureAgent, HandSample, InteractionObject

    clock, seq = _Clock(), [0]
    agent = GestureAgent("sess_loss", cfg, clock=clock)
    obj = [InteractionObject("cube_1", (0.05, 0.0, 0.0))]

    def frame(ratio: float, valid=True):
        clock.advance(60)
        seq[0] += 1
        sample = HandSample("sess_loss", clock.now_ms() - 10, valid, (0.05, 0.0, 0.0) if valid else None,
                            0.9 if valid else None, ratio, seq[0], "board_frame")
        return agent.update(sample, obj, clock.now_ms())

    for _ in range(4):
        frame(0.9)
    for _ in range(6):
        out = frame(0.1)
        req = next((e for e in out.events if e.event_type.value == "GRAB_REQUEST"), None)
        if req is not None:
            agent.acknowledge(req.event_id, clock.now_ms(), accepted=True)
            break
    if agent.state.value != "GRABBED":
        raise AssertionError(f"could not reach GRABBED (state={agent.state.value})")
    events = []
    cancel_event = None
    for _ in range(9):
        for ev in frame(0.1, valid=False).events:
            events.append(ev.event_type.value)
            if ev.event_type.value == "GRAB_CANCELLED":
                cancel_event = ev
    clock.advance(int(cfg.grab_loss_timeout_ms) + 200)
    out = agent.tick(clock.now_ms())
    for ev in out.events:
        events.append(ev.event_type.value)
        if ev.event_type.value == "GRAB_CANCELLED":
            cancel_event = ev
    if cancel_event is None:
        raise AssertionError(f"tracking loss did not end in GRAB_CANCELLED (events={events})")
    if "TRACKING_LOST" not in events:
        raise AssertionError(f"tracking loss was not announced (events={events})")
    if cancel_event.hand_target_xyz_m is not None:
        raise AssertionError("GRAB_CANCELLED replayed a stale position")
    return {"cancel_reason": cancel_event.cancel_reason.value, "final_state": agent.state.value}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Offline Phase 3 software readiness checks.")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    from saga4_world.config import load_world_config
    from saga4_world.p3 import p3

    world_cfg = load_world_config()
    p3f = p3()
    results: list[dict] = []

    def config_check():
        cfg = p3f.load_gesture_config()
        cfg.validate()
        return {"defaults_authoritative": str(p3f.load_gesture_config.__module__)}

    def contract_split_check():
        overlap = set(p3f.CONTRACT_FIELDS) & set(p3f.TUNABLE_FIELDS)
        if overlap:
            raise AssertionError(f"contract/tunable overlap: {sorted(overlap)}")
        required = {"require_adapter_ack", "ack_timeout_ms", "release_ack_required", "release_ack_timeout_ms"}
        if not required <= set(p3f.CONTRACT_FIELDS):
            raise AssertionError(f"missing contract fields: {sorted(required - set(p3f.CONTRACT_FIELDS))}")
        cfg = p3f.load_gesture_config()
        for bad in ({"require_adapter_ack": False}, {"not_a_field": 1}, {"pinch_enter_ratio": 0.99}):
            try:
                cfg.with_overrides(bad)
            except Exception:
                continue
            raise AssertionError(f"with_overrides accepted forbidden override {bad}")
        good = cfg.with_overrides({"confirm_ms": cfg.confirm_ms + 10.0})
        if good.confirm_ms != cfg.confirm_ms + 10.0:
            raise AssertionError("valid override was not applied")
        return {"contract_fields": sorted(p3f.CONTRACT_FIELDS)}

    def protocol_check():
        from host.app.gesture.events import PROTOCOL_VERSION
        if str(world_cfg.world_protocol_version) != str(PROTOCOL_VERSION):
            raise AssertionError(f"world_protocol_version={world_cfg.world_protocol_version!r} "
                                 f"!= PROTOCOL_VERSION={PROTOCOL_VERSION!r}")
        return {"protocol_version": PROTOCOL_VERSION}

    def world_overrides_check():
        cfg = p3f.gesture_cfg_with(world_cfg.gesture_overrides)
        expected = bool(world_cfg.gesture_overrides.get("require_adapter_ack", cfg.require_adapter_ack))
        if cfg.require_adapter_ack != expected:
            raise AssertionError("world ack override was not applied")
        return {"require_adapter_ack": cfg.require_adapter_ack}

    _check(results, "gesture config loads and validates", config_check)
    _check(results, "runtime tunable/contract split is enforced", contract_split_check)
    _check(results, "world protocol version matches Phase 3 events", protocol_check)
    _check(results, "world adapter ack overrides are applied", world_overrides_check)

    ack_cfg = p3f.gesture_cfg_with(world_cfg.gesture_overrides)
    _check(results, "synthetic tabletop FSM (hover/grab/ack/move/release)", lambda: _synthetic_tabletop(ack_cfg))
    _check(results, "synthetic tracking-loss safe cancel", lambda: _tracking_loss_safety(ack_cfg))

    ok = all(r["ok"] for r in results)
    if args.json:
        print(json.dumps({"software_ready": ok, "checks": results}, indent=2, sort_keys=True))
    else:
        print("Phase 3 software readiness pre-flight")
        for r in results:
            print(f"  [{'PASS' if r['ok'] else 'FAIL'}] {r['check']}: {r['detail']}")
        print(f"\nSOFTWARE: {'READY' if ok else 'NOT READY'}")
        print("Real-camera/human validation is still PENDING: docs/phase3/OPERATIONAL_VALIDATION_PACK.md")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
