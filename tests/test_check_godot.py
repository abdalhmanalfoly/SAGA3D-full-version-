"""P4-D1: the Godot headless harness must be honest and testable without Godot installed.

These tests never start a real Godot process; a fake runner returns canned process results.
The point is to pin the locating rules, version/build classification, command construction,
exit codes and the JSON contract.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_godot.py"
PROJECT = Path(__file__).resolve().parents[1] / "godot"


def load_module():
    spec = importlib.util.spec_from_file_location("check_godot", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeRunner:
    """Return a canned ProcessResult per command substring, recording every invocation."""

    def __init__(self, module, responses):
        self.calls = []
        self.responses = responses
        self.result = module.ProcessResult

    def __call__(self, cmd, timeout):
        self.calls.append((list(cmd), timeout))
        joined = " ".join(cmd[1:])
        for needle, response in self.responses.items():
            if needle in joined:
                return response
        return self.result(0, "", "")


@pytest.fixture()
def cg():
    return load_module()


def ok(module, stdout=""):
    return module.ProcessResult(0, stdout, "")


def fail(module, code=1, stdout="", stderr=""):
    return module.ProcessResult(code, stdout, stderr)


# ---------------------------------------------------------------- version / build
def test_parse_version_accepts_release_and_label(cg):
    assert cg.parse_version("4.3.stable.official.77dcf97d8") == (4, 3, 0)
    assert cg.parse_version("Godot Engine v4.3.1.stable.official") == (4, 3, 1)
    assert cg.parse_version("not a version") is None


def test_classify_version_standard_43_is_ok(cg):
    line, code = cg.classify_version("4.3.stable.official.77dcf97d8\n")
    assert line == "4.3.stable.official.77dcf97d8"
    assert code == cg.EXIT_OK


def test_classify_version_rejects_other_versions(cg):
    _, code = cg.classify_version("4.4.stable.official.123")
    assert code == cg.EXIT_UNSUPPORTED_VERSION


def test_classify_version_detects_mono(cg):
    line, code = cg.classify_version("4.3.stable.mono.official.77dcf97d8")
    assert line.startswith("4.3")
    assert code == cg.EXIT_MONO_BUILD
    assert cg.is_mono_build("4.3.stable.mono.official") is True
    assert cg.is_mono_build("4.3.stable.official") is False


def test_classify_version_undetectable(cg):
    _, code = cg.classify_version("")
    assert code == cg.EXIT_LAUNCH_ERROR


# ---------------------------------------------------------------- locating the executable
def test_locate_prefers_explicit_then_env(cg, tmp_path, monkeypatch):
    monkeypatch.setattr(cg, "common_godot_candidates", lambda env=None: [])
    explicit = tmp_path / "explicit.exe"
    explicit.write_text("", encoding="utf-8")
    env_exe = tmp_path / "env.exe"
    env_exe.write_text("", encoding="utf-8")
    assert cg.locate_godot(str(explicit), env={"SAGA_GODOT_EXE": str(env_exe)}, which=lambda n: None) == str(explicit)
    assert cg.locate_godot(None, env={"SAGA_GODOT_EXE": str(env_exe)}, which=lambda n: None) == str(env_exe)


def test_locate_uses_path_when_no_env(cg, monkeypatch):
    monkeypatch.setattr(cg, "common_godot_candidates", lambda env=None: [])
    assert cg.locate_godot(None, env={}, which=lambda name: "/usr/bin/godot" if name == "godot" else None) == "/usr/bin/godot"


def test_locate_returns_none_when_missing(cg, monkeypatch, tmp_path):
    monkeypatch.setattr(cg, "common_godot_candidates", lambda env=None: [])
    assert cg.locate_godot(str(tmp_path / "nope.exe"), env={}, which=lambda n: None) is None
    assert cg.locate_godot(None, env={}, which=lambda n: None) is None


# ---------------------------------------------------------------- command construction
def test_command_shapes(cg):
    exe = "C:/Tools/Godot.exe"
    assert cg.build_import_command(exe, PROJECT) == [exe, "--headless", "--path", str(PROJECT), "--import"]
    parse = cg.build_parse_command(exe, PROJECT, "scripts/main.gd")
    assert parse[:5] == [exe, "--headless", "--path", str(PROJECT), "--check-only"]
    assert parse[-2:] == ["--script", str(PROJECT / "scripts" / "main.gd")]
    smoke = cg.build_smoke_command(exe, PROJECT)
    assert smoke[-2:] == ["--script", str(PROJECT / "tests" / "scene_smoke.gd")]


# ---------------------------------------------------------------- run_checks orchestration
def test_run_checks_passes_and_covers_import_scripts(cg):
    runner = FakeRunner(cg, {"--version": ok(cg, "4.3.stable.official.77dcf97d8\n")})
    report = cg.run_checks("godot", PROJECT, runner=runner, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_OK
    assert report.ok is True
    assert report.version.startswith("4.3")
    names = [c.name for c in report.checks]
    assert names[0] == "headless project import"
    assert "parse scripts/world_client.gd" in names
    assert len([n for n in names if n.startswith("parse ")]) == len(cg.GODOT_SCRIPTS)
    assert all(c.returncode == 0 for c in report.checks)


def test_run_checks_import_failure_is_exit_1(cg):
    runner = FakeRunner(cg, {
        "--version": ok(cg, "4.3.stable.official.77dcf97d8\n"),
        "--import": fail(cg, 1, stderr="Parse Error: bad token"),
    })
    report = cg.run_checks("godot", PROJECT, runner=runner, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_CHECK_FAILED
    assert report.ok is False
    assert report.checks[0].ok is False


def test_run_checks_parse_failure_is_exit_1(cg):
    runner = FakeRunner(cg, {
        "--version": ok(cg, "4.3.stable.official.77dcf97d8\n"),
        "status_ui.gd": fail(cg, 1, stderr="SCRIPT ERROR: parse"),
    })
    report = cg.run_checks("godot", PROJECT, runner=runner, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_CHECK_FAILED
    assert any(c.name == "parse scripts/status_ui.gd" and not c.ok for c in report.checks)


def test_run_checks_fatal_output_fails_even_with_zero_exit(cg):
    runner = FakeRunner(cg, {
        "--version": ok(cg, "4.3.stable.official.77dcf97d8\n"),
        "--import": ok(cg, "Parse Error: unexpected indentation\n"),
    })
    report = cg.run_checks("godot", PROJECT, runner=runner, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_CHECK_FAILED


def test_run_checks_mono_refused_by_default(cg):
    runner = FakeRunner(cg, {"--version": ok(cg, "4.3.stable.mono.official.77dcf97d8\n")})
    report = cg.run_checks("godot", PROJECT, runner=runner, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_MONO_BUILD
    assert len(runner.calls) == 1, "must not run project checks on a refused build"


def test_run_checks_mono_can_be_allowed(cg):
    runner = FakeRunner(cg, {"--version": ok(cg, "4.3.stable.mono.official.77dcf97d8\n")})
    report = cg.run_checks("godot", PROJECT, runner=runner, allow_mono=True, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_OK


def test_run_checks_wrong_version_refused(cg):
    runner = FakeRunner(cg, {"--version": ok(cg, "4.2.stable.official.1\n")})
    report = cg.run_checks("godot", PROJECT, runner=runner, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_UNSUPPORTED_VERSION


def test_run_checks_launch_error_is_exit_5(cg):
    runner = FakeRunner(cg, {"--version": cg.ProcessResult(cg.EXIT_LAUNCH_ERROR, "", "no such file", launch_error="no such file")})
    report = cg.run_checks("godot", PROJECT, runner=runner, printer=lambda *a, **k: None)
    assert report.exit_code == cg.EXIT_LAUNCH_ERROR


def test_run_checks_smoke_is_opt_in(cg):
    base = {"--version": ok(cg, "4.3.stable.official.77dcf97d8\n")}

    report_without = cg.run_checks("godot", PROJECT, runner=FakeRunner(cg, base), printer=lambda *a, **k: None)
    assert not any(c.name.startswith("scene smoke") for c in report_without.checks)

    runner_with = FakeRunner(cg, dict(base))
    report_with = cg.run_checks("godot", PROJECT, smoke=True, runner=runner_with, printer=lambda *a, **k: None)
    assert any(c.name.startswith("scene smoke") for c in report_with.checks)
    assert any("scene_smoke.gd" in " ".join(c.command) for c in report_with.checks)


# ---------------------------------------------------------------- CLI
def test_main_missing_godot_exits_2(cg, monkeypatch, capsys):
    monkeypatch.setattr(cg, "locate_godot", lambda *a, **k: None)
    assert cg.main([]) == cg.EXIT_GODOT_NOT_FOUND
    err = capsys.readouterr().err
    assert "Godot executable not found" in err
    assert "SAGA_GODOT_EXE" in err


def test_main_json_report_contract(cg, monkeypatch, capsys):
    monkeypatch.setattr(cg, "locate_godot", lambda *a, **k: "godot")
    monkeypatch.setattr(cg, "run_process", lambda cmd, timeout: cg.ProcessResult(0, "4.3.stable.official.1\n", ""))
    assert cg.main(["--json"]) == cg.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert payload["version"].startswith("4.3")
    assert payload["checks"]


def test_main_missing_godot_json(cg, monkeypatch, capsys):
    monkeypatch.setattr(cg, "locate_godot", lambda *a, **k: None)
    assert cg.main(["--json"]) == cg.EXIT_GODOT_NOT_FOUND
    payload = json.loads(capsys.readouterr().out)
    assert payload["exit_code"] == cg.EXIT_GODOT_NOT_FOUND
    assert payload["godot_exe"] is None
