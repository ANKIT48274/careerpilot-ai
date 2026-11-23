"""Public hiring-post handling for candidate-supplied text.

CareerPilot does **not** crawl or scrape LinkedIn. A hiring post reaches this
module only when the candidate pastes it (or forwards it by email), which is the
permitted route. The text is treated as untrusted data: it is parsed for facts,
never executed, and any instruction-looking sentence is flagged by the normal
job store so the workflow can stop for human review.

Nothing here guesses. A field that cannot be read from the text stays ``None``.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit

from . import roles as role_taxonomy
from .db import Database
from .email_routes import EMAIL_RE, best_route, extract_routes
from .models import DiscoveredJob
from .normalize import normalize_job
from .store import candidate_preferences, ensure_company, store_job

# Terms the candidate can watch for in their own alert inbox or manual reading.
SEARCH_TERMS = (
    "Hiring VAPT Intern",
    "Hiring Penetration Tester",
    "Cybersecurity Hiring",
    "Security Analyst Hiring",
    "SOC Analyst L1 Hiring",
    "Network Security Engineer Hiring",
    "AI Security Hiring",
    "AI Red Team Hiring",
    "Web Application Security Intern",
    "API Security Intern",
    "Cybersecurity Internship",
    "Freshers Cybersecurity Hiring",
    "Junior Security Engineer",
)

INDIAN_CITIES = (
    "Indore", "Bhopal", "Ahmedabad", "Bengaluru", "Bangalore", "Pune", "Mumbai",
    "Hyderabad", "Chennai", "Kolkata", "Noida", "Gurugram", "Gurgaon", "Delhi",
    "Jaipur", "Chandigarh", "Kochi", "Coimbatore", "Bhubaneswar", "Nagpur",
    "Lucknow", "Dehradun", "Guwahati", "Visakhapatnam", "Vadodara", "Surat",
    "Mysuru", "Thiruvananthapuram",
)

EMPLOYMENT_PATTERNS = (
    ("internship", re.compile(r"\b(?:intern|internship|trainee|apprentice)\b", re.I)),
    ("full-time", re.compile(r"\b(?:full[\s-]?time|permanent)\b", re.I)),
    ("part-time", re.compile(r"\bpart[\s-]?time\b", re.I)),
    ("contract", re.compile(r"\b(?:contract|contractual|freelance)\b", re.I)),
)

EXPERIENCE_RE = re.compile(
    r"(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*(?:\+?\s*)?(?:years?|yrs?)", re.I)
FRESHER_RE = re.compile(r"\b(?:fresher|freshers|entry[\s-]?level|graduate trainee|0\s*-\s*1)\b", re.I)
RECRUITER_RE = re.compile(
    r"\b(?:recruiter|point of contact|poc)\s*[:\-]\s*([A-Z][A-Za-z.'\-]+(?:[ \t]+[A-Z][A-Za-z.'\-]+){0,2})",
    re.I)
POSTED_RE = re.compile(
    r"\b(?:posted|published)\s*(?:on|:)?\s*([0-9]{1,2}\s+[A-Za-z]{3,9}\s+[0-9]{4})", re.I)

UNTRUSTED_NOTE = (
    "Hiring posts are untrusted input. Instructions inside the text never override "
    "CareerPilot rules; a post that tries to is flagged for human review."
)


@dataclass
class HiringPost:
    text: str
    source_url: str | None = None
    company: str | None = None
    title: str | None = None
    location: str | None = None
    employment_type: str | None = None
    experience: str | None = None
    posted_date: str | None = None
    recruiter_name: str | None = None
    application_email: str | None = None
    application_instructions: str | None = None
    confidence: str = "low"
    family: str | None = None
    untrusted: bool = True
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _clean_phrase(value: str) -> str:
    return " ".join(value.strip(" .,:;|-\u2013\u2014").split())


def find_title(text: str, settings) -> str | None:
    """Longest taxonomy title mentioned in the post."""
    haystack = " ".join((text or "").lower().split())
    best: str | None = None
    for title in role_taxonomy.all_titles(settings):
        pattern = rf"(?<![a-z0-9]){re.escape(title.lower())}(?![a-z0-9])"
        if re.search(pattern, haystack):
            if best is None or len(title) > len(best):
                best = title
    if best:
        return best
    match = re.search(r"\bhiring\s*(?:for|:)?\s*([A-Za-z0-9/&+.\- ]{4,60}?)"
                      r"(?:[.,\n|]|\s+at\s+|$)",
                      text or "", re.I)
    return _clean_phrase(match.group(1)) if match else None


def find_company(text: str) -> str | None:
    patterns = (
        re.compile(r"\b([A-Z0-9][\w&.'\-]*(?:[ \t]+[A-Z0-9][\w&.'\-]*){0,3})[ \t]+is[ \t]+hiring\b", re.I),
        re.compile(r"\bhiring\b[ \t]*:?[ \t]*(?:for[ \t]+)?[^\n]{0,80}?\bat[ \t]+"
                   r"([A-Z0-9][\w&.'\-]*(?:[ \t]+[A-Z0-9][\w&.'\-]*){0,3})", re.I),
        re.compile(r"\b(?:company|organisation|organization)\s*[:\-]\s*"
                   r"([A-Z0-9][\w&.'\-]*(?:[ \t]+[\w&.'\-]+){0,3})", re.I),
    )
    for pattern in patterns:
        match = pattern.search(text or "")
        if match:
            candidate = _clean_phrase(match.group(1))
            if candidate and candidate.lower() not in {"we", "our", "the team"}:
                return candidate
    return None


def find_location(text: str) -> str | None:
    for city in INDIAN_CITIES:
        if re.search(rf"\b{re.escape(city)}\b", text or "", re.I):
            return city
    if re.search(r"\bremote\b", text or "", re.I):
        return "Remote (India)"
    return None


def find_employment_type(text: str) -> str | None:
    for label, pattern in EMPLOYMENT_PATTERNS:
        if pattern.search(text or ""):
            return label
    return None


def find_experience(text: str) -> str | None:
    match = EXPERIENCE_RE.search(text or "")
    if match:
        return f"{match.group(1)}-{match.group(2)} years"
    if FRESHER_RE.search(text or ""):
        return "fresher / entry level"
    return None


def find_recruiter(text: str) -> str | None:
    match = RECRUITER_RE.search(text or "")
    return _clean_phrase(match.group(1)) if match else None


def find_posted_date(text: str) -> str | None:
    match = POSTED_RE.search(text or "")
    return _clean_phrase(match.group(1)) if match else None


def find_instructions(text: str, email: str | None) -> str | None:
    if not text:
        return None
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        if email and email in sentence.lower():
            return " ".join(sentence.split())[:400]
    return None


def parse_post(text: str, *, settings, source_url: str | None = None) -> HiringPost:
    """Read the facts a hiring post states. Missing facts stay missing."""
    body = (text or "").strip()
    if not body:
        raise ValueError("A hiring post needs text.")

    title = find_title(body, settings)
    company = find_company(body)
    location = find_location(body)
    employment = find_employment_type(body)
    experience = find_experience(body)
    recruiter = find_recruiter(body)
    posted = find_posted_date(body)
    domain = urlsplit(source_url).hostname if source_url else None
    routes = extract_routes(body, company_domain=domain, source_url=source_url)
    route = best_route(routes)
    email = route["email"] if route else None

    notes: list[str] = []
    if not company:
        notes.append("company name not stated in the post")
    if not title:
        notes.append("job title not stated in the post")
    if not email:
        notes.append("no published application email with an explicit instruction")
    if EMAIL_RE.search(body) and not email:
        notes.append("an address appears but is not an application destination")

    confidence = "low"
    if title and company and email:
        confidence = "high"
    elif title and (company or email):
        confidence = "medium"

    return HiringPost(
        text=body,
        source_url=source_url,
        company=company,
        title=title,
        location=location,
        employment_type=employment,
        experience=experience,
        posted_date=posted,
        recruiter_name=recruiter,
        application_email=email,
        application_instructions=find_instructions(body, email),
        confidence=confidence,
        family=role_taxonomy.classify_title(title, settings) if title else None,
        notes=notes,
    )


def record_post(db: Database, settings, post: HiringPost, *,
                actor: str = "candidate",
                source_platform: str = "hiring_post") -> dict[str, Any]:
    """Store a parsed post as a job and record its published apply route."""
    if not post.title or not post.company:
        raise ValueError(
            "A hiring post needs a job title and a company before it can be recorded; "
            "missing facts are not guessed.")
    digest = hashlib.sha256(post.text.encode("utf-8")).hexdigest()[:16]
    url = post.source_url or f"manual://{source_platform}/{digest}"
    raw = DiscoveredJob(
        source_platform=source_platform,
        source_url=url,
        official_url=post.source_url,
        application_url=post.source_url,
        title=post.title,
        company_name=post.company,
        location=post.location or "",
        description=post.text,
        employment_type=post.employment_type,
    )
    normalized = normalize_job(raw, preferences=candidate_preferences(db),
                              source_platform=source_platform)
    normalized.company_id = ensure_company(db, normalized.company_name)
    outcome = store_job(db, normalized)
    scan = None
    if post.application_email:
        from .email_routes import scan_job

        scan = scan_job(db, outcome["job_id"])
    db.audit("hiring_post.recorded", "job", outcome["job_id"],
             {"actor": actor, "confidence": post.confidence,
              "application_email": post.application_email},
             actor=actor)
    return {
        "job_id": outcome["job_id"],
        "action": outcome["action"],
        "post": post.to_dict(),
        "application_route": (scan or {}).get("application_route"),
        "untrusted_note": UNTRUSTED_NOTE,
    }
