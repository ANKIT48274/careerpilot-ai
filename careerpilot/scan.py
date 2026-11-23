"""Job discovery orchestration: connectors -> normalise -> dedupe -> store."""
from __future__ import annotations

import json
import re
import time
from typing import Any

from .connectors import get_connector
from .connectors.base import ConnectorHealth, FetchError, PublicHTTPClient
from .db import Database, now_iso
from .dedupe import refresh_statuses
from .matching import analyze_job
from .models import DiscoveredJob
from .normalize import normalize_job
from .profile import load_evidence
from .requirements import extract_requirements, save_requirements
from .store import (
    candidate_preferences,
    company_by_token,
    enabled_sources,
    ensure_company,
    seed_companies,
    seed_preferences,
    seed_sources,
    store_job,
)

ATS_KINDS = ("greenhouse", "lever", "ashby", "careers_page")


def _experience_limit(prefs: dict[str, Any]) -> float | None:
    exp = prefs.get("experience", {}) or {}
    if exp.get("include_secondary", True) and exp.get("secondary_max_years") is not None:
        return float(exp["secondary_max_years"])
    if exp.get("primary_max_years") is not None:
        return float(exp["primary_max_years"])
    return None


def _exceeds_experience(job, prefs: dict[str, Any]) -> bool:
    limit = _experience_limit(prefs)
    if limit is None or job.exp_min is None:
        return False
    try:
        return float(job.exp_min) > limit
    except (TypeError, ValueError):
        return False


# Country/region markers that make a "remote" posting non-applicable from India
# unless the employer explicitly offers global remote work.
_RESTRICTED_REMOTE_MARKERS = (
    "usa", "u.s.", "united states", "canada", "mexico", "brazil", "emea", "europe",
    "united kingdom", " uk", "ireland", "germany", "france", "israel", "poland",
    "costa rica", "singapore", "australia", "japan", "philippines", "taguig",
    "portugal", "lisbon", "spain", "madrid", "barcelona",
)

_INDIA_MARKERS = (
    "india", ", ind", "bengaluru", "bangalore", "pune", "mumbai", "hyderabad", "delhi",
    "noida", "gurgaon", "gurugram", "ahmedabad", "indore", "chennai", "kolkata",
    "jaipur", "kochi", "coimbatore", "chandigarh", "ncr",
)

_FOREIGN_LOCATION_MARKERS = _RESTRICTED_REMOTE_MARKERS + (
    "san francisco", "new york", "seattle", "austin", "boston", "chicago", "denver",
    "atlanta", "dallas", "los angeles", "san diego", "washington", "california",
    "texas", "virginia", "toronto", "vancouver", "montreal", "london", "dublin",
    "berlin", "munich", "paris", "amsterdam", "tel aviv", "bellevue", "santa clara",
    "crystal city", "remote (us", "remote - us", "remote, us", "us - remote", "usa - remote",
    "remote (canada", "remote - canada", "remote, canada", "canada - remote",
)


_VAGUE_LOCATIONS = {"", "hybrid", "on-site", "onsite", "in-office", "in office", "distributed", "flexible"}


def _available_locations(description: str) -> str:
    match = re.search(r"available locations?\s*[:\-]?\s*(.{0,300})", description or "", re.I | re.S)
    return " ".join(match.group(1).split()) if match else ""


def _outside_location_scope(job) -> bool:
    """True when the posting is plainly outside the configured India/remote scope."""
    title = (job.title or "").lower()
    if re.search(r"\b(usa|u\.s\.|united states)\b", title):
        return True
    country = (job.country or "").strip()
    if country and country.lower() == "india":
        return False
    location = (job.location or "").strip().lower()
    if location in _VAGUE_LOCATIONS:
        # Many boards put "Hybrid" in the location and list the real cities in
        # the description. Keep the job only when the description names an
        # Indian location; an unverifiable location is out of scope.
        snippet = _available_locations(job.description or "").lower()
        return not any(marker in snippet for marker in _INDIA_MARKERS)
    if country and country.lower() != "india":
        return True
    if "remote" in location:
        # Keep global remote roles, drop country-restricted remote roles.
        return any(marker in f" {location} " for marker in _FOREIGN_LOCATION_MARKERS)
    if any(marker in location for marker in _INDIA_MARKERS):
        return False
    if any(marker in location for marker in _FOREIGN_LOCATION_MARKERS):
        return True
    return False


