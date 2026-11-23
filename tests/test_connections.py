"""Connection matrix: implemented is never reported as connected."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from careerpilot import connections, source_matrix
from careerpilot.security import COOKIE_NAME, SessionManager
from careerpilot.web import app as webapp

CONNECTED_STATES = {"CONNECTED", "AUTHORIZED", "LIVE_TESTED"}
NON_CONNECTED_STATES = {"IMPLEMENTED", "PARTIALLY_AVAILABLE", "BLOCKED", "NOT_AVAILABLE"}


@pytest.fixture(autouse=True)
def _reset_probe():
    connections.reset_probe_cache()
    yield
    connections.reset_probe_cache()


@pytest.fixture()
def matrix(db, settings):
    return connections.build(settings, db, probe_harness=False)


def _row(matrix, platform_id):
    return next(row for row in matrix["rows"] if row["id"] == platform_id)


class TestRegistry:
    def test_every_configured_source_is_reported(self, matrix):
        ids = {row["id"] for row in matrix["rows"]}
        for source in source_matrix.SOURCES:
            if source["id"] == "gmail_alerts":
                assert "gmail" in ids
                continue
            assert source["id"] in ids

    def test_services_are_reported(self, matrix):
        ids = {row["id"] for row in matrix["rows"]}
        assert {"gmail", "resume_harness", "whatsapp", "scheduler"} <= ids

    def test_status_vocabulary_is_fixed(self, matrix):
        assert set(matrix["status_legend"]) == {
            "LIVE_TESTED", "AUTHORIZED", "CONNECTED", "CONFIGURED", "IMPLEMENTED",
            "PARTIALLY_AVAILABLE", "BLOCKED", "NOT_AVAILABLE",
        }
        for row in matrix["rows"]:
            assert row["state"] in matrix["status_legend"]


class TestHonesty:
    def test_no_platform_claims_connected_without_a_connection(self, matrix):
        for row in matrix["rows"]:
            if row["state"] in CONNECTED_STATES:
                assert row["implemented"] is True
            if row["state"] == "CONNECTED":
                assert row["connected"] is True
            if row["state"] == "LIVE_TESTED":
                assert row["live_tested"] is True
            if row["connected"] is False and row["state"] in CONNECTED_STATES:
                raise AssertionError(f"{row['id']} claims {row['state']} while disconnected")

    def test_portals_without_an_api_are_partially_available(self, matrix):
        for portal in ("naukri", "linkedin", "indeed", "foundit", "hirist",
                       "timesjobs", "freshersworld", "instahyre", "cutshort",
                       "iimjobs", "apna", "wellfound", "workday"):
            row = _row(matrix, portal)
            assert row["state"] == "PARTIALLY_AVAILABLE", portal
            assert row["missing"], portal

    def test_automated_sources_are_live_tested_only_when_recorded(self, matrix):
        for source in source_matrix.SOURCES:
            if source["id"] in {"gmail_alerts"}:
                continue
            row = _row(matrix, source["id"])
            if source["id"] in {"naukri", "linkedin"}:
                continue
            if row["id"] in {"instahyre", "cutshort", "iimjobs", "apna", "wellfound", "workday"}:
                continue
            if row["id"] == "feeds" and not row["configured"]:
                # The seeded feed placeholder is not a configured pipeline.
                assert row["live_tested"] is False
                continue
            assert row["live_tested"] is bool(source.get("live_tested")), source["id"]

    def test_gmail_is_not_connected_without_a_token(self, matrix):
        row = _row(matrix, "gmail")
        assert row["connected"] is False
        assert row["authorized"] is False
        assert row["state"] == "PARTIALLY_AVAILABLE"
        assert any("OAuth" in item or "consent" in item for item in row["missing"])

    def test_whatsapp_never_claims_a_connection(self, matrix):
        row = _row(matrix, "whatsapp")
        assert row["connected"] is False
        assert row["authorized"] is False
        assert row["capabilities"]["web_automation"] is False

    def test_scheduler_is_off_until_enabled(self, matrix):
        row = _row(matrix, "scheduler")
        assert row["capabilities"]["enabled"] is False
        assert row["state"] != "LIVE_TESTED"
        assert row["missing"]


class TestFailedRunsWithdrawClaims:
    def test_a_failed_last_run_is_not_reported_as_live_tested(self, db, settings):
        from careerpilot.store import add_feed

        add_feed(db, "Alert feed", "https://example.org/jobs.xml")
        db.execute(
            "UPDATE job_source SET health_status = 'error', last_error = 'blocked URL (empty URL)' "
            "WHERE id = 'feeds'"
        )
        matrix = connections.build(settings, db, probe_harness=False)
        row = _row(matrix, "feeds")
        assert row["live_tested"] is False
        assert row["state"] == "PARTIALLY_AVAILABLE"
        assert any("empty URL" in item for item in row["missing"])
        assert row["action"]

    def test_an_empty_feed_registry_is_not_a_failed_run(self, db, settings):
        db.execute(
            "UPDATE job_source SET health_status = 'error', last_error = 'blocked URL (empty URL)' "
            "WHERE id = 'feeds'"
        )
        row = _row(connections.build(settings, db, probe_harness=False), "feeds")
        assert row["configured"] is False
        assert row["state"] == "PARTIALLY_AVAILABLE"
        assert all("empty URL" not in item for item in row["missing"])
        assert any("No candidate-supplied alert feed" in item for item in row["missing"])

    def test_a_healthy_source_keeps_its_live_tested_state(self, db, settings):
        db.execute(
            "UPDATE job_source SET health_status = 'healthy', last_error = NULL, "
            "last_ok_at = '2026-11-18T08:00:00+05:30' WHERE id = 'greenhouse'"
        )
        row = _row(connections.build(settings, db, probe_harness=False), "greenhouse")
        assert row["live_tested"] is True
        assert row["state"] == "LIVE_TESTED"


class TestSummary:
    def test_summary_counts_match_the_rows(self, matrix):
        rows = matrix["rows"]
        summary = matrix["summary"]
        assert summary["platforms"] == len(rows)
        assert summary["configured"] == sum(1 for r in rows if r["configured"])
        assert summary["connected"] == sum(1 for r in rows if r["connected"])
        assert summary["live_tested"] == sum(1 for r in rows if r["live_tested"])
        assert summary["needs_action"] == sum(1 for r in rows if r["missing"])

    def test_summary_helper_is_cheap_and_consistent(self, db, settings):
        summary = connections.summary(settings, db)
        assert "operational_ids" in summary
        assert summary["platforms"] >= 20


class TestWeb:
    @pytest.fixture()
    def client(self, settings, monkeypatch):
        monkeypatch.setattr(webapp, "settings", settings)
        with TestClient(webapp.app, follow_redirects=False) as test_client:
            yield test_client

    def _cookies(self, settings):
        manager = SessionManager(settings.session_secret)
        token, _data = manager.issue(settings.dashboard_user)
        return {COOKIE_NAME: token}

    def test_page_requires_authentication(self, client):
        response = client.get("/connections")
        assert response.status_code == 303
        assert response.headers["location"] == "/login"

    def test_page_renders_every_platform(self, client, settings):
        response = client.get("/connections", cookies=self._cookies(settings))
        assert response.status_code == 200
        for name in ("Gmail", "Resume Harness", "Naukri", "LinkedIn", "Indeed India",
                     "WhatsApp", "Daily scheduler"):
            assert name in response.text

    def test_api_returns_the_matrix(self, client, settings):
        response = client.get("/api/connections", cookies=self._cookies(settings))
        assert response.status_code == 200
        data = response.json()
        assert data["rows"]
        assert data["summary"]["platforms"] == len(data["rows"])
        assert data["schema_version"] >= 5
