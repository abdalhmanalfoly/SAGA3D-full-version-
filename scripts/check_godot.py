#!/usr/bin/env python
"""Godot 4.3 headless validation harness (Phase 4, P4-D1).

Purpose
-------
Give Phase 4 a *repeatable* Godot-side check instead of a one-off manual command:

  1. locate the Godot editor executable (``--exe``, ``SAGA_GODOT_EXE``, PATH, common install dirs);
  2. report the detected engine version and refuse non-4.3 / Mono (.NET) builds by default;
  3. import the project headlessly (``--import``: parses every resource and script);
  4. parse-check each GDScript individually (``--check-only --script``);
  5. optionally run the scene smoke test (``--smoke`` -> ``godot/tests/scene_smoke.gd``).

It never fakes a result: if Godot is not installed it exits ``2`` and prints the exact
install command. It does not change any runtime behaviour of the host or the Godot project.

Usage
-----
    .venv\\Scripts\\python scripts\\check_godot.py
    .venv\\Scripts\\python scripts\\check_godot.py --smoke
    .venv\\Scripts\\python scripts\\check_godot.py --json

    set SAGA_GODOT_EXE=C:\\Tools\\Godot_v4.3-stable_win64.exe
    .venv\\Scripts\\python scripts\\check_godot.py --smoke

Exit codes
----------
    0  every requested check passed
    1  a check failed (import, script parse, scene smoke, or fatal output)
    2  Godot executable not found
    3  unsupported engine version (not 4.3.x)
    4  Mono/.NET build detected (standard build required)
    5  could not launch Godot / could not determine its version / timed out
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROJECT = REPO_ROOT / "godot"

# The five runtime scripts plus the headless smoke test that make up the Godot side.
GODOT_SCRIPTS = (
    "scripts/world_client.gd",
    "scripts/main.gd",
    "scripts/hand_marker.gd",
    "scripts/grabbable_cube.gd",
    "scripts/status_ui.gd",
)
SMOKE_SCRIPT = "tests/scene_smoke.gd"

REQUIRED_MAJOR = 4
REQUIRED_MINOR = 3
REQUIRED_VERSION_LABEL = f"{REQUIRED_MAJOR}.{REQUIRED_MINOR}"

EXIT_OK = 0
EXIT_CHECK_FAILED = 1
EXIT_GODOT_NOT_FOUND = 2
EXIT_UNSUPPORTED_VERSION = 3
EXIT_MONO_BUILD = 4
EXIT_LAUNCH_ERROR = 5

# Godot prints script failures as "SCRIPT ERROR:" / "Parse Error:"; only these are treated
# as hard failures. Ordinary "ERROR:" lines can be benign (missing optional icon, etc.).
_FATAL_OUTPUT_MARKERS = (
    "Parse Error",
    "SCRIPT ERROR",
    "Failed to load script",
    "Failed to instantiate",
    "Can't open file",
)

_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_EXECUTABLE_NAMES = ("godot", "godot4", "Godot")


@dataclass
class ProcessResult:
    """Result of one external process invocation (kept simple so tests can fake it)."""

    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    launch_error: str | None = None


@dataclass
class CheckResult:
    name: str
    command: list[str]
    returncode: int
    ok: bool
    timed_out: bool = False
    output_tail: str = ""


@dataclass
class HarnessReport:
    godot_exe: str
    project: str
    version: str | None = None
    version_ok: bool = False
    mono: bool = False
    checks: list[CheckResult] = field(default_factory=list)
    ok: bool = False
    exit_code: int = EXIT_OK

    def as_dict(self) -> dict:
        return {
            "godot_exe": self.godot_exe,
            "project": self.project,
            "version": self.version,
            "version_ok": self.version_ok,
            "mono": self.mono,
            "checks": [
                {
                    "name": c.name,
                    "command": c.command,
                    "returncode": c.returncode,
                    "ok": c.ok,
                    "timed_out": c.timed_out,
                    "output_tail": c.output_tail,
                }
                for c in self.checks
            ],
            "ok": self.ok,
            "exit_code": self.exit_code,
        }


# --------------------------------------------------------------------------- locating Godot
def common_godot_candidates(env: Mapping[str, str] | None = None) -> list[Path]:
    """Best-effort standard install locations (never network, never expensive)."""
    env = os.environ if env is None else env
    home = Path(env.get("USERPROFILE") or env.get("HOME") or str(Path.home()))
    candidates: list[Path] = []
    for directory in (
        home / "Downloads",
        home / "Desktop",
        Path(env.get("ProgramFiles", "C:/Program Files")) / "Godot",
        Path(env.get("LOCALAPPDATA", "")) / "Programs" / "Godot",
        Path("C:/Godot"),
        Path("/opt/godot"),
        Path("/usr/local/bin"),
    ):
        if not str(directory):
            continue
        candidates.append(directory)
    files: list[Path] = []
    for directory in candidates:
        if not directory.is_dir():
            continue
        try:
            for pattern in ("Godot_v4.3*.exe", "Godot*.exe", "godot*"):
                files.extend(sorted(directory.glob(pattern)))
        except OSError:
            continue
    return files


def _console_variant(exe: str) -> str:
    """On Windows the GUI binary may not print to a redirected stdout; prefer the console alias."""
    path = Path(exe)
    if path.suffix.lower() != ".exe":
        return exe
    if path.stem.endswith("_console"):
        return exe
    console = path.with_name(path.stem + "_console" + path.suffix)
    return str(console) if console.is_file() else exe


def locate_godot(
    explicit: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> str | None:
    """Resolve the Godot executable: --exe > SAGA_GODOT_EXE > PATH > common dirs."""
    env = os.environ if env is None else env
    requested = explicit or env.get("SAGA_GODOT_EXE")
    if requested:
        return _console_variant(requested) if Path(requested).is_file() else None
    for name in _EXECUTABLE_NAMES:
        found = which(name)
        if found:
            return _console_variant(found)
    for candidate in common_godot_candidates(env):
        if candidate.is_file():
            return _console_variant(str(candidate))
    return None


# --------------------------------------------------------------------------- version
def parse_version(text: str) -> tuple[int, int, int] | None:
    match = _VERSION_RE.search(text or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)


def is_mono_build(text: str) -> bool:
    low = (text or "").lower()
    return "mono" in low or "dotnet" in low or ".net" in low


def classify_version(text: str) -> tuple[str | None, int]:
    """Return (version line, exit code contribution). ``None`` version means undetectable."""
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), None)
    if line is None or parse_version(line) is None:
        return line, EXIT_LAUNCH_ERROR
    major, minor, _ = parse_version(line)  # type: ignore[misc]
    if (major, minor) != (REQUIRED_MAJOR, REQUIRED_MINOR):
        return line, EXIT_UNSUPPORTED_VERSION
    if is_mono_build(line):
        return line, EXIT_MONO_BUILD
    return line, EXIT_OK


# --------------------------------------------------------------------------- process helpers
def _as_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_process(cmd: list[str], timeout: float = 300.0) -> ProcessResult:
    """Run one command; never raise for launch/timeout (the report carries the failure)."""
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        return ProcessResult(completed.returncode, _as_text(completed.stdout), _as_text(completed.stderr))
    except subprocess.TimeoutExpired as exc:
        return ProcessResult(
            EXIT_LAUNCH_ERROR,
            _as_text(exc.stdout),
            _as_text(exc.stderr),
            timed_out=True,
        )
    except OSError as exc:
        return ProcessResult(EXIT_LAUNCH_ERROR, "", str(exc), launch_error=str(exc))


def _tail(text: str, limit: int = 2000) -> str:
    text = text or ""
    return text if len(text) <= limit else text[-limit:]


def _fatal_output(text: str) -> str | None:
    for line in (text or "").splitlines():
        if any(marker in line for marker in _FATAL_OUTPUT_MARKERS):
            return line.strip()
    return None


def build_import_command(exe: str, project: Path) -> list[str]:
    return [exe, "--headless", "--path", str(project), "--import"]


def build_parse_command(exe: str, project: Path, script: str) -> list[str]:
    return [exe, "--headless", "--path", str(project), "--check-only", "--script", str(project / script)]


def build_smoke_command(exe: str, project: Path) -> list[str]:
    return [exe, "--headless", "--path", str(project), "--script", str(project / SMOKE_SCRIPT)]


# --------------------------------------------------------------------------- orchestration
Runner = Callable[[list[str], float], ProcessResult]


def _run_check(
    report: HarnessReport,
    name: str,
    command: list[str],
    *,
    runner: Runner,
    timeout: float,
    printer: Callable[..., None],
) -> bool:
    result = runner(command, timeout)
    combined = "\n".join(part for part in (result.stdout, result.stderr) if part)
    fatal = _fatal_output(combined)
    ok = (
        result.returncode == 0
        and not result.timed_out
        and result.launch_error is None
        and fatal is None
    )
    check = CheckResult(
        name=name,
        command=command,
        returncode=result.returncode,
        ok=ok,
        timed_out=result.timed_out,
        output_tail=_tail(combined),
    )
    report.checks.append(check)
    status = "ok" if ok else "FAIL"
    suffix = ""
    if result.timed_out:
        suffix = " (timed out)"
    elif result.launch_error:
        suffix = f" (launch error: {result.launch_error})"
    elif fatal:
        suffix = f" (fatal output: {fatal})"
    printer(f"[{status}] {name} (exit {result.returncode}){suffix}")
    return ok


def run_checks(
    exe: str,
    project: Path | str = DEFAULT_PROJECT,
    *,
    smoke: bool = False,
    timeout: float = 300.0,
    runner: Runner | None = None,
    allow_mono: bool = False,
    allow_version_mismatch: bool = False,
    printer: Callable[..., None] = print,
) -> HarnessReport:
    """Run the whole harness and return a structured report (no process is started if it cannot run)."""
    runner = run_process if runner is None else runner
    project = Path(project)
    report = HarnessReport(godot_exe=exe, project=str(project))

    version_proc = runner([exe, "--version"], timeout)
    version_text = "\n".join(part for part in (version_proc.stdout, version_proc.stderr) if part)
    version, version_code = classify_version(version_text)
    report.version = version
    report.version_ok = version_code == EXIT_OK
    report.mono = is_mono_build(version_text)

    if version_proc.launch_error or version_proc.timed_out:
        report.exit_code = EXIT_LAUNCH_ERROR
        printer(f"[FAIL] could not run Godot: {version_proc.launch_error or 'timed out'}")
        report.ok = False
        return report
    if version is None:
        report.exit_code = EXIT_LAUNCH_ERROR
        printer("[FAIL] could not determine the Godot version")
        report.ok = False
        return report

    printer(f"[info] Godot executable: {exe}")
    printer(f"[info] Godot version:    {version}")
    if report.mono and not allow_mono:
        report.exit_code = EXIT_MONO_BUILD
        printer("[FAIL] Mono/.NET build detected; this project requires the standard Godot 4.3 build "
                "(re-run with --allow-mono only if you accept the difference)")
        report.ok = False
        return report
    if version_code == EXIT_UNSUPPORTED_VERSION and not allow_version_mismatch:
        report.exit_code = EXIT_UNSUPPORTED_VERSION
        printer(f"[FAIL] unsupported version {version!r}; expected Godot {REQUIRED_VERSION_LABEL}.x")
        report.ok = False
        return report

    if not project.is_dir():
        report.exit_code = EXIT_CHECK_FAILED
        printer(f"[FAIL] Godot project directory not found: {project}")
        report.ok = False
        return report

    all_ok = True
    all_ok &= _run_check(
        report,
        "headless project import",
        build_import_command(exe, project),
        runner=runner,
        timeout=timeout,
        printer=printer,
    )
    for script in GODOT_SCRIPTS:
        all_ok &= _run_check(
            report,
            f"parse {script}",
            build_parse_command(exe, project, script),
            runner=runner,
            timeout=timeout,
            printer=printer,
        )
    if smoke:
        all_ok &= _run_check(
            report,
            f"scene smoke {SMOKE_SCRIPT}",
            build_smoke_command(exe, project),
            runner=runner,
            timeout=timeout,
            printer=printer,
        )

    report.ok = bool(all_ok)
    report.exit_code = EXIT_OK if all_ok else EXIT_CHECK_FAILED
    printer(f"[{'PASS' if all_ok else 'FAIL'}] Godot {REQUIRED_VERSION_LABEL} headless checks "
            f"({'all passed' if all_ok else 'one or more checks failed'})")
    return report


# --------------------------------------------------------------------------- CLI
def _print_install_help(env: Mapping[str, str]) -> None:
    print("Godot executable not found.", file=sys.stderr)
    print("", file=sys.stderr)
    print("Install the STANDARD (non-Mono) Godot 4.3 editor build, then point the harness at it:", file=sys.stderr)
    print("  https://godotengine.org/download/archive/4.3-stable/", file=sys.stderr)
    print("", file=sys.stderr)
    print("  Windows (PowerShell):", file=sys.stderr)
    print("    $env:SAGA_GODOT_EXE = 'C:\\\\Tools\\\\Godot_v4.3-stable_win64.exe'", file=sys.stderr)
    print("  Windows (cmd.exe):", file=sys.stderr)
    print("    set SAGA_GODOT_EXE=C:\\\\Tools\\\\Godot_v4.3-stable_win64.exe", file=sys.stderr)
    print("  Linux/macOS:", file=sys.stderr)
    print("    export SAGA_GODOT_EXE=/path/to/Godot_v4.3-stable_linux.x86_64", file=sys.stderr)
    print("", file=sys.stderr)
    print("Then re-run:", file=sys.stderr)
    print("  .venv\\\\Scripts\\\\python scripts\\\\check_godot.py --smoke", file=sys.stderr)
    if env.get("SAGA_GODOT_EXE"):
        print("", file=sys.stderr)
        print(f"NOTE: SAGA_GODOT_EXE is set to {env['SAGA_GODOT_EXE']!r} but that file does not exist.",
              file=sys.stderr)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Godot 4.3 headless validation harness (Phase 4, P4-D1).")
    parser.add_argument("--exe", default=None, help="path to the Godot editor executable (default: SAGA_GODOT_EXE/PATH)")
    parser.add_argument("--project", default=str(DEFAULT_PROJECT), help="Godot project directory (default: godot/)")
    parser.add_argument("--smoke", action="store_true", help="also run godot/tests/scene_smoke.gd")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report on stdout")
    parser.add_argument("--timeout", type=float, default=300.0, help="per-command timeout in seconds (default: 300)")
    parser.add_argument("--allow-mono", action="store_true", help="do not fail on a Mono/.NET build")
    parser.add_argument("--allow-version-mismatch", action="store_true", help="do not fail on a non-4.3 version")
    args = parser.parse_args(list(argv) if argv is not None else None)

    env = os.environ
    exe = locate_godot(args.exe, env=env)
    if exe is None:
        if args.json:
            print(json.dumps({"godot_exe": None, "ok": False, "exit_code": EXIT_GODOT_NOT_FOUND}, indent=2))
        _print_install_help(env)
        return EXIT_GODOT_NOT_FOUND

    report = run_checks(
        exe,
        Path(args.project),
        smoke=args.smoke,
        timeout=args.timeout,
        allow_mono=args.allow_mono,
        allow_version_mismatch=args.allow_version_mismatch,
        printer=(lambda *a, **k: None) if args.json else print,
    )
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
