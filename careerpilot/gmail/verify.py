"""Capability self-check for the Gmail connection.

Two capabilities are reported separately and honestly:

``read``  the token works and ``gmail.readonly`` was granted, so job-alert
          ingestion and reply sync can run;
``send``  ``gmail.send`` was granted **and** the sending flag is on.

No email is sent by this command. A real send test needs a candidate-supplied
test address and an explicit confirmation, so it is never attempted here.
"""
from __future__ import annotations

from typing import Any

from ..db import Database
from . import auth


def _client_file_check(settings) -> dict[str, Any]:
    try:
        path = auth.client_file_path(settings)
    except auth.GmailError as exc:
        return {"ok": False, "path": None, "reason": str(exc)[:300]}
    if not path.is_file():
        return {"ok": False, "path": str(path), "reason": "client file does not exist"}
    try:
        import json

        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "path": str(path), "reason": f"client file is not valid JSON: {exc}"}
    client_type = "installed" if "installed" in payload else (
        "web" if "web" in payload else "unknown")
    if client_type != "installed":
        return {
            "ok": False, "path": str(path), "client_type": client_type,
            "reason": "an OAuth client of type 'Desktop app' is required (JSON key 'installed')",
        }
    return {"ok": True, "path": str(path), "client_type": client_type, "reason": None}


def verify(settings, db: Database, *, client: Any | None = None) -> dict[str, Any]:
    state = auth.status(settings, db)
    checks: list[dict[str, Any]] = []

    file_check = _client_file_check(settings)
    checks.append({
        "check": "oauth_client_file",
        "ok": file_check["ok"],
        "detail": file_check["path"] or "not configured",
        "reason": file_check["reason"],
    })
    checks.append({
        "check": "token_present",
        "ok": bool(state.get("connected")),
        "detail": state.get("token_file") or "no stored token",
        "reason": None if state.get("connected") else "run: careerpilot gmail connect",
    })

    profile_email = None
    live_ok = False
    live_error = None
    if state.get("connected"):
        try:
            token_client = client or auth.connected_client(settings)
            profile_email = token_client.profile_email()
            live_ok = True
        except Exception as exc:  # noqa: BLE001 - report, never raise from a check
            live_error = f"{type(exc).__name__}: {str(exc)[:300]}"
    checks.append({
        "check": "token_refresh_and_profile",
        "ok": live_ok,
        "detail": profile_email or ("not attempted" if not state.get("connected") else "failed"),
        "reason": live_error or (None if live_ok else "run: careerpilot gmail connect"),
    })

    granted = list(state.get("granted_scopes") or [])
    read_ok = live_ok and any("gmail.readonly" in scope for scope in granted)
    send_scope = any("gmail.send" in scope for scope in granted)
    send_flag = bool(state.get("send_enabled"))
    send_ok = live_ok and send_scope and send_flag

    checks.append({
        "check": "scope_gmail_readonly",
        "ok": read_ok,
        "detail": "granted" if read_ok else "not granted",
        "reason": None if read_ok else "re-run careerpilot gmail connect and approve read access",
    })
    checks.append({
        "check": "scope_gmail_send",
        "ok": send_scope,
        "detail": "granted" if send_scope else "not granted",
        "reason": None if send_scope else "re-run careerpilot gmail connect and approve sending",
    })
    checks.append({
        "check": "send_flag",
        "ok": send_flag,
        "detail": "CAREERPILOT_GMAIL_SEND_ENABLED is on" if send_flag else "off",
        "reason": None if send_flag else "set CAREERPILOT_GMAIL_SEND_ENABLED=true only when ready",
    })

    result = {
        "configured": bool(state.get("configured")),
        "connected": bool(state.get("connected")),
        "authorized": bool(read_ok or send_scope),
        "account": state.get("account") or profile_email,
        "expected_account": state.get("expected_account"),
        "scopes_required": list(state.get("scopes") or []),
        "scopes_granted": granted,
        "missing_scopes": list(state.get("missing_scopes") or []),
        "read": {
            "available": read_ok,
            "capabilities": ["job alerts", "application thread replies"] if read_ok else [],
        },
        "send": {
            "available": send_ok,
            "scope_granted": send_scope,
            "flag_enabled": send_flag,
            "capabilities": ["approval-gated application email"] if send_ok else [],
            "test": "not performed: a live send test needs a candidate-supplied test address "
                    "and an explicit confirmation, and is never run automatically",
        },
        "last_sync_at": state.get("last_sync_at"),
        "token_expiry": state.get("token_expiry"),
        "checks": checks,
        # "ok" means the read path is healthy. Sending is optional and is
        # reported separately in result["send"].
        "ok": all(check["ok"] for check in checks
                  if check["check"] not in {"send_flag", "scope_gmail_send"}),
    }
    db.audit("gmail.verified", "gmail", result["account"],
             {"read": read_ok, "send": send_ok, "connected": result["connected"]})
    return result
