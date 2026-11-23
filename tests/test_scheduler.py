"""Scheduler state, next-run calculation and safety defaults."""
from __future__ import annotations

from datetime import datetime

import pytest

from careerpilot.scheduler import disable, enable, next_run, status


class TestStatus:
    def test_defaults_are_disabled(self, db, settings):
        data = status(db, settings)
        assert data["enabled"] is False
        assert data["configured_time"] == "08:30"
        assert data["timezone"] == "Asia/Kolkata"
        assert data["missed_runs"] == 0
        assert "next_run" in data

    def test_next_run_is_timezone_aware_and_future(self, db, settings):
        value = next_run(settings)
        parsed = datetime.fromisoformat(value)
        assert parsed.tzinfo is not None
        assert parsed.strftime("%H:%M") == "08:30"
        assert parsed.utcoffset().total_seconds() == 5.5 * 3600
        assert parsed > datetime.now(parsed.tzinfo)


class TestEnableRequiresConfirmation:
    def test_wrong_phrase_is_rejected(self, db, settings):
        with pytest.raises(ValueError):
            enable(settings.data_dir.parent, settings, db, confirm="yes")

    def test_default_phrase_is_rejected(self, db, settings):
        with pytest.raises(ValueError):
            enable(settings.data_dir.parent, settings, db, confirm="ENABLE")

    def test_disable_requires_phrase(self, db, settings):
        with pytest.raises(ValueError):
            disable(db, settings, confirm="off")


class TestDailyAutoApply:
    def test_skipped_when_no_rule_based_policy(self, db, settings):
        from careerpilot.scheduler import _run_auto_apply

        data = _run_auto_apply(db, settings)
        assert data["status"] == "skipped"
        assert "rule_based" in data["reason"]

    def test_switch_off_never_touches_the_queue(self, db, settings, monkeypatch):
        from careerpilot.scheduler import _run_auto_apply

        settings.settings.setdefault("scheduler", {})["auto_apply"] = False
        monkeypatch.setattr(
            "careerpilot.apply.queue",
            lambda *a, **k: pytest.fail("queue must not run when the switch is off"))
        data = _run_auto_apply(db, settings)
        assert data["status"] == "skipped"
        assert "auto_apply" in data["reason"]

    def test_enabled_policy_runs_the_queue_with_send(self, db, settings, monkeypatch):
        from careerpilot.apply import set_policy
        from careerpilot.scheduler import _run_auto_apply

        set_policy(db, {
            "mode": "rule_based", "enabled": True,
            "allowed_families": ["offsec"], "signature_name": "Test Candidate",
        }, confirm="ENABLE AUTO APPLY")
        seen = {}

        def fake_queue(db_, settings_, *, confirm=None, dry_run=False):
            seen["confirm"] = confirm
            seen["dry_run"] = dry_run
            return {"sent": [], "blocked": []}

        monkeypatch.setattr("careerpilot.apply.queue", fake_queue)
        data = _run_auto_apply(db, settings)
        assert seen == {"confirm": "SEND", "dry_run": False}
        assert data["status"] == "ok"

    def test_queue_failure_is_reported_not_raised(self, db, settings, monkeypatch):
        from careerpilot.apply import set_policy
        from careerpilot.scheduler import _run_auto_apply

        set_policy(db, {
            "mode": "rule_based", "enabled": True,
            "allowed_families": ["offsec"], "signature_name": "Test Candidate",
        }, confirm="ENABLE AUTO APPLY")

        def boom(*a, **k):
            raise ValueError("gmail token expired")

        monkeypatch.setattr("careerpilot.apply.queue", boom)
        data = _run_auto_apply(db, settings)
        assert data["status"] == "error"
        assert "gmail" in data["reason"]


