"""LinkedIn reads from the Python backend through Composio.

Two credentials work, and the backend accepts the one the candidate has:

``ak_...`` project API key
    Calls Composio's platform REST API directly
    (``POST /api/v3/tools/execute/{tool_slug}`` with ``x-api-key``).

``ck_...`` workspace consumer key
    Calls the Composio MCP endpoint (``connect.composio.dev/mcp``) over
    Streamable HTTP with ``x-consumer-api-key``, using the same meta-tool the
    OpenCode agent uses (``COMPOSIO_MULTI_EXECUTE_TOOL``).

Safety rules:

* only slugs in :data:`BACKEND_READ_TOOLS` may run; every entry is a real
  ``read`` tool from the recorded catalogue, and write slugs are rejected before
  any HTTP request;
* the paid ``job_search`` tools are deliberately absent, so the backend can
  never spend credits by itself;
* the key is read from the environment or a ``0600`` file, never stored in the
  database, and never printed or written to an error message;
* no retries: one call, one result, so a read cannot duplicate a side effect.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

from .db import Database, now_iso
from .store import get_preference, set_preference

PREFERENCE_KEY = "linkedin_backend"
API_BASE = "https://backend.composio.dev"
MCP_URL = "https://connect.composio.dev/mcp"
ENV_KEY = "COMPOSIO_API_KEY"
ENV_ACCOUNT = "COMPOSIO_CONNECTED_ACCOUNT_ID"
ENV_BASE = "COMPOSIO_API_BASE"
ENV_MCP_URL = "COMPOSIO_MCP_URL"
ENV_KEY_FILE = "CAREERPILOT_COMPOSIO_KEY_FILE"

TIMEOUT_SECONDS = 30.0
MCP_TIMEOUT_SECONDS = 60.0
MAX_RESPONSE_BYTES = 2_000_000
PROTOCOL_VERSION = "2025-06-18"

AUTH_REST = "rest"
AUTH_MCP = "mcp"

# Every slug here is a read tool recorded from the real LinkedIn catalogue.
# Nothing that creates, updates, deletes, uploads, sends, comments or applies.
BACKEND_READ_TOOLS = frozenset({
    "LINKEDIN_WHO_AM_I",
    "LINKEDIN_GET_MY_INFO",
    "LINKEDIN_GET_PERSON",
    "LINKEDIN_GET_COMPANY_INFO",
    "LINKEDIN_GET_POST_CONTENT",
    "LINKEDIN_LIST_REACTIONS",
    "LINKEDIN_GET_SHARE_STATS",
    "LINKEDIN_GET_ORG_PAGE_STATS",
    "LINKEDIN_GET_NETWORK_SIZE",
    "LINKEDIN_GET_GROUP_DEFINITION",
    "LINKEDIN_GET_IMAGE",
    "LINKEDIN_GET_IMAGES",
    "LINKEDIN_GET_VIDEOS",
    "LINKEDIN_GET_AD_TARGETING_FACETS",
    "LINKEDIN_GET_AUDIENCE_COUNTS",
    "LINKEDIN_SEARCH_AD_TARGETING_ENTITIES",
})

WRITE_TOKENS = frozenset({
    "CREATE", "DELETE", "UPDATE", "UPLOAD", "SEND", "PUBLISH", "COMMENT",
    "INVITE", "CONNECT", "REACT", "FOLLOW", "REMOVE", "APPLY", "SUBMIT",
    "REGISTER", "INITIALIZE", "ADD", "EDIT",
})


class BackendError(Exception):
    """The backend link could not be configured or the call failed."""


# --------------------------------------------------------------------------
# Credentials
# --------------------------------------------------------------------------


def key_file() -> Path:
    explicit = os.environ.get(ENV_KEY_FILE)
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "careerpilot" / "composio_api_key"


def api_key() -> str | None:
    """Return the key from the environment or the ``0600`` file, else None."""
    from_env = (os.environ.get(ENV_KEY) or "").strip()
    if from_env:
        return from_env
    path = key_file()
    try:
        if path.is_file():
            value = path.read_text(encoding="utf-8").strip()
            return value or None
    except OSError:
        return None
    return None


def key_source() -> str | None:
    if (os.environ.get(ENV_KEY) or "").strip():
        return "env"
    return "file" if api_key() else None


def key_kind(key: str) -> str:
    """``rest`` for a project key, ``mcp`` for a workspace consumer key."""
    if key.startswith("ak_"):
        return AUTH_REST
    if key.startswith("ck_"):
        return AUTH_MCP
    if key.startswith("uak_"):
        raise BackendError(
            "this is a user API key (uak_...); the backend expects a project "
            "key (ak_...) or a workspace consumer key (ck_...)")
    raise BackendError(
        "unrecognised Composio key. Expected a project key (ak_...) or a "
        "workspace consumer key (ck_...) from Settings -> Sessions & API Key.")


def mask_secret(value: str | None) -> str:
    if not value:
        return "not set"
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}***{value[-2:]}"


def mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return value
    local, domain = value.split("@", 1)
    return f"{local[:2]}***@{domain}"


def _redact(text: str, key: str | None) -> str:
    if key:
        text = text.replace(key, "***")
    return text[:1000]


# --------------------------------------------------------------------------
# Read-only allow-list
# --------------------------------------------------------------------------


def _check_read_slug(tool_slug: str) -> str:
    slug = str(tool_slug or "").strip().upper()
    if not slug:
        raise BackendError("tool slug is required")
    if any(token in slug.split("_") for token in WRITE_TOKENS):
        raise BackendError(f"{slug} names a write action; the backend never runs it")
    if slug not in BACKEND_READ_TOOLS:
        raise BackendError(
            f"{slug} is not in the backend read allow-list "
            "(paid job_search tools are excluded)")
    return slug


# --------------------------------------------------------------------------
# REST transport (project key)
# --------------------------------------------------------------------------


def _base_url() -> str:
    return (os.environ.get(ENV_BASE) or API_BASE).rstrip("/")


def _mcp_url() -> str:
    return (os.environ.get(ENV_MCP_URL) or MCP_URL).rstrip("/")


def _client(transport: httpx.BaseTransport | None, timeout: float) -> httpx.Client:
    return httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)


def _error_message(response: httpx.Response, key: str | None) -> str:
    message = ""
    try:
        body = response.json()
        if isinstance(body, dict):
            message = str(body.get("error") or body.get("message") or "")
    except ValueError:
        message = response.text[:300]
    message = message or response.reason_phrase or "request failed"
    return _redact(f"HTTP {response.status_code}: {message}", key)


def _rest_request(method: str, path: str, *, key: str, transport: httpx.BaseTransport | None,
                  params: list[tuple[str, str]] | None = None,
                  payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if key_kind(key) != AUTH_REST:
        raise BackendError("the REST transport needs a project key (ak_...)")
    url = f"{_base_url()}{path}"
    headers = {"x-api-key": key, "accept": "application/json"}
    try:
        with _client(transport, TIMEOUT_SECONDS) as client:
            response = client.request(method, url, headers=headers,
                                      params=params, json=payload)
    except httpx.HTTPError as exc:
        raise BackendError(_redact(f"network error: {exc.__class__.__name__}", key)) from exc
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise BackendError("response too large; refusing to read it")
    if response.status_code >= 400:
        raise BackendError(_error_message(response, key))
    try:
        body = response.json()
    except ValueError as exc:
        raise BackendError("Composio returned a non-JSON response") from exc
    if not isinstance(body, dict):
        raise BackendError("Composio returned an unexpected response shape")
    return body


def list_accounts(key: str, *, transport: httpx.BaseTransport | None = None,
                  toolkit: str = "linkedin") -> list[dict[str, Any]]:
    body = _rest_request("GET", "/api/v3/connected_accounts", key=key, transport=transport,
                         params=[("toolkit_slugs", toolkit), ("statuses", "ACTIVE"),
                                 ("limit", "50")])
    items = body.get("items")
    if not isinstance(items, list):
        raise BackendError("Composio returned no connected-account list")
    return [item for item in items if isinstance(item, dict)]


def _pick_account(accounts: list[dict[str, Any]], toolkit: str = "linkedin",
                  account_id: str | None = None) -> dict[str, Any]:
    if account_id:
        for item in accounts:
            if str(item.get("id")) == account_id:
                return item
        raise BackendError(f"connected account {account_id} is not active for {toolkit}")
    active = [item for item in accounts
              if (item.get("toolkit") or {}).get("slug") == toolkit
              and str(item.get("status", "ACTIVE")).upper() == "ACTIVE"]
    if not active:
        raise BackendError(f"no active {toolkit} connected account was returned")
    return active[0]


def _rest_execute(slug: str, arguments: dict[str, Any], key: str,
                  account_id: str | None,
                  transport: httpx.BaseTransport | None) -> dict[str, Any]:
    account = (account_id or os.environ.get(ENV_ACCOUNT) or "").strip() or None
    body: dict[str, Any] = {"arguments": dict(arguments or {})}
    if account:
        body["connected_account_id"] = account
    response = _rest_request("POST", f"/api/v3/tools/execute/{slug}", key=key,
                             transport=transport, payload=body)
    if not bool(response.get("successful")):
        raise BackendError(_redact(
            f"{slug} failed: {response.get('error') or 'no error text returned'}", key))
    data = response.get("data")
    return {
        "successful": True,
        "slug": slug,
        "data": data if isinstance(data, dict) else {"value": data},
        "log_id": response.get("log_id"),
        "transport": AUTH_REST,
    }


# --------------------------------------------------------------------------
# MCP transport (workspace consumer key)
# --------------------------------------------------------------------------


def _mcp_headers(key: str, session_id: str | None = None) -> dict[str, str]:
    headers = {
        "x-consumer-api-key": key,
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
    }
    if session_id:
        headers["mcp-session-id"] = session_id
    return headers


def _sse_messages(text: str) -> list[dict[str, Any]]:
    events: list[str] = []
    lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("data:"):
            lines.append(line[5:].lstrip())
        elif not line.strip() and lines:
            events.append("\n".join(lines))
            lines = []
    if lines:
        events.append("\n".join(lines))
    messages: list[dict[str, Any]] = []
    for event in events:
        try:
            parsed = json.loads(event)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            messages.append(parsed)
    return messages


def _mcp_messages(response: httpx.Response, key: str) -> list[dict[str, Any]]:
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise BackendError("response too large; refusing to read it")
    if response.status_code >= 400:
        raise BackendError(_error_message(response, key))
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        return _sse_messages(response.text)
    try:
        body = response.json()
    except ValueError as exc:
        raise BackendError("Composio MCP returned a non-JSON response") from exc
    return [body] if isinstance(body, dict) else []


def _mcp_post(client: httpx.Client, key: str, body: dict[str, Any],
              session_id: str | None = None) -> httpx.Response:
    try:
        return client.post(_mcp_url(), headers=_mcp_headers(key, session_id), json=body)
    except httpx.HTTPError as exc:
        raise BackendError(_redact(f"network error: {exc.__class__.__name__}", key)) from exc


def _mcp_initialize(client: httpx.Client, key: str) -> str | None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                       "clientInfo": {"name": "careerpilot", "version": "2.1.0"}}}
    response = _mcp_post(client, key, body)
    messages = _mcp_messages(response, key)
    session_id = response.headers.get("mcp-session-id")
    _check_rpc(messages, 1, key, "initialize")
    note = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
    ack = _mcp_post(client, key, note, session_id)
    if ack.status_code >= 400:
        raise BackendError(_error_message(ack, key))
    return session_id


def _check_rpc(messages: list[dict[str, Any]], rid: int, key: str, method: str) -> dict[str, Any]:
    message = next((item for item in messages if item.get("id") == rid), None)
    if message is None:
        message = messages[-1] if messages else None
    if message is None:
        raise BackendError(f"Composio MCP returned no response for {method}")
    error = message.get("error")
    if isinstance(error, dict):
        raise BackendError(_redact(
            f"{method} failed: {error.get('message') or error.get('code')}", key))
    result = message.get("result")
    return result if isinstance(result, dict) else {}


def _mcp_call(name: str, arguments: dict[str, Any], key: str,
              transport: httpx.BaseTransport | None) -> dict[str, Any]:
    with _client(transport, MCP_TIMEOUT_SECONDS) as client:
        session_id = _mcp_initialize(client, key)
        body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": name, "arguments": arguments}}
        response = _mcp_post(client, key, body, session_id)
        messages = _mcp_messages(response, key)
        result = _check_rpc(messages, 2, key, name)
    if result.get("isError"):
        text = " ".join(str(item.get("text", "")) for item in result.get("content", [])
                        if isinstance(item, dict))
        raise BackendError(_redact(f"{name} failed: {text or 'tool error'}", key))
    content = result.get("content")
    if isinstance(content, list) and content:
        text = content[0].get("text") if isinstance(content[0], dict) else None
        if isinstance(text, str):
            try:
                parsed = json.loads(text)
            except ValueError:
                return {"value": text}
            return parsed if isinstance(parsed, dict) else {"value": parsed}
    return result


def _mcp_execute(slug: str, arguments: dict[str, Any], key: str,
                 transport: httpx.BaseTransport | None) -> dict[str, Any]:
    envelope = _mcp_call("COMPOSIO_MULTI_EXECUTE_TOOL", {
        "tools": [{"tool_slug": slug, "arguments": dict(arguments or {})}],
        "sync_response_to_workbench": False,
    }, key, transport)
    inner = envelope.get("data") if isinstance(envelope.get("data"), dict) else {}
    results = inner.get("results") or []
    if not results:
        error = envelope.get("error") or inner.get("error") or "no result returned"
        raise BackendError(_redact(f"{slug} failed: {error}", key))
    first = results[0] if isinstance(results[0], dict) else {}
    response = first.get("response") if isinstance(first.get("response"), dict) else {}
    if not response.get("successful"):
        error = response.get("error") or inner.get("error") or "no error text returned"
        raise BackendError(_redact(f"{slug} failed: {error}", key))
    data = response.get("data")
    return {
        "successful": True,
        "slug": slug,
        "data": data if isinstance(data, dict) else {"value": data},
        "log_id": envelope.get("log_id"),
        "transport": AUTH_MCP,
    }


# --------------------------------------------------------------------------
# Public execution
# --------------------------------------------------------------------------


def execute(tool_slug: str, arguments: dict[str, Any] | None = None, *,
            key: str | None = None, account_id: str | None = None,
            transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Run one allow-listed read tool and return ``{successful, data, ...}``."""
    slug = _check_read_slug(tool_slug)
    api = key or api_key()
    if not api:
        raise BackendError(
            "no Composio key: set COMPOSIO_API_KEY or write the key to "
            f"{key_file()}")
    kind = key_kind(api)
    args = dict(arguments or {})
    if kind == AUTH_REST:
        return _rest_execute(slug, args, api, account_id, transport)
    return _mcp_execute(slug, args, api, transport)


