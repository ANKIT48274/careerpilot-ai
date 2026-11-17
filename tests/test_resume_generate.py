"""Headless Resume Harness setup and generation against a fake runner.

No real harness directory is touched: every command result is scripted.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from careerpilot.normalize import normalize_job
from careerpilot.store import store_job
from careerpilot.tracker import create_application, get_application
from integrations.resume_harness.generate import (
    START_MENU,
    CommandResult,
    HarnessDecisionRequired,
    HarnessError,
    generate,
    prepare,
)


def _ok(stdout: str = "", code: int = 0) -> CommandResult:
    return CommandResult(argv=[], returncode=code, stdout=stdout, stderr="")


class FakeRunner:
    """Scripted runner: one queue of results per subcommand."""

    harness_dir = Path("/nonexistent/harness")

    def __init__(self, script: dict[str, list[CommandResult]] | None = None):
        self.script = {key: list(value) for key, value in (script or {}).items()}
        self.calls: list[list[str]] = []

    def run(self, args):
        args = [str(a) for a in args]
        self.calls.append(args)
        queue = self.script.get(args[0]) or [_ok("")]
        if len(queue) > 1:
            return queue.pop(0)
        return queue[0]


@pytest.fixture()
def application(db, make_job):
    outcome = store_job(db, normalize_job(make_job()))
    return create_application(db, outcome["job_id"])["application"]


def _prepare_script(*, similar: bool = False) -> dict[str, list[CommandResult]]:
    job_find = ("SIMILAR TITLE (different text): old-analyst\n" if similar
                else "No existing job matches.\n")
    return {
        "company": [
            _ok("No company matches 'Acme Security'.\n"),
            _ok("Created company: acme-security (Acme Security)\n"),
        ],
        "job": [
            _ok(job_find),
            _ok("Created job: security-analyst\n"),
        ],
        "app": [
            _ok("No existing application matches.\n"),
            _ok("Created application: 01APP\n"),
            _ok("Saved start menu settings.\n"),
            _ok("resume.md\n"),
        ],
    }


class TestPrepare:
    def test_creates_company_job_and_application(self, db, application, settings, tmp_path):
        runner = FakeRunner(_prepare_script())
        result = prepare(db, application["id"], person="rh-person", runner=runner,
                         settings=settings)

        assert result["company_slug"] == "acme-security"
        assert result["job_slug"] == "security-analyst"
        assert result["rh_app_id"] == "01APP"
        assert result["status"] == "harness_prepared"

        row = db.one("SELECT * FROM resume_handoff WHERE application_id = ?", (application["id"],))
        assert row["rh_person"] == "rh-person"
        assert row["rh_app_id"] == "01APP"
        assert row["method"] == "harness_cli"
        assert Path(row["packet_path"]).is_file()

    def test_start_menu_flags_are_saved(self, db, application, settings):
        runner = FakeRunner(_prepare_script())
        prepare(db, application["id"], person="rh-person", runner=runner, settings=settings)
        settings_call = next(call for call in runner.calls if call[:2] == ["app", "settings"])
        joined = " ".join(settings_call)
        assert "--region india" in joined
        assert "--pages 1" in joined
        assert "--photo off" in joined
        assert "--cover-letter off" in joined
        assert "--apply-routes on" in joined
        assert "--cv off" in joined

    def test_jd_file_comes_from_the_packet(self, db, application, settings):
        runner = FakeRunner(_prepare_script())
        result = prepare(db, application["id"], person="rh-person", runner=runner,
                         settings=settings)
        create = next(call for call in runner.calls if call[0] == "job" and "create" in call)
        assert "--jd-file" in create
        assert Path(create[create.index("--jd-file") + 1]) == Path(result["packet_path"])

    def test_similar_job_requires_a_candidate_decision(self, db, application, settings):
        runner = FakeRunner(_prepare_script(similar=True))
        with pytest.raises(HarnessDecisionRequired):
            prepare(db, application["id"], person="rh-person", runner=runner,
                    settings=settings)
        assert not any(call[0] == "app" for call in runner.calls)

    def test_failed_company_create_is_reported(self, db, application, settings):
        script = _prepare_script()
        script["company"] = [_ok("No company matches.\n"),
                             _ok("", code=2)]
        with pytest.raises(HarnessError, match="company create"):
            prepare(db, application["id"], person="rh-person",
                    runner=FakeRunner(script), settings=settings)

    def test_supplied_company_slug_skips_lookup(self, db, application, settings):
        script = _prepare_script()
        script["company"] = []
        runner = FakeRunner(script)
        result = prepare(db, application["id"], person="rh-person", runner=runner,
                         settings=settings, company_slug="acme")
        assert result["company_slug"] == "acme"
        assert not any(call[:2] == ["company", "find"] for call in runner.calls)

    def test_start_menu_constants_match_the_operator_defaults(self):
        assert START_MENU == {
            "region": "india", "pages": 1, "paper": "a4", "photo": "off",
            "cover_letter": "off", "apply_routes": "on", "cv": "off",
        }


def _generate_script(tmp_path: Path, *, check_code: int = 0, build_code: int = 0,
                     create_files: bool = True) -> tuple[dict, dict[str, Path]]:
    pdf = tmp_path / "resume.pdf"
    docx = tmp_path / "resume.docx"
    tex = tmp_path / "resume.tex"
    zipfile = tmp_path / "resume.zip"
    outdir = tmp_path / "export"
    outdir.mkdir(exist_ok=True)
    paths = {"pdf": pdf, "docx": docx, "tex": tex, "zip": zipfile, "folder": outdir}
    if create_files:
        for path in (pdf, docx, tex, zipfile):
            path.write_bytes(b"stub")
        (outdir / "resume.pdf").write_bytes(b"stub")

    build_stdout = (
        f"LaTeX: {tex}\n"
        f"Overleaf upload zip: {zipfile}\n"
        f"Word file (DOCX): {docx}\n"
        f"PDF: {pdf}\n"
        "Pages: 1 (target 1)  Layout preset: standard  Last page fill: 90%\n"
    )
    script = {
        "truth": [_ok("Result: 0 FAIL, 1 WARN, 12 PASS\n")],
        "lint": [_ok("Result: 0 FAIL, 0 WARN, 9 PASS\n")],
        "build": [_ok(build_stdout, code=build_code)],
        "check": [_ok("Result: 0 FAIL, 1 WARN, 7 PASS\n", code=check_code)],
        "export": [_ok(f"Exported 3 file(s) to: {outdir}\n")],
    }
    return script, paths


class TestGenerate:
    def test_verified_export_marks_the_resume_ready(self, db, application, settings, tmp_path):
        prepare(db, application["id"], person="rh-person", runner=FakeRunner(_prepare_script()),
                settings=settings)
        script, paths = _generate_script(tmp_path)
        result = generate(db, application["id"], runner=FakeRunner(script))

        assert result["status"] == "resume_ready"
        assert result["verified"]["pdf"] == str(paths["pdf"])
        assert get_application(db, application["id"])["status"] == "RESUME_READY"
        assert get_application(db, application["id"])["resume_ref"] == str(paths["pdf"])

    def test_command_order_matches_the_harness_stages(self, db, application, settings, tmp_path):
        prepare(db, application["id"], person="rh-person", runner=FakeRunner(_prepare_script()),
                settings=settings)
        script, _paths = _generate_script(tmp_path)
        runner = FakeRunner(script)
        generate(db, application["id"], runner=runner)
        assert [call[0] for call in runner.calls] == ["truth", "lint", "build", "check", "export"]

    def test_failed_check_does_not_mark_the_resume_ready(self, db, application, settings, tmp_path):
        prepare(db, application["id"], person="rh-person", runner=FakeRunner(_prepare_script()),
                settings=settings)
        script, _paths = _generate_script(tmp_path, check_code=1)
        result = generate(db, application["id"], runner=FakeRunner(script))
        assert result["status"] == "built_needs_review"
        assert get_application(db, application["id"])["status"] != "RESUME_READY"

    def test_failed_build_stops_the_workflow(self, db, application, settings, tmp_path):
        prepare(db, application["id"], person="rh-person", runner=FakeRunner(_prepare_script()),
                settings=settings)
        script, _paths = _generate_script(tmp_path, build_code=1, create_files=False)
        runner = FakeRunner(script)
        result = generate(db, application["id"], runner=runner)
        assert result["status"] == "harness_error"
        assert [call[0] for call in runner.calls] == ["truth", "lint", "build"]
        assert get_application(db, application["id"])["status"] != "RESUME_READY"

    def test_missing_output_file_is_never_marked_ready(self, db, application, settings, tmp_path):
        prepare(db, application["id"], person="rh-person", runner=FakeRunner(_prepare_script()),
                settings=settings)
        script, _paths = _generate_script(tmp_path, create_files=False)
        result = generate(db, application["id"], runner=FakeRunner(script))
        assert result["status"] == "build_needs_review"
        assert result["missing_files"]
        assert get_application(db, application["id"])["status"] != "RESUME_READY"

    def test_generate_without_prepare_is_refused(self, db, application):
        with pytest.raises(HarnessError, match="resume prepare"):
            generate(db, application["id"], runner=FakeRunner({}))

    def test_generation_is_audited(self, db, application, settings, tmp_path):
        prepare(db, application["id"], person="rh-person", runner=FakeRunner(_prepare_script()),
                settings=settings)
        script, _paths = _generate_script(tmp_path)
        generate(db, application["id"], runner=FakeRunner(script))
        assert db.one("SELECT 1 FROM audit_event WHERE action = 'handoff.generated'")
