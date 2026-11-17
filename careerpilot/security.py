"""Local dashboard authentication, CSRF and small security helpers."""
from __future__ import annotations

import hmac
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from passlib.hash import pbkdf2_sha256

COOKIE_NAME = "cp_session"
CSRF_FIELD = "_csrf"


class AuthError(RuntimeError):
    pass


def hash_password(password: str) -> str:
    return pbkdf2_sha256.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return pbkdf2_sha256.verify(password, hashed)
    except (ValueError, TypeError):
        return False


def check_password_strength(password: str) -> tuple[bool, str]:
    if not password:
        return False, "CAREERPILOT_DASHBOARD_PASSWORD is not set."
    if len(password) < 10:
        return False, "Dashboard password must be at least 10 characters."
    if password.lower() in {"password", "changeme", "change-me-to-a-long-random-value"}:
        return False, "Dashboard password is a placeholder. Set a real value in .env."
    return True, "ok"


@dataclass
class SessionData:
    user: str
    csrf: str


class SessionManager:
    def __init__(self, secret: str, max_age_hours: int = 12):
        if not secret or len(secret) < 16:
            raise AuthError("CAREERPILOT_SESSION_SECRET is missing or too short.")
        self.serializer = URLSafeTimedSerializer(secret, salt="careerpilot-session")
        self.max_age = int(max_age_hours * 3600)

    def issue(self, user: str) -> tuple[str, SessionData]:
        data = SessionData(user=user, csrf=secrets.token_urlsafe(24))
        token = self.serializer.dumps({"u": data.user, "c": data.csrf})
        return token, data

    def load(self, token: str) -> SessionData | None:
        if not token:
            return None
        try:
            payload = self.serializer.loads(token, max_age=self.max_age)
        except (BadSignature, SignatureExpired):
            return None
        if not isinstance(payload, dict) or "u" not in payload:
            return None
        return SessionData(user=str(payload["u"]), csrf=str(payload.get("c", "")))

    @staticmethod
    def csrf_ok(session: SessionData | None, submitted: str | None) -> bool:
        if not session or not submitted:
            return False
        return hmac.compare_digest(session.csrf, submitted)


def secure_file(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


REDACT_KEYS = {"password", "secret", "token", "api_key", "apikey", "authorization", "cookie"}


def redact(data: dict) -> dict:
    out = {}
    for key, value in data.items():
        if any(marker in key.lower() for marker in REDACT_KEYS):
            out[key] = "***redacted***"
        elif isinstance(value, dict):
            out[key] = redact(value)
        else:
            out[key] = value
    return out
