"""Gmail OAuth, sending and reply sync — everything runs against fakes.

No test contacts Google, no test touches a real token file, and no email is sent.
"""
from __future__ import annotations

import json
import stat
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from careerpilot import delivery
from careerpilot.db import now_iso
from careerpilot.gmail import auth as gmail_auth
from careerpilot.gmail import send as gmail_send
from careerpilot.gmail.replies import sync_replies
from careerpilot.normalize import normalize_job
from careerpilot.outreach import approve_draft, draft_outreach, get_draft, update_draft
from careerpilot.security import COOKIE_NAME, SessionManager
from careerpilot.store import store_job
from careerpilot.tracker import create_application
from careerpilot.web import app as webapp

TOKEN_PAYLOAD = {
    "token": "access-token-placeholder",
    "refresh_token": "refresh-token-placeholder",
    "token_uri": gmail_auth.TOKEN_ENDPOINT,
    "client_id": "client-id.apps.googleusercontent.com",
    "client_secret": "client-secret-placeholder",
    "scopes": list(gmail_auth.SCOPES),
    "expiry": "2099-01-01T00:00:00",
    "account": "candidate@example.test",
}


@pytest.fixture()
def client_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "client_secret.json"
    path.write_text(json.dumps({
        "installed": {
            "client_id": "client-id.apps.googleusercontent.com",
            "client_secret": "client-secret-placeholder",
            "auth_uri": gmail_auth.AUTH_ENDPOINT,
            "token_uri": gmail_auth.TOKEN_ENDPOINT,
            "redirect_uris": ["http://localhost"],
        }
    }), encoding="utf-8")
    monkeypatch.setenv("CAREERPILOT_GMAIL_CLIENT_FILE", str(path))
    monkeypatch.delenv("CAREERPILOT_GMAIL_ACCOUNT", raising=False)
    monkeypatch.delenv("CAREERPILOT_GMAIL_TOKEN_PATH", raising=False)
    monkeypatch.delenv(gmail_auth.SEND_FLAG, raising=False)
    return path


@pytest.fixture()
def application(db, make_job):
    outcome = store_job(db, normalize_job(make_job()))
    return create_application(db, outcome["job_id"])["application"]


@pytest.fixture()
def approved_draft(db, settings, application):
    created = draft_outreach(
        db, settings, application["id"], "hr_intro",
        recipient_email="recruiter@acme.test", recipient_name="Priya",
    )
    update_draft(db, created["id"], subject="Application for Security Analyst",
                 body="Hello,\n\nI am writing about the Security Analyst role at Acme Security.")
    return approve_draft(db, created["id"], approver="tester", confirm="APPROVE")


class FakeClient:
    def __init__(self, *, thread: dict | None = None, send_result: dict | None = None):
        self.sent: list[str] = []
        self.thread_calls: list[str] = []
        self._thread = thread or {"messages": []}
        self._send_result = send_result or {"id": "msg-1", "threadId": "thread-1"}

    def profile_email(self) -> str:
        return "candidate@example.test"

    def send_raw(self, raw: str) -> dict:
        self.sent.append(raw)
        return self._send_result

    def get_thread(self, thread_id: str) -> dict:
        self.thread_calls.append(thread_id)
        return self._thread


class TestClientConfig:
    def test_web_client_is_rejected(self, tmp_path):
        path = tmp_path / "web.json"
        path.write_text(json.dumps({"web": {"client_id": "x"}}), encoding="utf-8")
        with pytest.raises(gmail_auth.GmailAuthError, match="Desktop app"):
            gmail_auth.load_client_config(path)

    def test_missing_client_file_is_not_configured(self, settings, monkeypatch):
        monkeypatch.delenv("CAREERPILOT_GMAIL_CLIENT_FILE", raising=False)
        with pytest.raises(gmail_auth.GmailNotConfigured):
            gmail_auth.client_file_path(settings)

    def test_installed_client_is_accepted(self, client_file):
        config = gmail_auth.load_client_config(client_file)
        assert config["client_id"].endswith("apps.googleusercontent.com")