def _identity(payload: dict[str, Any]) -> dict[str, Any]:
    """Flatten the shapes Composio has returned for ``WHO_AM_I``."""
    data = payload
    if isinstance(data.get("data"), dict) and not data.get("email"):
        data = data["data"]
    email = data.get("email") if isinstance(data.get("email"), str) else None
    return {
        "name": data.get("name"),
        "email": email,
        "sub": data.get("sub"),
        "verified": bool(email or data.get("name")),
    }


# --------------------------------------------------------------------------
# Recording and status
# --------------------------------------------------------------------------


def _record(db: Database) -> dict[str, Any]:
    return get_preference(db, PREFERENCE_KEY)


def connect(db: Database, *, key: str | None = None, account_id: str | None = None,
            transport: httpx.BaseTransport | None = None,
            actor: str = "opencode-agent") -> dict[str, Any]:
    """Verify the backend link and store only the account id and identity."""
    api = key or api_key()
    if not api:
        raise BackendError(
            "no Composio key found. Copy it from Settings -> Sessions & API Key "
            f"and save it to {key_file()} (chmod 600), or export {ENV_KEY}.")
    kind = key_kind(api)
    account_value = (account_id or "").strip() or None
    if kind == AUTH_REST:
        accounts = list_accounts(api, transport=transport)
        account = _pick_account(accounts, account_id=account_value)
        account_value = str(account.get("id"))

    who = execute("LINKEDIN_WHO_AM_I", {}, key=api, account_id=account_value,
                  transport=transport)
    identity = _identity(who["data"])
    if not identity["verified"]:
        raise BackendError("WHO_AM_I returned no identity; not marking the backend connected")

    record = {
        "account_id": account_value,
        "auth": kind,
        "toolkit": "linkedin",
        "identity": {k: identity[k] for k in ("name", "email", "sub")},
        "connected_at": now_iso(),
        "last_check_at": now_iso(),
        "last_error": None,
        "source": key_source() or "argument",
    }
    set_preference(db, PREFERENCE_KEY, record, actor=actor)
    db.audit("linkedin.backend_connected", "preference", PREFERENCE_KEY,
             {"account_id": record["account_id"], "auth": kind,
              "identity": bool(identity["verified"])}, actor=actor)
    return {
        "connected": True,
        "account_id": record["account_id"],
        "auth": kind,
        "identity": identity,
        "transport": "Composio REST API" if kind == AUTH_REST else "Composio MCP",
        "live_test": {
            "capability": "account_identity",
            "tool": "LINKEDIN_WHO_AM_I",
            "ok": True,
            "at": record["connected_at"],
            "evidence": ("backend call (Composio "
                         + ("REST API" if kind == AUTH_REST else "MCP, consumer key")
                         + ") returned the member identity"),
            "observed_fields": [k for k in ("name", "email", "sub") if identity.get(k)],
        },
    }


