"""Shared test fixtures.

Every test runs against a temporary data directory. No test touches the real
``~/careerpilot-data`` directory, the Resume Harness, or the network.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from careerpilot.config import get_settings, reset_settings
from careerpilot.db import Database, ensure_data_dirs
from careerpilot.models import DiscoveredJob
from careerpilot.store import seed_companies, seed_preferences, seed_sources


@pytest.fixture(autouse=True)
def _isolate_composio_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Never read the operator's real Composio key or environment in a test."""
    monkeypatch.setenv("CAREERPILOT_COMPOSIO_KEY_FILE", str(tmp_path / "no-composio-key"))
    monkeypatch.delenv("COMPOSIO_API_KEY", raising=False)
    monkeypatch.delenv("COMPOSIO_CONNECTED_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("COMPOSIO_API_BASE", raising=False)


@pytest.fixture()
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data = tmp_path / "data"
    # Never inherit the operator's real credentials from .env: every test is
    # offline and starts from "nothing connected".
    for name in (
        "CAREERPILOT_GMAIL_CLIENT_FILE",
        "CAREERPILOT_GMAIL_TOKEN_PATH",
        "CAREERPILOT_GMAIL_ACCOUNT",
        "CAREERPILOT_GMAIL_SEND_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CAREERPILOT_DATA_DIR", str(data))
    monkeypatch.setenv("CAREERPILOT_DASHBOARD_USER", "tester")
    monkeypatch.setenv("CAREERPILOT_DASHBOARD_PASSWORD", "a-long-test-password")
    monkeypatch.setenv("CAREERPILOT_SESSION_SECRET", "test-session-secret-0123456789")
    monkeypatch.setenv("RESUME_HARNESS_DIR", str(tmp_path / "harness-missing"))
    reset_settings()
    cfg = get_settings()
    ensure_data_dirs(cfg.data_dir)
    yield cfg
    reset_settings()


@pytest.fixture()
def db(settings):
    database = Database(settings.db_path)
    database.initialize()
    seed_sources(database, settings)
    seed_companies(database, settings)
    seed_preferences(database, settings)
    return database


@pytest.fixture()
def make_job():
    def factory(**overrides) -> DiscoveredJob:
        payload = {
            "source_platform": "greenhouse",
            "source_url": "https://boards.greenhouse.io/acme/jobs/1",
            "company_name": "Acme Security",
            "title": "Security Analyst",
            "description": "We need a security analyst with Python and Linux experience.",
            "location": "Bengaluru, India",
            "official_url": "https://boards.greenhouse.io/acme/jobs/1",
            "application_url": "https://boards.greenhouse.io/acme/jobs/1",
        }
        payload.update(overrides)
        return DiscoveredJob(**payload)

    return factory
