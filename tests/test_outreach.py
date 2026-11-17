"""Outreach drafts are local-only, approval-gated and never auto-sent."""
from __future__ import annotations

from pathlib import Path

import pytest

from careerpilot.normalize import normalize_job
from careerpilot.outreach import (
    approve_draft,
    draft_outreach,
    export_eml,
    get_draft,
    list_drafts,
    mark_sent_manually,
    record_reply,
    send_approved,
    smtp_configured,
    update_draft,
)
from careerpilot.store import store_job
from careerpilot.tracker import create_application


@pytest.fixture()
def application(db, make_job):
    outcome = store_job(db, normalize_job(make_job()))
    return create_application(db, outcome["job_id"])["application"]


@pytest.fixture()
def draft(db, settings, application):
    return draft_outreach(
        db, settings, application["id"], "hr_intro",
        recipient_email="recruiter@acme.test", recipient_name="Priya",
    )


class TestDrafting:
    def test_draft_is_not_sent(self, db, settings, application):
        created = draft_outreach(
            db, settings, application["id"], "hr_intro",
            recipient_email="recruiter@acme.test", recipient_name="Priya",
        )
        assert created["status"] == "draft"
        assert created["channel"] == "email"
        assert "Acme Security" in created["body"]
        assert "Security Analyst" in created["body"]
        assert created["source_refs"]["application_id"] == application["id"]

    def test_unknown_kind_is_rejected(self, db, settings, application):
        with pytest.raises(ValueError):
            draft_outreach(db, settings, application["id"], "cold_mass_mail")

    def test_follow_up_without_prior_contact_becomes_intro(self, db, settings, application):
        created = draft_outreach(
            db, settings, application["id"], "follow_up",
            recipient_email="recruiter@acme.test",
        )
        assert "Following up" not in created["subject"]
        assert "Interest in" in created["subject"]

    def test_thank_you_requires_an_interview(self, db, settings, application):
        with pytest.raises(ValueError):
            draft_outreach(db, settings, application["id"], "thank_you",
                           recipient_email="recruiter@acme.test")

    def test_linkedin_note_is_short(self, db, settings, application):
        created = draft_outreach(
            db, settings, application["id"], "linkedin_note",
            recipient_email=None, channel="linkedin",
        )
        assert len(created["body"]) <= 280
        assert created["channel"] == "linkedin"


class TestApprovalGate:
    def test_approval_requires_exact_confirmation(self, db, draft):
        with pytest.raises(ValueError):
            approve_draft(db, draft["id"], approver="tester", confirm="yes")
        approved = approve_draft(db, draft["id"], approver="tester", confirm="APPROVE")
        assert approved["status"] == "approved"
        assert approved["approved_by"] == "tester"

    def test_approval_requires_recipient(self, db, settings, application):
        created = draft_outreach(db, settings, application["id"], "hr_intro")
        with pytest.raises(ValueError):
            approve_draft(db, created["id"], approver="tester", confirm="APPROVE")

    def test_approved_drafts_cannot_be_edited(self, db, draft):
        approve_draft(db, draft["id"], approver="tester", confirm="APPROVE")
        with pytest.raises(ValueError):
            update_draft(db, draft["id"], body="rewritten")

    def test_drafts_are_listed_and_readable(self, db, draft):
        assert get_draft(db, draft["id"])["subject"] == draft["subject"]
        assert [d["id"] for d in list_drafts(db, application_id=draft["application_id"])] == [draft["id"]]


class TestExportAndSending:
    def test_eml_export_writes_a_file(self, db, settings, draft):
        path = Path(export_eml(db, draft["id"], settings.data_dir / "outreach"))
        assert path.exists()
        content = path.read_text(encoding="utf-8")
        assert "recruiter@acme.test" in content
        assert draft["subject"] in content
        assert oct(path.stat().st_mode)[-3:] == "600"

    def test_eml_export_requires_recipient(self, db, settings, application):
        created = draft_outreach(db, settings, application["id"], "hr_intro")
        with pytest.raises(ValueError):
            export_eml(db, created["id"], settings.data_dir / "outreach")

    def test_manual_send_requires_approval_and_confirmation(self, db, draft):
        with pytest.raises(ValueError):
            mark_sent_manually(db, draft["id"], confirm="SENT")
        approve_draft(db, draft["id"], approver="tester", confirm="APPROVE")
        with pytest.raises(ValueError):
            mark_sent_manually(db, draft["id"], confirm="yes")
        sent = mark_sent_manually(db, draft["id"], confirm="SENT")
        assert sent["status"] == "sent"
        assert sent["send_method"] == "manual"

    def test_smtp_is_not_configured_by_default(self, monkeypatch):
        for key in ("CAREERPILOT_SMTP_HOST", "CAREERPILOT_SMTP_USER", "CAREERPILOT_SMTP_PASSWORD"):
            monkeypatch.delenv(key, raising=False)
        assert smtp_configured() is False

    def test_send_is_blocked_when_smtp_is_absent(self, db, draft, monkeypatch):
        for key in ("CAREERPILOT_SMTP_HOST", "CAREERPILOT_SMTP_USER", "CAREERPILOT_SMTP_PASSWORD"):
            monkeypatch.delenv(key, raising=False)
        approve_draft(db, draft["id"], approver="tester", confirm="APPROVE")
        with pytest.raises(ValueError, match="not configured"):
            send_approved(db, draft["id"], confirm="SEND")

    def test_send_requires_exact_confirmation(self, db, draft):
        with pytest.raises(ValueError, match="confirm='SEND'"):
            send_approved(db, draft["id"], confirm="send")

    def test_reply_requires_a_sent_draft(self, db, draft):
        with pytest.raises(ValueError):
            record_reply(db, draft["id"], "They replied")
        approve_draft(db, draft["id"], approver="tester", confirm="APPROVE")
        mark_sent_manually(db, draft["id"], confirm="SENT")
        replied = record_reply(db, draft["id"], "Recruiter asked for availability")
        assert replied["status"] == "replied"
