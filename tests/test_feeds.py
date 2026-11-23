"""Alert feeds: validation, storage, single-feed test and scan."""
from __future__ import annotations

import pytest

from careerpilot import scan as scan_module
from careerpilot.models import DiscoveredJob
from careerpilot.scan import scan_feed
from careerpilot.scan import test_feed as run_feed_test
from careerpilot.store import add_feed, list_feeds, remove_feed, set_feed_enabled

FEED_URL = "https://93.184.216.34/jobs.xml"


class FakeConnector:
    def __init__(self, jobs):
        self.jobs = jobs
        self.closed = False

    def fetch_feed(self, url, title="", *, limit=100):
        return list(self.jobs)[:limit]

    def close(self):
        self.closed = True


class FakeClient:
    def close(self):
        pass


def _discovered(**overrides) -> DiscoveredJob:
    payload = {
        "source_platform": "feed",
        "source_url": "https://93.184.216.34/jobs/soc-analyst-l1",
        "official_url": "https://93.184.216.34/jobs/soc-analyst-l1",
        "application_url": "https://93.184.216.34/jobs/soc-analyst-l1",
        "company_name": "CloudSEK",
        "title": "SOC Analyst L1",
        "description": "Fresher-friendly SOC role. Python and Linux. India based.",
        "location": "Indore, India",
        "published_date": "2026-11-10",
    }
    payload.update(overrides)
    return DiscoveredJob(**payload)


@pytest.fixture()
def patched_connector(monkeypatch):
    def install(jobs):
        monkeypatch.setattr(scan_module, "PublicHTTPClient", lambda: FakeClient())
        monkeypatch.setattr(scan_module, "get_connector", lambda kind, client=None: FakeConnector(jobs))
    return install


class TestFeedStorage:
    def test_add_and_list(self, db):
        feed = add_feed(db, "Naukri SOC alert", FEED_URL)
        assert feed["id"].startswith("feed_")
        rows = list_feeds(db)
        assert len(rows) == 1
        assert rows[0]["url"] == FEED_URL
        assert rows[0]["enabled"] is True

    def test_duplicate_url_is_rejected(self, db):
        add_feed(db, "First", FEED_URL)
        with pytest.raises(ValueError, match="already registered"):
            add_feed(db, "Second", FEED_URL)

    @pytest.mark.parametrize("name, url, message", [
        ("", FEED_URL, "name is required"),
        ("Feed", "", "must start with http"),
        ("Feed", "   ", "must start with http"),
        ("Feed", "ftp://example.org/feed.xml", "must start with http"),
    ])
    def test_invalid_input_is_rejected(self, db, name, url, message):
        with pytest.raises(ValueError, match=message):
            add_feed(db, name, url)
        assert list_feeds(db) == []

    def test_empty_url_never_creates_a_record(self, db):
        with pytest.raises(ValueError):
            add_feed(db, "Placeholder", " \t\n ")
        assert list_feeds(db) == []
        assert db.one("SELECT COUNT(*) AS n FROM job_source WHERE kind = 'feed'")["n"] == 1


class TestFeedValidationWithoutNetwork:
    def test_empty_url_is_rejected_before_any_request(self):
        from careerpilot.connectors.feeds import FeedConnector
        from careerpilot.connectors.base import FetchError

        class ExplodingClient:
            def get(self, *args, **kwargs):  # pragma: no cover - must not run
                raise AssertionError("network request attempted for an empty feed URL")

        connector = FeedConnector(client=ExplodingClient())
        with pytest.raises(FetchError, match="feed URL is empty"):
            connector.fetch_feed("")
        with pytest.raises(FetchError, match="feed URL is empty"):
            connector.fetch_feed("   ")

    def test_invalid_scheme_is_rejected_with_a_clear_message(self):
        from careerpilot.connectors.feeds import FeedConnector
        from careerpilot.connectors.base import FetchError

        connector = FeedConnector(client=object())
        with pytest.raises(FetchError, match="invalid feed URL"):
            connector.fetch_feed("ftp://example.org/feed.xml")

    def test_enable_disable_and_remove(self, db):
        feed = add_feed(db, "Naukri", FEED_URL)
        assert set_feed_enabled(db, feed["id"], False)["enabled"] is False
        assert list_feeds(db)[0]["enabled"] is False
        assert set_feed_enabled(db, feed["id"], True)["enabled"] is True
        assert remove_feed(db, feed["id"])["removed"] is True
        assert list_feeds(db) == []

    def test_unknown_feed_raises(self, db):
        with pytest.raises(ValueError, match="feed not found"):
            set_feed_enabled(db, "feed_missing", False)
        with pytest.raises(ValueError, match="feed not found"):
            remove_feed(db, "feed_missing")


