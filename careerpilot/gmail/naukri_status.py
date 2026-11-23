"""Naukri application-status notifications through Gmail read-only access.

Naukri emails the candidate when an application is submitted, viewed,
shortlisted, tested, interviewed or rejected. This module reads only those
messages, requires an explicit evidence phrase, maps the signal onto the tracker
and refuses to change anything when the message is ambiguous.

It never marks an application as applied without a submission confirmation and
never turns a profile-view marketing email into application evidence.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from ..db import Database, now_iso
from ..tracker import record_signal
from .alerts import _headers, message_text
from .auth import GmailAuthError, connected_client, connection_metadata

DEFAULT_QUERY = (
    "newer_than:30d from:(naukri.com OR naukri.co.in) "
    "-subject:(\"New job\" OR \"jobs for you\" OR \"job alert\" OR \"recommended jobs\" "
    "OR \"job recommendation\" OR \"jobs matching your search\" OR \"check out jobs\" "
    "OR \"Top companies are hiring\" OR \"resume might be saying\")"
)

PUBLIC_NOTE = (
    "Only Naukri notification emails are read (read-only Gmail scope). A status "
    "changes only when the message states it; ambiguous mail is recorded as unknown."
)

# Marketing digests are not application evidence even when a job description in
# them happens to contain the word "offer" or "interview".
_MARKETING_SUBJECTS = re.compile(
    r"(?:jobs?\s+matching\s+your\s+search|check\s+out\s+jobs|top\s+companies\s+are\s+hiring|"
    r"job\s*\|\s|resume\s+might\s+be\s+saying|job\s+recommendation|jobs\s+for\s+you|"
    r"career\s+advice|newsletter|hiring\s+on\s+naukri|new\s+jobs?\s+in\s+)", re.I)


_SIGNAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("rejected", re.compile(
        r"(?:not\s+(?:been\s+)?shortlisted|regret\s+to\s+inform|we\s+regret|"
        r"not\s+moving\s+forward|application\s+(?:has\s+been\s+)?rejected|"
        r"position\s+has\s+been\s+filled|did\s+not\s+get\s+selected|unsuccessful)", re.I)),
    ("offer", re.compile(
        r"(?:congratulations[^.\n]{0,80}(?:selected|offer)|pleased\s+to\s+offer\s+you|"
        r"your\s+offer\s+letter|offer\s+letter\s+for\s+your\s+application)", re.I)),
    ("interview", re.compile(
        r"(?:interview\s+(?:invitation|scheduled|call|details)|"
        r"schedule\s+(?:your\s+|an\s+)?interview|invited\s+for\s+(?:an\s+)?interview|"
        r"your\s+interview\s+(?:is|has\s+been))", re.I)),
    ("assessment", re.compile(
        r"(?:(?:invited|invitation)[^.\n]{0,40}(?:assessment|online\s+test|coding\s+test|aptitude\s+test)|"
        r"(?:assessment|online\s+test|coding\s+test|aptitude\s+test)[^.\n]{0,40}"
        r"(?:invitation|scheduled|complete|attempt))", re.I)),
    ("shortlisted", re.compile(
        r"(?:you\s+(?:have\s+been|are)\s+shortlisted|profile\s+(?:has\s+been\s+)?shortlisted|"
        r"shortlisted\s+for|shortlist(?:ed)?\s+by)", re.I)),
    ("submitted", re.compile(
        r"(?:application\s+(?:has\s+been\s+|was\s+)?submitted|successfully\s+applied|"
        r"you\s+have\s+(?:successfully\s+)?applied|application\s+(?:has\s+been\s+)?received|"
        r"thanks\s+for\s+applying)", re.I)),
    ("viewed", re.compile(
        r"(?:viewed\s+your\s+application|application\s+(?:has\s+been|was)\s+viewed|"
        r"recruiter\s+viewed\s+your\s+(?:application|resume))", re.I)),
    ("response", re.compile(
        r"(?:recruiter\s+(?:has\s+)?responded|recruiter\s+response|"
        r"replied\s+to\s+your\s+application|message\s+from\s+the\s+recruiter)", re.I)),
    ("profile_viewed", re.compile(
        r"(?:viewed\s+your\s+profile|profile\s+(?:has\s+been|was)\s+viewed|"
        r"your\s+profile\s+was\s+viewed)", re.I)),
]

_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+")
_JOB_REF_RE = re.compile(r"(\d{6,})")
_TITLE_COMPANY_PATTERNS = [
    re.compile(r"(?:position|role|job)\s+of\s+(?P<title>[^\n.]{3,120}?)\s+(?:at|with)\s+"
               r"(?P<company>[^\n.]{2,120})", re.I),
    re.compile(r"application\s+for\s+(?P<title>[^\n.]{3,120}?)\s+(?:at|with)\s+"
               r"(?P<company>[^\n.]{2,120})", re.I),
    re.compile(r"your\s+application\s+to\s+(?P<company>[^\n.]{2,120}?)\s+for\s+"
               r"(?P<title>[^\n.]{3,120})", re.I),
]


def _line_evidence(text: str, match: re.Match[str]) -> str:
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    if end == -1:
        end = min(len(text), match.end() + 160)
    line = " ".join(text[start:end].split())
    return line[:300]


def classify_status(subject: str, text: str) -> dict[str, Any]:
    """Classify one Naukri message. Returns ``unknown`` when nothing is stated."""
    blob = f"{subject}\n{text}"
    signal = "unknown"
    evidence = ""
    if _MARKETING_SUBJECTS.search(subject or ""):
        # A job digest is not an application notification.
        return {
            "signal": "unknown", "evidence": "", "urls": [], "job_refs": [],
            "title": None, "company": None,
        }
    for name, pattern in _SIGNAL_PATTERNS:
        match = pattern.search(blob)
        if match:
            signal = name
            evidence = _line_evidence(blob, match)
            break

    urls = []
    for raw in _URL_RE.findall(blob):
        url = raw.rstrip(".,;:'\"")
        host = (urlsplit(url).hostname or "").lower()
        if host == "naukri.com" or host.endswith(".naukri.com"):
            urls.append(url)
    refs: list[str] = []
    for url in urls:
        for value in re.findall(r"(?:jobid|jid|job_id)=(\d{5,})", url, re.I):
            if value not in refs:
                refs.append(value)
        tail = (urlsplit(url).path or "").rstrip("/").rsplit("/", 1)[-1]
        match = re.search(r"(\d{5,})$", tail)
        if match and match.group(1) not in refs:
            refs.append(match.group(1))

    title = company = None
    for pattern in _TITLE_COMPANY_PATTERNS:
        match = pattern.search(blob)
        if match:
            title = " ".join(match.group("title").split()).strip(" -–—:")
            company = " ".join(match.group("company").split()).strip(" -–—:")
            break
    return {
        "signal": signal,
        "evidence": evidence,
        "urls": urls,
        "job_refs": refs,
        "title": title,
        "company": company,
    }


def _canonical(url: str) -> str:
    parts = urlsplit(url or "")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{(parts.path or '').lower().rstrip('/')}"


def match_application(db: Database, classified: dict[str, Any]) -> tuple[dict[str, Any] | None,
                                                                        str]:
    """Find exactly one application for a notification, or explain why not."""
    for ref in classified.get("job_refs") or []:
        job = db.one(
            "SELECT id FROM job WHERE source_job_ref = ? AND source_platform = 'naukri' "
            "ORDER BY discovered_at DESC LIMIT 1", (ref,))
        if job:
            app = db.one("SELECT * FROM application WHERE job_id = ?", (job["id"],))
            if app:
                return dict(app), f"job id {ref}"
    urls = {_canonical(url) for url in classified.get("urls") or []}
    if urls:
        for job in db.query(
            "SELECT id, source_url FROM job WHERE source_platform = 'naukri' "
            "AND source_url IS NOT NULL"
        ):
            if _canonical(job["source_url"]) in urls:
                app = db.one("SELECT * FROM application WHERE job_id = ?", (job["id"],))
                if app:
                    return dict(app), "posting URL"

    company = (classified.get("company") or "").strip().casefold()
    title = (classified.get("title") or "").strip()
    if company and title:
        from ..textutil import normalize_title

        target = normalize_title(title)
        matches: list[dict[str, Any]] = []
        for row in db.query(
            "SELECT a.*, j.company_name, j.title FROM application a "
            "JOIN job j ON j.id = a.job_id WHERE j.source_platform = 'naukri'"
        ):
            if company not in (row["company_name"] or "").casefold():
                continue
            if normalize_title(row["title"]) == target:
                matches.append(dict(row))
        if len(matches) == 1:
            return matches[0], "company and designation"
        if len(matches) > 1:
            return None, f"ambiguous: {len(matches)} applications match company and designation"
    return None, "no stored application matches this notification"


def sync_status(db: Database, settings, *, client: Any | None = None,
                query: str | None = None, limit: int = 25,
                dry_run: bool = False) -> dict[str, Any]:
    account = (connection_metadata(db).get("account") or "").strip().lower()
    if not account:
        raise GmailAuthError("Connected Gmail account is unknown; run: careerpilot gmail connect")
    client = client or connected_client(settings)
    query = query or DEFAULT_QUERY
    ids = client.search_message_ids(query, max_results=limit)

    updated: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    ignored: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    checked = 0
    new_messages = 0
    for message_id in ids:
        data = client.get_message(message_id)
        headers = _headers(data)
        subject = headers.get("subject", "")
        sender = headers.get("from", "")
        received = headers.get("date") or now_iso()
        text = message_text(data) or (data.get("snippet") or "")
        checked += 1
        is_new = not db.one("SELECT 1 FROM gmail_message WHERE message_id = ?", (message_id,))
        if is_new:
            new_messages += 1
        classified = classify_status(subject, text)
        signal = classified["signal"]
        if is_new and not dry_run:
            db.execute(
                "INSERT OR IGNORE INTO gmail_message(message_id, thread_id, draft_id, "
                "application_id, direction, account, from_addr, to_addr, subject, "
                "received_at, snippet, recorded_at, category) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (message_id, data.get("threadId"), None, None, "inbound", account,
                 sender, headers.get("to", ""), subject, received,
                 (data.get("snippet") or "")[:500], now_iso(), "naukri_status"),
            )
        if signal in {"unknown", "profile_viewed"}:
            ignored.append({"message_id": message_id, "subject": subject[:160],
                            "signal": signal, "reason": "not application evidence"})
            continue
        application, how = match_application(db, classified)
        if application is None:
            unmatched.append({"message_id": message_id, "subject": subject[:160],
                              "signal": signal, "reason": how})
            continue
        if dry_run:
            updated.append({"message_id": message_id, "application_id": application["id"],
                            "signal": signal, "match": how, "dry_run": True})
            continue
        note = (
            f"Naukri notification ({signal}) matched by {how}. "
            f"{classified['evidence'] or subject}"
        )
        result = record_signal(
            db, application["id"], signal, evidence=f"gmail:{message_id}",
            note=note, at=received, actor="gmail",
        )
        entry = {"message_id": message_id, "application_id": application["id"],
                 "subject": subject[:160], "match": how, **result}
        if result.get("duplicate"):
            duplicates.append(entry)
        else:
            updated.append(entry)

    synced_at = now_iso()
    if not dry_run:
        db.audit("gmail.naukri_status_synced", "gmail", account,
                 {"messages": checked, "new_messages": new_messages,
                  "updated": len(updated), "duplicates": len(duplicates),
                  "ignored": len(ignored), "unmatched": len(unmatched)})
    return {
        "account": account,
        "query": query,
        "messages": checked,
        "new_messages": new_messages,
        "updated": updated,
        "duplicates": duplicates,
        "ignored": ignored,
        "unmatched": unmatched,
        "dry_run": dry_run,
        "synced_at": synced_at,
        "note": PUBLIC_NOTE,
    }
