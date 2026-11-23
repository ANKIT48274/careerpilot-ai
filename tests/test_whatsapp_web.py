"""Local WhatsApp Web notifier: digest text and safe failure paths (offline)."""
from __future__ import annotations

import pytest

from careerpilot import whatsapp_web


class TestNumberHandling:
    def test_digits_strips_formatting(self):
        assert whatsapp_web.digits("+91 81035-48282") == "918103548282"

    def test_mask_hides_the_middle(self):
        masked = whatsapp_web.mask("918103548282")
        assert masked.startswith("+91")
        assert masked.endswith("8282")
        assert "0354" not in masked

    def test_missing_number_is_reported(self, monkeypatch, tmp_path):
        monkeypatch.delenv(whatsapp_web.NUMBER_FLAG, raising=False)
        monkeypatch.setattr(whatsapp_web, "PROFILE_ROOT", tmp_path / "wa")
        assert whatsapp_web.configured_number() == ""
        state = whatsapp_web.status()
        assert state["number_configured"] is False
        assert state["logged_in"] is False


class TestSendGuards:
    def test_send_requires_a_number(self, monkeypatch):
        monkeypatch.delenv(whatsapp_web.NUMBER_FLAG, raising=False)
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="not set"):
            whatsapp_web.send_text("hello")

    def test_send_requires_a_saved_session(self, monkeypatch, tmp_path):
        monkeypatch.setenv(whatsapp_web.NUMBER_FLAG, "918103548282")
        monkeypatch.setattr(whatsapp_web, "PROFILE_ROOT", tmp_path / "wa")
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="login"):
            whatsapp_web.send_text("hello")

    def test_empty_text_is_refused(self, monkeypatch, tmp_path):
        monkeypatch.setenv(whatsapp_web.NUMBER_FLAG, "918103548282")
        monkeypatch.setattr(whatsapp_web, "PROFILE_ROOT", tmp_path / "wa")
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="empty"):
            whatsapp_web.send_text("   ")


class TestDigestText:
    def test_digest_names_new_jobs_and_the_dashboard(self, db, settings):
        text = whatsapp_web.digest_text(db, settings)
        assert "CareerPilot" in text
        assert "Naye jobs: 0" in text
        assert "http://127.0.0.1:8765" in text

    def test_digest_lists_a_strong_match(self, db, settings, make_job):
        from careerpilot.matching import analyze_job
        from careerpilot.models import CandidateEvidence
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern",
            description="Python, Linux, Burp Suite, Nmap, web application security.",
        )))
        analyze_job(db, outcome["job_id"], CandidateEvidence(
            source="manual", revision="test-wa", skills=[
                "Python", "Linux", "Burp Suite", "Nmap", "Web application security"],
            projects=[{"title": "ShadowAI", "technologies": ["Python"]}],
            total_experience_months=6, internship_months=6,
        ))
        text = whatsapp_web.digest_text(db, settings)
        assert "Acme Security" in text


class TestSchedulerHook:
    def test_skipped_when_switched_off(self, db, settings):
        from careerpilot.scheduler import _notify_whatsapp_web

        settings.settings.setdefault("notifications", {})["whatsapp_web"] = False
        data = _notify_whatsapp_web(db, settings)
        assert data["status"] == "skipped"
        assert "off" in data["reason"]

    def test_send_failure_is_reported_not_raised(self, db, settings, monkeypatch):
        from careerpilot.scheduler import _notify_whatsapp_web

        settings.settings.setdefault("notifications", {})["whatsapp_web"] = True
        monkeypatch.setenv(whatsapp_web.NUMBER_FLAG, "918103548282")

        def boom(text):
            raise whatsapp_web.WhatsAppWebError("session expired")

        monkeypatch.setattr(whatsapp_web, "send_text", boom)
        data = _notify_whatsapp_web(db, settings)
        assert data["status"] == "error"
        assert "session" in data["reason"]


class TestApplyLinks:
    def test_published_email_becomes_a_mailto_link(self):
        link = whatsapp_web._apply_link({"title": "VAPT Intern"}, "hr@acme.test")
        assert link.startswith("mailto:hr@acme.test?subject=")

    def test_official_url_is_used_without_an_email(self):
        link = whatsapp_web._apply_link(
            {"official_url": "https://boards.greenhouse.io/acme/jobs/1"}, None)
        assert link == "https://boards.greenhouse.io/acme/jobs/1"

    def test_source_url_is_the_last_resort(self):
        link = whatsapp_web._apply_link(
            {"source_url": "https://www.linkedin.com/jobs/view/123"}, None)
        assert link.endswith("/123")

    def test_manual_sources_have_no_link(self):
        assert whatsapp_web._apply_link({"source_url": "manual://linkedin/abc"}, None) is None


class TestFullJobList:
    def test_every_relevant_job_is_listed(self, db, settings, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        for index in range(3):
            store_job(db, normalize_job(make_job(
                title="VAPT Intern", company_name=f"Acme {index}",
                source_url=f"https://acme.test/jobs/{index}",
                official_url=f"https://acme.test/jobs/{index}",
                application_url=f"https://acme.test/jobs/{index}",
            )))
        text = whatsapp_web.digest_text(db, settings)
        for index in range(3):
            assert f"Acme {index}" in text
            assert f"https://acme.test/jobs/{index}" in text

    def test_unrelated_low_score_jobs_are_left_out(self, db, settings, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        store_job(db, normalize_job(make_job(
            title="Sales Executive", company_name="Shopmart",
            description="Retail sales targets and customer billing.",
            source_url="https://shopmart.test/jobs/1",
            official_url="https://shopmart.test/jobs/1",
            application_url="https://shopmart.test/jobs/1",
        )))
        text = whatsapp_web.digest_text(db, settings)
        assert "Shopmart" not in text