def _record_scan(db: Database, source_id: str, started: str, status: str, *, seen=0, new=0,
                 updated=0, failed=0, error: str | None = None, duration_ms: int | None = None) -> None:
    db.execute(
        "INSERT INTO scan_history(source_id, started_at, finished_at, status, jobs_seen, jobs_new, "
        "jobs_updated, jobs_failed, error, duration_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (source_id, started, now_iso(), status, seen, new, updated, failed, error, duration_ms),
    )


def _update_source_health(db: Database, kind: str, ok: bool, error: str | None = None) -> None:
    row = db.one("SELECT id FROM job_source WHERE kind = ?", (kind,))
    if not row:
        return
    db.execute(
        "UPDATE job_source SET health_status = ?, last_checked_at = ?, last_ok_at = CASE WHEN ? THEN ? ELSE last_ok_at END, "
        "last_error = ? WHERE id = ?",
        ("healthy" if ok else "error", now_iso(), 1 if ok else 0, now_iso(), error, row["id"]),
    )


def _retry(settings, fn, *args, **kwargs):
    attempts = int(settings.get("scheduler.retry_attempts", 2))
    backoff = float(settings.get("scheduler.retry_backoff_seconds", 20))
    last: Exception | None = None
    for attempt in range(attempts + 1):
        try:
            return fn(*args, **kwargs)
        except (FetchError, OSError) as exc:
            last = exc
            if attempt < attempts:
                time.sleep(min(backoff, 3) * (attempt + 1))
    raise last  # type: ignore[misc]


def companies_for_kind(db: Database, kind: str, settings) -> list[dict[str, Any]]:
    rows = [dict(r) for r in db.query("SELECT * FROM company WHERE ats_kind = ? ORDER BY name", (kind,))]
    if rows:
        return rows
    # Fall back to config entries if the registry was not seeded.
    out = []
    for c in settings.companies.get("companies", []) or []:
        if c.get("ats_kind") == kind:
            out.append(c)
    return out


def _scan_linkedin_guest(db: Database, settings, prefs: dict[str, Any],
                         client: PublicHTTPClient, max_jobs: int, dry_run: bool,
                         summary: dict[str, Any]) -> None:
    """Discover jobs from the public LinkedIn guest search (no login involved)."""
    from .connectors.base import title_matches
    from .connectors.linkedin_guest import LinkedInGuestConnector

    roles = prefs.get("roles", []) or []
    keywords = [str(k) for k in (settings.get("search.linkedin_keywords") or roles[:4]) if str(k).strip()]
    if not keywords:
        return
    location = str(settings.get("search.linkedin_location", "India"))
    pages = int(settings.get("search.linkedin_pages", 1))
    detail_limit = int(settings.get("search.linkedin_detail_limit", 12))
    exclude = settings.get("search.title_exclude_tokens", [])
    connector = LinkedInGuestConnector(client=client)
    source_id = f"linkedin_guest:{location}"
    started = now_iso()
    t0 = time.monotonic()
    try:
        cards = _retry(settings, connector.search_cards, keywords, location, pages=pages)
        relevant = [c for c in cards if title_matches(c["title"], roles or keywords, exclude)]
        new = updated = dup = failed = filtered = 0
        if not dry_run:
            for index, card in enumerate(relevant):
                detail: dict[str, Any] = {}
                if index < detail_limit:
                    try:
                        detail = _retry(settings, connector.detail, card["source_url"])
                    except Exception:  # noqa: BLE001 - card data is still usable
                        detail = {}
                raw = DiscoveredJob(
                    source_platform="linkedin",
                    source_url=card["source_url"],
                    company_name=card.get("company_name") or "LinkedIn employer",
                    title=card["title"],
                    description=detail.get("description") or "",
                    location=card.get("location") or "",
                    published_date=card.get("published_date"),
                    official_url=card["source_url"],
                    application_url=detail.get("apply_url") or card["source_url"],
                    source_job_ref=card.get("source_job_ref"),
                )
                normalized = normalize_job(raw, preferences=prefs)
                if _exceeds_experience(normalized, prefs):
                    filtered += 1
                    continue
                if _outside_location_scope(normalized):
                    filtered += 1
                    continue
                normalized.company_id = ensure_company(db, normalized.company_name)
                try:
                    outcome = store_job(db, normalized)
                    save_requirements(db, outcome["job_id"],
                                      extract_requirements(normalized.description, normalized.title))
                except Exception as exc:  # noqa: BLE001 - one bad card must not abort
                    failed += 1
                    summary["errors"].append(f"{source_id}: store failed: {exc}")
                    continue
                if outcome["action"] == "new":
                    new += 1
                elif outcome["action"] == "updated":
                    updated += 1
                else:
                    dup += 1
        duration = int((time.monotonic() - t0) * 1000)
        summary["new"] += new
        summary["updated"] += updated
        summary["duplicates"] += dup
        summary["failed"] += failed
        summary["filtered"] += filtered
        summary["sources"].append({
            "source": source_id, "kind": "linkedin_guest", "company": "LinkedIn search",
            "seen": len(cards), "new": new, "updated": updated, "duplicates": dup,
            "filtered": filtered, "failed": failed, "status": "ok", "duration_ms": duration,
        })
        if not dry_run:
            _record_scan(db, source_id, started, "ok", seen=len(cards), new=new,
                         updated=updated, failed=failed, duration_ms=duration)
    except Exception as exc:  # noqa: BLE001 - discovery failure must not kill the run
        message = str(exc)[:400]
        summary["errors"].append(f"{source_id}: {message}")
        summary["sources"].append({"source": source_id, "kind": "linkedin_guest",
                                   "seen": 0, "new": 0, "status": "error", "error": message})
        if not dry_run:
            _record_scan(db, source_id, started, "error", failed=1, error=message)


