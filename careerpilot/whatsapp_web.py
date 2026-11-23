"""Local WhatsApp Web sender for the candidate's own number.

This is deliberately separate from :mod:`careerpilot.whatsapp`, which speaks the
official Meta Cloud API. There is no Meta app here: the candidate signs into
WhatsApp Web once in a dedicated browser profile and CareerPilot drives that
session to send a plain-text summary to the candidate's own number.

Rules this module keeps:

* one recipient only - the number configured in
  ``CAREERPILOT_WHATSAPP_WEB_NUMBER``;
* plain text only, no attachments, no media, no calls;
* never opens or replies to another person's chat;
* off by default, and the daily run uses it only when
  ``notifications.whatsapp_web`` is true.

WhatsApp's terms do not cover browser automation, so the session is opt-in and
the project documents the risk. The Meta Cloud API remains the supported path.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .db import Database, now_iso

NUMBER_FLAG = "CAREERPILOT_WHATSAPP_WEB_NUMBER"
PROFILE_ROOT = Path.home() / ".local/share/careerpilot/whatsapp-web"
MARKER_NAME = "careerpilot-whatsapp.json"
WEB_URL = "https://web.whatsapp.com"
MAX_TEXT = 6000

COMPOSER = 'footer div[contenteditable="true"], div[role="textbox"][contenteditable="true"]'
CHAT_LIST = '#pane-side, div[aria-label="Chat list"], div[role="grid"]'
QR_MARK = 'canvas[aria-label*="Scan"], div[data-ref]'
INVALID_NUMBER = re.compile(r"phone number shared via url is invalid|invalid phone number", re.I)


class WhatsAppWebError(RuntimeError):
    """Raised when the local WhatsApp Web session cannot send."""


def digits(number: str | None) -> str:
    return re.sub(r"\D", "", number or "")


def configured_number() -> str:
    return digits(os.environ.get(NUMBER_FLAG, ""))


def mask(number: str) -> str:
    number = digits(number)
    return f"+{number[:2]} ******{number[-4:]}" if len(number) >= 6 else "—"


def profile_dir() -> Path:
    return PROFILE_ROOT


def _marker_path() -> Path:
    return PROFILE_ROOT / MARKER_NAME


def _read_marker() -> dict[str, Any]:
    try:
        return json.loads(_marker_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _write_marker(**values: Any) -> None:
    PROFILE_ROOT.mkdir(parents=True, exist_ok=True)
    data = _read_marker()
    data.update(values)
    _marker_path().write_text(json.dumps(data, indent=2))
    _marker_path().chmod(0o600)


def status() -> dict[str, Any]:
    marker = _read_marker()
    number = configured_number()
    return {
        "transport": "whatsapp-web (local Playwright session)",
        "profile": str(PROFILE_ROOT),
        "profile_exists": (PROFILE_ROOT / "Default").is_dir(),
        "logged_in": bool(marker.get("logged_in")),
        "last_login_at": marker.get("last_login_at"),
        "last_sent_at": marker.get("last_sent_at"),
        "number": mask(number) if number else None,
        "number_configured": bool(number),
        "note": "Plain text to your own number only. Unofficial; Meta Cloud API is the supported path.",
    }


def _browser():
    from playwright.sync_api import sync_playwright

    PROFILE_ROOT.mkdir(parents=True, exist_ok=True)
    return sync_playwright()


def login(*, timeout_s: int = 240, headless: bool = False) -> dict[str, Any]:
    """Open WhatsApp Web so the candidate can scan the QR code once."""
    with _browser() as pw:
        context = pw.chromium.launch_persistent_context(
            str(PROFILE_ROOT), headless=headless, args=["--no-first-run"])
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(WEB_URL, wait_until="domcontentloaded")
        logged_in = False
        try:
            page.wait_for_selector(CHAT_LIST, timeout=timeout_s * 1000)
            logged_in = True
        except Exception:  # noqa: BLE001 - timeout means the QR is still showing
            logged_in = False
        finally:
            if logged_in:
                _write_marker(logged_in=True, last_login_at=now_iso())
            context.close()
    return {"logged_in": logged_in, "profile": str(PROFILE_ROOT)}


def _composer_ready(page, timeout_ms: int) -> bool:
    try:
        page.wait_for_selector(COMPOSER, timeout=timeout_ms)
        return True
    except Exception:  # noqa: BLE001
        return False


def send_text(text: str, *, headless: bool = True, timeout_s: int = 90) -> dict[str, Any]:
    """Send one plain-text message to the configured number."""
    number = configured_number()
    if not number:
        raise WhatsAppWebError(f"{NUMBER_FLAG} is not set")
    body = (text or "").strip()
    if not body:
        raise WhatsAppWebError("refusing to send an empty message")
    if len(body) > MAX_TEXT:
        body = body[:MAX_TEXT - 1] + "…"
    if not _read_marker().get("logged_in"):
        raise WhatsAppWebError("no saved WhatsApp Web session; run: careerpilot notify whatsapp-web login")

    url = f"{WEB_URL}/send?phone={number}"
    with _browser() as pw:
        context = pw.chromium.launch_persistent_context(
            str(PROFILE_ROOT), headless=headless, args=["--no-first-run"])
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded")
            if not _composer_ready(page, timeout_s * 1000):
                page_text = (page.inner_text("body") or "")[:400]
                if INVALID_NUMBER.search(page_text):
                    raise WhatsAppWebError(
                        f"WhatsApp Web says this number is invalid: {mask(number)}")
                raise WhatsAppWebError(
                    "WhatsApp Web did not show the message box; the session may have "
                    "expired. Run: careerpilot notify whatsapp-web login")
            if INVALID_NUMBER.search(page.inner_text("body") or ""):
                raise WhatsAppWebError(
                    f"WhatsApp Web says this number is invalid: {mask(number)}")
            composer = page.locator(COMPOSER).first
            composer.click()
            page.keyboard.insert_text(body)
            page.wait_for_timeout(400)
            page.keyboard.press("Enter")
            page.wait_for_timeout(2500)
            remaining = (composer.inner_text() or "").strip()
            if remaining:
                # Enter did not submit (rare); try the send button once.
                button = page.locator('button[aria-label="Send"], span[data-icon="send"]').first
                if button.count():
                    button.click()
                    page.wait_for_timeout(2000)
                    remaining = (composer.inner_text() or "").strip()
            if remaining:
                raise WhatsAppWebError("message did not leave the composer")
            _write_marker(logged_in=True, last_sent_at=now_iso(), last_number=mask(number))
            return {"sent": True, "number": mask(number), "chars": len(body)}
        finally:
            context.close()


def digest_text(db: Database, settings, *, today: date | None = None) -> str:
    """Short plain-text summary: new jobs, best matches, what was applied today."""
    day = (today or date.today()).isoformat()
    new_jobs = int(db.scalar(
        "SELECT COUNT(*) FROM job WHERE date(discovered_at) = ?", (day,), default=0))
    rows = db.query(
        "SELECT j.company_name, j.title, j.location, m.score FROM job j "
        "JOIN job_match m ON m.id = ("
        "  SELECT m2.id FROM job_match m2 WHERE m2.job_id = j.id "
        "  ORDER BY m2.created_at DESC, m2.id DESC LIMIT 1) "
        "WHERE j.ignored = 0 AND m.score >= ? "
        "ORDER BY m.score DESC LIMIT 8",
        (float(settings.get("matching.recommendation_thresholds.consider", 55)),),
    )
    sent = db.query(
        "SELECT a.id, j.company_name, j.title, a.status FROM application a "
        "JOIN job j ON j.id = a.job_id WHERE date(a.updated_at) = ? "
        "AND a.status IN ('USER_APPROVED','APPLIED','SUBMITTED','INTERVIEW','OFFER')",
        (day,),
    )
    lines = [f"CareerPilot — {datetime.now().strftime('%d %b %Y')}",
             f"Naye jobs: {new_jobs} | Match list: {len(rows)} | Apply hua: {len(sent)}"]
    if rows:
        lines.append("")
        lines.append("Top matches:")
        for index, row in enumerate(rows, 1):
            where = f" — {row['location']}" if row["location"] else ""
            lines.append(f"{index}. {row['company_name']} — {row['title']} "
                         f"({float(row['score']):.0f}){where}")
    if sent:
        lines.append("")
        lines.append("Aaj bheja:")
        for row in sent:
            lines.append(f"- {row['company_name']} — {row['title']} [{row['status']}]")
    lines.append("")
    lines.append("Details dashboard: http://127.0.0.1:8765")
    return "\n".join(lines)
