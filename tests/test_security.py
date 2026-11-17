"""Dashboard authentication, CSRF and redaction helpers."""
from __future__ import annotations

import pytest

from careerpilot.security import (
    AuthError,
    SessionManager,
    check_password_strength,
    hash_password,
    redact,
    verify_password,
)


class TestPasswords:
    def test_hash_verifies(self):
        hashed = hash_password("a-long-test-password")
        assert verify_password("a-long-test-password", hashed)
        assert not verify_password("wrong-password", hashed)

    def test_bad_hash_is_false_not_an_exception(self):
        assert verify_password("anything", "not-a-real-hash") is False

    def test_strength_rules(self):
        assert check_password_strength("")[0] is False
        assert check_password_strength("short")[0] is False
        assert check_password_strength("changeme")[0] is False
        assert check_password_strength("a-long-test-password") == (True, "ok")


class TestSessions:
    def test_issue_and_load(self):
        manager = SessionManager("test-session-secret-0123456789")
        token, data = manager.issue("tester")
        loaded = manager.load(token)
        assert loaded is not None
        assert loaded.user == "tester"
        assert loaded.csrf == data.csrf

    def test_tampered_token_is_rejected(self):
        manager = SessionManager("test-session-secret-0123456789")
        token, _ = manager.issue("tester")
        assert manager.load(token + "tampered") is None

    def test_short_secret_is_refused(self):
        with pytest.raises(AuthError):
            SessionManager("short")
        with pytest.raises(AuthError):
            SessionManager("")

    def test_csrf_comparison(self):
        manager = SessionManager("test-session-secret-0123456789")
        _, data = manager.issue("tester")
        assert manager.csrf_ok(data, data.csrf)
        assert not manager.csrf_ok(data, "wrong")
        assert not manager.csrf_ok(None, data.csrf)


class TestRedaction:
    def test_sensitive_keys_are_masked(self):
        out = redact({"password": "hunter2", "cookie": "abc", "name": "Ankit"})
        assert out["password"] == "***redacted***"
        assert out["cookie"] == "***redacted***"
        assert out["name"] == "Ankit"
