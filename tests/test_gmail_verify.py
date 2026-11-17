"""Gmail capability self-check: read and send are reported separately."""
from __future__ import annotations

import json

import pytest

from careerpilot.gmail import auth
from careerpilot.gmail.verify import verify


@pytest.fixture()
def token(settings):
    path = auth.token_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"refresh_token": "stub", "scopes": list(auth.SCOPES)}))
    path.chmod(0o600)
    return path


@pytest.fixture()
def client_file(settings, tmp_path, monkeypatch):
    """A structurally valid Desktop-app client file (no real credentials)."""
    path = tmp_path / "gmail-desktop-client.json"
    path.write_text(json.dumps({"installed": {
        "client_id": "stub.apps.googleusercontent.com",
        "client_secret": "stub-secret",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://127.0.0.1"],
    }}))
    path.chmod(0o600)
    monkeypatch.setenv("CAREERPILOT_GMAIL_CLIENT_FILE", str(path))
    return path


class FakeClient:
    def __init__(self, email: str = "candidate@example.test"):
        self.email = email

    def profile_email(self) -> str:
        return self.email


def _grant(db, scopes):
    auth._save_metadata(db, account="candidate@example.test", scopes=scopes)


class TestUnconfigured:
    def test_missing_client_file_is_reported_without_raising(self, db, settings):
        result = verify(settings, db, client=FakeClient())
        assert result["configured"] is False
        assert result["connected"] is False
        assert result["read"]["available"] is False
        assert result["send"]["available"] is False
        names = {check["check"] for check in result["checks"]}
        assert "oauth_client_file" in names
        assert result["ok"] is False

    def test_no_email_is_ever_sent(self, db, settings):
        result = verify(settings, db, client=FakeClient())
        assert "not performed" in result["send"]["test"]


class TestReadOnly:
    def test_read_scope_grants_read_not_send(self, db, settings, client_file, token):
        _grant(db, ["https://www.googleapis.com/auth/gmail.readonly"])
        result = verify(settings, db, client=FakeClient())
        assert result["connected"] is True
        assert result["read"]["available"] is True
        assert result["send"]["scope_granted"] is False
        assert result["send"]["available"] is False
        assert result["account"] == "candidate@example.test"
        assert result["ok"] is True

    def test_account_pin_mismatch_is_visible(self, db, settings, client_file, token, monkeypatch):
        _grant(db, ["https://www.googleapis.com/auth/gmail.readonly"])
        monkeypatch.setenv("CAREERPILOT_GMAIL_ACCOUNT", "other@example.test")
        result = verify(settings, db, client=FakeClient())
        assert result["expected_account"] == "other@example.test"
        assert result["account"] == "candidate@example.test"


class TestSend:
    def test_send_scope_alone_is_not_sending(self, db, settings, client_file, token, monkeypatch):
        monkeypatch.delenv(auth.SEND_FLAG, raising=False)
        _grant(db, list(auth.SCOPES))
        result = verify(settings, db, client=FakeClient())
        assert result["send"]["scope_granted"] is True
        assert result["send"]["flag_enabled"] is False
        assert result["send"]["available"] is False

    def test_send_scope_plus_flag_enables_send(self, db, settings, client_file, token, monkeypatch):
        monkeypatch.setenv(auth.SEND_FLAG, "true")
        _grant(db, list(auth.SCOPES))
        result = verify(settings, db, client=FakeClient())
        assert result["send"]["available"] is True
        assert result["send"]["capabilities"]

    def test_verification_is_audited(self, db, settings, client_file, token):
        _grant(db, ["https://www.googleapis.com/auth/gmail.readonly"])
        verify(settings, db, client=FakeClient())
        assert db.one("SELECT 1 FROM audit_event WHERE action = 'gmail.verified'")


class TestFailure:
    def test_broken_token_reports_the_error(self, db, settings, client_file, token):
        _grant(db, list(auth.SCOPES))

        class Boom:
            def profile_email(self):
                raise RuntimeError("refresh token invalid")

        result = verify(settings, db, client=Boom())
        assert result["connected"] is True
        assert result["read"]["available"] is False
        check = next(c for c in result["checks"] if c["check"] == "token_refresh_and_profile")
        assert "invalid" in (check["reason"] or "")
        assert result["ok"] is False
