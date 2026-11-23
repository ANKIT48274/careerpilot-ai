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
