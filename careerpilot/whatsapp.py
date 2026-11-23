"""Optional WhatsApp notifications through the official Meta Cloud API.

Disabled by default. There is no WhatsApp Web automation, no QR pairing and no
session cookie: the only transport is an HTTPS POST to
``graph.facebook.com`` with an approved template. Nothing is sent unless the
operator has configured every credential and passes ``confirm="SEND"``.
"""
from __future__ import annotations

import os
import re
from typing import Any

import httpx

from .db import Database, now_iso

GRAPH_VERSION = "v21.0"
GRAPH_BASE = "https://graph.facebook.com"

ENABLED_FLAG = "CAREERPILOT_WHATSAPP_ENABLED"
PHONE_ID = "CAREERPILOT_WHATSAPP_PHONE_ID"
TOKEN = "CAREERPILOT_WHATSAPP_TOKEN"
RECIPIENT = "CAREERPILOT_WHATSAPP_RECIPIENT"
TEMPLATE_DIGEST = "CAREERPILOT_WHATSAPP_TEMPLATE_DIGEST"
TEMPLATE_ALERT = "CAREERPILOT_WHATSAPP_TEMPLATE_ALERT"
TEMPLATE_LANG = "CAREERPILOT_WHATSAPP_TEMPLATE_LANG"

REQUIRED = (PHONE_ID, TOKEN, RECIPIENT)

# Official documentation only. Kept here so the CLI, dashboard and docs report
# the same links without duplicating them.
DOCS = {
    "cloud_api": "https://developers.facebook.com/docs/whatsapp/cloud-api",
    "templates": "https://developers.facebook.com/docs/whatsapp/business-management-api/message-templates",
    "phone_numbers": "https://developers.facebook.com/docs/whatsapp/cloud-api/phone-numbers",
    "access_tokens": "https://developers.facebook.com/docs/whatsapp/business-management-api/get-started",
    "business_policy": "https://business.whatsapp.com/policy",
    "app_dashboard": "https://developers.facebook.com/apps/",
}


class WhatsAppError(RuntimeError):
    """Configuration or delivery failure."""


def _flag(name: str) -> str:
    return os.environ.get(name, "").strip()


def enabled() -> bool:
    return _flag(ENABLED_FLAG).lower() in {"1", "true", "yes", "on"}


def _local_issues() -> list[str]:
    """Format checks that need no Meta call and never reveal a value."""
    issues: list[str] = []
    phone_id = _flag(PHONE_ID)
    if phone_id and not phone_id.isdigit():
        issues.append(f"{PHONE_ID} must be the numeric Meta Phone Number ID (digits only)")
    recipient = _flag(RECIPIENT)
    if recipient and not re.fullmatch(r"\+?[1-9]\d{7,14}", recipient):
        issues.append(f"{RECIPIENT} must be an E.164 number such as 919800000000")
    language = _flag(TEMPLATE_LANG) or "en"
    if not re.fullmatch(r"[a-z]{2}(?:_[A-Z]{2})?", language):
        issues.append(f"{TEMPLATE_LANG} must look like 'en' or 'en_US'")
    if not _flag(TEMPLATE_DIGEST) and not _flag(TEMPLATE_ALERT):
        issues.append("at least one approved template name is required")
    return issues


def status() -> dict[str, Any]:
    missing = [name for name in REQUIRED if not _flag(name)]
    issues = _local_issues()
    templates = {
        "digest": _flag(TEMPLATE_DIGEST) or None,
        "alert": _flag(TEMPLATE_ALERT) or None,
    }
    ready = bool(enabled() and not missing and not issues and any(templates.values()))
    return {
        "enabled": enabled(),
        "configured": not missing,
        "ready_to_send": ready,
        "missing": missing,
        "issues": issues,
        "recipient_set": bool(_flag(RECIPIENT)),
        "templates": templates,
        "language": _flag(TEMPLATE_LANG) or "en",
        "transport": "meta_cloud_api",
        "web_automation": False,
        "live_test": "never run",
        "docs": DOCS,
        "note": ("Template messages only, and only with every Meta credential present. "
                 "A live test is required before this can be reported as connected."),
    }


def build_payload(recipient: str, template: str, language: str,
                  params: list[str]) -> dict[str, Any]:
    return {
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": language},
            "components": [{
                "type": "body",
                "parameters": [{"type": "text", "text": str(value)[:200]} for value in params],
            }],
        },
    }


def send_template(kind: str, params: list[str], *, confirm: str,
                  db: Database | None = None,
                  client: httpx.Client | None = None) -> dict[str, Any]:
    """Send one approved template. Every gate is checked before any HTTP call."""
    if confirm != "SEND":
        raise ValueError("Sending requires confirm='SEND'.")
    if not enabled():
        raise WhatsAppError(f"WhatsApp notifications are disabled. Set {ENABLED_FLAG}=true.")
    state = status()
    if not state["configured"]:
        raise WhatsAppError("WhatsApp is not configured: missing " + ", ".join(state["missing"]))
    if state["issues"]:
        raise WhatsAppError("WhatsApp configuration is invalid: " + "; ".join(state["issues"]))
    if kind not in {"digest", "alert"}:
        raise WhatsAppError(f"Unknown template kind: {kind}")
    template = (state["templates"].get(kind) or "").strip()
    if not template:
        raise WhatsAppError(f"No approved template configured for '{kind}'.")

    payload = build_payload(_flag(RECIPIENT), template, state["language"], params)
    url = f"{GRAPH_BASE}/{GRAPH_VERSION}/{_flag(PHONE_ID)}/messages"
    headers = {"Authorization": f"Bearer {_flag(TOKEN)}",
               "Content-Type": "application/json"}
    owns = client is None
    http = client or httpx.Client(timeout=20.0)
    try:
        response = http.post(url, json=payload, headers=headers)
    finally:
        if owns:
            http.close()
    if response.status_code >= 400:
        raise WhatsAppError(f"WhatsApp API rejected the message (HTTP {response.status_code}).")
    data = response.json() if response.content else {}
    message_id = None
    messages = data.get("messages") or []
    if messages:
        message_id = messages[0].get("id")
    if db is not None:
        db.audit("whatsapp.sent", "notification", message_id,
                 {"kind": kind, "template": template})
        db.execute(
            "INSERT INTO notification(kind, title, body, created_at, channel, link) "
            "VALUES (?,?,?,?,?,?)",
            (f"whatsapp.{kind}", f"WhatsApp {kind} notification sent",
             "Template message delivered to the configured recipient.",
             now_iso(), "whatsapp", message_id),
        )
    return {"sent": True, "message_id": message_id, "kind": kind, "template": template}
