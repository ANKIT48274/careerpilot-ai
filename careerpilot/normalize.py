"""Job normalisation: raw connector output -> consistent CareerPilot record."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from .db import new_id, now_iso
from .models import DiscoveredJob, NormalizedJob
from .textutil import (
    detect_country,
    detect_instruction_injection,
    detect_work_mode,
    html_to_text,
    normalize_title,
    parse_experience,
    parse_salary,
    sanitize_text,
    slugify,
)
from .urls import canonicalize_url


_EDU_RE = re.compile(
    r"\b(bachelor(?:'s)?|b\.?tech|b\.e\.?|bca|mca|m\.?tech|master(?:'s)?|degree|graduation|diploma)\b",
    re.I,
)
_RESP_HEADING = re.compile(
    r"^(responsibilities|what you(?:'|’)ll do|key responsibilities|duties|your role|the role)\s*:?\s*$",
    re.I,
)
_SKILL_SECTION = re.compile(
    r"^(requirements|qualifications|required skills|must have|mandatory|preferred|nice to have|skills)\s*:?\s*$",
    re.I,
)
_BULLET = re.compile(r"^\s*[•●▪◦\-\*\u2022]\s*")


def _norm_location(location: str) -> str:
    low = (location or "").lower()
    low = re.sub(r"[^a-z0-9, ]+", " ", low)
    low = re.sub(r"\s+", " ", low).strip(" ,")
    return low


def fingerprint_description(description: str) -> str:
    """Stable fingerprint of description content for similarity checks."""
    text = re.sub(r"\s+", " ", (description or "").lower())[:6000]
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_responsibilities(description: str) -> str | None:
    lines = (description or "").splitlines()
    collecting = False
    collected: list[str] = []
    for line in lines:
        stripped = line.strip()
        if _RESP_HEADING.match(stripped):
            collecting = True
            continue
        if collecting:
            if _SKILL_SECTION.match(stripped):
                break
            if stripped:
                collected.append(_BULLET.sub("", stripped))
    if not collected:
        return None
    return sanitize_text("\n".join(f"- {c}" for c in collected[:25]), 4000)


def extract_education_requirement(description: str) -> str | None:
    for line in (description or "").splitlines():
        if _EDU_RE.search(line) and len(line) < 240:
            return sanitize_text(line.strip(), 240)
    return None


def normalize_job(
    raw: DiscoveredJob,
    *,
    preferences: dict | None = None,
    source_platform: str | None = None,
) -> NormalizedJob:
    platform = source_platform or raw.source_platform
    title = sanitize_text(raw.title, 300)
    company = sanitize_text(raw.company_name, 200)
    location = sanitize_text(raw.location, 240)
    description = sanitize_text(
        html_to_text(raw.description) if "<" in (raw.description or "") else raw.description,
        20000,
    )
    salary_text = raw.salary_text or ""
    exp = parse_experience(f"{title}\n{description}")
    if exp.min_years is None:
        exp = parse_experience(raw.extra.get("experience_text", "") if raw.extra else "")
    salary = parse_salary(salary_text or description)
    work_mode = raw.work_mode or detect_work_mode(description, location, raw.employment_type)
    # Country comes from the stated location. The description is only a
    # fallback when the location is empty, because global JDs often mention
    # many countries and would otherwise misclassify the role.
    country = detect_country(location) or (detect_country(description[:2000]) if not location else None)
    official = (raw.official_url or raw.source_url or "").strip() or None
    application = (raw.application_url or official or "").strip() or None

    canonical = canonicalize_url(official) if official else ""
    if canonical:
        dedupe_key = "url:" + hashlib.sha256(canonical.encode()).hexdigest()[:32]
    else:
        dedupe_key = "ct:" + hashlib.sha256(
            f"{company.lower()}|{normalize_title(title)}|{_norm_location(location)}".encode()
        ).hexdigest()[:32]

    flags = detect_instruction_injection(description)

    return NormalizedJob(
        id=new_id("job"),
        company_id=None,
        company_name=company,
        title=title,
        department=sanitize_text(raw.department, 200) or None,
        location=location or None,
        country=country,
        work_mode=work_mode,
        employment_type=sanitize_text(raw.employment_type, 80) or None,
        exp_min=exp.min_years,
        exp_max=exp.max_years,
        exp_basis=exp.basis,
        education_requirement=extract_education_requirement(description),
        description=description,
        responsibilities=extract_responsibilities(description),
        published_date=_iso_date(raw.published_date or raw.extra.get("published_date")),
        deadline=_iso_date(raw.extra.get("deadline") if raw.extra else None),
        salary_min=salary.min_amount,
        salary_max=salary.max_amount,
        salary_currency=salary.currency,
        salary_period=salary.period,
        official_url=official,
        application_url=application,
        source_platform=platform,
        source_url=sanitize_text(raw.source_url, 1000) or None,
        source_job_ref=sanitize_text(raw.source_job_ref, 200) or None,
        discovered_at=now_iso(),
        last_verified_at=now_iso(),
        status="new",
        dedupe_key=dedupe_key,
        fingerprint=fingerprint_description(description),
        injection_flags=flags,
        raw={
            "company_domain": raw.company_domain,
            "salary_text": salary_text,
            "experience_text": raw.extra.get("experience_text") if raw.extra else None,
            "published": raw.published_date,
            "updated": raw.updated_date,
            "raw_extra": raw.extra,
        },
    )


def _iso_date(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    # Already ISO?
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.date().isoformat()
    except ValueError:
        pass
    # Unix timestamps (seconds or millis) from ATS payloads.
    if re.fullmatch(r"\d{10,13}", text):
        ts = int(text)
        if len(text) == 13:
            ts //= 1000
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
        except (ValueError, OSError):
            return None
    for fmt in ("%b %d, %Y", "%d %b %Y", "%Y/%m/%d", "%d-%m-%Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:20], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def company_slug(name: str) -> str:
    return slugify(name)