class TestTokenStorage:
    def test_token_file_is_owner_only_and_outside_project(self, settings):
        path = gmail_auth.token_path(settings)
        gmail_auth.save_token(path, dict(TOKEN_PAYLOAD))
        mode = stat.S_IMODE(path.stat().st_mode)
        assert mode == 0o600
        assert Path(settings.data_dir) in path.parents
        assert "careerpilot-ai" not in str(path)

    def test_concurrent_saves_do_not_collide(self, settings):
        path = gmail_auth.token_path(settings)
        errors: list[BaseException] = []

        def write(index: int) -> None:
            try:
                gmail_auth.save_token(path, {**TOKEN_PAYLOAD, "index": index})
            except BaseException as exc:  # noqa: BLE001 - the test reports it
                errors.append(exc)

        threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert json.loads(path.read_text(encoding="utf-8"))["index"] in range(8)
        assert not list(path.parent.glob("*.tmp"))

    def test_status_is_false_without_token(self, settings, db, client_file):
        state = gmail_auth.status(settings, db)
        assert state["configured"] is True
        assert state["connected"] is False
        assert state["account"] is None
        assert len(state["missing_scopes"]) == 2

    def test_status_reports_no_secret_material(self, settings, db, client_file):
        gmail_auth.save_token(gmail_auth.token_path(settings), dict(TOKEN_PAYLOAD))
        state = gmail_auth.status(settings, db)
        serialized = json.dumps(state)
        assert "refresh-token-placeholder" not in serialized
        assert "access-token-placeholder" not in serialized
        assert "client-secret-placeholder" not in serialized


class TestConnect:
    def test_connect_stores_token_metadata_and_audits(self, settings, db, client_file, monkeypatch):
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "false")

        def flow(config, scopes, *, open_browser, timeout):
            assert list(scopes) == list(gmail_auth.SCOPES)
            return dict(TOKEN_PAYLOAD)

        state = gmail_auth.connect(settings, db, flow=flow)
        assert state["connected"] is True
        assert state["account"] == "candidate@example.test"
        assert state["missing_scopes"] == []
        assert gmail_auth.token_path(settings).is_file()
        assert db.one("SELECT 1 FROM audit_event WHERE action = 'gmail.connected'")

    def test_account_mismatch_writes_nothing(self, settings, db, client_file, monkeypatch):
        monkeypatch.setenv("CAREERPILOT_GMAIL_ACCOUNT", "someone-else@example.test")

        def flow(config, scopes, *, open_browser, timeout):
            return dict(TOKEN_PAYLOAD)

        with pytest.raises(gmail_auth.GmailAuthError, match="does not match"):
            gmail_auth.connect(settings, db, flow=flow)
        assert not gmail_auth.token_path(settings).exists()
        assert gmail_auth.connection_metadata(db) == {}

    def test_consent_error_is_not_persisted(self, settings, db, client_file):
        def flow(config, scopes, *, open_browser, timeout):
            raise gmail_auth.GmailAuthError("Consent was not granted: access_denied")

        with pytest.raises(gmail_auth.GmailAuthError):
            gmail_auth.connect(settings, db, flow=flow)
        assert not gmail_auth.token_path(settings).exists()


class TestRevoke:
    def test_revoke_deletes_token_and_metadata(self, settings, db, client_file):
        gmail_auth.save_token(gmail_auth.token_path(settings), dict(TOKEN_PAYLOAD))
        gmail_auth._save_metadata(db, account="candidate@example.test", scopes=list(gmail_auth.SCOPES))
        calls: list[dict] = []

        def poster(url, data):
            calls.append({"url": url, "data": data})
            return {}

        result = gmail_auth.revoke(settings, db, poster=poster)
        assert result == {"revoked": True, "token_removed": True}
        assert calls and calls[0]["url"] == gmail_auth.REVOKE_ENDPOINT
        assert not gmail_auth.token_path(settings).exists()
        assert gmail_auth.connection_metadata(db) == {}

    def test_revoke_survives_network_failure(self, settings, db, client_file):
        gmail_auth.save_token(gmail_auth.token_path(settings), dict(TOKEN_PAYLOAD))

        def poster(url, data):
            raise gmail_auth.GmailAuthError("Could not reach Google")

        result = gmail_auth.revoke(settings, db, poster=poster)
        assert result == {"revoked": False, "token_removed": True}
        assert not gmail_auth.token_path(settings).exists()


