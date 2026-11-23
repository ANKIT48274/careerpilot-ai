"""Job-alert email ingestion through Gmail read-only access.

Only messages that match a narrow alert query are inspected. From each message
the extractor keeps the subject, sender, date, a short snippet and the links it
contains. Recognised public ATS links are imported as jobs; portals that forbid
automated access are recorded as a manual action instead of being fetched.
"""
from __future__ import annotations

import base64
import binascii
import re
from typing import Any
from urllib.parse import urlsplit

from ..connectors import ManualImportConnector, detect_restricted_platform
from ..db import Database, now_iso
from .auth import GmailAuthError, connected_client, connection_metadata, update_metadata

# Only actual job alerts. A bare ``from:linkedin`` also matches newsletters and
# messaging digests, which carry no postings; those senders are excluded and
# LinkedIn is matched through its alert address only.
DEFAULT_QUERY = (
    "newer_than:7d "
    "-from:(newsletters-noreply@linkedin.com OR messaging-digest-noreply@linkedin.com) "
    "("
    "from:(naukri OR foundit OR instahyre OR cutshort OR hirist OR iimjobs OR timesjobs "
    "OR freshersworld OR apna OR wellfound OR glassdoor) "
    "OR from:(jobalert.indeed.com OR match.indeed.com OR alert.indeed.com) "
    "OR from:(jobalerts-noreply@linkedin.com OR jobs-noreply@linkedin.com) "
    "OR subject:(\"job alert\" OR \"jobs for you\" OR \"new jobs\" OR \"new job\" "
    "OR \"vacancies\" OR \"job opportunity\" OR \"recommended jobs\")"
    ")"
)

URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+")
SNIPPET_LIMIT = 500
# Safety budget per message, not per run: a digest can legitimately carry ten
# postings, and a run-wide cap silently deferred the rest of every digest.
MAX_IMPORTS = 25


def _headers(message: dict[str, Any]) -> dict[str, str]:
    payload = message.get("payload") or {}
    return {str(h.get("name") or "").lower(): str(h.get("value") or "")
            for h in payload.get("headers") or []}


def _decode(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data.encode("ascii")).decode("utf-8", "replace")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return ""


def message_text(message: dict[str, Any]) -> str:
    """Collect text/plain and text/html body text from a full Gmail message."""
    chunks: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = str(part.get("mimeType") or "").lower()
        body = part.get("body") or {}
        # A part without a MIME type is still text in most alert messages.
        if body.get("data") and (not mime or mime in {"text/plain", "text/html"}):
            chunks.append(_decode(body["data"]))
        for child in part.get("parts") or []:
            walk(child)

    walk(message.get("payload") or {})
    return "\n".join(chunks)


def extract_links(text: str) -> list[str]:
    links: list[str] = []
    for raw in URL_RE.findall(text or ""):
        url = raw.rstrip(".,;:'\"")
        if url not in links:
            links.append(url)
    return links


def classify_link(url: str, sources: dict[str, Any]) -> str:
    host = (urlsplit(url).hostname or "").lower()
    ats_hosts = sources.get("ats_hosts") or {}
    for kind, hosts in ats_hosts.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return kind
    if detect_restricted_platform(url):
        return "restricted"
    return "other"


