"""The offline Phase 3 readiness pre-flight must keep passing on the software side."""
import importlib.util
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "phase3_readiness.py"


def load_module():
    spec = importlib.util.spec_from_file_location("phase3_readiness", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_phase3_readiness_is_green_and_json_contract(capsys):
    mod = load_module()
    assert mod.main(["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["software_ready"] is True
    names = {c["check"] for c in payload["checks"]}
    assert any("synthetic tabletop" in n for n in names)
    assert any("tracking-loss" in n for n in names)
