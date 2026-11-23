"""Gmail OAuth 2.0 for a local, single-user installed application.

This is the flow described in ``docs/GMAIL_OAUTH_PLAN.md``: a Desktop-app OAuth
client, a dynamic loopback redirect on ``127.0.0.1`` and PKCE. It performs the
same steps as ``google_auth_oauthlib.InstalledAppFlow.run_local_server`` but uses
the standard library for the redirect listener and the token exchange, because
``google-auth-oauthlib`` is not installed on this machine and system pip is
blocked by PEP 668.

Rules enforced here:

* no token, client secret or authorization code is ever printed or logged;
* the token file lives outside the source tree with mode 0600;
* an optional expected account is checked before anything is persisted;
* nothing runs at import time and no network call happens unless a command asks.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from ..db import Database, now_iso
from ..store import get_preference, set_preference

SCOPES = (
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
)

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"

PREFERENCE_KEY = "gmail"
SEND_FLAG = "CAREERPILOT_GMAIL_SEND_ENABLED"


class GmailError(RuntimeError):
    """Base class for Gmail integration failures."""


class GmailNotConfigured(GmailError):
    """No client file or no stored token."""


class GmailAuthError(GmailError):
    """Consent, exchange or refresh failed."""


# ------------------------------------------------------------------ paths
def client_file_path(settings) -> Path:
    raw = os.environ.get("CAREERPILOT_GMAIL_CLIENT_FILE", "").strip()
    if not raw:
        raise GmailNotConfigured(
            "Set CAREERPILOT_GMAIL_CLIENT_FILE to the downloaded Desktop-app client JSON."
        )
    path = Path(raw).expanduser()
    if not path.is_file():
        raise GmailNotConfigured(f"Gmail client file not found: {path}")
    return path


def token_path(settings) -> Path:
    raw = os.environ.get("CAREERPILOT_GMAIL_TOKEN_PATH", "").strip()
    if raw:
        return Path(raw).expanduser()
    # Read-only resolution: the directory is only created when a token is saved.
    return Path(settings.data_dir) / "secrets" / "gmail_token.json"


def load_client_config(path: Path) -> dict[str, Any]:
    """Read the Desktop-app client JSON. A Web client is rejected explicitly."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GmailAuthError(f"Gmail client file is not readable JSON: {exc}") from exc
    if "installed" in data and isinstance(data["installed"], dict):
        config = dict(data["installed"])
        if not config.get("client_id"):
            raise GmailAuthError("Client file has no client_id.")
        return config
    if "web" in data:
        raise GmailAuthError(
            "This is a Web application client. Create a Desktop app client; "
            "the loopback redirect cannot be registered in advance."
        )
    raise GmailAuthError("Unrecognised client file: expected an 'installed' section.")