class TestSending:
    def _enable(self, monkeypatch):
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")

    def test_requires_send_confirmation(self, db, settings, approved_draft, monkeypatch):
        self._enable(monkeypatch)
        with pytest.raises(ValueError, match="confirm='SEND'"):
            gmail_send.send_draft(db, settings, approved_draft["id"], confirm="yes", client=FakeClient())

    def test_blocked_when_flag_is_off(self, db, settings, approved_draft, monkeypatch):
        monkeypatch.delenv(gmail_auth.SEND_FLAG, raising=False)
        with pytest.raises(ValueError, match=gmail_auth.SEND_FLAG):
            gmail_send.send_draft(db, settings, approved_draft["id"], confirm="SEND", client=FakeClient())

    def test_refuses_unapproved_draft(self, db, settings, application, monkeypatch):
        self._enable(monkeypatch)
        created = draft_outreach(db, settings, application["id"], "hr_intro",
                                 recipient_email="recruiter@acme.test")
        with pytest.raises(ValueError, match="not approved"):
            gmail_send.send_draft(db, settings, created["id"], confirm="SEND", client=FakeClient())

    def test_refuses_unresolved_placeholders(self, db, settings, approved_draft, monkeypatch):
        self._enable(monkeypatch)
        db.execute("UPDATE outreach_draft SET body = 'Hi {{RECRUITER_NAME}}' WHERE id = ?",
                   (approved_draft["id"],))
        with pytest.raises(ValueError, match="(?i)placeholder"):
            gmail_send.send_draft(db, settings, approved_draft["id"], confirm="SEND", client=FakeClient())

    def test_refuses_unknown_account(self, db, settings, approved_draft, monkeypatch, client_file):
        self._enable(monkeypatch)
        with pytest.raises(gmail_auth.GmailAuthError, match="account is unknown"):
            gmail_send.send_draft(db, settings, approved_draft["id"], confirm="SEND", client=FakeClient())

    def test_send_records_state_and_never_double_sends(self, db, settings, approved_draft,
                                                      monkeypatch):
        self._enable(monkeypatch)
        gmail_auth._save_metadata(db, account="candidate@example.test", scopes=list(gmail_auth.SCOPES))
        client = FakeClient()
        result = gmail_send.send_draft(db, settings, approved_draft["id"], confirm="SEND", client=client)
        assert result["message_id"] == "msg-1"
        assert len(client.sent) == 1
        draft = get_draft(db, approved_draft["id"])
        assert draft["status"] == "sent"
        assert draft["send_method"] == "gmail_api"
        assert db.one("SELECT 1 FROM communication_log WHERE draft_id = ? AND direction = 'outbound'",
                      (approved_draft["id"],))
        assert db.one("SELECT 1 FROM gmail_message WHERE draft_id = ? AND direction = 'outbound'",
                      (approved_draft["id"],))
        with pytest.raises(ValueError, match="already sent"):
            gmail_send.send_draft(db, settings, approved_draft["id"], confirm="SEND", client=client)
        assert len(client.sent) == 1

    def test_raw_message_is_base64_and_carries_both_parties(self):
        raw = gmail_send.build_raw_message(
            from_addr="candidate@example.test", to_addr="recruiter@acme.test",
            subject="Hello", body="Body text")
        import base64

        decoded = base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8")
        assert "candidate@example.test" in decoded
        assert "recruiter@acme.test" in decoded
        assert "Subject: Hello" in decoded


class TestProviders:
    def test_default_is_none_without_smtp(self, monkeypatch, settings):
        monkeypatch.delenv("CAREERPILOT_EMAIL_PROVIDER", raising=False)
        for key in ("CAREERPILOT_SMTP_HOST", "CAREERPILOT_SMTP_USER", "CAREERPILOT_SMTP_PASSWORD"):
            monkeypatch.delenv(key, raising=False)
        assert delivery.resolve_provider() == "none"

    def test_explicit_gmail_provider_is_honoured(self, monkeypatch):
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        assert delivery.resolve_provider() == "gmail_api"

    def test_none_provider_refuses_to_send(self, db, settings, approved_draft):
        with pytest.raises(ValueError, match="No email provider"):
            delivery.send_approved(db, settings, approved_draft["id"], provider="none")

    def test_unknown_provider_is_rejected(self, db, settings, approved_draft):
        with pytest.raises(ValueError, match="Unknown email provider"):
            delivery.send_approved(db, settings, approved_draft["id"], provider="carrier_pigeon")

    def test_smtp_path_still_requires_credentials(self, db, settings, approved_draft, monkeypatch):
        for key in ("CAREERPILOT_SMTP_HOST", "CAREERPILOT_SMTP_USER", "CAREERPILOT_SMTP_PASSWORD"):
            monkeypatch.delenv(key, raising=False)
        with pytest.raises(ValueError, match="SMTP"):
            delivery.send_approved(db, settings, approved_draft["id"], provider="smtp")