def sync_alerts(db: Database, settings, *, client: Any | None = None,
                query: str | None = None, limit: int = 20,
                dry_run: bool = False, max_imports: int = MAX_IMPORTS) -> dict[str, Any]:
    account = (connection_metadata(db).get("account") or "").strip().lower()
    if not account:
        raise GmailAuthError("Connected Gmail account is unknown; run: careerpilot gmail connect")

    client = client or connected_client(settings)
    query = query or DEFAULT_QUERY
    ids = client.search_message_ids(query, max_results=limit)

    from ..requirements import extract_requirements, save_requirements
    from ..normalize import normalize_job
    from ..store import candidate_preferences, ensure_company, store_job
    from .. import email_routes

    from .alert_parse import listing_to_discovered, parse_listings

    connector = ManualImportConnector()
    imported: list[dict[str, Any]] = []
    parsed: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    checked = 0
    new_messages = 0
    locations = (candidate_preferences(db).get("locations") or [])
    try:
        for message_id in ids:
            data = client.get_message(message_id)
            headers = _headers(data)
            sender = headers.get("from", "")
            subject = headers.get("subject", "")
            received = headers.get("date") or now_iso()
            snippet = (data.get("snippet") or "")[:SNIPPET_LIMIT]
            text = message_text(data)
            links = extract_links(text or snippet)
            portal_listings = parse_listings(text or snippet, known_locations=locations)
            structured_urls = {item["url"] for item in portal_listings
                               if item["confidence"] == "high"}
            checked += 1
            # Budget is per message. Duplicates do not consume it, so a digest
            # seen again on a later run never starves the postings behind it.
            stored_here = 0

            if not db.one("SELECT 1 FROM gmail_message WHERE message_id = ?", (message_id,)):
                new_messages += 1
                if not dry_run:
                    db.execute(
                        "INSERT OR IGNORE INTO gmail_message(message_id, thread_id, draft_id, "
                        "application_id, direction, account, from_addr, to_addr, subject, "
                        "received_at, snippet, recorded_at, category) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (message_id, data.get("threadId"), None, None, "inbound", account,
                         sender, headers.get("to", ""), subject, received, snippet, now_iso(),
                         "job_alert"),
                    )

            for url in links:
                kind = classify_link(url, getattr(settings, "sources", {}) or {})
                if kind in {"greenhouse", "lever", "ashby"}:
                    if dry_run or stored_here >= max_imports:
                        deferred.append({"url": url, "kind": kind, "reason": "dry run" if dry_run
                                         else "import cap reached"})
                        continue
                    try:
                        raw_jobs = connector.import_url(url)
                    except Exception as exc:  # noqa: BLE001 - one bad link must not stop the run
                        manual.append({"url": url, "kind": kind, "reason": str(exc)[:200]})
                        continue
                    for raw in raw_jobs:
                        normalized = normalize_job(raw, preferences=candidate_preferences(db))
                        normalized.company_id = ensure_company(db, normalized.company_name)
                        outcome = store_job(db, normalized)
                        save_requirements(db, outcome["job_id"],
                                          extract_requirements(normalized.description,
                                                               normalized.title))
                        if outcome["action"] != "duplicate":
                            stored_here += 1
                        route = None
                        if "@" in (normalized.description or ""):
                            # Published application addresses are recorded at
                            # import time so the workflow can evaluate them.
                            try:
                                route = email_routes.scan_job(db, outcome["job_id"]).get(
                                    "application_route")
                            except ValueError:
                                route = None
                        imported.append({"job_id": outcome["job_id"], "action": outcome["action"],
                                         "url": url,
                                         "application_email": (route or {}).get("email")})
                elif kind == "restricted":
                    if url in structured_urls:
                        # The alert body itself describes this posting; it is
                        # imported below with the portal tagged as the source.
                        continue
                    manual.append({"url": url, "kind": "restricted",
                                   "reason": "portal requires manual import; not fetched"})

            for listing in portal_listings:
                if listing["confidence"] != "high":
                    manual.append({
                        "url": listing["url"], "kind": listing["portal"],
                        "reason": listing.get("reason") or "title, company or location not identifiable",
                    })
                    continue
                if dry_run or stored_here >= max_imports:
                    deferred.append({
                        "url": listing["url"], "kind": listing["portal"],
                        "reason": "dry run" if dry_run else "import cap reached",
                    })
                    continue
                discovered = listing_to_discovered(listing, subject=subject, sender=sender)
                if discovered is None:
                    continue
                normalized = normalize_job(discovered, preferences=candidate_preferences(db))
                normalized.company_id = ensure_company(db, normalized.company_name)
                outcome = store_job(db, normalized)
                save_requirements(db, outcome["job_id"],
                                  extract_requirements(normalized.description, normalized.title))
                if outcome["action"] != "duplicate":
                    stored_here += 1
                parsed.append({
                    "job_id": outcome["job_id"], "action": outcome["action"],
                    "portal": listing["portal"], "url": listing["url"],
                    "confidence": listing["confidence"],
                })
    finally:
        connector.close()

    synced_at = now_iso()
    if not dry_run:
        update_metadata(db, last_alert_sync_at=synced_at)
        db.audit("gmail.alerts_synced", "gmail", account,
                 {"messages": checked, "new_messages": new_messages,
                  "imported": len(imported), "parsed": len(parsed),
                  "manual": len(manual), "deferred": len(deferred)})
    return {
        "account": account,
        "query": query,
        "messages": checked,
        "new_messages": new_messages,
        "imported": imported,
        "parsed_jobs": parsed,
        "manual_actions": manual,
        "deferred_imports": deferred,
        "dry_run": dry_run,
        "synced_at": synced_at,
    }
