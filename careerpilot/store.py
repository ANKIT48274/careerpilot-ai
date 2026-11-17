"""Persistence helpers: reference data, companies, jobs, preferences."""
from __future__ import annotations

import json
import hashlib
from typing import Any

from .db import Database, new_id, now_iso
from .dedupe import find_duplicate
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
        db.execute(
            "INSERT OR IGNORE INTO preference(key, value_json, updated_at) VALUES (?,?,?)",
            (key, json.dumps(value, ensure_ascii=False), now_iso()),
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
        }
    return prefs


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
            return {"action": "duplicate", "job_id": existing["id"], "reason": dup.reason}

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
