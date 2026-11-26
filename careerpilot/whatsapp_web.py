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
MAX_TEXT = 60000

CHUNK_CHARS = 2500
CHUNK_LINES = 80

COMPOSER = 'footer div[contenteditable="true"], div[aria-label="Type a message"]'
CHAT_LIST = '#pane-side, div[aria-label="Chat list"]'
NEW_CHAT = '[aria-label="New chat"]'
SEARCH = 'input[aria-label="Search name, number or @username"], input[aria-label="Search or start a new chat"]'
RESULT = 'div[role="listitem"], div[role="button"][tabindex="0"]'
QR_MARK = 'canvas[aria-label*="Scan"], div[data-ref]'
INVALID_NUMBER = re.compile(r"phone number shared via url is invalid|invalid phone number|no results found", re.I)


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


def _launch(pw, *, headless: bool):
    """Prefer the installed Google Chrome; WhatsApp Web blocks bundled Chromium."""
    options = dict(headless=headless, args=["--no-first-run", "--window-size=1280,900"])
    try:
        return pw.chromium.launch_persistent_context(str(PROFILE_ROOT), channel="chrome", **options)
    except Exception:  # noqa: BLE001 - fall back when Chrome is not installed
        return pw.chromium.launch_persistent_context(str(PROFILE_ROOT), **options)


def login(*, timeout_s: int = 240, headless: bool = False) -> dict[str, Any]:
    """Open WhatsApp Web so the candidate can scan the QR code once."""
    with _browser() as pw:
        context = _launch(pw, headless=headless)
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


def _norm(text: str) -> str:
    """Whitespace-insensitive form used to look for a message in the thread."""
    return re.sub(r"\s+", "", text or "")


LIST_MARK = re.compile(r"(?m)^\s*(?:\d+[.)]|[-•*])\s+")
# WhatsApp renders an emoji as an <img>, so it is absent from the text nodes.
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")


def _signature(text: str) -> str:
    """Text without list markers, the way WhatsApp Web prints it.

    WhatsApp renders a leading ``8.`` or ``-`` as a list marker and drops it from
    the text nodes, so the marker is removed on both sides before comparing.
    """
    cleaned = LIST_MARK.sub("", text or "")
    return _norm(EMOJI.sub("", cleaned))


def _chunks(text: str, limit: int = CHUNK_CHARS,
            max_lines: int = CHUNK_LINES) -> list[str]:
    """Split a long message into parts WhatsApp Web can actually deliver.

    A single very long paste is silently dropped, so the digest goes out as
    several numbered parts. Splitting happens between blocks (a job entry or a
    heading), never inside one, so a link is never cut in half.
    """
    text = (text or "").strip()
    if not text:
        return []
    units: list[str] = []
    for block in text.split("\n\n"):
        block = block.strip("\n")
        if not block.strip():
            continue
        if len(block) <= limit and block.count("\n") + 1 <= max_lines:
            units.append(block)
        else:  # a block that is itself too big: fall back to its lines
            units.extend(block.split("\n"))
    blocks: list[str] = []
    for unit in units:
        while len(unit) > limit:  # a single line longer than a whole part
            blocks.append(unit[:limit])
            unit = unit[limit:]
        blocks.append(unit)
    parts: list[str] = []
    current: list[str] = []
    size = lines = 0
    for block in blocks:
        block_lines = block.count("\n") + 1
        extra = len(block) + (2 if current else 0)
        if current and (size + extra > limit or lines + block_lines > max_lines):
            parts.append("\n\n".join(current))
            current, size, lines = [], 0, 0
            extra = len(block)
        current.append(block)
        size += extra
        lines += block_lines
    if current:
        parts.append("\n\n".join(current))
    return parts