def probe(db: Database, *, key: str | None = None,
          transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Read the profile through the backend and refresh the stored state."""
    record = _record(db)
    account_id = str(record.get("account_id") or "") or None
    result = execute("LINKEDIN_GET_MY_INFO", {}, key=key,
                     account_id=account_id, transport=transport)
    data = result["data"]
    record.update({
        "last_check_at": now_iso(),
        "last_error": None,
        "connected_at": record.get("connected_at") or now_iso(),
    })
    set_preference(db, PREFERENCE_KEY, record, actor="opencode-agent")
    fields = sorted(k for k in ("firstName", "lastName", "headline", "profileUrl")
                    if k in data)
    return {
        "ok": True,
        "account_id": account_id,
        "auth": record.get("auth"),
        "fields": fields,
        "live_test": {
            "capability": "profile_retrieval",
            "tool": "LINKEDIN_GET_MY_INFO",
            "ok": True,
            "at": now_iso(),
            "evidence": ("backend call (Composio "
                         + ("REST API" if record.get("auth") == AUTH_REST else "MCP")
                         + ") returned the member profile"),
            "observed_fields": fields,
        },
    }


def record_error(db: Database, message: str) -> None:
    record = _record(db)
    record["last_error"] = str(message)[:500]
    record["last_check_at"] = now_iso()
    set_preference(db, PREFERENCE_KEY, record, actor="opencode-agent")


def status(db: Database) -> dict[str, Any]:
    """Report the backend link without making a network call."""
    record = _record(db)
    configured = bool(api_key())
    identity = record.get("identity") or {}
    connected = bool(configured and record.get("auth")
                     and (identity.get("name") or identity.get("email")))
    if not configured:
        state = "NOT_CONFIGURED"
    elif record.get("last_error") and not connected:
        state = "ERROR"
    elif connected:
        state = "CONNECTED"
    else:
        state = "CONFIGURED"
    auth = record.get("auth")
    return {
        "state": state,
        "configured": configured,
        "connected": connected,
        "key_source": key_source(),
        "auth": auth,
        "account_id": record.get("account_id"),
        "identity": {
            "name": identity.get("name"),
            "email": mask_email(identity.get("email")),
            "sub": identity.get("sub"),
        },
        "connected_at": record.get("connected_at"),
        "last_check_at": record.get("last_check_at"),
        "last_error": record.get("last_error"),
        "transport": ("Composio REST API" if auth == AUTH_REST
                      else "Composio MCP (consumer key)" if auth == AUTH_MCP else None),
        "read_tools": len(BACKEND_READ_TOOLS),
    }


def human_line(data: dict[str, Any]) -> str:
    if not data.get("configured"):
        return ("not connected: no Composio key is set (expected at "
                f"{key_file()})")
    if data.get("connected"):
        who = data["identity"].get("name") or "the authorized member"
        if data.get("auth") == AUTH_REST:
            return f"connected via Composio REST API (read-only) as {who}"
        return f"connected via Composio MCP with the workspace consumer key (read-only) as {who}"
    return "configured, not verified yet: run careerpilot linkedin backend-connect"