class TestFeedTest:
    def test_reports_sample_entries_and_updates_health(self, db, settings, patched_connector):
        feed = add_feed(db, "Naukri", FEED_URL)
        patched_connector([_discovered()])
        result = run_feed_test(db, settings, feed["id"], limit=2)
        assert result["ok"] is True
        assert result["entries"] == 1
        assert result["sample"][0]["title"] == "SOC Analyst L1"
        health = db.one("SELECT health_status FROM job_source WHERE id = ?", (feed["id"],))
        assert health["health_status"] == "healthy"

    def test_failure_is_reported_not_raised(self, db, settings, monkeypatch):
        feed = add_feed(db, "Naukri", FEED_URL)

        class BrokenConnector(FakeConnector):
            def fetch_feed(self, url, title="", *, limit=100):
                raise RuntimeError("feed unreachable")

        monkeypatch.setattr(scan_module, "PublicHTTPClient", lambda: FakeClient())
        monkeypatch.setattr(scan_module, "get_connector",
                            lambda kind, client=None: BrokenConnector([]))
        result = run_feed_test(db, settings, feed["id"])
        assert result["ok"] is False
        assert "unreachable" in result["error"]
        health = db.one("SELECT health_status, last_error FROM job_source WHERE id = ?", (feed["id"],))
        assert health["health_status"] == "error"
        assert "unreachable" in health["last_error"]


class TestFeedScan:
    def test_scan_stores_new_jobs_through_normal_pipeline(self, db, settings, patched_connector):
        feed = add_feed(db, "Naukri", FEED_URL)
        patched_connector([_discovered()])
        result = scan_feed(db, settings, feed["id"])
        assert result["status"] == "ok"
        assert result["seen"] == 1
        assert result["new"] == 1
        assert result["duplicates"] == 0
        stored = db.one("SELECT title, source_platform FROM job")
        assert stored["title"] == "SOC Analyst L1"
        assert stored["source_platform"] == "feed"
        scan_row = db.one("SELECT status, jobs_new FROM scan_history")
        assert scan_row["status"] == "ok"
        assert scan_row["jobs_new"] == 1

    def test_second_scan_is_a_duplicate(self, db, settings, patched_connector):
        feed = add_feed(db, "Naukri", FEED_URL)
        patched_connector([_discovered()])
        scan_feed(db, settings, feed["id"])
        second = scan_feed(db, settings, feed["id"])
        assert second["new"] == 0
        assert second["duplicates"] == 1
        assert db.one("SELECT COUNT(*) AS n FROM job")["n"] == 1

    def test_dry_run_stores_nothing(self, db, settings, patched_connector):
        feed = add_feed(db, "Naukri", FEED_URL)
        patched_connector([_discovered()])
        result = scan_feed(db, settings, feed["id"], dry_run=True)
        assert result["seen"] == 1
        assert db.one("SELECT COUNT(*) AS n FROM job")["n"] == 0

    def test_out_of_scope_location_is_filtered(self, db, settings, patched_connector):
        feed = add_feed(db, "Naukri", FEED_URL)
        patched_connector([_discovered(location="Austin, Texas, United States",
                                       title="SOC Analyst L1",
                                       source_url="https://93.184.216.34/jobs/2",
                                       official_url="https://93.184.216.34/jobs/2")])
        result = scan_feed(db, settings, feed["id"])
        assert result["filtered"] == 1
        assert result["new"] == 0
