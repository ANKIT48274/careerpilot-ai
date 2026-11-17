"""Reply detection for tracked Gmail threads.

Only threads that CareerPilot sent into are inspected, and only message
metadata plus a short snippet is stored. A reply is attached to the originating
draft and application; anything ambiguous stays unverified rather than being
guessed.
"""
from __future__ import annotations

from typing import Any

from ..db import Database, now_iso
from .auth import GmailAuthError, connected_client, connection_metadata, update_metadata


def _header_map(message: dict[str, Any]) -> dict[str, str]:
    payload = message.get("payload") or {}
    headers = payload.get("headers") or []
    result: dict[str, str] = {}
    for header in headers:
        name = str(header.get("name") or "").lower()
        if name:
            result[name] = str(header.get("value") or "")
    return result


def sync_replies(db: Database, settings, *, client: Any | None = None,
                 max_threads: int = 25) -> dict[str, Any]:
    metadata = connection_metadata(db)
    account = (metadata.get("account") or "").strip().lower()
    if not account:
        raise GmailAuthError("Connected Gmail account is unknown; run: careerpilot gmail connect")

    rows = db.query(
        "SELECT thread_id, draft_id, application_id FROM gmail_message "
        "WHERE direction = 'outbound' AND thread_id IS NOT NULL "
        "ORDER BY received_at DESC, id DESC"
    )
    threads: dict[str, dict[str, Any]] = {}
    for row in rows:
        threads.setdefault(row["thread_id"], {
            "draft_id": row["draft_id"], "application_id": row["application_id"]})

    client = client or connected_client(settings)
    added = 0
    checked = 0
    for thread_id, link in list(threads.items())[:max_threads]:
        checked += 1
        data = client.get_thread(thread_id)
        for message in data.get("messages") or []:
            message_id = message.get("id")
            if not message_id:
                continue
            if db.one("SELECT 1 FROM gmail_message WHERE message_id = ?", (message_id,)):
                continue
            headers = _header_map(message)
            sender = headers.get("from", "")
            if account in sender.lower():
                continue
            subject = headers.get("subject", "")
            received = headers.get("date") or now_iso()
            snippet = (message.get("snippet") or "")[:500]
            db.execute(
                "INSERT OR IGNORE INTO gmail_message(message_id, thread_id, draft_id, application_id, "
                "direction, account, from_addr, to_addr, subject, received_at, snippet, recorded_at, "
                "category) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (message_id, thread_id, link["draft_id"], link["application_id"], "inbound",
                 account, sender, headers.get("to", ""), subject, received, snippet, now_iso(),
                 "reply"),
            )
            if link["draft_id"]:
                db.execute(
                    "INSERT INTO communication_log(application_id, draft_id, at, direction, channel, "
                    "summary) VALUES (?,?,?,?,?,?)",
                    (link["application_id"], link["draft_id"], now_iso(), "inbound", "email",
                     f"Gmail reply: {subject}".strip()),
                )
                db.execute(
                    "UPDATE outreach_draft SET status = 'replied' "
                    "WHERE id = ? AND status = 'sent'",
                    (link["draft_id"],),
                )
            added += 1

    synced_at = now_iso()
    update_metadata(db, last_sync_at=synced_at)
    db.audit("gmail.replies_synced", "gmail", account,
             {"threads": checked, "new_messages": added})
    return {"account": account, "threads": checked, "new_messages": added,
            "last_sync_at": synced_at}
