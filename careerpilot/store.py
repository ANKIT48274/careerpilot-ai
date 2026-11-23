"""Persistence helpers: reference data, companies, jobs, preferences."""
from __future__ import annotations

import json
import hashlib
from typing import Any

from .db import Database, new_id, now_iso
from .dedupe import ALERT_STUB_MARKER, find_duplicate
from .models import NormalizedJob
from .textutil import slugify
from .urls import canonicalize_url


# ---------------------------------------------------------------- preferences
DEFAULT_PREFERENCE_KEYS = ("search", "matching", "scheduler", "notifications")


def seed_preferences(db: Database, settings) -> None:
    defaults = {
        "search": {
            "locations": settings.get("search.locations", []),
            "roles": settings.get("search.roles", []),
            "work_modes": settings.get("search.work_modes", ["onsite", "hybrid", "remote"]),
            "experience": settings.get("search.experience", {}),
            "salary": settings.get("search.salary", {"min": None, "max": None}),
            "freshness_days": settings.get("search.freshness_days", 60),
            "focus": settings.get("search.focus", {}),
        },
        "matching": {"weights": settings.get("matching.weights", {})},
        "scheduler": {
            "time": settings.get("scheduler.time", "08:30"),
            "timezone": settings.get("scheduler.timezone", "Asia/Kolkata"),
            "enabled": False,
        },
        "notifications": settings.get("notifications", {}),
    }
    for key, value in defaults.items():
        existing = db.one("SELECT value_json FROM preference WHERE key = ?", (key,))
        if existing is None:
            db.execute(
                "INSERT INTO preference(key, value_json, updated_at) VALUES (?,?,?)",
                (key, json.dumps(value, ensure_ascii=False), now_iso()),
            )
            continue
        # A saved focus is a candidate decision; only add the default when the
        # stored preferences predate the focus setting.
        if key == "search" and value.get("focus"):
            try:
                stored = json.loads(existing["value_json"])
            except json.JSONDecodeError:
                stored = {}
            if isinstance(stored, dict) and not stored.get("focus"):
                stored["focus"] = value["focus"]
                db.execute(
                    "UPDATE preference SET value_json = ?, updated_at = ? WHERE key = ?",
                    (json.dumps(stored, ensure_ascii=False), now_iso(), key),
                )


def get_preference(db: Database, key: str) -> dict[str, Any]:
    row = db.one("SELECT value_json FROM preference WHERE key = ?", (key,))
    if not row:
        return {}
    try:
        return json.loads(row["value_json"])
    except json.JSONDecodeError:
        return {}


def set_preference(db: Database, key: str, value: dict[str, Any], actor: str = "user") -> None:
    db.execute(
        "INSERT INTO preference(key, value_json, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), now_iso()),
    )
    db.audit("preference.update", "preference", key, {"value": value}, actor=actor)


def candidate_preferences(db: Database) -> dict[str, Any]:
    prefs = get_preference(db, "search")
    if not prefs:
        return {
            "locations": [], "roles": [], "work_modes": ["onsite", "hybrid", "remote"],
            "experience": {}, "salary": {"min": None, "max": None}, "freshness_days": 60,
            "focus": {},
        }
    return prefs


WORK_MODES = ("onsite", "hybrid", "remote")


def _text_list(values: Any, *, split_commas: bool = True) -> list[str]:
    """Accept a list or a newline-separated string and return clean unique strings."""
    if values is None:
        return []
    if isinstance(values, str):
        parts: list[str] = []
        for line in values.replace("\r", "\n").split("\n"):
            parts.extend(line.split(",") if split_commas else [line])
        values = parts
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        text = " ".join(str(raw).split())
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(text)
    return cleaned


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"1", "true", "on", "yes"}


def parse_location_label(label: str, priority: int | None = None) -> dict[str, Any]:
    """Turn a free-text location label into the stored location shape.

    Nothing is inferred beyond what the label says: an unknown country stays
    null rather than being assumed to be India.
    """
    text = " ".join(str(label).split())
    lower = text.casefold()
    record: dict[str, Any] = {"label": text}
    if "remote" in lower:
        record.update({"city": None, "region": None, "country": None, "remote": True})
    elif lower.startswith("anywhere"):
        record.update({"city": None, "region": None, "remote": False,
                       "country": "India" if "india" in lower else None})
    else:
        parts = [p.strip() for p in text.split(",") if p.strip()]
        city = parts[0] if parts else None
        region = None
        country = None
        if len(parts) >= 3:
            region, country = parts[1], parts[2]
        elif len(parts) == 2:
            if parts[1].casefold() in {"india", "in"}:
                country = parts[1]
            else:
                region = parts[1]
        record.update({"city": city, "region": region, "country": country, "remote": False})
    if priority is not None:
        record["priority"] = priority
    return record


