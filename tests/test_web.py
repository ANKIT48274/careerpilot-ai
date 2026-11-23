"""Dashboard: authentication required, CSRF enforced, no data leak."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from careerpilot.security import COOKIE_NAME, SessionManager
from careerpilot.web import app as webapp


@pytest.fixture()
def client(settings, monkeypatch):
    monkeypatch.setattr(webapp, "settings", settings)
    webapp.LOGIN_ATTEMPTS.clear()
    with TestClient(webapp.app, follow_redirects=False) as test_client:
        yield test_client


class TestAuth:
    def test_unauthenticated_pages_redirect_to_login(self, client):
        for path in ("/", "/jobs", "/applications", "/outreach", "/reports"):
            response = client.get(path)
            assert response.status_code == 303
            assert response.headers["location"] == "/login"

    def test_health_is_public(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["ok"] is True

    def test_login_page_renders(self, client):
        response = client.get("/login")
        assert response.status_code == 200
        assert "Password" in response.text or "password" in response.text

    def test_wrong_password_is_rejected(self, client):
        response = client.post("/login", data={"username": "tester", "password": "wrong-password"})
        assert response.status_code == 401
        assert COOKIE_NAME not in response.cookies

    def test_correct_login_sets_httponly_cookie(self, client):
        response = client.post("/login", data={
            "username": "tester", "password": "a-long-test-password",
        })
        assert response.status_code == 303
        cookie = response.cookies.get(COOKIE_NAME)
        assert cookie
        assert "httponly" in response.headers["set-cookie"].lower()

        home = client.get("/", cookies={COOKIE_NAME: cookie})
        assert home.status_code == 200
        assert "CareerPilot" in home.text

    def test_automation_page_reports_whatsapp_state(self, client):
        response = client.post("/login", data={
            "username": "tester", "password": "a-long-test-password",
        })
        cookie = response.cookies.get(COOKIE_NAME)
        page = client.get("/automation", cookies={COOKIE_NAME: cookie})
        assert page.status_code == 200
        assert "WhatsApp (Meta Cloud API)" in page.text
        assert "No WhatsApp Web automation" in page.text


class TestCSRF:
    def _session_cookie(self, settings) -> tuple[dict, str]:
        manager = SessionManager(settings.session_secret)
        token, data = manager.issue(settings.dashboard_user)
        return {COOKIE_NAME: token}, data.csrf

    def test_post_without_csrf_is_rejected(self, client, settings):
        cookies, _ = self._session_cookie(settings)
        response = client.post("/applications/app_missing/note",
                               data={"note": "hello"}, cookies=cookies)
        assert response.status_code == 400

    def test_post_with_csrf_reaches_the_handler(self, client, settings, db, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job
        from careerpilot.tracker import create_application

        outcome = store_job(db, normalize_job(make_job()))
        application = create_application(db, outcome["job_id"])["application"]
        cookies, csrf = self._session_cookie(settings)
        response = client.post(f"/applications/{application['id']}/note",
                               data={"note": "hello", "_csrf": csrf}, cookies=cookies)
        assert response.status_code == 303
