"""Local notifications: dashboard rows and optional desktop notifications."""
from __future__ import annotations

import shutil
import subprocess
from typing import Any

from .db import Database, now_iso


def create_notification(db: Database, kind: str, title: str, body: str = "",
                        link: str | None = None, channel: str = "dashboard") -> int:
    db.execute(
        "INSERT INTO notification(kind, title, body, created_at, channel, link) VALUES (?,?,?,?,?,?)",
        (kind, title, body, now_iso(), channel, link),
    )
    return int(db.scalar("SELECT last_insert_rowid()", default=0))


def desktop_notify(title: str, body: str = "") -> bool:
    """Best-effort desktop notification. No email or remote channel is used."""
    binary = shutil.which("notify-send")
    if not binary:
        return False
    try:
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            [binary, "--app-name=CareerPilot", title, body[:500]],
            check=False, timeout=10,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except (OSError, subprocess.TimeoutExpired):
        return False


def unread(db: Database, limit: int = 20) -> list[dict[str, Any]]:
    return [dict(r) for r in db.query(
        "SELECT * FROM notification WHERE read_at IS NULL ORDER BY created_at DESC LIMIT ?", (limit,)
    )]


def mark_read(db: Database, notification_id: int) -> None:
    db.execute("UPDATE notification SET read_at = ? WHERE id = ?", (now_iso(), notification_id))