def normalise_locations(labels: Any, existing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Rebuild the location list, preserving stored details for unchanged labels."""
    known = {}
    for item in existing or []:
        if isinstance(item, dict) and item.get("label"):
            known[str(item["label"]).casefold()] = dict(item)
    if isinstance(labels, (list, tuple)):
        labels = [item.get("label") if isinstance(item, dict) else item for item in labels]
    result: list[dict[str, Any]] = []
    for index, label in enumerate(_text_list(labels, split_commas=False), start=1):
        record = dict(known.get(label.casefold()) or parse_location_label(label))
        record["label"] = label
        record["priority"] = index
        result.append(record)
    return result


def save_search_preferences(db: Database, payload: dict[str, Any], *,
                            actor: str = "dashboard") -> dict[str, Any]:
    """Validate and persist candidate search preferences.

    These are search settings, never candidate qualifications. Invalid input
    raises ValueError with a message safe to show in the dashboard or CLI.
    """
    current = candidate_preferences(db)

    locations = normalise_locations(payload.get("locations", current.get("locations", [])),
                                    current.get("locations", []))
    if not locations:
        raise ValueError("At least one search location is required.")

    roles = _text_list(payload.get("roles", current.get("roles", [])))
    if not roles:
        raise ValueError("At least one target role is required.")

    modes = [m.casefold() for m in _text_list(
        payload.get("work_modes", current.get("work_modes", list(WORK_MODES))))]
    unknown = [m for m in modes if m not in WORK_MODES]
    if unknown:
        raise ValueError(f"Unknown work mode(s): {', '.join(unknown)}. Allowed: {', '.join(WORK_MODES)}.")
    if not modes:
        raise ValueError("Select at least one work mode.")

    experience = dict(current.get("experience") or {})
    incoming = payload.get("experience")
    if isinstance(incoming, dict):
        experience.update(incoming)
    experience["primary_labels"] = [label.casefold() for label in
                                    _text_list(experience.get("primary_labels") or [])]
    for key, default in (("primary_max_years", 1), ("secondary_min_years", 1),
                         ("secondary_max_years", 3)):
        try:
            years = int(experience.get(key, default))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key.replace('_', ' ')} must be a whole number.") from exc
        if not 0 <= years <= 50:
            raise ValueError(f"{key.replace('_', ' ')} must be between 0 and 50.")
        experience[key] = years
    if experience["secondary_min_years"] > experience["secondary_max_years"]:
        raise ValueError("Secondary experience minimum cannot exceed its maximum.")
    experience["include_secondary"] = _as_bool(experience.get("include_secondary", True))

    try:
        freshness = int(payload.get("freshness_days", current.get("freshness_days", 60)))
    except (TypeError, ValueError) as exc:
        raise ValueError("Posted-date window must be a whole number of days.") from exc
    if not 1 <= freshness <= 365:
        raise ValueError("Posted-date window must be between 1 and 365 days.")

    focus = payload.get("focus", current.get("focus") or {})
    focus = dict(focus) if isinstance(focus, dict) else {}
    if focus:
        focus["keywords"] = _text_list(focus.get("keywords") or [], split_commas=False)
        focus["families"] = _text_list(focus.get("families") or [])

    updated = {
        "locations": locations,
        "roles": roles,
        "work_modes": modes,
        "experience": experience,
        "salary": dict(current.get("salary") or {"min": None, "max": None}),
        "freshness_days": freshness,
        "focus": focus,
    }
    set_preference(db, "search", updated, actor=actor)
    return updated


# ------------------------------------------------------------------- sources
def seed_sources(db: Database, settings) -> None:
    for src in settings.sources.get("sources", []) or []:
        db.execute(
            "INSERT OR IGNORE INTO job_source(id, kind, name, enabled, config_json, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (
                src.get("id") or slugify(src.get("name", "source")),
                src.get("kind", "unknown"),
                src.get("name", ""),
                1 if src.get("enabled", True) else 0,
                json.dumps({}, ensure_ascii=False),
                now_iso(),
            ),
        )


def enabled_sources(db: Database) -> list[dict[str, Any]]:
    return [dict(r) for r in db.query("SELECT * FROM job_source WHERE enabled = 1 ORDER BY id")]


def list_feeds(db: Database) -> list[dict[str, Any]]:
    """Candidate-supplied alert feeds (RSS/Atom). URLs are private data.

    The seeded ``feeds`` row is a source placeholder, not a feed, so only rows
    that actually carry a URL are returned.
    """
    feeds = []
    for row in db.query("SELECT * FROM job_source WHERE kind = 'feed' ORDER BY created_at, id"):
        data = dict(row)
        try:
            config = json.loads(data.get("config_json") or "{}")
        except json.JSONDecodeError:
            config = {}
        url = (config.get("url") or "").strip()
        if not url:
            continue
        data["url"] = url
        data["enabled"] = bool(data.get("enabled"))
        feeds.append(data)
    return feeds


def feed_registry_summary(db: Database) -> dict[str, Any]:
    """Whether any real alert feed URL is registered.

    The seeded ``feeds`` job_source row is only a placeholder. Without at least
    one row carrying a URL the feed pipeline is *not configured*, which is not
    the same as failed. Callers use this to avoid surfacing a stale transport
    error for an empty registry.
    """
    feeds = list_feeds(db)
    return {
        "registered": len(feeds),
        "enabled": sum(1 for feed in feeds if feed.get("enabled")),
        "configured": bool(feeds),
        "state": "configured" if feeds else "not_configured",
    }


def add_feed(db: Database, name: str, url: str) -> dict[str, Any]:
    name = (name or "").strip()
    url = (url or "").strip()
    if not name:
        raise ValueError("A feed name is required.")
    if not url:
        raise ValueError("A feed URL is required and must start with http:// or https://.")
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("A feed URL must start with http:// or https://.")
    for existing in list_feeds(db):
        if existing["url"] == url:
            raise ValueError(f"This feed is already registered as {existing['id']}.")
    feed_id = new_id("feed")
    db.execute(
        "INSERT INTO job_source(id, kind, name, enabled, config_json, health_status, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (feed_id, "feed", name, 1, json.dumps({"url": url}, ensure_ascii=False), "unknown", now_iso()),
    )
    db.audit("feed.added", "job_source", feed_id, {"name": name})
    return {"id": feed_id, "name": name, "url": url, "enabled": True}


def set_feed_enabled(db: Database, feed_id: str, enabled: bool) -> dict[str, Any]:
    row = db.one("SELECT id FROM job_source WHERE id = ? AND kind = 'feed'", (feed_id,))
    if not row:
        raise ValueError(f"feed not found: {feed_id}")
    db.execute("UPDATE job_source SET enabled = ? WHERE id = ?", (1 if enabled else 0, feed_id))
    db.audit("feed.updated", "job_source", feed_id, {"enabled": bool(enabled)})
    return {"id": feed_id, "enabled": bool(enabled)}


def remove_feed(db: Database, feed_id: str) -> dict[str, Any]:
    row = db.one("SELECT id FROM job_source WHERE id = ? AND kind = 'feed'", (feed_id,))
    if not row:
        raise ValueError(f"feed not found: {feed_id}")
    db.execute("DELETE FROM job_source WHERE id = ?", (feed_id,))
    db.audit("feed.removed", "job_source", feed_id, {})
    return {"id": feed_id, "removed": True}


# ----------------------------------------------------------------- companies
def ensure_company(
    db: Database,
    name: str,
    *,
    domain: str | None = None,
    website: str | None = None,
    careers_url: str | None = None,
    industry: str | None = None,
    ats_kind: str | None = None,
    ats_token: str | None = None,
    locations: list[str] | None = None,
    notes: str | None = None,
) -> str:
    normalized = slugify(name)
    row = db.one("SELECT id FROM company WHERE normalized_name = ?", (normalized,))
    if row:
        company_id = row["id"]
        updates: dict[str, Any] = {}
        for field_name, value in {
            "domain": domain, "website": website, "careers_url": careers_url,
            "industry": industry, "ats_kind": ats_kind, "ats_token": ats_token,
        }.items():
            if value:
                updates[field_name] = value
        if locations:
            updates["locations_json"] = json.dumps(locations, ensure_ascii=False)
        if updates:
            sets = ", ".join(f"{k} = ?" for k in updates)  # keys are fixed field names
            db.execute(
                f"UPDATE company SET {sets}, updated_at = ? WHERE id = ?",  # noqa: S608 - fixed identifiers
                (*updates.values(), now_iso(), company_id),
            )
        return company_id

    company_id = new_id("co")
    try:
        db.execute(
            "INSERT INTO company(id, name, normalized_name, domain, website, careers_url, industry, "
            "locations_json, ats_kind, ats_token, notes, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                company_id, name.strip(), normalized, domain, website, careers_url, industry,
                json.dumps(locations or [], ensure_ascii=False), ats_kind, ats_token, notes,
                now_iso(), now_iso(),
            ),
        )
    except Exception:
        # Unique ATS token or race: return the existing record.
        existing = db.one(
            "SELECT id FROM company WHERE normalized_name = ? "
            "OR (ats_kind = ? AND ats_token = ? AND ats_token IS NOT NULL AND ats_token <> '')",
            (normalized, ats_kind, ats_token),
        )
        if existing:
            return existing["id"]
        raise
    return company_id


def seed_companies(db: Database, settings) -> int:
    count = 0
    for c in settings.companies.get("companies", []) or []:
        ensure_company(
            db,
            c["name"],
            domain=c.get("domain"),
            website=c.get("website"),
            careers_url=c.get("careers_url"),
            industry=c.get("industry"),
            ats_kind=c.get("ats_kind"),
            ats_token=c.get("ats_token"),
            locations=c.get("locations", []),
            notes=c.get("notes"),
        )
        count += 1
    return count


def company_by_token(db: Database, ats_kind: str, token: str) -> dict[str, Any] | None:
    row = db.one(
        "SELECT * FROM company WHERE ats_kind = ? AND ats_token = ? COLLATE NOCASE",
        (ats_kind, token),
    )
    return dict(row) if row else None


def list_companies(db: Database) -> list[dict[str, Any]]:
    return [dict(r) for r in db.query("SELECT * FROM company ORDER BY name")]


# ---------------------------------------------------------------------- jobs
def store_job(db: Database, job: NormalizedJob) -> dict[str, Any]:
    """Insert a normalised job or update the existing duplicate.

    Returns {"action": "new"|"updated"|"duplicate", "job_id": str, "reason": str}
    """
    dup = find_duplicate(db, job)
    if dup.duplicate and dup.existing_id:
        existing = db.one("SELECT id, source_platform, official_url, description FROM job WHERE id = ?", (dup.existing_id,))
        if existing:
            # Merge verification evidence into the existing record without
            # creating a second job. Preserve the original discovery time.
            db.execute(
                "UPDATE job SET last_verified_at = ?, status = CASE WHEN status IN ('new','unverified','expired') "
                "THEN 'active' ELSE status END, updated_at = ? WHERE id = ?",
                (now_iso(), now_iso(), existing["id"]),
            )
            db.audit(
                "job.duplicate",
                "job",
                existing["id"],
                {"reason": dup.reason, "incoming_source": job.source_platform},
            )
            refreshed = _refresh_alert_stub(db, existing["id"], existing, job)
            return {"action": "duplicate", "job_id": existing["id"], "reason": dup.reason,
                    "refreshed": refreshed}

    company_id = job.company_id
    if not company_id:
        company_id = ensure_company(db, job.company_name)

    row = job.to_row()
    row["company_id"] = company_id
    row["created_at"] = row.get("created_at") or now_iso()
    row["updated_at"] = row["created_at"]
    columns = list(row.keys())
    placeholders = ",".join("?" for _ in columns)
    sql = f"INSERT INTO job({','.join(columns)}) VALUES ({placeholders})"  # noqa: S608 - columns from dataclass
    db.execute(sql, [row[c] for c in columns])
    db.audit("job.discovered", "job", job.id, {"platform": job.source_platform, "title": job.title})
    return {"action": "new", "job_id": job.id, "reason": ""}


ALERT_STUB_MARKER = ALERT_STUB_MARKER  # re-exported for existing callers
# Facts an alert parser can improve on a later run. Only ever applied to a
# system-generated alert stub, never to candidate-edited text.
ALERT_FACT_FIELDS = (
    "description", "location", "employment_type", "exp_min", "exp_max",
    "exp_basis", "published_date", "salary_min", "salary_max", "salary_currency",
    "application_url", "source_job_ref", "raw_json",
)


def _refresh_alert_stub(db: Database, job_id: str, existing: Any, job: NormalizedJob) -> bool:
    """Refresh a stored alert excerpt when a re-import parses more of the card.

    The description is only replaced by another alert excerpt from the same
    portal; a candidate-supplied full description is never overwritten.
    """
    previous = (existing["description"] or "").lower()
    incoming = (job.description or "").lower()
    if ALERT_STUB_MARKER not in previous or ALERT_STUB_MARKER not in incoming:
        return False
    updates: dict[str, Any] = {}
    for field in ALERT_FACT_FIELDS:
        if field == "raw_json":
            if job.raw:
                updates[field] = json.dumps(job.raw, ensure_ascii=False)[:200000]
            continue
        value = getattr(job, field, None)
        if value in (None, ""):
            continue
        updates[field] = value
    if not updates:
        return False
    assignments = ", ".join(f"{key} = ?" for key in updates)
    db.execute(
        f"UPDATE job SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608 - allow-listed keys
        list(updates.values()) + [now_iso(), job_id],
    )
    db.audit("job.alert_refreshed", "job", job_id, {"fields": sorted(updates)})
    return True


JOB_DETAIL_FIELDS = (
    "description",
    "responsibilities",
    "official_url",
    "application_url",
    "location",
    "employment_type",
)


def update_job_details(db: Database, job_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Replace candidate-verified job details. Never invents or merges silently.

    Used when an alert stub is replaced by the full posting text the candidate
    confirmed. The record keeps its id, discovery time and audit history.
    """
    from .textutil import sanitize_text

    row = db.one("SELECT id, description, status FROM job WHERE id = ?", (job_id,))
    if not row:
        raise ValueError(f"job not found: {job_id}")
    unknown = set(patch) - set(JOB_DETAIL_FIELDS)
    if unknown:
        raise ValueError(f"Unknown field(s): {', '.join(sorted(unknown))}")
    updates: dict[str, Any] = {}
    for key, value in patch.items():
        if value is None:
            continue
        text = sanitize_text(str(value), 20000).strip()
        if key in {"description", "responsibilities"} and not text:
            raise ValueError(f"{key} must not be empty")
        if key in {"official_url", "application_url"}:
            from .urls import validate_public_url

            validate_public_url(text)
        updates[key] = text
    if not updates:
        raise ValueError("nothing to update")
    if "description" in updates and "partial listing" in updates["description"].lower():
        raise ValueError("description is still an alert excerpt; paste the full posting text")
    now = now_iso()
    assignments = ", ".join(f"{key} = ?" for key in updates)
    values = list(updates.values()) + [now, now, job_id]
    db.execute(
        f"UPDATE job SET {assignments}, last_verified_at = ?, updated_at = ?, "  # noqa: S608 - keys allow-listed
        "status = CASE WHEN status IN ('new','unverified','expired') THEN 'active' ELSE status END "
        "WHERE id = ?",
        values,
    )
    db.audit("job.details_updated", "job", job_id,
             {"fields": sorted(updates), "chars": {k: len(v) for k, v in updates.items()}})
    return {"job_id": job_id, "updated_fields": sorted(updates),
            "description_chars": len(updates.get("description") or row["description"] or "")}


def get_job(db: Database, job_id: str) -> dict[str, Any] | None:
    row = db.one(
        "SELECT j.*, c.domain AS company_domain, c.website AS company_website "
        "FROM job j LEFT JOIN company c ON c.id = j.company_id WHERE j.id = ?",
        (job_id,),
    )
    if not row:
        return None
    data = dict(row)
    for key in ("injection_flags_json", "raw_json"):
        if data.get(key):
            try:
                data[key.replace("_json", "")] = json.loads(data[key])
            except json.JSONDecodeError:
                data[key.replace("_json", "")] = []
    return data


def job_by_url(db: Database, url: str) -> dict[str, Any] | None:
    canonical = canonicalize_url(url)
    row = db.one(
        "SELECT * FROM job WHERE official_url = ? OR source_url = ? "
        "OR dedupe_key = ? LIMIT 1",
        (url, url, "url:" + hashlib.sha256(canonical.encode()).hexdigest()[:32]),
    )
    return dict(row) if row else None


def search_jobs(
    db: Database,
    *,
    text: str | None = None,
    company: str | None = None,
    location: str | None = None,
    source: str | None = None,
    status: str | None = None,
    work_mode: str | None = None,
    employment_type: str | None = None,
    posted_since: str | None = None,
    skill: str | None = None,
    skills: list[str] | None = None,
    skill_mode: str = "any",
    role: str | None = None,
    min_score: float | None = None,
    saved: bool | None = None,
    include_ignored: bool = False,
    limit: int = 100,
    offset: int = 0,
    order: str = "match",
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if not include_ignored:
        clauses.append("j.ignored = 0")
    if saved is not None:
        clauses.append("j.saved = ?")
        params.append(1 if saved else 0)
    if text:
        clauses.append("(j.title LIKE ? OR j.company_name LIKE ? OR j.description LIKE ?)")
        like = f"%{text}%"
        params.extend([like, like, like])
    if company:
        clauses.append("j.company_name LIKE ?")
        params.append(f"%{company}%")
    if location:
        clauses.append("j.location LIKE ?")
        params.append(f"%{location}%")
    if source:
        clauses.append("j.source_platform = ?")
        params.append(source)
    if status:
        clauses.append("j.status = ?")
        params.append(status)
    if work_mode:
        clauses.append("j.work_mode = ?")
        params.append(work_mode)
    if employment_type:
        clauses.append("j.employment_type LIKE ?")
        params.append(f"%{employment_type}%")
    if posted_since:
        clauses.append("j.published_date IS NOT NULL AND j.published_date >= ?")
        params.append(posted_since)
    wanted = [s.strip() for s in (skills or []) if s and s.strip()]
    if skill and skill.strip():
        wanted.insert(0, skill.strip())
    if wanted:
        if skill_mode not in ("any", "all"):
            raise ValueError("skill_mode must be 'any' or 'all'")
        expressions = []
        for term in wanted:
            expressions.append(
                "EXISTS (SELECT 1 FROM job_requirement r WHERE r.job_id = j.id AND r.skill LIKE ?)"
            )
            params.append(f"%{term}%")
        joiner = " AND " if skill_mode == "all" else " OR "
        clauses.append("(" + joiner.join(expressions) + ")")
    if role:
        clauses.append("j.title LIKE ?")
        params.append(f"%{role}%")
    if min_score is not None:
        clauses.append("COALESCE(m.score, 0) >= ?")
        params.append(min_score)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    order_sql = {
        "match": "COALESCE(m.score, -1) DESC, j.published_date DESC",
        "newest": "j.discovered_at DESC",
        "published": "j.published_date DESC",
        "company": "j.company_name ASC, j.title ASC",
        "score": "COALESCE(m.score, -1) DESC",
    }.get(order, "COALESCE(m.score, -1) DESC")
    sql = (
        "SELECT j.*, m.score AS match_score, m.verdict AS match_verdict, "
        "c.domain AS company_domain "
        "FROM job j LEFT JOIN job_match m ON m.id = ("
        "  SELECT id FROM job_match WHERE job_id = j.id ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ") "
        "LEFT JOIN company c ON c.id = j.company_id "
        f"{where} ORDER BY {order_sql} LIMIT ? OFFSET ?"  # noqa: S608 - order from allowlist
    )
    params.extend([int(limit), int(offset)])
    return [dict(r) for r in db.query(sql, params)]


def job_status_counts(db: Database) -> dict[str, int]:
    return {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) AS n FROM job GROUP BY status")}


def set_job_flags(db: Database, job_id: str, *, saved: bool | None = None,
                  ignored: bool | None = None) -> dict[str, Any]:
    sets, params = [], []
    if saved is not None:
        sets.append("saved = ?")
        params.append(1 if saved else 0)
    if ignored is not None:
        sets.append("ignored = ?")
        params.append(1 if ignored else 0)
    if not sets:
        raise ValueError("nothing to update")
    params.append(now_iso())
    params.append(job_id)
    db.execute(f"UPDATE job SET {', '.join(sets)}, updated_at = ? WHERE id = ?", params)  # noqa: S608
    row = db.one("SELECT id, saved, ignored FROM job WHERE id = ?", (job_id,))
    return dict(row) if row else {}