def _scan_workable(db: Database, settings, prefs: dict[str, Any],
                   client: PublicHTTPClient, max_jobs: int, dry_run: bool,
                   summary: dict[str, Any]) -> None:
    """Discover jobs from the public Workable search (no login involved)."""
    from .connectors.base import title_matches
    from .connectors.workable import WorkableConnector, job_to_discovered

    roles = prefs.get("roles", []) or []
    keywords = [str(k) for k in (settings.get("search.workable_keywords") or roles[:4])
                if str(k).strip()]
    if not keywords:
        return
    location = str(settings.get("search.workable_location", "India"))
    per_keyword = int(settings.get("search.workable_per_keyword", 50))
    exclude = settings.get("search.title_exclude_tokens", [])
    connector = WorkableConnector(client=client)
    source_id = f"workable:{location}"
    started = now_iso()
    t0 = time.monotonic()
    try:
        seen: dict[str, DiscoveredJob] = {}
        for keyword in keywords:
            try:
                cards = _retry(settings, connector.search, keyword, location, per_keyword)
            except Exception as exc:  # noqa: BLE001 - one keyword must not stop the rest
                summary["errors"].append(f"{source_id}: {keyword}: {str(exc)[:160]}")
                continue
            for card in cards:
                url = str(card.get("url") or "")
                if url and url not in seen:
                    seen[url] = card
        relevant = [card for card in seen.values()
                    if title_matches(str(card.get("title") or ""), roles or keywords, exclude)]
        new = updated = dup = failed = filtered = 0
        if not dry_run:
            for card in relevant[:max_jobs]:
                raw = job_to_discovered(card)
                normalized = normalize_job(raw, preferences=prefs)
                if _exceeds_experience(normalized, prefs):
                    filtered += 1
                    continue
                if _outside_location_scope(normalized):
                    filtered += 1
                    continue
                normalized.company_id = ensure_company(db, normalized.company_name)
                try:
                    outcome = store_job(db, normalized)
                    save_requirements(db, outcome["job_id"],
                                      extract_requirements(normalized.description, normalized.title))
                except Exception as exc:  # noqa: BLE001 - one bad record must not abort
                    failed += 1
                    summary["errors"].append(f"{source_id}: store failed: {exc}")
                    continue
                if outcome["action"] == "new":
                    new += 1
                elif outcome["action"] == "updated":
                    updated += 1
                else:
                    dup += 1
        duration = int((time.monotonic() - t0) * 1000)
        summary["new"] += new
        summary["updated"] += updated
        summary["duplicates"] += dup
        summary["failed"] += failed
        summary["filtered"] += filtered
        summary["sources"].append({
            "source": source_id, "kind": "workable", "company": "Workable search",
            "seen": len(seen), "new": new, "updated": updated, "duplicates": dup,
            "filtered": filtered, "failed": failed, "status": "ok", "duration_ms": duration,
        })
        if not dry_run:
            _record_scan(db, source_id, started, "ok", seen=len(seen), new=new,
                         updated=updated, failed=failed, duration_ms=duration)
    except Exception as exc:  # noqa: BLE001 - discovery failure must not kill the run
        message = str(exc)[:400]
        summary["errors"].append(f"{source_id}: {message}")
        summary["sources"].append({"source": source_id, "kind": "workable",
                                   "seen": 0, "new": 0, "status": "error", "error": message})
        if not dry_run:
            _record_scan(db, source_id, started, "error", failed=1, error=message)