class TestReplySync:
    def _seed_outbound(self, db, draft):
        db.execute(
            "INSERT INTO gmail_message(message_id, thread_id, draft_id, application_id, direction, "
            "account, from_addr, to_addr, subject, received_at, snippet, recorded_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("msg-out", "thread-1", draft["id"], draft["application_id"], "outbound",
             "candidate@example.test", "candidate@example.test", "recruiter@acme.test",
             "Application", now_iso(), None, now_iso()),
        )

    def test_requires_known_account(self, db, settings):
        with pytest.raises(gmail_auth.GmailAuthError, match="account is unknown"):
            sync_replies(db, settings, client=FakeClient())

    def test_reply_is_linked_and_draft_marked_replied(self, db, settings, approved_draft):
        gmail_auth._save_metadata(db, account="candidate@example.test", scopes=list(gmail_auth.SCOPES))
        db.execute("UPDATE outreach_draft SET status = 'sent' WHERE id = ?", (approved_draft["id"],))
        self._seed_outbound(db, approved_draft)
        thread = {"messages": [
            {"id": "msg-out", "payload": {"headers": [
                {"name": "From", "value": "candidate@example.test"}]}},
            {"id": "msg-in", "snippet": "Thanks, can you call on Monday?", "payload": {"headers": [
                {"name": "From", "value": "Priya <recruiter@acme.test>"},
                {"name": "Subject", "value": "Re: Application"},
                {"name": "Date", "value": "Tue, 17 Nov 2026 10:00:00 +0530"},
            ]}},
        ]}
        client = FakeClient(thread=thread)
        first = sync_replies(db, settings, client=client)
        assert first["new_messages"] == 1
        assert client.thread_calls == ["thread-1"]
        assert get_draft(db, approved_draft["id"])["status"] == "replied"
        inbound = db.one("SELECT * FROM gmail_message WHERE message_id = 'msg-in'")
        assert inbound["direction"] == "inbound"
        assert "Monday" in inbound["snippet"]
        second = sync_replies(db, settings, client=client)
        assert second["new_messages"] == 0
        assert db.count("gmail_message") == 2

    def test_own_messages_are_ignored(self, db, settings, approved_draft):
        gmail_auth._save_metadata(db, account="candidate@example.test")
        self._seed_outbound(db, approved_draft)
        thread = {"messages": [
            {"id": "msg-mine", "payload": {"headers": [
                {"name": "From", "value": "Candidate <candidate@example.test>"}]}},
        ]}
        result = sync_replies(db, settings, client=FakeClient(thread=thread))
        assert result["new_messages"] == 0
        assert get_draft(db, approved_draft["id"])["status"] != "replied"

    def test_metadata_watermark_is_updated(self, db, settings, approved_draft):
        gmail_auth._save_metadata(db, account="candidate@example.test")
        self._seed_outbound(db, approved_draft)
        sync_replies(db, settings, client=FakeClient(thread={"messages": []}))
        assert gmail_auth.connection_metadata(db)["last_sync_at"]


class TestCli:
    def test_gmail_status_reports_disconnected(self, settings, db, capsys, monkeypatch):
        from careerpilot import cli

        monkeypatch.delenv("CAREERPILOT_GMAIL_CLIENT_FILE", raising=False)
        assert cli.main(["gmail", "status"]) == 0
        out = capsys.readouterr().out
        assert "Connected: no" in out
        assert "gmail.send" in out

    def test_gmail_connect_without_client_file_is_blocked(self, settings, db, monkeypatch, capsys):
        from careerpilot import cli

        monkeypatch.delenv("CAREERPILOT_GMAIL_CLIENT_FILE", raising=False)
        assert cli.main(["gmail", "connect", "--no-browser"]) == 3
        assert "CAREERPILOT_GMAIL_CLIENT_FILE" in capsys.readouterr().err

    def test_outreach_send_refuses_without_provider(self, settings, db, approved_draft,
                                                    monkeypatch, capsys):
        from careerpilot import cli

        monkeypatch.delenv("CAREERPILOT_EMAIL_PROVIDER", raising=False)
        for key in ("CAREERPILOT_SMTP_HOST", "CAREERPILOT_SMTP_USER", "CAREERPILOT_SMTP_PASSWORD"):
            monkeypatch.delenv(key, raising=False)
        assert cli.main(["outreach", "send", approved_draft["id"], "--confirm", "SEND"]) == 1
        assert "No email provider" in capsys.readouterr().err


class TestDashboard:
    @pytest.fixture()
    def client(self, settings, monkeypatch):
        monkeypatch.delenv("CAREERPILOT_GMAIL_CLIENT_FILE", raising=False)
        monkeypatch.setattr(webapp, "settings", settings)
        webapp.LOGIN_ATTEMPTS.clear()
        with TestClient(webapp.app, follow_redirects=False) as test_client:
            yield test_client

    @pytest.fixture()
    def auth(self, settings):
        manager = SessionManager(settings.session_secret)
        token, data = manager.issue(settings.dashboard_user)
        return {COOKIE_NAME: token}, data.csrf

    def test_automation_page_shows_gmail_card(self, client, auth):
        cookies, _ = auth
        response = client.get("/automation", cookies=cookies)
        assert response.status_code == 200
        assert "Gmail" in response.text
        assert "careerpilot gmail connect" in response.text

    def test_sync_requires_session(self, client):
        response = client.post("/gmail/sync", data={"_csrf": "x"})
        assert response.status_code == 303

    def test_sync_fails_closed_without_connection(self, client, auth):
        cookies, csrf = auth
        response = client.post("/gmail/sync", data={"_csrf": csrf}, cookies=cookies)
        assert response.status_code == 409