def _send_part(page, body: str) -> None:
    """Type one part and press send, falling back to the send button."""
    composer = page.locator(COMPOSER).first
    composer.click()
    page.keyboard.insert_text(body)
    page.wait_for_timeout(400)
    page.keyboard.press("Enter")
    page.wait_for_timeout(1500)
    if (composer.text_content() or "").strip():
        button = page.locator('button[aria-label="Send"], span[data-icon="send"]').first
        if button.count():
            button.click()
            page.wait_for_timeout(1500)
    if (composer.text_content() or "").strip():
        raise WhatsAppWebError("message did not leave the composer")


def _visible(page) -> str:
    """Normalised text of the open conversation, without the composer.

    ``#main`` contains the footer with the message box, so reading its
    ``innerText`` can find the text of a message that is still sitting unsent in
    the composer. The footer is hidden for the read so the check only sees
    messages that actually left.
    """
    page.evaluate(
        "() => { const main = document.querySelector('#main');"
        " const sc = main && [...main.querySelectorAll('div')]"
        "   .find(d => d.scrollHeight > d.clientHeight + 200);"
        " if (sc) sc.scrollTop = sc.scrollHeight; }")
    page.wait_for_timeout(300)
    return _signature(page.evaluate(
        "() => { const main = document.querySelector('#main');"
        " if (!main) return '';"
        " const footer = main.querySelector('footer');"
        " const previous = footer ? footer.style.display : null;"
        " if (footer) footer.style.display = 'none';"
        " const text = main.innerText || '';"
        " if (footer) footer.style.display = previous || '';"
        " return text; }"))


def _chat_header(page) -> str:
    return page.evaluate(
        "() => (document.querySelector('#main header')?.innerText || '')")


def _verify_recipient(page, number: str) -> None:
    """Refuse to type into a chat that is not the configured number.

    The search result list is a broad selector, so a half-loaded WhatsApp Web
    can open a different conversation. The digest is personal, so the header has
    to name the configured number or the "Message yourself" chat before a single
    character is typed.
    """
    header = _chat_header(page)
    tail = digits(number)[-10:]
    if "message yourself" in header.lower() or (tail and tail in digits(header)):
        return
    raise WhatsAppWebError(
        "the open chat is not the configured number; refusing to send")


DELIVERED_STATES = {"sent", "delivered", "read"}


def _last_outgoing_state(page) -> str:
    """State of the newest outgoing bubble: sent, pending, failed or unknown.

    This WhatsApp Web build renders the receipt as an ``aria-label`` inside
    ``[data-testid="msg-meta"]`` ("Sent", "Delivered", "Read", "Pending") and
    marks a rejected message with a ``fail-container`` ("Something went wrong").
    A failed bubble still shows the text in the thread, which is exactly how a
    dropped digest used to look like a successful send.
    """
    return page.evaluate(
        "() => { const rows = [...document.querySelectorAll('#main [role=\"row\"]')]"
        " .filter(r => r.querySelector('[data-testid=\"tail-out\"]'));"
        " const last = rows[rows.length - 1];"
        " if (!last) return 'missing';"
        " if (last.querySelector('[data-testid=\"fail-container\"]')"
        "     || last.querySelector('[aria-label*=\"Something went wrong\"]')) return 'failed';"
        " const meta = last.querySelector('[data-testid=\"msg-meta\"]');"
        " const labels = meta ? [...meta.querySelectorAll('[aria-label]')]"
        "     .map(e => (e.getAttribute('aria-label') || '').toLowerCase()) : [];"
        " const joined = labels.join(' ');"
        " if (joined.includes('pending') || last.querySelector('[data-icon=\"msg-time\"]'))"
        "   return 'pending';"
        " for (const word of ['read', 'delivered', 'sent'])"
        "   if (joined.includes(word)) return word;"
        " return 'unknown'; }")


def _verify_delivery(page, *, timeout_ms: int = 25000) -> str:
    """Wait for a receipt, and treat a rejected bubble as a failure."""
    deadline = datetime.now().timestamp() + timeout_ms / 1000
    state = "missing"
    while datetime.now().timestamp() < deadline:
        state = _last_outgoing_state(page)
        if state in DELIVERED_STATES:
            return state
        if state == "failed":
            raise WhatsAppWebError(
                "WhatsApp rejected the message (\"Something went wrong\"): it is "
                "in the thread but was never delivered")
        page.wait_for_timeout(700)
    if state == "pending":
        raise WhatsAppWebError(
            "the message stayed pending: WhatsApp did not accept it, so it never "
            "reached the phone")
    raise WhatsAppWebError(
        f"no delivery receipt appeared ({state}); treat the message as not delivered")


