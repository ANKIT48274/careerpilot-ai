"""Duplicate detection and status reconciliation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .db import now_iso
from .models import NormalizedJob
from .textutil import jaccard, normalize_title, token_set
from .urls import canonicalize_url


@dataclass
class DuplicateResult:
    duplicate: bool
    reason: str = ""
    existing_id: str | None = None


# System-generated alert excerpts are not job descriptions. Two different
# postings at one employer produce near-identical alert text (company, rating,
# city, salary band), so excerpt similarity must never merge them.
ALERT_STUB_MARKER = "partial listing"


def _is_alert_stub(description: str | None) -> bool:
    return ALERT_STUB_MARKER in (description or "").lower()


def _norm_loc(value: str | None) -> str:
    return " ".join((value or "").lower().replace(",", " ").split())


def find_duplicate(db, job: NormalizedJob) -> DuplicateResult:
    exact = db.one("SELECT id FROM job WHERE dedupe_key = ?", (job.dedupe_key,))
    if exact:
        return DuplicateResult(True, "canonical_key", exact["id"])

    if job.official_url:
        canonical = canonicalize_url(job.official_url)
        for row in db.query("SELECT id, official_url, source_url FROM job WHERE official_url IS NOT NULL"):
            if row["official_url"] and canonicalize_url(row["official_url"]) == canonical:
                return DuplicateResult(True, "canonical_url", row["id"])

    # Company + normalised title + location
    candidates = db.query(
        "SELECT id, title, location, company_name, fingerprint, description FROM job "
        "WHERE lower(company_name) = lower(?) ORDER BY discovered_at DESC LIMIT 300",
        (job.company_name,),
    )
    target_title = normalize_title(job.title)
    for row in candidates:
        if normalize_title(row["title"]) == target_title and _norm_loc(row["location"]) == _norm_loc(job.location):
            return DuplicateResult(True, "company_title_location", row["id"])

    # Description similarity within the same company. An alert-imported job has
    # no description yet, so an empty fingerprint must not match another empty
    # one or two unrelated postings at the same company would merge. Two alert
    # excerpts are also excluded: they are template text, not a job description.
    if _is_alert_stub(job.description):
        return DuplicateResult(False)
    target_tokens = token_set(job.description)
    has_description = bool((job.description or "").strip())
    for row in candidates:
        if _is_alert_stub(row["description"]):
            continue
        row_has_description = bool((row["description"] or "").strip())
        if has_description and row_has_description:
            if row["fingerprint"] and job.fingerprint and row["fingerprint"] == job.fingerprint:
                return DuplicateResult(True, "description_fingerprint", row["id"])
        score = jaccard(target_tokens, token_set(row["description"]))
        if score >= 0.92:
            return DuplicateResult(True, f"description_similarity:{score:.2f}", row["id"])

    return DuplicateResult(False)


def refresh_statuses(db, stale_days: int = 21) -> dict[str, int]:
    """Update job status from evidence, never from 'the page still exists'.

    * deadline in the past -> expired
    * no verification within stale_days -> unverified
    * verified recently and previously unverified/expired -> active
    """
    changed = {"expired": 0, "unverified": 0, "active": 0}
    rows = db.query("SELECT id, status, deadline, last_verified_at FROM job WHERE status != 'closed'")
    today = date.today()
    for row in rows:
        new_status = row["status"]
        deadline = row["deadline"]
        verified = (row["last_verified_at"] or "")[:10]
        if deadline and deadline < today.isoformat():
            new_status = "expired"
        elif verified:
            try:
                delta = (today - date.fromisoformat(verified)).days
            except ValueError:
                delta = stale_days + 1
            if delta > stale_days:
                new_status = "unverified"
            elif row["status"] in {"new", "unverified", "expired"}:
                new_status = "active"
        if new_status != row["status"]:
            db.execute(
                "UPDATE job SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now_iso(), row["id"]),
            )
            changed[new_status] = changed.get(new_status, 0) + 1
    return changed
