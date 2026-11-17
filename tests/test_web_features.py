"""Dashboard coverage for preferences, alert feeds, preparation and filters."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from careerpilot import scan as scan_module
from careerpilot.models import DiscoveredJob
from careerpilot.normalize import normalize_job
from careerpilot.security import COOKIE_NAME, SessionManager
from careerpilot.store import (
    candidate_preferences,
    ensure_company,
    list_feeds,
    store_job,
)
from careerpilot.tracker import create_application, get_application
from careerpilot.web import app as webapp


@pytest.fixture()
def client(settings, monkeypatch):
    monkeypatch.setattr(webapp, "settings", settings)
    webapp.LOGIN_ATTEMPTS.clear()
    with TestClient(webapp.app, follow_redirects=False) as test_client:
        yield test_client


@pytest.fixture()
def auth(settings):
    manager = SessionManager(settings.session_secret)
    token, data = manager.issue(settings.dashboard_user)
    return {COOKIE_NAME: token}, data.csrf


def _get(client, auth, path):
    cookies, _ = auth
    return client.get(path, cookies=cookies)


def _post(client, auth, path, data=None):
    cookies, csrf = auth
    payload = {"_csrf": csrf}
    payload.update(data or {})
    return client.post(path, data=payload, cookies=cookies)


class TestPreferencesPage:
    def test_requires_authentication(self, client):
        response = client.get("/settings")
        assert response.status_code == 303
        assert response.headers["location"] == "/login"

    def test_renders_locations_roles_and_modes(self, client, auth):
        response = _get(client, auth, "/settings")
        assert response.status_code == 200
        assert "Search preferences" in response.text
        assert "Indore, Madhya Pradesh, India" in response.text
        assert "VAPT Engineer" in response.text
        assert 'name="work_modes"' in response.text

    def test_post_without_csrf_is_rejected(self, client, auth):
        cookies, _ = auth
        response = client.post("/settings", data={"locations": "Remote"}, cookies=cookies)
        assert response.status_code == 400

    def test_save_persists_preferences(self, client, auth, db):
        response = _post(client, auth, "/settings", {
            "locations": "Indore, Madhya Pradesh, India\nRemote",
            "roles": "SOC Analyst L1\nSecurity Analyst",
            "work_modes": ["remote", "hybrid"],
            "primary_labels": "fresher, junior",
            "primary_max_years": "1",
            "secondary_min_years": "1",
            "secondary_max_years": "3",
            "include_secondary": "on",
            "freshness_days": "14",
        })
        assert response.status_code == 303
        assert response.headers["location"].startswith("/settings?saved=1")
        stored = candidate_preferences(db)
        assert stored["roles"] == ["SOC Analyst L1", "Security Analyst"]
        assert stored["work_modes"] == ["remote", "hybrid"]
        assert stored["freshness_days"] == 14

    def test_invalid_input_shows_an_error(self, client, auth, db):
        response = _post(client, auth, "/settings", {
            "locations": "  ",
            "roles": "SOC Analyst L1",
            "work_modes": ["remote"],
            "freshness_days": "30",
        })
        assert response.status_code == 200
        assert "At least one search location" in response.text
        assert candidate_preferences(db)["freshness_days"] == 60

    def test_saved_banner_is_shown(self, client, auth):
        response = _get(client, auth, "/settings?saved=1")
        assert "Preferences saved" in response.text


FEED_URL = "https://93.184.216.34/jobs.xml"


class FakeConnector:
    def __init__(self, jobs):
        self.jobs = jobs

    def fetch_feed(self, url, title="", *, limit=100):
        return list(self.jobs)[:limit]

    def close(self):
        pass


class FakeClient:
    def close(self):
        pass


@pytest.fixture()
def fake_feed(monkeypatch):
    jobs = [DiscoveredJob(
        source_platform="feed",
        source_url="https://93.184.216.34/jobs/soc-analyst-l1",
        official_url="https://93.184.216.34/jobs/soc-analyst-l1",
        application_url="https://93.184.216.34/jobs/soc-analyst-l1",
        company_name="CloudSEK",
        title="SOC Analyst L1",
        description="Fresher-friendly SOC role. Python and Linux. India based.",
        location="Indore, India",
        published_date=date.today().isoformat(),
    )]
    monkeypatch.setattr(scan_module, "PublicHTTPClient", lambda: FakeClient())
    monkeypatch.setattr(scan_module, "get_connector", lambda kind, client=None: FakeConnector(jobs))
    return jobs


class TestFeedsPage:
    def test_requires_authentication(self, client):
        assert client.get("/feeds").status_code == 303

    def test_empty_state_explains_how_to_add(self, client, auth):
        response = _get(client, auth, "/feeds")
        assert response.status_code == 200
        assert "No feeds registered yet" in response.text

    def test_add_feed_from_dashboard(self, client, auth, db):
        response = _post(client, auth, "/feeds/add", {"name": "Naukri SOC alert", "url": FEED_URL})
        assert response.status_code == 303
        assert "Feed+registered" in response.headers["location"] or "message=" in response.headers["location"]
        feeds = list_feeds(db)
        assert feeds[0]["name"] == "Naukri SOC alert"
        page = _get(client, auth, "/feeds")
        assert "Naukri SOC alert" in page.text

    def test_private_url_is_rejected(self, client, auth, db):
        response = _post(client, auth, "/feeds/add",
                         {"name": "Local", "url": "http://127.0.0.1/feed.xml"})
        assert response.status_code == 303
        assert "rejected" in response.headers["location"].lower()
        assert list_feeds(db) == []

    def test_enable_disable_and_remove(self, client, auth, db):
        _post(client, auth, "/feeds/add", {"name": "Naukri", "url": FEED_URL})
        feed_id = list_feeds(db)[0]["id"]

        assert _post(client, auth, f"/feeds/{feed_id}/disable").status_code == 303
        assert list_feeds(db)[0]["enabled"] is False
        assert _post(client, auth, f"/feeds/{feed_id}/enable").status_code == 303
        assert list_feeds(db)[0]["enabled"] is True

        response = _post(client, auth, f"/feeds/{feed_id}/remove")
        assert response.status_code == 303
        assert list_feeds(db) == []

    def test_scan_feed_from_dashboard(self, client, auth, db, fake_feed):
        _post(client, auth, "/feeds/add", {"name": "Naukri", "url": FEED_URL})
        feed_id = list_feeds(db)[0]["id"]
        response = _post(client, auth, f"/feeds/{feed_id}/scan")
        assert response.status_code == 303
        assert db.one("SELECT COUNT(*) AS n FROM job")["n"] == 1

    def test_test_feed_from_dashboard(self, client, auth, db, fake_feed):
        _post(client, auth, "/feeds/add", {"name": "Naukri", "url": FEED_URL})
        feed_id = list_feeds(db)[0]["id"]
        response = _post(client, auth, f"/feeds/{feed_id}/test")
        assert response.status_code == 303
        assert "sample" in response.headers["location"].lower()


def _make_application(db, make_job) -> dict:
    job = normalize_job(make_job(
        title="Security Analyst",
        description="Security analyst. Python and Linux. Fresher friendly. India based.",
        location="Bengaluru, India",
    ))
    job.company_id = ensure_company(db, job.company_name)
    job_id = store_job(db, job)["job_id"]
    return create_application(db, job_id)["application"]


class TestPreparationPage:
    def test_detail_page_shows_preparation_section(self, client, auth, db, make_job):
        application = _make_application(db, make_job)
        response = _get(client, auth, f"/applications/{application['id']}")
        assert response.status_code == 200
        assert "Application preparation" in response.text
        assert "Prepare application" in response.text

    def test_prepare_then_review_through_the_dashboard(self, client, auth, db, make_job):
        application = _make_application(db, make_job)
        response = _post(client, auth, f"/applications/{application['id']}/prepare")
        assert response.status_code == 303

        page = _get(client, auth, f"/applications/{application['id']}")
        assert "Checklist" in page.text
        assert "Human submission review" in page.text
        assert "Likely application questions" in page.text
        assert get_application(db, application["id"])["status"] == "SHORTLISTED"

        wrong = _post(client, auth, f"/applications/{application['id']}/reviewed",
                      {"confirm": "yes"})
        assert wrong.status_code == 409

        right = _post(client, auth, f"/applications/{application['id']}/reviewed",
                      {"confirm": "REVIEWED"})
        assert right.status_code == 303
        page = _get(client, auth, f"/applications/{application['id']}")
        assert "reviewed" in page.text


class TestJobFiltersPage:
    def test_employment_type_and_skill_filters(self, client, auth, db, make_job):
        def add(key, title, employment_type, skill):
            job = normalize_job(make_job(
                title=title, employment_type=employment_type, location="Indore, India",
                description=f"Posting {key}: {title} role with {skill} and Linux. India based.",
                official_url=f"https://93.184.216.34/jobs/{key}",
                application_url=f"https://93.184.216.34/jobs/{key}",
            ))
            job.company_id = ensure_company(db, job.company_name)
            job_id = store_job(db, job)["job_id"]
            db.execute("INSERT INTO job_requirement(job_id, kind, skill) VALUES (?,?,?)",
                       (job_id, "mandatory", skill))
            return job_id

        add("soc", "SOC Analyst L1", "Full-time", "Python")
        add("vapt", "VAPT Engineer", "Internship", "Burp Suite")

        page = _get(client, auth, "/jobs?employment_type=full")
        assert "SOC Analyst L1" in page.text
        assert "VAPT Engineer" not in page.text

        page = _get(client, auth, "/jobs?skill=Burp+Suite&skill_mode=all")
        assert "VAPT Engineer" in page.text
        assert "SOC Analyst L1" not in page.text
