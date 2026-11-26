"""Email application workflow: modes, gates, duplicates and sending."""
from __future__ import annotations

import pytest

from careerpilot import apply as workflow
from careerpilot.db import now_iso
from careerpilot.gmail import auth as gmail_auth
from careerpilot.matching import analyze_job, save_match
from careerpilot.models import CandidateEvidence
from careerpilot.normalize import normalize_job
from careerpilot.outreach import approve_draft, get_draft
from careerpilot.store import store_job
from careerpilot.tracker import create_application, get_application

POSTING = """\
VAPT Intern - Acme Security, Pune (Hybrid).

Requirements:
- Python and Linux
- Burp Suite and Nmap
- Web application penetration testing

Send your resume to careers@acme.test by 30 November 2026.
"""


def evidence() -> CandidateEvidence:
    return CandidateEvidence(
        source="manual",
        revision="test-rev-apply",
        skills=["Python", "Linux", "Burp Suite", "Nmap", "Penetration testing",
                "Web application security"],
        projects=[{"title": "ShadowAI", "technologies": ["Python", "Linux"]}],
        total_experience_months=6,
        internship_months=6,
    )


class FakeClient:
    def __init__(self):
        self.sent: list[str] = []

    def send_raw(self, raw: str) -> dict:
        self.sent.append(raw)
        return {"id": "msg-apply-1", "threadId": "thread-apply-1"}


@pytest.fixture()
def job(db, make_job):
    outcome = store_job(db, normalize_job(make_job(
        title="VAPT Intern",
        description=POSTING,
        company_name="Acme Security",
        location="Pune, India",
        source_url="https://boards.greenhouse.io/acmesecurity/jobs/9",
        official_url="https://boards.greenhouse.io/acmesecurity/jobs/9",
        application_url="https://boards.greenhouse.io/acmesecurity/jobs/9",
    )))
    from careerpilot import email_routes

    email_routes.scan_job(db, outcome["job_id"])
    analyze_job(db, outcome["job_id"], evidence())
    return outcome["job_id"]


def _prepare(db, settings, job, *, signature="Test Candidate"):
    workflow.set_policy(db, {"signature_name": signature} if signature else {})
    return workflow.prepare(db, settings, job)


class TestPolicy:
    def test_default_mode_is_approval_required(self, db):
        policy = workflow.get_policy(db)
        assert policy["mode"] == "approval_required"
        assert policy["enabled"] is False
        assert policy["require_published_email"] is True

    def test_unknown_mode_is_rejected(self, db):
        with pytest.raises(ValueError, match="Unknown mode"):
            workflow.set_policy(db, {"mode": "yolo"})

    def test_rule_based_requires_phrase_families_and_signature(self, db):
        with pytest.raises(ValueError, match="confirm"):
            workflow.set_policy(db, {"mode": "rule_based", "enabled": True})
        with pytest.raises(ValueError, match="family"):
            workflow.set_policy(db, {"mode": "rule_based", "enabled": True,
                                     "signature_name": "Test Candidate"},
                                 confirm=workflow.AUTO_ENABLE_PHRASE)
        with pytest.raises(ValueError, match="signature_name"):
            workflow.set_policy(db, {"mode": "rule_based", "enabled": True,
                                     "allowed_families": ["offsec"]},
                                 confirm=workflow.AUTO_ENABLE_PHRASE)

    def test_rule_based_can_be_enabled_explicitly(self, db):
        policy = workflow.set_policy(
            db,
            {"mode": "rule_based", "enabled": True, "allowed_families": ["offsec"],
             "signature_name": "Test Candidate", "daily_limit": 3},
            confirm=workflow.AUTO_ENABLE_PHRASE,
        )
        assert policy["mode"] == "rule_based"
        assert policy["enabled"] is True
        assert policy["daily_limit"] == 3

    def test_scores_are_validated(self, db):
        with pytest.raises(ValueError):
            workflow.set_policy(db, {"min_match_score": 140})
        with pytest.raises(ValueError):
            workflow.set_policy(db, {"daily_limit": -1})


