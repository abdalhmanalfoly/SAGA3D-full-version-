"""P3-D2: per-session runtime threshold controls on the world bridge."""
import pytest

from conftest import make_bridge

from saga4_world.bridge import RuntimeConfigError


def test_snapshot_reports_startup_values_and_tunable_contract_split(world_cfg):
    world, session, clock, events = make_bridge(world_cfg)
    snap = world.gesture_config_snapshot()
    assert snap["session_id"] == session.session_id and snap["revision"] == 0
    assert snap["config"]["confirm_ms"] == world.gesture_cfg.confirm_ms
    assert "confirm_ms" in snap["tunable_fields"]
    assert "require_adapter_ack" not in snap["tunable_fields"]
    assert "require_adapter_ack" in snap["contract_fields"]
    assert snap["session_active"] is True


def test_apply_and_reset_hot_swaps_without_restart(world_cfg):
    world, session, clock, events = make_bridge(world_cfg)
    start = world.gesture_cfg
    applied = world.apply_gesture_config({"confirm_ms": 95.0, "reach_enter_m": 0.10}, source="test")
    assert applied["revision"] == 1 and applied["source"] == "test"
    assert world.gesture_cfg.confirm_ms == 95.0 and world.gesture_cfg.reach_enter_m == 0.10
    assert world.gesture.cfg.confirm_ms == 95.0                         # the LIVE agent also changed
    assert world.gesture.config_revision == 1
    # idempotent values do not bump the revision
    again = world.apply_gesture_config({"confirm_ms": 95.0})
    assert again["revision"] == 1
    reset = world.reset_gesture_config()
    assert reset["revision"] == 2 and reset["source"] == "startup"
    assert world.gesture_cfg.as_dict() == start.as_dict()
    assert world.gesture.cfg.as_dict() == start.as_dict()


def test_apply_refuses_contract_unknown_and_invalid_hysteresis(world_cfg):
    world, *_ = make_bridge(world_cfg)
    for bad in ({"require_adapter_ack": False}, {"release_ack_required": True},
                {"ack_timeout_ms": 1.0}, {"not_a_key": 1}, {"pinch_enter_ratio": 0.99}):
        with pytest.raises(ValueError):
            world.apply_gesture_config(bad)
    assert world.gesture_config_revision == 0 and world.gesture.state.value == "IDLE"


def test_apply_refuses_a_stopped_session(world_cfg):
    world, *_ = make_bridge(world_cfg)
    world.on_session_stop("test")
    with pytest.raises(RuntimeConfigError):
        world.apply_gesture_config({"confirm_ms": 80.0})
    assert world.gesture_config_revision == 0


def test_hot_swap_shortens_confirmation_for_the_live_agent(world_cfg):
    world, session, clock, events = make_bridge(world_cfg)
    from conftest import fusion_result, pinch_landmarks
    import types
    world.register_client(types.SimpleNamespace(sequence_number=0, fields={
        "client_id": "godot_cfg",
        "objects": [types.SimpleNamespace(object_id="cube_1", position=(0.0, 0.04, -1.6), grabbable=True)]}), 1000.0)

    def feed(seq, ratio):
        buf = world.session.fusion.engine.sync.buffers["cam_a"]
        buf.append(type(buf[0])(seq, pinch_landmarks(ratio), int(clock.now_ms())))
        world.on_fusion_result(fusion_result(seq=seq, world=(0.0, 0.05, 0.05),
                                             sources=[("cam_a", seq)], ts=clock.now_ms()))
        clock.advance(60)

    for seq in range(1, 4):                                             # open hand -> HOVER + armed
        feed(seq, 0.8)
    assert world.gesture.state.value == "HOVER"
    world.apply_gesture_config({"confirm_ms": 0.0, "min_pinch_samples": 1, "smoothing_window": 1})
    feed(4, 0.15)                                                       # one sample now confirms
    assert world.gesture.state.value == "GRABBED"