# ------------------------------------------------------------------ tokens
def save_token(path: Path, payload: dict[str, Any]) -> None:
    """Write the token payload atomically with owner-only permissions."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    # A unique temporary name per write: two commands refreshing the token at
    # the same time (for example `gmail verify` and `gmail alerts --dry-run`)
    # must never consume each other's half-written file.
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    os.chmod(path, 0o600)


def load_token_payload(settings) -> dict[str, Any]:
    path = token_path(settings)
    if not path.is_file():
        raise GmailNotConfigured("No Gmail token. Run: careerpilot gmail connect")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GmailAuthError("Stored Gmail token is unreadable; reconnect.") from exc


def _expiry_iso(expires_in: Any) -> str | None:
    try:
        seconds = int(expires_in)
    except (TypeError, ValueError):
        return None
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).replace(tzinfo=None).isoformat(
        timespec="seconds")


def _payload_from_exchange(config: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "token": payload.get("access_token"),
        "refresh_token": payload.get("refresh_token"),
        "token_uri": TOKEN_ENDPOINT,
        "client_id": config.get("client_id"),
        "client_secret": config.get("client_secret"),
        "scopes": [s for s in str(payload.get("scope") or "").split() if s] or list(SCOPES),
        "expiry": _expiry_iso(payload.get("expires_in")),
        "account": None,
    }


def _credentials(payload: dict[str, Any]):
    from google.oauth2.credentials import Credentials

    creds = Credentials(
        token=payload.get("token"),
        refresh_token=payload.get("refresh_token"),
        token_uri=payload.get("token_uri") or TOKEN_ENDPOINT,
        client_id=payload.get("client_id"),
        client_secret=payload.get("client_secret"),
        scopes=payload.get("scopes") or list(SCOPES),
    )
    if payload.get("expiry"):
        try:
            creds.expiry = datetime.fromisoformat(str(payload["expiry"]))
        except ValueError:
            pass
    return creds


def _default_refresh(creds) -> None:
    from google.auth.transport.requests import Request

    creds.refresh(Request())


def load_credentials(settings, *, refresher: Callable | None = None):
    """Return valid google credentials, refreshing once when expired."""
    payload = load_token_payload(settings)
    creds = _credentials(payload)
    if not creds.valid:
        if not creds.refresh_token:
            raise GmailAuthError("Gmail token expired and no refresh token is stored; reconnect.")
        (refresher or _default_refresh)(creds)
        payload["token"] = creds.token
        if getattr(creds, "expiry", None):
            payload["expiry"] = creds.expiry.isoformat(timespec="seconds")
        save_token(token_path(settings), payload)
    return creds


# ------------------------------------------------------------------ HTTP
def _post_form(url: str, data: dict[str, Any], *, timeout: float = 30.0) -> dict[str, Any]:
    body = urlencode(data).encode("utf-8")
    request = Request(url, data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    })
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        raise GmailAuthError(f"Google rejected the request (HTTP {exc.code}).") from exc
    except URLError as exc:
        raise GmailAuthError(f"Could not reach Google: {exc.reason}") from exc
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GmailAuthError("Google returned a non-JSON response.") from exc


# ------------------------------------------------------------------ PKCE
def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def build_authorization_url(config: dict[str, Any], redirect_uri: str, *,
                            state: str, verifier: str) -> str:
    params = {
        "client_id": config.get("client_id", ""),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
    }
    return f"{AUTH_ENDPOINT}?{urlencode(params)}"


def exchange_code(config: dict[str, Any], code: str, redirect_uri: str, verifier: str, *,
                  poster: Callable[[str, dict[str, Any]], dict[str, Any]] = _post_form
                  ) -> dict[str, Any]:
    payload = poster(TOKEN_ENDPOINT, {
        "code": code,
        "client_id": config.get("client_id", ""),
        "client_secret": config.get("client_secret", ""),
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    })
    if "error" in payload:
        raise GmailAuthError(f"Token exchange failed: {payload.get('error')}")
    if not payload.get("access_token"):
        raise GmailAuthError("Token exchange returned no access token.")
    return _payload_from_exchange(config, payload)


# ------------------------------------------------------------------ loopback
class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        query = parse_qs(urlsplit(self.path).query)
        result = {key: values[0] for key, values in query.items() if values}
        self.server.oauth_result = result  # type: ignore[attr-defined]
        body = (b"<!doctype html><html><body><p>CareerPilot received the Google "
                b"response. You can close this window.</p></body></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.server.oauth_done.set()  # type: ignore[attr-defined]

    def log_message(self, *args: Any) -> None:  # silence access logging
        return


class _Loopback:
    """Small context manager around the one-shot redirect listener."""

    def __init__(self, *, timeout: float):
        self.timeout = timeout
        self._server: HTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.redirect_uri = ""
    def __enter__(self) -> "_Loopback":
        self._server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
        self._server.oauth_done = threading.Event()  # type: ignore[attr-defined]
        self._server.oauth_result = {}  # type: ignore[attr-defined]
        self.redirect_uri = f"http://127.0.0.1:{self._server.server_address[1]}/"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def wait(self) -> dict[str, str]:
        assert self._server is not None
        if not self._server.oauth_done.wait(self.timeout):  # type: ignore[attr-defined]
            raise GmailAuthError(
                f"Timed out after {int(self.timeout)}s waiting for the Google redirect.")
        return dict(self._server.oauth_result)  # type: ignore[attr-defined]

    def __exit__(self, *exc: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


# ------------------------------------------------------------------ metadata
def connection_metadata(db: Database) -> dict[str, Any]:
    return get_preference(db, PREFERENCE_KEY) or {}


def _save_metadata(db: Database, **fields: Any) -> dict[str, Any]:
    metadata = connection_metadata(db)
    metadata.update({key: value for key, value in fields.items() if value is not None})
    set_preference(db, PREFERENCE_KEY, metadata, actor="gmail")
    return metadata


def update_metadata(db: Database, **fields: Any) -> dict[str, Any]:
    """Public wrapper for non-secret connection metadata updates."""
    return _save_metadata(db, **fields)


def clear_connection(db: Database) -> None:
    set_preference(db, PREFERENCE_KEY, {}, actor="gmail")


# ------------------------------------------------------------------ connect
def default_flow(config: dict[str, Any], scopes, *, open_browser: bool = True,
                 timeout: float = 180.0) -> dict[str, Any]:
    """Consent on the loopback redirect, exchange the code, then read the account."""
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    with _Loopback(timeout=timeout) as loop:
        url = build_authorization_url(config, loop.redirect_uri, state=state, verifier=verifier)
        if open_browser:
            try:
                webbrowser.open(url)
            except Exception:  # noqa: BLE001 - a headless box simply prints the URL
                pass
        print("Open this URL in your browser to authorise Gmail access:\n" + url)
        result = loop.wait()
        redirect_uri = loop.redirect_uri
    if result.get("error"):
        raise GmailAuthError(f"Consent was not granted: {result['error']}")
    if result.get("state") != state:
        raise GmailAuthError("OAuth state mismatch; the redirect was ignored.")
    code = result.get("code")
    if not code:
        raise GmailAuthError("Google did not return an authorization code.")
    payload = exchange_code(config, code, redirect_uri, verifier)
    try:
        from .client import build_client

        payload["account"] = build_client(_credentials(payload)).profile_email()
    except Exception:  # noqa: BLE001 - account is convenience, not a gate here
        payload["account"] = None
    return payload


def connect(settings, db: Database, *, open_browser: bool = True, timeout: float = 180.0,
            flow: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    config = load_client_config(client_file_path(settings))
    runner = flow or default_flow
    payload = runner(config, SCOPES, open_browser=open_browser, timeout=timeout)

    account = (payload.get("account") or "").strip().lower()
    expected = os.environ.get("CAREERPILOT_GMAIL_ACCOUNT", "").strip().lower()
    if expected and account != expected:
        raise GmailAuthError(
            "Signed-in account does not match CAREERPILOT_GMAIL_ACCOUNT; nothing was stored."
        )

    save_token(token_path(settings), payload)
    _save_metadata(
        db,
        account=account or None,
        scopes=payload.get("scopes") or list(SCOPES),
        connected_at=now_iso(),
        expiry=payload.get("expiry"),
        last_sync_at=None,
    )
    db.audit("gmail.connected", "gmail", account or "unknown", {"scopes": payload.get("scopes")})
    return status(settings, db)


def _refresh_if_expired(settings, payload: dict[str, Any]) -> dict[str, Any]:
    """Refresh helper used by status so it reports a truthful token state."""
    expiry = payload.get("expiry")
    if not expiry:
        return payload
    try:
        expires_at = datetime.fromisoformat(str(expiry))
    except ValueError:
        return payload
    if expires_at > datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=2):
        return payload
    if not payload.get("refresh_token"):
        return payload
    creds = _credentials(payload)
    _default_refresh(creds)
    payload["token"] = creds.token
    if getattr(creds, "expiry", None):
        payload["expiry"] = creds.expiry.isoformat(timespec="seconds")
    save_token(token_path(settings), payload)
    return payload


def status(settings, db: Database) -> dict[str, Any]:
    """Connection state without any secret material."""
    configured = True
    client_file = None
    try:
        client_file = str(client_file_path(settings))
    except GmailNotConfigured:
        configured = False
    path = token_path(settings)
    connected = path.is_file()
    metadata = connection_metadata(db)
    granted = list(metadata.get("scopes") or [])
    return {
        "configured": configured,
        "client_file": client_file,
        "connected": connected,
        "token_file": str(path) if connected else None,
        "account": metadata.get("account"),
        "scopes": list(SCOPES),
        "granted_scopes": granted,
        "missing_scopes": [scope for scope in SCOPES if scope not in granted],
        "connected_at": metadata.get("connected_at"),
        "token_expiry": metadata.get("expiry"),
        "last_sync_at": metadata.get("last_sync_at"),
        "send_enabled": os.environ.get(SEND_FLAG, "").strip().lower() in {"1", "true", "yes", "on"},
        "expected_account": os.environ.get("CAREERPILOT_GMAIL_ACCOUNT", "").strip() or None,
    }


def revoke(settings, db: Database, *, poster: Callable[[str, dict[str, Any]], dict[str, Any]]
           | None = None) -> dict[str, Any]:
    """Revoke the grant at Google and delete the local token."""
    path = token_path(settings)
    revoked = False
    had_token = path.is_file()
    if had_token:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        token = payload.get("refresh_token") or payload.get("token")
        if token:
            try:
                (poster or _post_form)(REVOKE_ENDPOINT, {"token": token})
                revoked = True
            except GmailAuthError:
                revoked = False
        path.unlink(missing_ok=True)
    clear_connection(db)
    db.audit("gmail.revoked", "gmail", "local", {"revoked_at_google": revoked})
    return {"revoked": revoked, "token_removed": had_token}


def connected_client(settings, *, credentials=None):
    from .client import build_client

    return build_client(credentials or load_credentials(settings))