class TestEligibility:
    def test_eligible_when_every_gate_passes(self, db, settings, job):
        decision = workflow.evaluate(db, settings, job)
        assert decision["eligible"] is True
        assert decision["family"] == "offsec"
        assert decision["route"]["email"] == "careers@acme.test"

    def test_missing_match_blocks(self, db, settings, make_job):
        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern", description=POSTING,
            source_url="https://acme.test/jobs/3", official_url="https://acme.test/jobs/3",
            application_url="https://acme.test/jobs/3")))
        from careerpilot import email_routes

        email_routes.scan_job(db, outcome["job_id"])
        decision = workflow.evaluate(db, settings, outcome["job_id"])
        assert decision["eligible"] is False
        assert "match_score" in decision["blocking_failures"]

    def test_low_score_blocks(self, db, settings, job):
        workflow.set_policy(db, {"min_match_score": 99})
        decision = workflow.evaluate(db, settings, job)
        assert decision["eligible"] is False
        assert "match_score" in decision["blocking_failures"]

    def test_family_restriction_blocks(self, db, settings, job):
        workflow.set_policy(db, {"allowed_families": ["soc"]})
        decision = workflow.evaluate(db, settings, job)
        assert decision["eligible"] is False
        assert "family_allowed" in decision["blocking_failures"]

    def test_no_published_email_blocks(self, db, settings, make_job):
        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern", description="Apply through the portal.",
            source_url="https://acme.test/jobs/4", official_url="https://acme.test/jobs/4",
            application_url="https://acme.test/jobs/4")))
        analyze_job(db, outcome["job_id"], evidence())
        decision = workflow.evaluate(db, settings, outcome["job_id"])
        assert decision["eligible"] is False
        assert "published_email" in decision["blocking_failures"]

    def test_unknown_job_is_reported(self, db, settings):
        decision = workflow.evaluate(db, settings, "job_missing")
        assert decision["eligible"] is False


class TestPrepare:
    def test_prepare_creates_application_and_signed_draft(self, db, settings, job):
        result = _prepare(db, settings, job)
        assert result["prepared"] is True
        application = result["application"]
        assert application["status"] == "APPLICATION_READY"
        assert application["application_route"] == "email"
        assert application["application_email"] == "careers@acme.test"
        draft = result["draft"]
        assert draft["status"] == "draft"
        assert "{{" not in draft["body"]
        assert "Test Candidate" in draft["body"]

    def test_prepare_without_signature_keeps_placeholders(self, db, settings, job):
        result = _prepare(db, settings, job, signature=None)
        assert result["prepared"] is True
        assert result["needs_signature"] is True
        assert "{{NAME}}" in result["draft"]["body"]

    def test_prepare_is_idempotent(self, db, settings, job):
        first = _prepare(db, settings, job)
        second = workflow.prepare(db, settings, job)
        assert second["prepared"] is True
        assert second["draft"]["id"] == first["draft"]["id"]

    def test_prepare_refuses_when_not_eligible(self, db, settings, job):
        workflow.set_policy(db, {"min_match_score": 99})
        result = workflow.prepare(db, settings, job)
        assert result["prepared"] is False


