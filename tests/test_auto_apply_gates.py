"""Strict gates and resume attachment for rule-based automatic applications."""
from __future__ import annotations

import base64
from pathlib import Path

import pytest

from careerpilot import apply as workflow
from careerpilot import email_routes
from careerpilot.db import now_iso
from careerpilot.gmail import auth as gmail_auth
from careerpilot.gmail.send import build_raw_message
from careerpilot.matching import analyze_job
from careerpilot.models import CandidateEvidence
from careerpilot.normalize import normalize_job
from careerpilot.outreach import approve_draft, get_draft
from careerpilot.store import store_job

FULL_JD = """\
Junior Penetration Tester - Acme Security, Pune (Hybrid).

About the role:
We are hiring a junior penetration tester to join our offensive security team.
You will run web application and network assessments, write clear findings and
help developers fix what you find. This is a hands-on role with mentorship.

Requirements:
- Python and Linux
- Burp Suite and Nmap
- Web application penetration testing
- Clear written communication

Nice to have:
- OSCP or equivalent practical certification
- Experience with Active Directory testing
- Familiarity with cloud security basics

Send your resume to careers@acme.test by 30 November 2026.
"""

PDF_BYTES = b"%PDF-1.4\n% test resume\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def evidence() -> CandidateEvidence:
    return CandidateEvidence(
        source="manual",
        revision="test-rev-auto",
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
        return {"id": "msg-auto-1", "threadId": "thread-auto-1"}


def _make(db, make_job, *, description=FULL_JD, verified=True):
    outcome = store_job(db, normalize_job(make_job(
        title="Junior Penetration Tester",
        description=description,
        company_name="Acme Security",
        location="Pune, India",
        source_url="https://boards.greenhouse.io/acmesecurity/jobs/42",
        official_url="https://boards.greenhouse.io/acmesecurity/jobs/42",
        application_url="https://boards.greenhouse.io/acmesecurity/jobs/42",
    )))
    job_id = outcome["job_id"]
    email_routes.scan_job(db, job_id)
    analyze_job(db, job_id, evidence())
    if verified:
        db.execute("UPDATE job SET status = 'active', last_verified_at = ? WHERE id = ?",
                   (now_iso(), job_id))
    else:
        db.execute("UPDATE job SET last_verified_at = NULL WHERE id = ?", (job_id,))
    return job_id


def _enable_rule_based(db, *, min_score=1.0):
    return workflow.set_policy(
        db,
        {"mode": "rule_based", "enabled": True, "allowed_families": ["offsec"],
         "signature_name": "Test Candidate", "min_match_score": min_score},
        confirm=workflow.AUTO_ENABLE_PHRASE,
    )


class TestStrictGates:
    def test_alert_excerpt_blocks_full_jd(self, db, settings, make_job):
        alert = ("Imported from a Indeed job-alert email. This is a partial listing; "
                 "open the original posting to confirm the full description before applying.\n"
                 "Alert excerpt: Junior Penetration Tester, Acme, Pune.")
        job_id = _make(db, make_job, description=alert)
        decision = workflow.evaluate(db, settings, job_id, strict=True)
        assert decision["eligible"] is False
        assert "full_jd" in decision["blocking_failures"]

    def test_short_description_blocks(self, db, settings, make_job):
        job_id = _make(db, make_job, description="VAPT role. Apply now at Acme.")
        decision = workflow.evaluate(db, settings, job_id, strict=True)
        assert "full_jd" in decision["blocking_failures"]

    def test_unverified_job_blocks(self, db, settings, make_job):
        job_id = _make(db, make_job, verified=False)
        decision = workflow.evaluate(db, settings, job_id, strict=True)
        assert "job_active" in decision["blocking_failures"]

    def test_closed_job_blocks(self, db, settings, make_job):
        from careerpilot.db import now_iso

        job_id = _make(db, make_job)
        db.execute("UPDATE job SET status = 'closed', last_verified_at = ? WHERE id = ?",
                   (now_iso(), job_id))
        decision = workflow.evaluate(db, settings, job_id, strict=True)
        assert "job_active" in decision["blocking_failures"]

    def test_full_jd_passes_strict(self, db, settings, make_job):
        job_id = _make(db, make_job)
        decision = workflow.evaluate(db, settings, job_id, strict=True)
        # Score may still block; the JD and liveness gates must pass.
        assert "full_jd" not in decision["blocking_failures"]
        assert "job_active" not in decision["blocking_failures"]


class TestResumeAttachmentValidation:
    def test_missing_ref(self):
        path, reason = workflow.resume_attachment({"resume_ref": None})
        assert path is None and "resume_ref" in reason

    def test_relative_ref(self):
        path, reason = workflow.resume_attachment({"resume_ref": "resume.pdf"})
        assert path is None and "not a file path" in reason

    def test_missing_file(self, tmp_path):
        path, reason = workflow.resume_attachment({"resume_ref": str(tmp_path / "nope.pdf")})
        assert path is None and "does not exist" in reason

    def test_wrong_extension(self, tmp_path):
        ref = tmp_path / "resume.docx"
        ref.write_bytes(b"not a pdf")
        path, reason = workflow.resume_attachment({"resume_ref": str(ref)})
        assert path is None and "not a PDF" in reason

    def test_bad_header(self, tmp_path):
        ref = tmp_path / "resume.pdf"
        ref.write_bytes(b"plain text pretending to be a pdf")
        path, reason = workflow.resume_attachment({"resume_ref": str(ref)})
        assert path is None and "valid PDF" in reason

    def test_empty_file(self, tmp_path):
        ref = tmp_path / "resume.pdf"
        ref.write_bytes(b"")
        path, reason = workflow.resume_attachment({"resume_ref": str(ref)})
        assert path is None and "empty" in reason

    def test_valid_pdf(self, tmp_path):
        ref = tmp_path / "Ankit_Resume.pdf"
        ref.write_bytes(PDF_BYTES)
        path, reason = workflow.resume_attachment({"resume_ref": str(ref)})
        assert path == ref and "PDF header ok" in reason


class TestGmailAttachment:
    def test_raw_message_contains_pdf(self, tmp_path):
        ref = tmp_path / "Ankit_Resume.pdf"
        ref.write_bytes(PDF_BYTES)
        raw = build_raw_message(from_addr="me@example.test", to_addr="hr@acme.test",
                               subject="Application", body="Please find my resume.",
                               attachment_path=ref)
        decoded = base64.urlsafe_b64decode(raw.encode()).decode("utf-8", "replace")
        assert "Ankit_Resume.pdf" in decoded
        assert "multipart/mixed" in decoded.lower()

    def test_raw_message_without_attachment_is_plain(self):
        raw = build_raw_message(from_addr="me@example.test", to_addr="hr@acme.test",
                               subject="Application", body="Hello.")
        decoded = base64.urlsafe_b64decode(raw.encode()).decode("utf-8", "replace")
        assert "Ankit_Resume.pdf" not in decoded


class TestQueueDryRun:
    def test_dry_run_reports_and_never_writes(self, db, settings, make_job):
        job_id = _make(db, make_job, description=(
            "Imported from a LinkedIn job-alert email. This is a partial listing; "
            "open the original posting."))
        _enable_rule_based(db)
        before = db.scalar("SELECT COUNT(*) FROM application")
        result = workflow.queue(db, settings, dry_run=True)
        assert result["dry_run"] is True
        assert "sent" not in result
        assert result["eligible"] == 0
        assert db.scalar("SELECT COUNT(*) FROM application") == before
        blocked = {item["job_id"]: item["blocking"] for item in result["jobs"]}
        assert "full_jd" in blocked[job_id]


class TestRuleBasedSend:
    def _ready(self, db, settings, job_id, tmp_path):
        workflow.set_policy(db, {"signature_name": "Test Candidate"})
        prepared = workflow.prepare(db, settings, job_id)
        assert prepared["prepared"] is True
        draft_id = prepared["draft"]["id"]
        approve_draft(db, draft_id, approver="tester", confirm="APPROVE")
        app_id = prepared["application"]["id"]
        workflow.approve(db, app_id, confirm="APPROVE")
        return app_id

    def test_send_blocked_without_resume(self, db, settings, make_job, monkeypatch):
        settings.settings["apply"] = {}  # no resume library in this test
        job_id = _make(db, make_job)
        app_id = self._ready(db, settings, job_id, None)
        _enable_rule_based(db)
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        gmail_auth._save_metadata(db, account="candidate@example.test")
        with pytest.raises(ValueError, match="resume"):
            workflow.send(db, settings, app_id, confirm="SEND", client=FakeClient(), provider="gmail_api")

    def test_send_attaches_resume(self, db, settings, make_job, tmp_path, monkeypatch):
        job_id = _make(db, make_job)
        app_id = self._ready(db, settings, job_id, tmp_path)
        resume = tmp_path / "Ankit_Resume.pdf"
        resume.write_bytes(PDF_BYTES)
        db.execute("UPDATE application SET resume_ref = ? WHERE id = ?", (str(resume), app_id))
        _enable_rule_based(db)
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        gmail_auth._save_metadata(db, account="candidate@example.test")
        client = FakeClient()
        result = workflow.send(db, settings, app_id, confirm="SEND", client=client)
        assert result["attachment"] == "Ankit_Resume.pdf"
        decoded = base64.urlsafe_b64decode(client.sent[0].encode()).decode("utf-8", "replace")
        assert "Ankit_Resume.pdf" in decoded
        row = db.one("SELECT status, applied_on FROM application WHERE id = ?", (app_id,))
        assert row["status"] == "APPLIED" and row["applied_on"]

    def test_daily_limit_blocks_after_ten(self, db, settings, make_job, tmp_path, monkeypatch):
        from datetime import date

        job_id = _make(db, make_job)
        app_id = self._ready(db, settings, job_id, tmp_path)
        resume = tmp_path / "Ankit_Resume.pdf"
        resume.write_bytes(PDF_BYTES)
        db.execute("UPDATE application SET resume_ref = ? WHERE id = ?", (str(resume), app_id))
        _enable_rule_based(db)
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        gmail_auth._save_metadata(db, account="candidate@example.test")
        today = date.today().isoformat()
        for index in range(10):
            db.execute(
                "INSERT INTO communication_log(application_id, at, direction, channel, summary) "
                "VALUES (?,?,?,?,?)",
                (app_id, f"{today}T10:{index:02d}:00+05:30", "outbound", "email", "earlier send"),
            )
        with pytest.raises(ValueError, match="Daily limit"):
            workflow.send(db, settings, app_id, confirm="SEND", provider="gmail_api",
                          client=FakeClient())

    def test_second_send_refused(self, db, settings, make_job, tmp_path, monkeypatch):
        job_id = _make(db, make_job)
        app_id = self._ready(db, settings, job_id, tmp_path)
        resume = tmp_path / "Ankit_Resume.pdf"
        resume.write_bytes(PDF_BYTES)
        db.execute("UPDATE application SET resume_ref = ? WHERE id = ?", (str(resume), app_id))
        _enable_rule_based(db)
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        gmail_auth._save_metadata(db, account="candidate@example.test")
        client = FakeClient()
        workflow.send(db, settings, app_id, confirm="SEND", client=client, provider="gmail_api")
        with pytest.raises(ValueError):
            workflow.send(db, settings, app_id, confirm="SEND", client=client, provider="gmail_api")
        assert len(client.sent) == 1