def _send_part_with_retry(page, payload: str, *, expect_len: int) -> None:
    """Send one part, retrying once when WhatsApp rejects the bubble."""
    try:
        _send_part(page, payload)
        _verify_part(page, payload, expect_len=expect_len)
        _verify_delivery(page)
        return
    except WhatsAppWebError as first:
        if "rejected" not in str(first) and "not delivered" not in str(first):
            raise
        page.wait_for_timeout(4000)
        _send_part(page, payload)
        _verify_part(page, payload, expect_len=expect_len)
        try:
            _verify_delivery(page)
        except WhatsAppWebError as second:
            raise WhatsAppWebError(
                f"{second} (retried once; the digest is still on the dashboard)") from second


def _verify_part(page, body: str, *, expect_len: int, timeout_ms: int = 20000) -> None:
    """Wait until the sent part really appears in the thread.

    The Web UI collapses a long bubble behind "Read more", so only the opening
    of the part is checked. The ``(i/n)`` prefix makes that opening unique.
    """
    wanted = _signature(body)
    head = wanted[:80]
    deadline = datetime.now().timestamp() + timeout_ms / 1000
    while datetime.now().timestamp() < deadline:
        if head and head in _visible(page):
            return
        page.wait_for_timeout(700)
    raise WhatsAppWebError(
        f"part of the message was not found in the thread after sending "
        f"({expect_len} characters) — it may have been dropped by WhatsApp")


def _open_chat(page, number: str, *, attempts: int = 3) -> None:
    """Open the candidate's own chat, retrying a half-loaded WhatsApp Web.

    The composer regularly fails to mount on the first try while the page is
    still booting (slow network, flaky DNS). A reload and a fresh attempt is
    enough; after ``attempts`` the caller gets a clear error instead of a
    message that silently never leaves.
    """
    last_error = "the chat opened but the message box did not appear"
    for attempt in range(1, attempts + 1):
        if attempt > 1:
            try:
                page.reload(wait_until="domcontentloaded")
                page.wait_for_selector(CHAT_LIST, timeout=30000)
            except Exception as exc:  # noqa: BLE001
                last_error = f"WhatsApp Web did not reload: {type(exc).__name__}"
                continue
        page.locator(NEW_CHAT).first.click()
        search = page.locator(SEARCH).first
        search.wait_for(timeout=15000)
        search.fill(number)
        page.wait_for_timeout(2500)
        results = page.locator(RESULT)
        if results.count() == 0:
            raise WhatsAppWebError(
                f"no WhatsApp chat found for {mask(number)}; check the number")
        results.first.click()
        if _composer_ready(page, 20000):
            return
        last_error = "the chat opened but the message box did not appear"
    raise WhatsAppWebError(last_error)


def send_text(text: str, *, headless: bool = True, timeout_s: int = 90) -> dict[str, Any]:
    """Send a plain-text message, split into verified parts when it is long."""
    number = configured_number()
    if not number:
        raise WhatsAppWebError(f"{NUMBER_FLAG} is not set")
    body = (text or "").strip()
    if not body:
        raise WhatsAppWebError("refusing to send an empty message")
    if len(body) > MAX_TEXT:
        body = body[:MAX_TEXT - 1] + "…"
    parts = _chunks(body)
    total = len(parts)
    if not _read_marker().get("logged_in"):
        raise WhatsAppWebError("no saved WhatsApp Web session; run: careerpilot notify whatsapp-web login")

    with _browser() as pw:
        context = _launch(pw, headless=headless)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto(WEB_URL, wait_until="domcontentloaded")
            try:
                page.wait_for_selector(CHAT_LIST, timeout=timeout_s * 1000)
            except Exception as exc:  # noqa: BLE001
                raise WhatsAppWebError(
                    "WhatsApp Web did not load the chat list; the session may have "
                    "expired. Run: careerpilot notify whatsapp-web login") from exc

            _open_chat(page, number)
            _verify_recipient(page, number)

            sent_chars = 0
            for index, part in enumerate(parts, 1):
                payload = part if total == 1 else f"({index}/{total})\n{part}"
                _send_part_with_retry(page, payload, expect_len=len(part))
                sent_chars += len(part)
                if index < total:
                    # Rapid-fire parts are what WhatsApp silently throttles.
                    page.wait_for_timeout(2500)
            _write_marker(logged_in=True, last_sent_at=now_iso(), last_number=mask(number))
            return {"sent": True, "number": mask(number), "chars": sent_chars,
                    "parts": total}
        finally:
            context.close()