class TestApproveAndSend:
    def _ready(self, db, settings, job):
        prepared = _prepare(db, settings, job)
        approve_draft(db, prepared["draft"]["id"], approver="tester", confirm="APPROVE")
        return prepared

    def test_approve_requires_phrase(self, db, settings, job):
        _prepare(db, settings, job)
        app_id = db.one("SELECT id FROM application WHERE job_id = ?", (job,))["id"]
        with pytest.raises(ValueError, match="confirm='APPROVE'"):
            workflow.approve(db, app_id, confirm="yes")

    def test_send_requires_confirmation(self, db, settings, job):
        prepared = self._ready(db, settings, job)
        app_id = prepared["application"]["id"]
        with pytest.raises(ValueError, match="confirm='SEND'"):
            workflow.send(db, settings, app_id, confirm="no")

    def test_draft_only_mode_refuses_sending(self, db, settings, job):
        prepared = self._ready(db, settings, job)
        workflow.set_policy(db, {"mode": "draft_only"})
        with pytest.raises(ValueError, match="draft_only"):
            workflow.send(db, settings, prepared["application"]["id"], confirm="SEND")

    def test_approval_required_needs_application_approval(self, db, settings, job):
        prepared = self._ready(db, settings, job)
        with pytest.raises(ValueError, match="must be approved"):
            workflow.send(db, settings, prepared["application"]["id"], confirm="SEND")

    def test_unapproved_draft_is_refused(self, db, settings, job):
        workflow.set_policy(db, {"signature_name": "Test Candidate"})
        prepared = workflow.prepare(db, settings, job)
        workflow.approve(db, prepared["application"]["id"], confirm="APPROVE")
        with pytest.raises(ValueError, match="approved"):
            workflow.send(db, settings, prepared["application"]["id"], confirm="SEND")

    def test_send_success_records_evidence(self, db, settings, job, monkeypatch):
        prepared = self._ready(db, settings, job)
        app_id = prepared["application"]["id"]
        workflow.approve(db, app_id, confirm="APPROVE")
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        gmail_auth._save_metadata(db, account="candidate@example.test",
                                  scopes=list(gmail_auth.SCOPES))
        client = FakeClient()
        result = workflow.send(db, settings, app_id, confirm="SEND", client=client)
        assert result["message_id"] == "msg-apply-1"
        assert len(client.sent) == 1
        application = get_application(db, app_id)
        assert application["status"] == "APPLIED"
        assert application["applied_on"]
        assert application["gmail_message_id"] == "msg-apply-1"
        assert application["submission_confirmation"].startswith("gmail:")
        assert db.one("SELECT 1 FROM application_event WHERE application_id = ? AND kind = 'applied'",
                      (app_id,))
        assert db.one("SELECT category FROM gmail_message WHERE message_id = 'msg-apply-1'")[0] \
            == "application_sent"

    def test_duplicate_send_is_blocked(self, db, settings, job, monkeypatch):
        prepared = self._ready(db, settings, job)
        app_id = prepared["application"]["id"]
        workflow.approve(db, app_id, confirm="APPROVE")
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        gmail_auth._save_metadata(db, account="candidate@example.test")
        client = FakeClient()
        workflow.send(db, settings, app_id, confirm="SEND", client=client)
        with pytest.raises(ValueError, match="already"):
            workflow.send(db, settings, app_id, confirm="SEND", client=client)
        assert len(client.sent) == 1

    def test_evaluate_blocks_after_application(self, db, settings, job, monkeypatch):
        prepared = self._ready(db, settings, job)
        app_id = prepared["application"]["id"]
        workflow.approve(db, app_id, confirm="APPROVE")
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        gmail_auth._save_metadata(db, account="candidate@example.test")
        workflow.send(db, settings, app_id, confirm="SEND", client=FakeClient())
        decision = workflow.evaluate(db, settings, job)
        assert decision["eligible"] is False
        assert "duplicate_application" in decision["blocking_failures"]


class TestQueue:
    def test_queue_requires_rule_based_mode(self, db, settings, job):
        with pytest.raises(ValueError, match="rule_based"):
            workflow.queue(db, settings, confirm="SEND")

    def test_queue_reads_the_newest_match_not_a_stale_revision(self, db, settings, job):
        workflow.set_policy(db, {"mode": "rule_based", "enabled": True,
                                 "allowed_families": ["offsec"],
                                 "signature_name": "Test Candidate"},
                            confirm=workflow.AUTO_ENABLE_PHRASE)
        db.execute("DELETE FROM job_match WHERE job_id = ?", (job,))
        db.execute(
            "INSERT INTO job_match(job_id, profile_revision, score, verdict, created_at) "
            "VALUES (?,?,?,?,?)", (job, "old-revision", 88.0, "strong", "2026-11-01T09:00:00+05:30"))
        db.execute(
            "INSERT INTO job_match(job_id, profile_revision, score, verdict, created_at) "
            "VALUES (?,?,?,?,?)", (job, "current-revision", 34.0, "poor", "2026-11-23T09:00:00+05:30"))
        result = workflow.queue(db, settings, dry_run=True)
        # The stale 88.0 must not select the job; the current 34.0 is below the
        # queue minimum, so nothing is queued at all.
        assert result["jobs"] == []

    def test_queue_requires_confirmation(self, db, settings, job):
        workflow.set_policy(db, {"mode": "rule_based", "enabled": True,
                                 "allowed_families": ["offsec"],
                                 "signature_name": "Test Candidate"},
                            confirm=workflow.AUTO_ENABLE_PHRASE)
        with pytest.raises(ValueError, match="confirm='SEND'"):
            workflow.queue(db, settings, confirm="go")


