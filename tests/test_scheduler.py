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
        value = next_run(settings, db)
        parsed = datetime.fromisoformat(value)
        assert parsed.tzinfo is not None
        assert parsed.utcoffset().total_seconds() == 5.5 * 3600
        assert parsed > datetime.now(parsed.tzinfo)

    def test_daily_mode_still_obeys_the_configured_time(self, db, settings):
        settings.settings.setdefault("scheduler", {})["mode"] = "daily"
        settings.settings["scheduler"]["time"] = "08:30"
        parsed = datetime.fromisoformat(next_run(settings, db))
        assert parsed.strftime("%H:%M") == "08:30"

    def test_when_available_mode_checks_hourly(self, db, settings):
        data = status(db, settings)
        assert data["mode"] == "when_available"
        assert data["min_interval_hours"] == 24.0
        parsed = datetime.fromisoformat(data["next_run"])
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


class TestWhenAvailableSchedule:
    """The timer ticks hourly; a full run starts only when the day is up."""

    def _set_last_success(self, db, value: str) -> None:
        db.execute("UPDATE scheduler_state SET last_success_at = ? WHERE id = 1", (value,))

    def test_recent_success_blocks_the_hourly_tick(self, db, settings, monkeypatch):
        from careerpilot.db import now_iso
        from careerpilot.scheduler import interval_block, run_daily

        self._set_last_success(db, now_iso())
        assert "still within 24h" in interval_block(db, settings)
        monkeypatch.setattr("careerpilot.scheduler.scan_jobs",
                            lambda *a, **k: pytest.fail("scan must not run"))
        data = run_daily(db, settings, respect_interval=True)
        assert data["status"] == "skipped"
        assert "still within 24h" in data["reason"]

    def test_expired_interval_is_allowed(self, db, settings):
        from datetime import timedelta

        from careerpilot.scheduler import TZ, due_at, interval_block

        old = (datetime.now(TZ) - timedelta(hours=25)).isoformat(timespec="seconds")
        self._set_last_success(db, old)
        assert interval_block(db, settings) is None
        assert datetime.fromisoformat(due_at(db, settings)) < datetime.now(TZ)

    def test_a_hand_run_ignores_the_interval(self, db, settings, monkeypatch):
        from careerpilot.db import now_iso
        from careerpilot.scheduler import run_daily

        self._set_last_success(db, now_iso())

        def boom(*a, **k):
            raise RuntimeError("scan reached")

        monkeypatch.setattr("careerpilot.scheduler.scan_jobs", boom)
        data = run_daily(db, settings)
        assert data["status"] == "error"
        assert "scan reached" in data["error"]

    def test_units_tick_hourly_with_the_guard(self, settings, tmp_path):
        from careerpilot.scheduler import render_units

        units = render_units(tmp_path, settings)
        assert "OnCalendar=hourly" in units["timer"]
        assert "Persistent=true" in units["timer"]
        assert "scheduler run --respect-interval" in units["service"]

    def test_daily_mode_renders_one_fixed_time(self, settings, tmp_path):
        from careerpilot.scheduler import render_units

        settings.settings.setdefault("scheduler", {})["mode"] = "daily"
        settings.settings["scheduler"]["time"] = "08:30"
        units = render_units(tmp_path, settings)
        assert "OnCalendar=*-*-* 08:30:00" in units["timer"]
        assert "--respect-interval" not in units["service"]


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
