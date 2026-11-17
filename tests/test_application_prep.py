"""Application preparation: checklist, questions, documents, human review."""
from __future__ import annotations

import pytest

from careerpilot.application_assistant import (
    get_prep,
    mark_reviewed,
    prepare_application,
    prep_markdown,
)
from careerpilot.cli import main
from careerpilot.normalize import normalize_job
from careerpilot.store import ensure_company, store_job
from careerpilot.tracker import create_application, get_application


@pytest.fixture()
def application(db, make_job):
    job = normalize_job(make_job(
        title="Security Analyst",
        description=("Security analyst role. Python, Linux and Splunk. "
                     "Fresher or one year of experience. India based."),
        location="Bengaluru, India",
        employment_type="Full-time",
    ))
    job.company_id = ensure_company(db, job.company_name)
    job_id = store_job(db, job)["job_id"]
    return create_application(db, job_id)["application"]


class TestPrepare:
    def test_builds_checklist_documents_and_questions(self, db, settings, application):
        prep = prepare_application(db, settings, application["id"])
        assert prep["status"] == "prepared"
        assert len(prep["checklist"]) >= 4
        assert any(item["item"] == "Human submission review" for item in prep["checklist"])
        assert any(doc["document"] == "Resume" and doc["status"] == "missing"
                   for doc in prep["missing_documents"])
        assert any("interested in the" in q["question"] for q in prep["questions"])
        assert all(q["status"] in {"answer_ready", "needs_candidate_input"} for q in prep["questions"])

    def test_nothing_is_submitted_and_status_is_unchanged(self, db, settings, application):
        prepare_application(db, settings, application["id"])
        assert get_application(db, application["id"])["status"] == "SHORTLISTED"
        kinds = {row["kind"] for row in db.query(
            "SELECT kind FROM application_event WHERE application_id = ?", (application["id"],))}
        assert "application_prepared" in kinds
        assert "applied" not in kinds
        assert db.one("SELECT COUNT(*) AS n FROM application WHERE status = 'APPLIED'")["n"] == 0

    def test_regenerating_reuses_the_same_row(self, db, settings, application):
        first = prepare_application(db, settings, application["id"])
        second = prepare_application(db, settings, application["id"])
        assert first["id"] == second["id"]
        assert db.one("SELECT COUNT(*) AS n FROM application_prep")["n"] == 1

    def test_unknown_application_is_rejected(self, db, settings):
        with pytest.raises(ValueError, match="application not found"):
            prepare_application(db, settings, "app_missing")

    def test_every_question_has_an_honest_outline(self, db, settings, application):
        prep = prepare_application(db, settings, application["id"])
        assert prep["questions"]
        for question in prep["questions"]:
            assert question["outline"].strip()
            assert question["status"] in {"answer_ready", "needs_candidate_input"}


class TestSkillOutlines:
    def test_direct_evidence_points_at_a_recorded_project(self):
        from types import SimpleNamespace

        from careerpilot.application_assistant import _skill_outline

        evidence = SimpleNamespace(projects=[{"title": "Home SOC lab"}])
        outline = _skill_outline("Python", True, evidence)
        assert outline["status"] == "answer_ready"
        assert "Home SOC lab" in outline["outline"]
        assert "Do not add numbers" in outline["outline"]

    def test_missing_evidence_is_never_claimed(self):
        from careerpilot.application_assistant import _skill_outline

        outline = _skill_outline("Kubernetes", False, None)
        assert outline["status"] == "needs_candidate_input"
        assert "Do not claim it" in outline["outline"]

    def test_markdown_includes_no_submission_notice(self, db, settings, application):
        prep = prepare_application(db, settings, application["id"])
        markdown = prep_markdown(prep, get_application(db, application["id"]))
        assert "does not submit applications" in markdown
        assert "## Checklist" in markdown


class TestReview:
    def test_wrong_phrase_is_rejected(self, db, settings, application):
        prepare_application(db, settings, application["id"])
        with pytest.raises(ValueError, match="REVIEWED"):
            mark_reviewed(db, application["id"], confirm="yes")

    def test_review_before_prepare_is_rejected(self, db, application):
        with pytest.raises(ValueError, match="Prepare the application"):
            mark_reviewed(db, application["id"], confirm="REVIEWED")

    def test_review_marks_status_and_records_event(self, db, settings, application):
        prepare_application(db, settings, application["id"])
        prep = mark_reviewed(db, application["id"], confirm="REVIEWED")
        assert prep["status"] == "reviewed"
        assert prep["reviewed_at"]
        kinds = {row["kind"] for row in db.query(
            "SELECT kind FROM application_event WHERE application_id = ?", (application["id"],))}
        assert "application_reviewed" in kinds

    def test_review_is_idempotent(self, db, settings, application):
        prepare_application(db, settings, application["id"])
        first = mark_reviewed(db, application["id"], confirm="REVIEWED")
        second = mark_reviewed(db, application["id"], confirm="REVIEWED")
        assert first["reviewed_at"] == second["reviewed_at"]


class TestPrepCli:
    def test_prepare_prints_markdown(self, db, settings, application, capsys):
        assert main(["applications", "prepare", application["id"]]) == 0
        out = capsys.readouterr().out
        assert "Application preparation" in out
        assert "Checklist" in out

    def test_prep_requires_existing_preparation(self, db, settings, application, capsys):
        assert main(["applications", "prep", application["id"]]) == 1
        assert "No preparation exists" in capsys.readouterr().err

    def test_reviewed_command(self, db, settings, application, capsys):
        assert main(["applications", "prepare", application["id"]]) == 0
        capsys.readouterr()
        assert main(["applications", "reviewed", application["id"], "--confirm", "REVIEWED"]) == 0
        assert get_prep(db, application["id"])["status"] == "reviewed"