class TestResumeLibrary:
    def _pdf(self, tmp_path):
        path = tmp_path / "resume.pdf"
        path.write_bytes(b"%PDF-1.4\n% careerpilot test\n")
        return path

    def test_family_resume_is_selected_from_the_library(self, settings, tmp_path):
        pdf = self._pdf(tmp_path)
        settings.settings["apply"] = {"resume_library": {"offsec": str(pdf)}}
        assert workflow.library_resume(settings, "offsec") == pdf
        assert workflow.library_resume(settings, "soc") is None

    def test_fallback_is_used_when_the_family_is_unknown(self, settings, tmp_path):
        pdf = self._pdf(tmp_path)
        settings.settings["apply"] = {"resume_fallback": str(pdf)}
        assert workflow.library_resume(settings, "unknown_family") == pdf

    def test_attach_fills_an_empty_resume_reference(self, db, settings, make_job, tmp_path):
        pdf = self._pdf(tmp_path)
        settings.settings["apply"] = {"resume_library": {"offsec": str(pdf)},
                                      "tailored_resume_required": False}
        outcome = store_job(db, normalize_job(make_job(title="VAPT Intern")))
        app = dict(create_application(db, outcome["job_id"])["application"])
        path, reason = workflow.attach_library_resume(db, settings, app, "offsec")
        assert path == pdf
        assert "PDF header ok" in reason
        row = dict(db.one("SELECT resume_ref FROM application WHERE id = ?", (app["id"],)))
        assert row["resume_ref"] == str(pdf)

    def test_missing_library_leaves_the_reference_empty(self, db, settings, make_job):
        settings.settings["apply"] = {"tailored_resume_required": False}
        outcome = store_job(db, normalize_job(make_job(title="VAPT Intern")))
        app = dict(create_application(db, outcome["job_id"])["application"])
        path, reason = workflow.attach_library_resume(db, settings, app, "offsec")
        assert path is None
        assert "resume_ref is empty" in reason


class TestTailoredResume:
    def test_the_family_library_is_refused_when_a_job_resume_is_required(
            self, db, settings, make_job, tmp_path):
        pdf = tmp_path / "resume.pdf"
        pdf.write_bytes(b"%PDF-1.4\n% family library\n")
        settings.settings["apply"] = {"resume_library": {"offsec": str(pdf)},
                                      "tailored_resume_required": True}
        outcome = store_job(db, normalize_job(make_job(title="VAPT Intern")))
        app = dict(create_application(db, outcome["job_id"])["application"])
        path, reason = workflow.attach_library_resume(db, settings, app, "offsec")
        assert path is None
        assert "no resume built for this job" in reason
        row = dict(db.one("SELECT resume_ref FROM application WHERE id = ?", (app["id"],)))
        assert row["resume_ref"] in (None, "")

    def test_a_resume_named_after_the_job_is_used(self, db, settings, make_job, tmp_path):
        folder = tmp_path / "jobs"
        folder.mkdir()
        outcome = store_job(db, normalize_job(make_job(title="VAPT Intern")))
        job_id = outcome["job_id"]
        pdf = folder / f"{job_id}.pdf"
        pdf.write_bytes(b"%PDF-1.4\n% built for this job\n")
        settings.settings["apply"] = {"resume_jobs_dir": str(folder),
                                      "tailored_resume_required": True}
        app = dict(create_application(db, job_id)["application"])
        path, reason = workflow.attach_library_resume(db, settings, app, "offsec")
        assert path == pdf
        assert "PDF header ok" in reason
        row = dict(db.one("SELECT resume_ref FROM application WHERE id = ?", (app["id"],)))
        assert row["resume_ref"] == str(pdf)

    def test_a_resume_for_another_job_is_never_attached(self, db, settings, make_job, tmp_path):
        folder = tmp_path / "jobs"
        folder.mkdir()
        (folder / "job_someone_else.pdf").write_bytes(b"%PDF-1.4\n")
        outcome = store_job(db, normalize_job(make_job(title="VAPT Intern")))
        settings.settings["apply"] = {"resume_jobs_dir": str(folder),
                                      "tailored_resume_required": True}
        app = dict(create_application(db, outcome["job_id"])["application"])
        path, _ = workflow.attach_library_resume(db, settings, app, "offsec")
        assert path is None


