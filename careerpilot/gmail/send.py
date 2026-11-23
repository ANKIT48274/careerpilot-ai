"""Approval-gated sending through the Gmail API.

Sending requires all of:

1. ``confirm="SEND"``;
2. ``CAREERPILOT_GMAIL_SEND_ENABLED`` set to a true value;
3. an existing draft in ``approved`` status with a recipient;
4. no unresolved ``{{PLACEHOLDER}}`` tokens in subject or body;
5. a known connected account.

The SMTP path in :mod:`careerpilot.outreach` is untouched; this is an
additional provider, selected explicitly.
"""
from __future__ import annotations

import base64
import os
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from ..db import Database, now_iso
from ..outreach import get_draft
from .auth import (
    SEND_FLAG,
    GmailAuthError,
    GmailNotConfigured,
    connected_client,
    connection_metadata,
)

PLACEHOLDER_MARKERS = ("{{", "}}")
MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024


def build_raw_message(*, from_addr: str, to_addr: str, subject: str, body: str,
                      attachment_path: Path | None = None) -> str:
    message = EmailMessage()
    message["From"] = from_addr
    message["To"] = to_addr
    message["Subject"] = subject
    message.set_content(body)
    if attachment_path is not None:
        message.add_attachment(
            attachment_path.read_bytes(),
            maintype="application",
            subtype="pdf",
            filename=attachment_path.name,
        )
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


def send_flag_enabled() -> bool:
    return os.environ.get(SEND_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def send_draft(db: Database, settings, draft_id: str, *, confirm: str,
               client: Any | None = None,
               attachment_path: Path | None = None) -> dict[str, Any]:
    if confirm != "SEND":
        raise ValueError("Sending requires confirm='SEND'.")
    if not send_flag_enabled():
        raise ValueError(
            f"Gmail sending is disabled. Set {SEND_FLAG}=true and approve the draft first."
        )
    draft = get_draft(db, draft_id)
    if not draft:
        raise ValueError(f"draft not found: {draft_id}")
    if draft["status"] == "sent":
        raise ValueError("This draft was already sent; refusing to send it twice.")
    if draft["status"] != "approved":
        raise ValueError("Draft is not approved.")
    if draft.get("channel") != "email":
        raise ValueError("Only email drafts can be sent through Gmail.")
    recipient = (draft.get("recipient_email") or "").strip()
    if not recipient:
        raise ValueError("Draft has no recipient address.")

    subject = draft.get("subject") or ""
    body = draft.get("body") or ""
    joined = f"{subject}\n{body}"
    if any(marker in joined for marker in PLACEHOLDER_MARKERS):
        raise ValueError("Draft still contains unresolved {{PLACEHOLDER}} tokens; edit it first.")

    metadata = connection_metadata(db)
    account = (metadata.get("account") or "").strip()
    if not account:
        raise GmailAuthError("Connected Gmail account is unknown; run: careerpilot gmail connect")

    if attachment_path is not None:
        path = Path(attachment_path).expanduser()
        if not path.is_file():
            raise ValueError(f"Attachment is not a readable file: {path}")
        if path.suffix.lower() != ".pdf":
            raise ValueError(f"Attachment is not a PDF: {path}")
        size = path.stat().st_size
        if size == 0 or size > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"Attachment size is invalid ({size} bytes): {path}")
        if path.open("rb").read(5) != b"%PDF-":
            raise ValueError(f"Attachment is not a valid PDF: {path}")

    client = client or connected_client(settings)
    raw = build_raw_message(from_addr=account, to_addr=recipient, subject=subject,
                            body=body, attachment_path=attachment_path)
    result = client.send_raw(raw)
    message_id = result.get("id")
    thread_id = result.get("threadId")

    now = now_iso()
    db.execute(
        "UPDATE outreach_draft SET status = 'sent', sent_at = ?, send_method = 'gmail_api' WHERE id = ?",
        (now, draft_id),
    )
    db.execute(
        "INSERT INTO communication_log(application_id, draft_id, at, direction, channel, summary) "
        "VALUES (?,?,?,?,?,?)",
        (draft["application_id"], draft_id, now, "outbound", "email",
         f"Sent via Gmail API: {subject}"),
    )
    if message_id:
        db.execute(
            "INSERT OR IGNORE INTO gmail_message(message_id, thread_id, draft_id, application_id, "
            "direction, account, from_addr, to_addr, subject, received_at, snippet, recorded_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (message_id, thread_id, draft_id, draft["application_id"], "outbound", account,
             account, recipient, subject, now, None, now),
        )
    db.audit("outreach.sent_gmail", "outreach_draft", draft_id,
             {"message_id": message_id, "thread_id": thread_id})
    return {
        "draft": get_draft(db, draft_id),
        "message_id": message_id,
        "thread_id": thread_id,
        "send_method": "gmail_api",
    }


__all__ = ["build_raw_message", "send_draft", "send_flag_enabled", "GmailNotConfigured"]