def _short_link(url: str) -> str:
    """Drop tracking parameters so a pasted link stays short and still works."""
    from urllib.parse import ParseResult, parse_qs, urlsplit, urlunsplit

    try:
        split: ParseResult = urlsplit(url or "")
    except ValueError:
        return url
    if split.scheme not in ("http", "https") or not split.netloc:
        return url
    host = split.netloc.lower()
    query = parse_qs(split.query)
    rebuilt = urlunsplit((split.scheme, split.netloc, split.path, "", ""))
    if "linkedin.com" in host:
        match = re.search(r"/jobs/view/(\d+)", split.path)
        if match:
            return f"https://www.linkedin.com/jobs/view/{match.group(1)}"
    if "indeed." in host:
        jk = query.get("jk")
        if jk:
            return f"https://{split.netloc}/viewjob?jk={jk[0]}"
    if "glassdoor." in host:  # the whole query is required for this partner link
        return url
    gh = query.get("gh_jid")
    if gh:  # rubrik and cloudflare put the real job id in the query
        return f"{rebuilt}?gh_jid={gh[0]}"
    return rebuilt


def _apply_link(row: dict[str, Any], email: str | None, name: str = "") -> str | None:
    """Prefer the published email, then the company posting, then the source link."""
    from urllib.parse import quote

    if email:
        subject = f"Application: {row.get('title') or 'Role'}"
        if name:
            subject += f" - {name}"
        return f"mailto:{email}?subject={quote(subject)}"
    for key in ("official_url", "application_url", "source_url"):
        value = str(row.get(key) or "").strip()
        if value.startswith(("http://", "https://")):
            return _short_link(value)
    return None


def _short_reason(reason: Any, limit: int = 120) -> str:
    """A short, human hint for why an ATS form stopped."""
    text = " ".join(str(reason or "").split())
    if not text:
        return ""
    for prefix, hint in (
        ("form wants an answer the candidate has not supplied:", "Jawab nahi hai:"),
        ("employer asked for an emailed security code", "Email code nahi mila"),
        ("captcha challenge appeared", "Captcha aaya — tumhe karna hoga"),
        ("submit clicked but no confirmation appeared", "Submit confirm nahi hua"),
        ("security code entered", "Code ke baad confirm nahi hua"),
    ):
        if text.startswith(prefix):
            text = hint + " " + text[len(prefix):].strip()
            break
    return text[:limit]


def _setting_int(settings, key: str, default: int) -> int:
    try:
        value = int(settings.get(key, default) or default)
    except (TypeError, ValueError):
        return default
    return max(0, value)