def scan_jobs(
    db: Database,
    settings,
    *,
    source_kinds: list[str] | None = None,
    limit_per_source: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    seed_preferences(db, settings)
    seed_sources(db, settings)
    seed_companies(db, settings)
    prefs = candidate_preferences(db)
    roles = prefs.get("roles", [])
    exclude = settings.get("search.title_exclude_tokens", [])
    max_jobs = int(limit_per_source or settings.get("search.max_jobs_per_source", 500))
    kinds = source_kinds or [k for k in ATS_KINDS]

    summary: dict[str, Any] = {
        "started_at": now_iso(), "dry_run": dry_run, "sources": [], "new": 0, "updated": 0,
        "duplicates": 0, "failed": 0, "filtered": 0, "errors": [],
    }
    client = PublicHTTPClient()

    for kind in kinds:
        if kind not in ATS_KINDS:
            continue
        companies = companies_for_kind(db, kind, settings)
        connector = get_connector(kind, client=client)
        for company in companies:
            token = company.get("ats_token") or company.get("normalized_name") or company.get("name")
            source_id = f"{kind}:{token}"
            started = now_iso()
            t0 = time.monotonic()
            try:
                raw_jobs = _retry(
                    settings, connector.fetch, company,
                    limit=max_jobs, roles=roles, exclude_tokens=exclude,
                )
                new = updated = dup = failed = filtered = 0
                if not dry_run:
                    for raw in raw_jobs:
                        normalized = normalize_job(raw, preferences=prefs)
                        if _exceeds_experience(normalized, prefs):
                            filtered += 1
                            continue
                        if _outside_location_scope(normalized):
                            filtered += 1
                            continue
                        if kind == "careers_page":
                            normalized.company_id = ensure_company(db, company.get("name", normalized.company_name))
                        elif company.get("id"):
                            normalized.company_id = company["id"]
                        try:
                            outcome = store_job(db, normalized)
                            req = extract_requirements(normalized.description, normalized.title)
                            save_requirements(db, outcome["job_id"], req)
                            if outcome["action"] == "new":
                                new += 1
                            elif outcome["action"] == "updated":
                                updated += 1
                            else:
                                dup += 1
                        except Exception as exc:  # noqa: BLE001 - one bad record must not abort a scan
                            failed += 1
                            summary["errors"].append(f"{source_id}: store failed: {exc}")
                duration = int((time.monotonic() - t0) * 1000)
                summary["new"] += new
                summary["updated"] += updated
                summary["duplicates"] += dup
                summary["failed"] += failed
                summary["filtered"] += filtered
                entry = {
                    "source": source_id, "kind": kind, "company": company.get("name"),
                    "seen": len(raw_jobs), "new": new, "updated": updated, "duplicates": dup,
                    "filtered": filtered, "failed": failed, "duration_ms": duration, "status": "ok",
                }
                summary["sources"].append(entry)
                if not dry_run:
                    _record_scan(db, source_id, started, "ok", seen=len(raw_jobs), new=new,
                                 updated=updated, failed=failed, duration_ms=duration)
                    _update_source_health(db, kind, True)
            except Exception as exc:  # noqa: BLE001 - report and continue other sources
                message = str(exc)[:400]
                summary["errors"].append(f"{source_id}: {message}")
                summary["sources"].append({
                    "source": source_id, "kind": kind, "company": company.get("name"),
                    "seen": 0, "new": 0, "updated": 0, "duplicates": 0, "failed": 1,
                    "status": "error", "error": message,
                })
                if not dry_run:
                    _record_scan(db, source_id, started, "error", failed=1, error=message,
                                 duration_ms=int((time.monotonic() - t0) * 1000))
                    _update_source_health(db, kind, False, message)
        connector.close()

    # Public LinkedIn guest search: no account, no cookies, login-free pages.
    if (not source_kinds or "linkedin_guest" in source_kinds) and \
            bool(settings.get("search.linkedin_guest", True)):
        _scan_linkedin_guest(db, settings, prefs, client, max_jobs, dry_run, summary)

    # Public Workable search: keyword boards whose application form is public.
    if (not source_kinds or "workable" in source_kinds) and \
            bool(settings.get("search.workable_search", True)):
        _scan_workable(db, settings, prefs, client, max_jobs, dry_run, summary)

    # Candidate-supplied alert feeds
    if not source_kinds or "feed" in source_kinds:
        feed_rows = [dict(r) for r in db.query("SELECT * FROM job_source WHERE kind = 'feed' AND enabled = 1")]
        feed_connector = get_connector("feed", client=client)
        for feed in feed_rows:
            config = json.loads(feed.get("config_json") or "{}")
            feed_url = config.get("url") or ""
            if not feed_url.strip():
                # An enabled feed row without a URL is not an error: the
                # candidate simply has not supplied an alert feed yet.
                continue
            source_id = f"feed:{feed['id']}"
            started = now_iso()
            t0 = time.monotonic()
            try:
                raw_jobs = _retry(settings, feed_connector.fetch_feed, feed_url, feed.get("name", ""), limit=max_jobs)
                new = dup = filtered = 0
                if not dry_run:
                    for raw in raw_jobs:
                        normalized = normalize_job(raw, preferences=prefs)
                        if _exceeds_experience(normalized, prefs):
                            filtered += 1
                            continue
                        if _outside_location_scope(normalized):
                            filtered += 1
                            continue
                        normalized.company_id = ensure_company(db, normalized.company_name)
                        outcome = store_job(db, normalized)
                        save_requirements(db, outcome["job_id"], extract_requirements(normalized.description, normalized.title))
                        new += 1 if outcome["action"] == "new" else 0
                        dup += 1 if outcome["action"] == "duplicate" else 0
                duration = int((time.monotonic() - t0) * 1000)
                summary["new"] += new
                summary["duplicates"] += dup
                summary["filtered"] += filtered
                summary["sources"].append({"source": source_id, "kind": "feed", "seen": len(raw_jobs),
                                           "new": new, "duplicates": dup, "filtered": filtered,
                                           "status": "ok", "duration_ms": duration})
                if not dry_run:
                    _record_scan(db, source_id, started, "ok", seen=len(raw_jobs), new=new, duration_ms=duration)
                    _update_source_health(db, "feed", True)
            except Exception as exc:  # noqa: BLE001
                summary["errors"].append(f"{source_id}: {exc}")
                summary["sources"].append({"source": source_id, "kind": "feed", "status": "error", "error": str(exc)[:300]})
                if not dry_run:
                    _record_scan(db, source_id, started, "error", failed=1, error=str(exc)[:300])
                    _update_source_health(db, "feed", False, str(exc)[:300])
        feed_connector.close()

    client.close()

    if not dry_run:
        summary["status_changes"] = refresh_statuses(db)
        summary["finished_at"] = now_iso()
        db.audit("scan.completed", "job", None, {
            "new": summary["new"], "duplicates": summary["duplicates"], "failed": summary["failed"],
            "sources": len(summary["sources"]),
        })
    return summary


def analyze_jobs(db: Database, settings, *, limit: int = 100, force: bool = False,
                 job_ids: list[str] | None = None) -> dict[str, Any]:
    evidence, status = load_evidence(db, settings)
    if evidence is None:
        return {"analyzed": 0, "error": status.get("error") or "no candidate projection available", "profile": status}
    weights = settings.get("matching.weights", {})
    preferences = candidate_preferences(db)
    thresholds = settings.get("matching.recommendation_thresholds", {})
    if job_ids:
        rows = [{"id": job_id} for job_id in job_ids]
    elif force:
        rows = db.query("SELECT id FROM job WHERE status IN ('new','active','unverified') ORDER BY discovered_at DESC LIMIT ?", (limit,))
    else:
        rows = db.query(
            "SELECT j.id FROM job j LEFT JOIN job_match m ON m.job_id = j.id AND m.profile_revision = ? "
            "WHERE m.id IS NULL AND j.status IN ('new','active','unverified') ORDER BY j.discovered_at DESC LIMIT ?",
            (evidence.revision, limit),
        )
    analyzed = 0
    errors: list[str] = []
    for row in rows:
        try:
            analyze_job(db, row["id"], evidence, weights=weights, preferences=preferences,
                        thresholds=thresholds, settings=settings)
            analyzed += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{row['id']}: {exc}")
    return {"analyzed": analyzed, "errors": errors, "profile": status, "revision": evidence.revision}


def _update_feed_health(db: Database, feed_id: str, ok: bool, error: str | None = None) -> None:
    db.execute(
        "UPDATE job_source SET health_status = ?, last_checked_at = ?, "
        "last_ok_at = CASE WHEN ? THEN ? ELSE last_ok_at END, last_error = ? WHERE id = ?",
        ("healthy" if ok else "error", now_iso(), 1 if ok else 0, now_iso(),
         None if ok else (error or "")[:300], feed_id),
    )


def _feed_target(db: Database, feed_id: str) -> tuple[dict[str, Any], str]:
    feed = db.one("SELECT * FROM job_source WHERE id = ? AND kind = 'feed'", (feed_id,))
    if not feed:
        raise ValueError(f"feed not found: {feed_id}")
    row = dict(feed)
    try:
        config = json.loads(row.get("config_json") or "{}")
    except json.JSONDecodeError:
        config = {}
    url = (config.get("url") or "").strip()
    if not url:
        raise ValueError(f"feed {feed_id} has no URL")
    return row, url


def test_feed(db: Database, settings, feed_id: str, *, limit: int = 3) -> dict[str, Any]:
    """Fetch a few entries from one registered alert feed. Read-only."""
    row, url = _feed_target(db, feed_id)
    client = PublicHTTPClient()
    connector = get_connector("feed", client=client)
    try:
        jobs = connector.fetch_feed(url, row.get("name") or "", limit=limit)
        result = {
            "ok": True, "feed_id": feed_id, "name": row.get("name"), "entries": len(jobs),
            "sample": [{"title": j.title, "company": j.company_name} for j in jobs[:limit]],
        }
        _update_feed_health(db, feed_id, True)
    except Exception as exc:  # noqa: BLE001
        message = str(exc)[:300]
        result = {"ok": False, "feed_id": feed_id, "name": row.get("name"), "entries": 0,
                  "error": message}
        _update_feed_health(db, feed_id, False, message)
    finally:
        connector.close()
        client.close()
    return result


def scan_feed(db: Database, settings, feed_id: str, *, limit: int = 150,
              dry_run: bool = False) -> dict[str, Any]:
    """Scan a single alert feed through the normal normalise/dedupe/store path."""
    row, url = _feed_target(db, feed_id)
    prefs = candidate_preferences(db)
    source_id = f"feed:{feed_id}"
    started = now_iso()
    t0 = time.monotonic()
    client = PublicHTTPClient()
    connector = get_connector("feed", client=client)
    summary: dict[str, Any] = {"source": source_id, "seen": 0, "new": 0, "duplicates": 0,
                               "filtered": 0, "status": "ok", "dry_run": dry_run}
    try:
        raw_jobs = _retry(settings, connector.fetch_feed, url, row.get("name") or "", limit=limit)
        summary["seen"] = len(raw_jobs)
        if not dry_run:
            for raw in raw_jobs:
                normalized = normalize_job(raw, preferences=prefs)
                if _exceeds_experience(normalized, prefs) or _outside_location_scope(normalized):
                    summary["filtered"] += 1
                    continue
                normalized.company_id = ensure_company(db, normalized.company_name)
                outcome = store_job(db, normalized)
                save_requirements(db, outcome["job_id"],
                                  extract_requirements(normalized.description, normalized.title))
                summary["new" if outcome["action"] == "new" else "duplicates"] += 1
        duration = int((time.monotonic() - t0) * 1000)
        summary["duration_ms"] = duration
        if not dry_run:
            _record_scan(db, source_id, started, "ok", seen=summary["seen"],
                         new=summary["new"], duration_ms=duration)
        _update_feed_health(db, feed_id, True)
    except Exception as exc:  # noqa: BLE001
        summary.update({"status": "error", "error": str(exc)[:300]})
        if not dry_run:
            _record_scan(db, source_id, started, "error", failed=1, error=str(exc)[:300])
        _update_feed_health(db, feed_id, False, str(exc))
    finally:
        connector.close()
        client.close()
    return summary


def test_sources(db: Database, settings, *, kind: str | None = None) -> list[dict[str, Any]]:
    seed_companies(db, settings)
    seed_sources(db, settings)
    client = PublicHTTPClient()
    results: list[dict[str, Any]] = []
    kinds = [kind] if kind else list(ATS_KINDS)
    for k in kinds:
        if k not in ATS_KINDS:
            continue
        connector = get_connector(k, client=client)
        for company in companies_for_kind(db, k, settings):
            health: ConnectorHealth = connector.test(company)
            results.append({
                "kind": k, "company": company.get("name"), "ok": health.ok,
                "message": health.message, "jobs_seen": health.jobs_seen, "endpoint": health.endpoint,
            })
            _update_source_health(db, k, health.ok, None if health.ok else health.message)
        connector.close()
    client.close()
    return results
