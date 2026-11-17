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