def digest_text(db: Database, settings, *, today: date | None = None) -> str:
    """Every active job with a usable apply link, plus what was sent today."""
    day = (today or date.today()).isoformat()

    def scalar(sql: str, params: tuple) -> int:
        return int(db.scalar(sql, params, default=0))

    new_jobs = scalar("SELECT COUNT(*) FROM job WHERE date(discovered_at) = ?", (day,))
    rows = [dict(row) for row in db.query(
        "SELECT j.id, j.company_name, j.title, j.location, j.source_platform, "
        "j.source_url, j.official_url, j.application_url, j.discovered_at, "
        "m.score AS score FROM job j "
        "LEFT JOIN job_match m ON m.id = ("
        "  SELECT m2.id FROM job_match m2 WHERE m2.job_id = j.id "
        "  ORDER BY m2.created_at DESC, m2.id DESC LIMIT 1) "
        "WHERE j.ignored = 0 AND lower(j.status) NOT IN "
        "('closed','expired','removed','archived','filled') "
        "ORDER BY COALESCE(m.score, 0) DESC, j.discovered_at DESC")]
    from . import roles as role_taxonomy
    from .focus import focus_config, is_entry_level, is_focus_title
    from .store import candidate_preferences

    prefs = candidate_preferences(db)
    focus = focus_config(settings, prefs)

    def is_focus(row: dict[str, Any]) -> bool:
        return is_focus_title(str(row.get("title") or ""), settings, prefs)

    def relevant(row: dict[str, Any]) -> bool:
        # A primary target is always listed, whatever its score.
        if is_focus(row):
            return True
        if role_taxonomy.classify_title(str(row.get("title") or ""), settings):
            return True
        score = row.get("score")
        return score is not None and float(score) >= 55

    rows = [row for row in rows if relevant(row)]
    rows.sort(key=lambda row: (0 if is_focus(row) else 1,
                               0 if is_entry_level(str(row.get("title") or "")) else 1,
                               -float(row.get("score") or 0)))
    from .contact import load_contact

    candidate_name = str((load_contact(settings, db) or {}).get("full_name") or "").strip()
    emails = {dict(r)["job_id"]: dict(r)["email"] for r in db.query(
        "SELECT job_id, email FROM recruiter_contact WHERE job_id IS NOT NULL "
        "AND source_type = 'job posting' AND verification = 'published in job posting' "
        "AND email IS NOT NULL ORDER BY CASE confidence WHEN 'high' THEN 0 "
        "WHEN 'medium' THEN 1 ELSE 2 END, id")}
    applications = {}
    for r in db.query("SELECT job_id, status, applied_on, updated_at, application_route "
                      "FROM application ORDER BY id"):
        applications[dict(r)["job_id"]] = dict(r)

    applied_today = []
    emailed, linked, bare = [], [], []
    for row in rows:
        app = applications.get(row["id"]) or {}
        link = _apply_link(row, emails.get(row["id"]), candidate_name)
        entry = (row, link, app)
        if (app.get("applied_on") == day
                or (str(app.get("updated_at") or "")[:10] == day
                    and str(app.get("status") or "") in
                    {"APPLIED", "SUBMITTED", "USER_APPROVED", "INTERVIEW", "OFFER"})):
            applied_today.append(entry)
        elif app.get("applied_on") or app.get("status") in {"APPLIED", "SUBMITTED", "INTERVIEW", "OFFER"}:
            continue  # already applied earlier; not an open action
        elif emails.get(row["id"]):
            emailed.append(entry)
        elif link:
            linked.append(entry)
        else:
            bare.append(entry)

    def entry(index: int, row: dict[str, Any], link: str | None,
              app: dict[str, Any], *, email: str | None = None) -> str:
        score = row.get("score")
        head = f"{index}) {row['company_name']} — {row['title']}"
        if score is not None:
            head += f" ({float(score):.0f})"
        if row.get("location"):
            head += f" — {row['location']}"
        if str(row.get("discovered_at") or "")[:10] == day:
            head += " [naya]"
        if app:
            head += f" [{app.get('status')}]"
        if link:
            return f"{head}\n{link}"
        if email:  # already applied: show which address it went to
            return f"{head}\n{email}"
        return head

    max_jobs = _setting_int(settings, "notifications.whatsapp_max_jobs", 12)
    max_chars = _setting_int(settings, "notifications.whatsapp_max_chars", 3000)

    def cap(items: list) -> tuple[list, int]:
        shown = items[:max_jobs]
        return shown, max(0, len(items) - len(shown))

    def more(rest: int) -> list[str]:
        return [f"… aur {rest} — dashboard par"] if rest else []

    blocks = [f"CareerPilot — {datetime.now().strftime('%a %d %b %Y')}",
              f"Naye jobs: {new_jobs} | Active: {len(rows)}",
              (f"Aaj ka kaam — auto ho gaya: {len(applied_today)} | "
               f"tumhe email karna hai: {len(emailed)} | "
               f"tumhe link kholna hai: {len(linked)}"),
              (f"Focus: {focus['label']} — "
               f"{sum(1 for r in rows if is_focus(r) and not (applications.get(r['id']) or {}).get('applied_on'))}"
               f" jobs tumhare liye")]
    if applied_today:
        ats_done = [e for e in applied_today
                    if (e[2].get("application_route") or "") == "ats"]
        email_done = [e for e in applied_today if e not in ats_done]
        if email_done:
            shown, rest = cap(email_done)
            blocks.append(f"AUTO-APPLY HO GAYA — EMAIL SE ({len(email_done)}):")
            blocks += [entry(i, r, None, a, email=emails.get(r["id"]))
                       for i, (r, _, a) in enumerate(shown, 1)]
            blocks += more(rest)
        if ats_done:
            shown, rest = cap(ats_done)
            blocks.append(f"AUTO-APPLY HO GAYA — COMPANY FORM SE ({len(ats_done)}):")
            blocks += [entry(i, r, None, a) for i, (r, _, a) in enumerate(shown, 1)]
            blocks += more(rest)

    from . import ats as ats_workflow

    pending_ats = ats_workflow.pending(db)
    if pending_ats:
        shown, rest = cap(pending_ats)
        blocks.append((f"COMPANY FORM — TUMHE KHUD SUBMIT KARNA HAI ({len(pending_ats)}) — "
                       f"captcha ya jawab chahiye tha, isliye ruk gaya:"))
        for index, item in enumerate(shown, 1):
            head = f"{index}) {item['company_name']} — {item['title']}"
            reason = _short_reason(item.get("reason"))
            if reason:
                head += f"\n   {reason}"
            link = item.get("application_url") or item.get("official_url") or item.get("url")
            blocks.append(f"{head}\n{link}" if link else head)
        blocks += more(rest)
    if emailed:
        shown, rest = cap(emailed)
        blocks.append((f"TUMHE EMAIL KARNA HAI ({len(emailed)}) — "
                       f"neeche link tap karo, mail apne aap ban jayega:"))
        blocks += [entry(i, r, l, {}, email=emails.get(r["id"]))
                   for i, (r, l, _) in enumerate(shown, 1)]
        blocks += more(rest)
    linked_focus = [item for item in linked if is_focus(item[0])]
    linked_other = [item for item in linked if not is_focus(item[0])]
    if linked_focus:
        shown, rest = cap(linked_focus)
        blocks.append((f"FOCUS — {focus['label'].upper()} ({len(linked_focus)}) — "
                       f"ye sabse pehle apply karo:"))
        blocks += [entry(i, r, l, {}) for i, (r, l, _) in enumerate(shown, 1)]
        blocks += more(rest)
    if linked_other:
        shown, rest = cap(linked_other)
        blocks.append((f"BAKI JOBS ({len(linked_other)}) — company ya LinkedIn page kholo:"))
        blocks += [entry(i, r, l, {}) for i, (r, l, _) in enumerate(shown, 1)]
        blocks += more(rest)
    if bare:
        shown, rest = cap(bare)
        blocks.append(f"LINK NAHI MILA ({len(bare)}) — dashboard par search karo:")
        blocks += [f"• {r['company_name']} — {r['title']}" for r, _, _ in shown]
        blocks += more(rest)
    blocks.append("Dashboard: http://127.0.0.1:8765")
    text = "\n\n".join(blocks)
    if len(text) > max_chars:
        text = text[:max_chars - 40].rsplit("\n\n", 1)[0] + "\n\n… (poori list dashboard par)"
    return text