class TestDailyAtsApply:
    """The ATS step must reach the policy check, not die on a missing import."""

    def test_skipped_when_no_rule_based_policy(self, db, settings):
        from careerpilot.scheduler import _run_ats_apply

        data = _run_ats_apply(db, settings)
        assert data["status"] == "skipped"
        assert "rule_based" in data["reason"]

    def test_switch_off_never_opens_a_form(self, db, settings, monkeypatch):
        from careerpilot.scheduler import _run_ats_apply

        settings.settings.setdefault("apply", {}).setdefault("ats", {})["enabled"] = False
        monkeypatch.setattr("careerpilot.ats.run",
                            lambda *a, **k: pytest.fail("ats.run must not run when off"))
        data = _run_ats_apply(db, settings)
        assert data["status"] == "skipped"
        assert "enabled" in data["reason"]

    def test_enabled_policy_runs_the_queue_with_send(self, db, settings, monkeypatch):
        from careerpilot.apply import set_policy
        from careerpilot.scheduler import _run_ats_apply

        set_policy(db, {
            "mode": "rule_based", "enabled": True,
            "allowed_families": ["offsec"], "signature_name": "Test Candidate",
        }, confirm="ENABLE AUTO APPLY")
        settings.settings.setdefault("apply", {}).setdefault("ats", {}).update(
            {"enabled": True, "submit": True})
        seen = {}

        def fake_run(db_, settings_, *, submit=None, confirm=None, limit=None, **kwargs):
            seen.update({"submit": submit, "confirm": confirm, "limit": limit})
            return {"attempted": 1, "submitted": 1, "blocked": 0}

        monkeypatch.setattr("careerpilot.ats.run", fake_run)
        data = _run_ats_apply(db, settings)
        assert seen["submit"] is True
        assert seen["confirm"] == "SEND"
        assert data["status"] == "ok"
        assert data["submitted"] == 1

    def test_failure_is_reported_not_raised(self, db, settings, monkeypatch):
        from careerpilot.apply import set_policy
        from careerpilot.scheduler import _run_ats_apply

        set_policy(db, {
            "mode": "rule_based", "enabled": True,
            "allowed_families": ["offsec"], "signature_name": "Test Candidate",
        }, confirm="ENABLE AUTO APPLY")
        settings.settings.setdefault("apply", {}).setdefault("ats", {}).update(
            {"enabled": True, "submit": True})
        monkeypatch.setattr("careerpilot.ats.run",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("browser crashed")))
        data = _run_ats_apply(db, settings)
        assert data["status"] == "error"
        assert "browser crashed" in data["reason"]


class TestDailyAlertIngestion:
    def test_skipped_when_gmail_is_not_connected(self, db, settings):
        from careerpilot.scheduler import _ingest_alerts

        data = _ingest_alerts(db, settings)
        assert data["status"] == "skipped"
        assert "Gmail" in data["reason"]

    def test_sync_failure_is_reported_not_raised(self, db, settings, monkeypatch):
        from careerpilot.scheduler import _ingest_alerts

        monkeypatch.setattr("careerpilot.gmail.auth.status",
                            lambda *a, **k: {"connected": True})
        monkeypatch.setattr("careerpilot.gmail.alerts.sync_alerts",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("quota")))
        data = _ingest_alerts(db, settings)
        assert data["status"] == "error"
        assert "quota" in data["reason"]


class TestDailyRouteScan:
    def test_published_email_is_recorded_before_the_queue(self, db, make_job):
        from careerpilot import email_routes
        from careerpilot.normalize import normalize_job
        from careerpilot.scheduler import _scan_email_routes
        from careerpilot.store import store_job

        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern",
            description="Send your resume to careers@acmesecurity.test today.",
            company_name="Acme Security",
        )))
        data = _scan_email_routes(db)
        assert data["status"] == "ok"
        assert data["routes"] >= 1
        assert email_routes.verified_route(db, outcome["job_id"]) is not None

    def test_job_without_an_address_records_no_route(self, db, make_job):
        from careerpilot import email_routes
        from careerpilot.normalize import normalize_job
        from careerpilot.scheduler import _scan_email_routes
        from careerpilot.store import store_job

        outcome = store_job(db, normalize_job(make_job(
            title="SOC Analyst", description="Apply on our careers portal.",
            company_name="Acme Security",
        )))
        _scan_email_routes(db)
        assert email_routes.verified_route(db, outcome["job_id"]) is None
