"""Read-only discovery of the Resume Harness interface.

Only documented, read-only commands are executed. Nothing in the harness is
created, modified or deleted, and private files are never opened directly.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .models import InterfaceReport

READ_ONLY_VERBS = ("profile show", "person list", "status", "where", "--help", "brief")


class InterfaceDiscoveryError(RuntimeError):
    pass


def _run(args: list[str], *, cwd: Path, python: str, timeout: int = 20) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", str(Path.home())),
        "LANG": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
    }
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [python, *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def discover_interface(harness_dir: Path, python: str = "python3") -> InterfaceReport:
    harness_dir = Path(harness_dir).expanduser()
    report = InterfaceReport(
        available=False, harness_dir=str(harness_dir), version=None, python=python
    )
    entry = harness_dir / "scripts" / "rh.py"
    if not harness_dir.exists():
        report.error = f"Resume Harness directory not found: {harness_dir}"
        return report
    if not entry.exists():
        report.error = f"rh.py not found at {entry}"
        return report

    try:
        version = _run(["scripts/rh.py", "--version"], cwd=harness_dir, python=python)
        if version.returncode == 0:
            report.version = version.stdout.strip().splitlines()[-1].strip() if version.stdout.strip() else None
        help_proc = _run(["scripts/rh.py", "--help"], cwd=harness_dir, python=python)
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.error = f"could not execute the harness: {exc}"
        return report

    if help_proc.returncode != 0:
        report.error = (help_proc.stderr or help_proc.stdout).strip()[:500]
        return report

    help_text = help_proc.stdout
    commands = [line.split()[0] for line in help_text.splitlines() if line.startswith("    ") and line.strip()]
    report.commands = commands
    report.available = True
    report.capabilities = {
        "profile_readonly_json": "profile" in help_text,
        "person_list": "person" in help_text,
        "job_handoff_cli": "job" in help_text and "app" in help_text,
        "build": "build" in help_text,
        "export": "export" in help_text,
        "read_only_only": True,
    }
    report.notes.append("Integration uses documented read-only CLI commands only.")
    report.notes.append("Resume writing stays inside Resume Harness; CareerPilot sends a job packet.")
    if not report.capabilities.get("profile_readonly_json"):
        report.notes.append("No read-only profile projection found; manual profile fallback required.")

    try:
        person = _run(["scripts/rh.py", "person", "list"], cwd=harness_dir, python=python)
        if person.returncode == 0:
            slugs = []
            for line in person.stdout.splitlines():
                if "|" in line and "profile entries" in line:
                    slugs.append(line.split("|")[0].strip())
            report.person_slug = slugs[0] if len(slugs) == 1 else None
            if len(slugs) > 1:
                report.notes.append(f"Multiple people found ({len(slugs)}); configure a person slug explicitly.")
            if not slugs:
                report.notes.append("No person profile exists yet in Resume Harness.")
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.notes.append(f"person list failed: {exc}")
    return report


def is_read_only_command(args: list[str]) -> bool:
    joined = " ".join(args)
    return any(verb in joined for verb in READ_ONLY_VERBS)


def profile_projection(harness_dir: Path, person: str, python: str = "python3") -> dict:
    """Return the documented read-only profile JSON for a person."""
    harness_dir = Path(harness_dir).expanduser()
    proc = _run(["scripts/rh.py", "profile", "show", person, "--json"], cwd=harness_dir, python=python)
    if proc.returncode != 0:
        raise InterfaceDiscoveryError((proc.stderr or proc.stdout).strip()[:500] or "profile show failed")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise InterfaceDiscoveryError(f"profile output was not JSON: {exc}") from exc
    if not isinstance(data, dict) or "entries" not in data:
        raise InterfaceDiscoveryError("unexpected profile projection format")
    return data
