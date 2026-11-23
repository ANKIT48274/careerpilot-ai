"""Capability matrix for every job source CareerPilot knows about.

The point is to be explicit about what is automated, what is read-only, what
needs a manual action, and what is not attempted at all. Nothing in this module
performs a network request.
"""
from __future__ import annotations

from typing import Any

LIVE_DATE = "2026-11-17"

SOURCES: list[dict[str, Any]] = [
    {
        "id": "greenhouse", "name": "Greenhouse boards", "region": "Global (India roles included)",
        "discovery": "public board API", "integration": "automated", "alerts": False,
        "api": "public read-only", "apply": "employer form (manual)", "messaging": False,
        "terms": "public postings, documented endpoint", "auth": "none", "live_tested": LIVE_DATE,
    },
    {
        "id": "lever", "name": "Lever postings", "region": "Global (India roles included)",
        "discovery": "public postings API", "integration": "automated", "alerts": False,
        "api": "public read-only", "apply": "employer form (manual)", "messaging": False,
        "terms": "public postings, documented endpoint", "auth": "none", "live_tested": LIVE_DATE,
    },
    {
        "id": "ashby", "name": "Ashby job boards", "region": "Global (India roles included)",
        "discovery": "public posting API", "integration": "automated", "alerts": False,
        "api": "public read-only", "apply": "employer form (manual)", "messaging": False,
        "terms": "public postings, documented endpoint", "auth": "none", "live_tested": LIVE_DATE,
    },
    {
        "id": "careers_page", "name": "Company career pages", "region": "India + global",
        "discovery": "HTML/JSON-LD on official pages", "integration": "automated",
        "alerts": False, "api": "none (structured data)", "apply": "employer form (manual)",
        "messaging": False, "terms": "public pages only, robots-aware", "auth": "none",
        "live_tested": LIVE_DATE,
    },
    {
        "id": "naukri", "name": "Naukri", "region": "India",
        "discovery": "job-alert emails, candidate exports, official account pages",
        "integration": "alert/manual + candidate exports",
        "alerts": True, "api": "no candidate API (paid employer partner key only)",
        "apply": "portal Apply/Easy Apply (prepared, submitted manually)",
        "messaging": False, "terms": "login required; automated access not permitted",
        "auth": "candidate account (never stored)", "live_tested": None,
    },
    {
        "id": "linkedin", "name": "LinkedIn", "region": "India + global",
        "discovery": "job-alert emails, candidate-supplied post/job links, Composio MCP reads",
        "integration": "alert/manual + Composio read-only",
        "alerts": True,
        "api": "no public job API; Composio LinkedIn toolkit is profile/post read",
        "apply": "candidate submits on LinkedIn (never automated)",
        "messaging": False,
        "terms": "no scraping, no session cookies, no message or application automation",
        "auth": "LinkedIn OAuth through Composio (agent-assisted)", "live_tested": None,
    },
    {
        "id": "indeed", "name": "Indeed India", "region": "India",
        "discovery": "job-alert emails, candidate-supplied links", "integration": "alert/manual",
        "alerts": True, "api": "no public apply API", "apply": "portal (manual)",
        "messaging": False, "terms": "restricted automated access", "auth": "candidate account",
        "live_tested": None,
    },
    {
        "id": "foundit", "name": "Foundit (Monster India)", "region": "India",
        "discovery": "job-alert emails, candidate-supplied links", "integration": "alert/manual",
        "alerts": True, "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "session required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "instahyre", "name": "Instahyre", "region": "India",
        "discovery": "candidate-supplied links", "integration": "manual", "alerts": False,
        "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "cutshort", "name": "Cutshort", "region": "India",
        "discovery": "candidate-supplied links", "integration": "manual", "alerts": False,
        "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "hirist", "name": "Hirist", "region": "India (tech)",
        "discovery": "candidate-supplied links, alert emails", "integration": "alert/manual",
        "alerts": True, "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "iimjobs", "name": "iimjobs", "region": "India",
        "discovery": "candidate-supplied links", "integration": "manual", "alerts": False,
        "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "timesjobs", "name": "TimesJobs", "region": "India",
        "discovery": "candidate-supplied links, alert emails", "integration": "alert/manual",
        "alerts": True, "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "freshersworld", "name": "Freshersworld", "region": "India (entry level)",
        "discovery": "candidate-supplied links, alert emails", "integration": "alert/manual",
        "alerts": True, "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "apna", "name": "Apna", "region": "India",
        "discovery": "candidate-supplied links", "integration": "manual", "alerts": False,
        "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "app/account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "wellfound", "name": "Wellfound (AngelList Talent)", "region": "India + global",
        "discovery": "candidate-supplied links", "integration": "manual", "alerts": False,
        "api": "none", "apply": "portal (manual)", "messaging": False,
        "terms": "account required", "auth": "candidate account", "live_tested": None,
    },
    {
        "id": "workday", "name": "Workday-hosted career sites", "region": "India + global",
        "discovery": "candidate-supplied links", "integration": "manual", "alerts": False,
        "api": "employer-specific, not used", "apply": "employer form (manual)", "messaging": False,
        "terms": "no public job API", "auth": "none", "live_tested": None,
    },
    {
        "id": "gmail_alerts", "name": "Gmail job alerts", "region": "India",
        "discovery": "Gmail read-only search, link extraction", "integration": "alert",
        "alerts": True, "api": "Gmail API (authorized)", "apply": "n/a", "messaging": False,
        "terms": "OAuth consent, read-only scope", "auth": "Google OAuth", "live_tested": None,
    },
    {
        "id": "feeds", "name": "Candidate-supplied RSS/Atom feeds", "region": "any",
        "discovery": "feed polling", "integration": "automated", "alerts": True,
        "api": "none", "apply": "n/a", "messaging": False,
        "terms": "feed owner's terms", "auth": "none", "live_tested": LIVE_DATE,
    },
    {
        "id": "manual_import", "name": "Candidate-supplied job links", "region": "any",
        "discovery": "URL fetch with JSON-LD parsing", "integration": "manual", "alerts": False,
        "api": "none", "apply": "n/a", "messaging": False,
        "terms": "public pages only; restricted hosts refused", "auth": "none",
        "live_tested": LIVE_DATE,
    },
]


def matrix(settings=None) -> list[dict[str, Any]]:
    """Return the matrix, marking which connectors are enabled in config."""
    enabled_kinds: set[str] = set()
    if settings is not None:
        for item in (settings.sources.get("sources") or []):
            if item.get("enabled"):
                enabled_kinds.add(str(item.get("kind") or item.get("id")))
    rows = []
    for source in SOURCES:
        row = dict(source)
        kind = source["id"]
        row["enabled"] = (kind in enabled_kinds) if enabled_kinds else bool(
            source["integration"] == "automated")
        rows.append(row)
    return rows


def summary(settings=None) -> dict[str, Any]:
    rows = matrix(settings)
    by_integration: dict[str, int] = {}
    for row in rows:
        by_integration[row["integration"]] = by_integration.get(row["integration"], 0) + 1
    return {
        "sources": len(rows),
        "by_integration": by_integration,
        "automated": [row["id"] for row in rows if row["integration"] == "automated"],
        "alert_or_manual": [row["id"] for row in rows
                            if row["integration"] in {"alert", "manual", "alert/manual"}],
        "no_messaging": all(not row["messaging"] for row in rows),
        "no_password_storage": True,
    }
