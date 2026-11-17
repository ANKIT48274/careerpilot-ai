"""Email provider selection.

The SMTP implementation in :mod:`careerpilot.outreach` is preserved unchanged.
Gmail is an additional provider and is never selected implicitly when the flag is
absent: the default is ``smtp`` only when SMTP is fully configured, otherwise
``none`` (draft export only).
"""
from __future__ import annotations

import os
from typing import Any

from .db import Database
from .outreach import send_approved as send_via_smtp
from .outreach import smtp_configured

PROVIDERS = ("none", "smtp", "gmail_api")


def resolve_provider() -> str:
    raw = os.environ.get("CAREERPILOT_EMAIL_PROVIDER", "").strip().lower()
    if raw in PROVIDERS:
        return raw
    return "smtp" if smtp_configured() else "none"


def send_approved(db: Database, settings, draft_id: str, *, confirm: str = "SEND",
                  provider: str | None = None) -> dict[str, Any]:
    """Send one approved draft through the selected provider."""
    selected = (provider or resolve_provider()).strip().lower()
    if selected not in PROVIDERS:
        raise ValueError(f"Unknown email provider: {selected}. Allowed: {', '.join(PROVIDERS)}.")
    if selected == "none":
        raise ValueError(
            "No email provider is configured. Drafts can be exported as .eml and sent manually."
        )
    if selected == "smtp":
        return {"provider": "smtp", "result": send_via_smtp(db, draft_id, confirm=confirm)}
    from .gmail.send import send_draft

    return {"provider": "gmail_api", "result": send_draft(db, settings, draft_id, confirm=confirm)}
