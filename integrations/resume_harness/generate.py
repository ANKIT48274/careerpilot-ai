"""Headless Resume Harness setup and document generation.

CareerPilot never writes resume text. This module only drives the documented
``rh.py`` commands that the harness already exposes:

``company find/create``  create the company record
``job find/create``      attach the job description packet
``app find/create``      create the application folder
``app settings``         store the operator's saved start-menu answers
``truth`` / ``lint`` / ``build`` / ``check`` / ``export``
                         validate and render the documents that the harness
                         already authored

Resume *authoring* (``app save resume-md``) is a human/agent workflow inside the
harness and is deliberately not automated here. When no resume text exists yet,
``generate`` stops and says so instead of inventing content.

Every command runs as a subprocess with a fixed argument vector; nothing is
written into the harness by CareerPilot itself.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from careerpilot.db import now_iso
from careerpilot.textutil import sanitize_text

from .handoff import build_packet, create_handoff, packet_markdown

START_MENU = {
    "region": "india",
    "pages": 1,
    "paper": "a4",
    "photo": "off",
    "cover_letter": "off",
    "apply_routes": "on",
    "cv": "off",
}

PATH_PATTERNS: dict[str, re.Pattern[str]] = {
    "pdf": re.compile(r"^PDF:\s+(.+?)\s*$", re.M),
    "docx": re.compile(r"^Word file \(DOCX\):\s+(.+?)\s*$", re.M),
    "zip": re.compile(r"^Overleaf upload zip:\s+(.+?)\s*$", re.M),
    "tex": re.compile(r"^LaTeX:\s+(.+?)\s*$", re.M),
    "cover_letter_pdf": re.compile(r"^Cover letter PDF:\s+(.+?)\s+\(\d+ page", re.M),
    "cv_pdf": re.compile(r"^CV PDF:\s+(.+?)\s+\(\d+ page", re.M),
    "export_folder": re.compile(r"^Exported \d+ file\(s\) to:\s+(.+?)\s*$", re.M),
}


class HarnessError(RuntimeError):
    """Raised when a documented harness command fails or is ambiguous."""


class HarnessDecisionRequired(HarnessError):
    """Raised when only the candidate can make the choice the harness asks for."""


@dataclass(frozen=True)
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def message(self) -> str:
        return (self.stderr or self.stdout or "").strip()[-600:]


@dataclass
class HarnessRunner:
    """Run ``rh.py`` with a fixed argv. Replaceable in tests."""

    harness_dir: Path
    python: str = "python3"
    timeout: int = 900

    def run(self, args: Iterable[str]) -> CommandResult:
        argv = [self.python, "scripts/rh.py", *[str(a) for a in args]]
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", str(Path.home())),
            "LANG": "C.UTF-8",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }
        try:
            proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
                argv, cwd=str(self.harness_dir), capture_output=True, text=True,
                timeout=self.timeout, env=env, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CommandResult(list(argv), 127, "", f"{type(exc).__name__}: {exc}")
        return CommandResult(list(argv), proc.returncode, proc.stdout, proc.stderr)


def _first_created(result: CommandResult, pattern: str) -> str | None:
    match = re.search(pattern, result.stdout or "", re.M)
    return match.group(1).strip() if match else None


def _matches(result: CommandResult, pattern: str) -> list[str]:
    return [m.strip() for m in re.findall(pattern, result.stdout or "", re.M)]


def _record(steps: list[dict[str, Any]], label: str, result: CommandResult,
            *, max_chars: int = 800) -> CommandResult:
    steps.append({
        "step": label,
        "argv": result.argv,
        "ok": result.ok,
        "returncode": result.returncode,
        "stdout": (result.stdout or "")[-max_chars:],
        "stderr": (result.stderr or "")[-max_chars:],
    })
    return result


def _require(result: CommandResult, label: str) -> CommandResult:
    if not result.ok:
        raise HarnessError(f"rh.py {label} failed (exit {result.returncode}): {result.message}")
    return result


def _pick_company(result: CommandResult, wanted: str) -> str | None:
    found = _matches(result, r"^MATCH:\s+(\S+)")
    if not found:
        return None
    if len(found) == 1:
        return found[0]
    exact = [slug for slug in found if slug == re.sub(r"[^a-z0-9]+", "-", wanted.lower()).strip("-")]
    if exact:
        return exact[0]
    raise HarnessDecisionRequired(
        "Resume Harness has several company records that could match "
        f"'{wanted}': {', '.join(found)}. Choose one and re-run with --company-slug."
    )


def prepare(db, application_id: str, *, person: str, runner: HarnessRunner,
            packet_dir: Path | None = None, settings=None,
            company_slug: str | None = None) -> dict[str, Any]:
    """Create the company/job/application inside the harness and save settings.

    Returns a dict describing every command that ran. Raises
    :class:`HarnessError` when the harness refuses a step.
    """
    row = db.one("SELECT * FROM resume_handoff WHERE application_id = ?", (application_id,))
    if row and row["packet_path"] and Path(row["packet_path"]).is_file():
        packet_path = Path(row["packet_path"])
        packet = build_packet(db, application_id)
    else:
        data_dir = Path(getattr(settings, "data_dir", Path.home() / "careerpilot-data"))
        root = Path(packet_dir) if packet_dir else data_dir / "scratch" / "harness"
        handoff = create_handoff(db, application_id, root)
        packet_path = Path(handoff.packet_path)
        packet = build_packet(db, application_id)

    steps: list[dict[str, Any]] = []

    if company_slug:
        steps.append({"step": "company_supplied", "argv": [], "ok": True, "returncode": 0,
                      "stdout": company_slug, "stderr": ""})
    else:
        result = _record(steps, "company_find",
                         runner.run(["company", "find", packet.company_name]))
        company_slug = _pick_company(result, packet.company_name)
        if not company_slug:
            result = _record(steps, "company_create",
                             runner.run(["company", "create", "--name", packet.company_name]))
            _require(result, "company create")
            company_slug = _first_created(result, r"^Created company:\s+(\S+)")
    if not company_slug:
        raise HarnessError("Could not determine the harness company slug.")

    result = _record(steps, "job_find", runner.run([
        "job", "find", company_slug, "--title", packet.job_title,
        "--jd-file", str(packet_path),
    ]))
    job_slug = _first_created(result, r"^EXACT MATCH[^:]*:\s*(\S+)")
    if not job_slug:
        similar = _matches(result, r"^SIMILAR TITLE[^:]*:\s*(\S+)")
        if similar:
            raise HarnessDecisionRequired(
                "Resume Harness has a job with a similar title but different text on "
                f"{company_slug}: {', '.join(similar)}. Decide whether it is the same "
                "posting (reuse) or a new one, then run the matching rh.py job command."
            )
        result = _record(steps, "job_create", runner.run([
            "job", "create", company_slug, "--title", packet.job_title,
            "--jd-file", str(packet_path),
            *(["--url", packet.official_apply_url] if packet.official_apply_url else []),
        ]))
        _require(result, "job create")
        job_slug = _first_created(result, r"^Created job:\s+(\S+)")
    if not job_slug:
        raise HarnessError("Could not determine the harness job slug.")

    result = _record(steps, "app_find", runner.run([
        "app", "find", person, "--company", company_slug, "--job", job_slug,
    ]))
    app_id = _first_created(result, r"^EXISTING:\s*(\S+)")
    if not app_id:
        result = _record(steps, "app_create", runner.run([
            "app", "create", person, "--company", company_slug, "--job", job_slug,
        ]))
        _require(result, "app create")
        app_id = _first_created(result, r"^Created application:\s*(\S+)")
    if not app_id:
        raise HarnessError("Could not determine the harness application id.")

    settings_cmd = [
        "app", "settings", person, app_id,
        "--region", START_MENU["region"],
        "--pages", str(START_MENU["pages"]),
        "--paper", START_MENU["paper"],
        "--photo", START_MENU["photo"],
        "--cover-letter", START_MENU["cover_letter"],
        "--apply-routes", START_MENU["apply_routes"],
        "--cv", START_MENU["cv"],
    ]
    _record(steps, "app_settings", runner.run(settings_cmd))

    result = _record(steps, "app_files", runner.run(["app", "files", person, app_id]))
    files = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]

    saved = _save_harness_refs(db, application_id, person=person, app_id=app_id,
                               method="harness_cli", status="harness_prepared")
    return {
        "application_id": application_id,
        "person": person,
        "company_slug": company_slug,
        "job_slug": job_slug,
        "rh_app_id": app_id,
        "packet_path": str(packet_path),
        "packet": packet_markdown(packet),
        "files": files,
        "settings": dict(START_MENU),
        "steps": steps,
        "handoff_status": saved["status"],
        **saved,
    }


def _save_harness_refs(db, application_id: str, *, person: str, app_id: str,
                       method: str, status: str, **extra: Any) -> dict[str, Any]:
    row = db.one("SELECT * FROM resume_handoff WHERE application_id = ?", (application_id,))
    now = now_iso()
    if not row:
        from careerpilot.db import new_id

        handoff_id = new_id("ho")
        db.execute(
            "INSERT INTO resume_handoff(id, application_id, method, packet_path, status, "
            "rh_person, rh_app_id, instructions, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (handoff_id, application_id, method, None, status, person, app_id,
             None, now, now),
        )
    else:
        handoff_id = row["id"]
        db.execute(
            "UPDATE resume_handoff SET method = ?, status = ?, rh_person = ?, rh_app_id = ?, "
            "updated_at = ? WHERE id = ?",
            (method, status, person, app_id, now, handoff_id),
        )
    db.audit("handoff.harness_refs", "application", application_id,
             {"person": person, "rh_app_id": app_id, "status": status, **extra})
    return {"handoff_id": handoff_id, "status": status, "person": person, "rh_app_id": app_id}


def _harness_paths(stdout: str) -> dict[str, str]:
    paths: dict[str, str] = {}
    for key, pattern in PATH_PATTERNS.items():
        match = pattern.search(stdout or "")
        if match:
            paths[key] = match.group(1).strip().strip('"')
    return paths


def _verify(paths: dict[str, str]) -> dict[str, Any]:
    verified: dict[str, str] = {}
    missing: list[str] = []
    for key in ("pdf", "docx", "zip", "tex", "cover_letter_pdf", "cv_pdf"):
        value = paths.get(key)
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            verified[key] = str(candidate)
        else:
            missing.append(f"{key}: {value}")
    return {"verified": verified, "missing": missing}


def generate(db, application_id: str, *, runner: HarnessRunner,
             paper: str = "a4", pages: int | None = None,
             include_cover_letter: bool = False) -> dict[str, Any]:
    """Run truth, lint, build, ATS check and export for a prepared application."""
    row = db.one("SELECT * FROM resume_handoff WHERE application_id = ?", (application_id,))
    if not row:
        raise HarnessError("No Resume Harness handoff exists for this application. "
                           "Run: careerpilot resume prepare <application-id>")
    person = (row["rh_person"] or "").strip()
    app_id = (row["rh_app_id"] or "").strip()
    if not person or not app_id:
        raise HarnessError("This handoff has no Resume Harness application reference. "
                           "Run: careerpilot resume prepare <application-id>")

    steps: list[dict[str, Any]] = []
    pages = pages or START_MENU["pages"]

    truth = _record(steps, "truth", runner.run(["truth", person, app_id]))
    lint = _record(steps, "lint", runner.run(["lint", person, app_id]))
    build = _record(steps, "build", runner.run(
        ["build", person, app_id, "--paper", paper, "--pages", str(pages)]))

    result: dict[str, Any] = {
        "application_id": application_id,
        "person": person,
        "rh_app_id": app_id,
        "steps": steps,
        "status": "harness_error",
    }

    if not build.ok:
        result["error"] = f"build failed: {build.message}"
        _save_harness_refs(db, application_id, person=person, app_id=app_id,
                           method="harness_cli", status="harness_error")
        return result

    paths = _harness_paths(build.stdout)
    pdf_for_check = paths.get("pdf")

    check_args = ["check", person, app_id, "--max-pages", str(pages)]
    if pdf_for_check:
        check_args += ["--pdf", pdf_for_check]
    check = _record(steps, "check", runner.run(check_args))
    export = _record(steps, "export", runner.run(["export", person, app_id]))

    paths.update({k: v for k, v in _harness_paths(export.stdout).items() if k not in paths})
    folder = paths.get("export_folder")
    if folder and Path(folder).expanduser().is_dir():
        for pattern, key in (("*.pdf", "pdf"), ("*.docx", "docx")):
            if key in paths:
                continue
            candidates = sorted(Path(folder).expanduser().glob(pattern))
            if candidates:
                paths[key] = str(candidates[0])

    verification = _verify(paths)
    result.update({
        "paths": paths,
        "verified": verification["verified"],
        "missing_files": verification["missing"],
        "truth_ok": truth.ok,
        "lint_ok": lint.ok,
        "build_ok": build.ok,
        "check_ok": check.ok,
        "export_ok": export.ok,
    })

    primary = verification["verified"].get("pdf") or verification["verified"].get("docx")
    if not primary:
        result["status"] = "build_needs_review" if build.ok else "harness_error"
        result["error"] = ("No generated PDF or DOCX could be verified on disk; "
                           "the resume is not marked ready.")
        _save_harness_refs(db, application_id, person=person, app_id=app_id,
                           method="harness_cli", status=result["status"])
        return result

    if not (truth.ok and lint.ok and check.ok):
        result["status"] = "built_needs_review"
        result["error"] = ("Documents were generated but truth/lint/ATS checks did not all pass; "
                           "the resume is not marked ready.")
        _mark_output(db, application_id, primary, status="built_needs_review",
                     ready=False, paths=verification["verified"],
                     cover_letter=include_cover_letter)
        return result

    result["status"] = "resume_ready"
    _mark_output(db, application_id, primary, status="resume_ready", ready=True,
                 paths=verification["verified"], cover_letter=include_cover_letter)
    return result


def _mark_output(db, application_id: str, primary: str, *, status: str, ready: bool,
                 paths: dict[str, str], cover_letter: bool) -> None:
    now = now_iso()
    db.execute(
        "UPDATE resume_handoff SET rh_output_ref = ?, status = ?, updated_at = ? "
        "WHERE application_id = ?",
        (primary, status, now, application_id),
    )
    if ready:
        db.execute(
            "UPDATE application SET resume_ref = ?, status = 'RESUME_READY', updated_at = ? "
            "WHERE id = ? AND status IN ('RESUME_REQUESTED','SHORTLISTED','ANALYZED','DISCOVERED')",
            (primary, now, application_id),
        )
        db.execute(
            "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
            (application_id, now, "resume_ready",
             f"Resume Harness export verified: {primary}"),
        )
    db.audit("handoff.generated", "application", application_id,
             {"status": status, "primary": primary, "paths": paths,
              "cover_letter_requested": cover_letter})


def describe_environment(runner: HarnessRunner) -> dict[str, Any]:
    """Cheap, read-only check that the harness is callable from here."""
    result = runner.run(["--version"])
    return {
        "harness_dir": str(runner.harness_dir),
        "python": runner.python,
        "available": result.ok,
        "version": (result.stdout or "").strip().splitlines()[-1] if result.ok and result.stdout.strip() else None,
        "error": None if result.ok else result.message,
    }


def sanitize_field(value: str | None, limit: int = 200) -> str:
    return sanitize_text(value or "", limit)


__all__ = [
    "CommandResult", "HarnessDecisionRequired", "HarnessError", "HarnessRunner",
    "START_MENU", "describe_environment", "generate", "prepare",
]