class TestSignature:
    def test_subject_placeholder_is_filled(self):
        subject, body, signed = workflow._apply_signature(
            {"signature_name": "Ankit Patidar"},
            "Application: VAPT — {{NAME}}",
            "Hello,\n\n{{NAME}}\n{{CONTACT}}",
        )
        assert signed is True
        assert subject == "Application: VAPT — Ankit Patidar"
        assert "Ankit Patidar" in body
        assert "{{" not in subject


class TestQueueSends:
    def test_queue_approves_the_draft_and_sends(self, db, settings, make_job, tmp_path,
                                                monkeypatch):
        """Regression: the rule-based queue never approved the draft, so it could
        not send even when every gate passed."""
        from careerpilot import email_routes
        from careerpilot.gmail import send as gmail_send

        description = POSTING + ("\n" + "Requirements: Python, Linux, Burp Suite, Nmap "
                                 "and web application penetration testing. " * 6)
        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern",
            description=description,
            source_platform="hiring_post",
            source_url="manual://linkedin/queue-test",
            official_url="manual://linkedin/queue-test",
            application_url="manual://linkedin/queue-test",
        )))
        job_id = outcome["job_id"]
        email_routes.scan_job(db, job_id)
        analyze_job(db, job_id, evidence())

        pdf = tmp_path / "resume.pdf"
        pdf.write_bytes(b"%PDF-1.4\n% queue test\n")
        settings.settings["apply"] = {"resume_library": {"offsec": str(pdf)},
                                      "tailored_resume_required": False}
        workflow.set_policy(db, {"mode": "rule_based", "enabled": True,
                                 "allowed_families": ["offsec"],
                                 "signature_name": "Test Candidate"},
                            confirm=workflow.AUTO_ENABLE_PHRASE)

        def fake_send(database, _settings, draft_id, *, confirm, client=None,
                      attachment_path=None):
            database.execute("UPDATE outreach_draft SET status = 'sent' WHERE id = ?",
                             (draft_id,))
            return {"message_id": "msg-queue-1",
                    "attachment": attachment_path.name if attachment_path else None}

        monkeypatch.setattr(gmail_send, "send_draft", fake_send)
        result = workflow.queue(db, settings, confirm="SEND")

        assert len(result["sent"]) == 1
        application = get_application(db, result["sent"][0]["application_id"])
        assert application["status"] == "APPLIED"
        assert application["resume_ref"] == str(pdf)
        draft = db.one("SELECT status FROM outreach_draft WHERE application_id = ?",
                       (application["id"],))
        assert draft["status"] == "sent"


class TestApplyOne:
    def test_requires_rule_based_policy(self, db, settings, job):
        with pytest.raises(ValueError, match="rule_based"):
            workflow.apply_one(db, settings, job, confirm="SEND")

    def test_blocked_job_reports_gates_and_sends_nothing(self, db, settings, job):
        workflow.set_policy(db, {"mode": "rule_based", "enabled": True,
                                 "allowed_families": ["offsec"],
                                 "signature_name": "Test Candidate"},
                            confirm=workflow.AUTO_ENABLE_PHRASE)
        result = workflow.apply_one(db, settings, job, confirm="SEND")
        assert result["sent"] is False
        assert "full_jd" in result["blocking"]
        assert db.scalar("SELECT COUNT(*) FROM application") == 0


class TestFormAnswers:
    def test_configured_answer_is_exposed(self, settings):
        settings.settings["apply"] = {"answers": {"current_ctc": "1.5 lakh"}}
        assert workflow.form_answers(settings) == {"current_ctc": "1.5 lakh"}

    def test_missing_answer_is_absent_not_guessed(self, settings):
        settings.settings["apply"] = {}
        assert workflow.form_answers(settings) == {}

    def test_blank_values_are_dropped(self, settings):
        settings.settings["apply"] = {"answers": {"current_ctc": "  "}}
        assert workflow.form_answers(settings) == {}
