"""The narrated coordination demo must assert the behaviour it claims, not just print a trace."""
import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo_coordination.py"


def load_demo():
    spec = importlib.util.spec_from_file_location("demo_coordination", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_every_coordination_scenario_meets_its_assertions():
    demo = load_demo()
    failures = []
    for name in demo.S.SCENARIOS:
        h = demo.S.SCENARIOS[name]()
        failures += [f"{name}: {msg}" for msg in demo.check_scenario(name, h)]
    assert not failures, failures


def test_gesture_demo_covers_the_documented_safe_path():
    demo = load_demo()
    failures = demo.check_gesture(demo.gesture_demo())
    assert not failures, failures
