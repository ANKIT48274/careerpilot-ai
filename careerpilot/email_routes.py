"""Published application-email detection.

Only addresses that literally appear in the posting are extracted; nothing is
ever guessed or synthesised. An address becomes an *application route* only when
the surrounding text explicitly tells candidates to send an application, resume
or CV to it. Support, sales, billing and personal addresses are classified as
non-application contacts even when they appear in the same posting.
"""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlsplit

from .db import Database, now_iso

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

APPLICATION_MAILBOXES = {
    "careers", "career", "jobs", "job", "recruitment", "recruit", "recruiting",
    "recruiter", "hiring", "hire", "hr", "talent", "apply", "application",
    "applications", "resume", "resumes", "cv", "cvs", "people", "team",
}

NON_APPLICATION_MAILBOXES = {
    "support", "help", "helpdesk", "sales", "billing", "accounts", "finance",
    "info", "contact", "enquiry", "enquiries", "inquiry", "press", "media",
    "marketing", "privacy", "legal", "compliance", "security", "abuse",
    "noreply", "no-reply", "donotreply", "unsubscribe", "webmaster", "admin",
}

# Phrases that explicitly route an application to an address.
CUE_PATTERNS = (
    re.compile(r"(?:send|share|mail|email|e-mail|forward|drop|submit|upload)\b[^.\n]{0,90}?"
               r"\b(?:resume|resumé|cv|curriculum vitae|application|profile|portfolio)\b", re.I),
    re.compile(r"\bapply\s+(?:by|via|through|using)\s+(?:e-?mail(?:ing)?|mail(?:ing)?)\b", re.I),
    re.compile(r"\bapply\s+(?:to|at)\s+[A-Za-z0-9._%+\-]+@", re.I),
    re.compile(r"\b(?:e-?mail|mail)\s+(?:your|the)\s+(?:resume|cv|application)\b", re.I),
    re.compile(r"\bsend\s+your\s+(?:details|documents)\s+to\b", re.I),
)

CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
WINDOW = 220


def _local_part(email: str) -> str:
    return email.split("@", 1)[0].strip().lower()


def _domain(email: str) -> str:
    return email.split("@", 1)[-1].strip().lower().lstrip(".")


def normalise_domain(value: str | None) -> str:
    """Reduce a hostname or URL to a bare lowercase domain."""
    if not value:
        return ""
    raw = str(value).strip().lower()
    if "://" in raw:
        raw = urlsplit(raw).hostname or ""
    return raw.removeprefix("www.").strip(".")


def domains_match(email_domain: str, company_domain: str) -> bool:
    email_domain = normalise_domain(email_domain)
    company_domain = normalise_domain(company_domain)
    if not email_domain or not company_domain:
        return False
    return (email_domain == company_domain
            or email_domain.endswith("." + company_domain)
            or company_domain.endswith("." + email_domain))


# Words that say nothing about which domain a company uses.
_NAME_STOPWORDS = {
    "pvt", "private", "ltd", "limited", "llp", "inc", "llc", "corp", "corporation",
    "company", "technologies", "technology", "tech", "solutions", "solution",
    "services", "service", "systems", "system", "labs", "lab", "assessments",
    "assessment", "security", "cyber", "global", "group", "india", "consulting",
    "consultancy", "infotech", "software", "academy", "media", "and", "the",
}


def name_matches_domain(company_name: str | None, email_domain: str | None) -> bool:
    """True when the posting company's name plausibly owns the email domain.

    A hiring post has no company website, so the employer domain cannot be read
    from a URL. Comparing the company name with the address domain keeps the
    "is this the employer?" check meaningful without inventing a recipient: the
    address still has to appear in the post.
    """
    domain = normalise_domain(email_domain)
    if not company_name or not domain:
        return False
    first = domain.split(".")[0]
    if len(first) < 4:
        return False
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", company_name.lower())
              if len(tok) >= 4 and tok not in _NAME_STOPWORDS]
    return any(first.startswith(tok) or tok.startswith(first) for tok in tokens)


def _context(text: str, start: int, end: int) -> str:
    return " ".join(text[max(0, start - WINDOW): end + WINDOW].split())


def _has_cue(context: str) -> bool:
    return any(pattern.search(context) for pattern in CUE_PATTERNS)


def classify_email(email: str, context: str, *, prefix: str = "") -> str:
    """Return application | non_application | unknown for one address."""
    local = _local_part(email)
    if re.search(r"(?:noreply|no-reply|donotreply)", local):
        return "non_application"
    if local in APPLICATION_MAILBOXES:
        return "application"
    # A sentence like "To apply, send your resume to support@..." is an explicit
    # instruction even when the mailbox is normally a support desk, so it wins
    # over the mailbox-name heuristic. No-reply addresses never qualify.
    segments = [seg for seg in re.split(r"[.\n;]", prefix) if seg.strip()]
    near = (segments[-1] if segments else prefix)[-220:]
    explicit = (re.search(r"\b(?:to apply|how to apply)\b", near, re.I)
                and re.search(r"\b(?:send|share|mail|email|forward|drop|submit)\b", near, re.I)
                and re.search(r"\b(?:resume|resumé|cv|application|profile)\b", near, re.I))
    if local in NON_APPLICATION_MAILBOXES:
        return "application" if explicit else "non_application"
    # A personal or role address (e.g. priya.sharma@) only counts when the text
    # immediately before it says to send an application there. The wider context
    # window is deliberately not used, to avoid borrowing a cue from a nearby
    # careers@ address.
    if _has_cue(near) and re.search(r"\b(?:resume|resumé|cv|application|profile)\b", near, re.I):
        return "application"
    return "unknown"


def _rate(kind: str, cue: bool, domain_ok: bool) -> tuple[str, bool]:
    if kind != "application":
        return "low", False
    if cue and domain_ok:
        return "high", True
    if cue:
        return "medium", True
    return ("medium" if domain_ok else "low"), False


def extract_routes(text: str, *, company_domain: str | None = None,
                   source_url: str | None = None,
                   company_name: str | None = None) -> list[dict[str, Any]]:
    """Extract every address from a posting and judge whether it is an apply route."""
    if not text:
        return []
    domain = normalise_domain(company_domain)
    if not domain and source_url:
        domain = normalise_domain(source_url)

    found: dict[str, dict[str, Any]] = {}
    for match in EMAIL_RE.finditer(text):
        email = match.group(0).strip().rstrip(".,;:").lower()
        context = _context(text, match.start(), match.end())
        prefix = text[max(0, match.start() - 160):match.start()]
        kind = classify_email(email, context, prefix=prefix)
        cue = _has_cue(context)
        email_domain = _domain(email)
        domain_ok = (domains_match(email_domain, domain)
                     or name_matches_domain(company_name, email_domain))
        confidence, is_route = _rate(kind, cue, domain_ok)
        candidate = {
            "email": email,
            "kind": kind,
            "confidence": confidence,
            "cue": cue,
            "domain_ok": domain_ok,
            "email_domain": email_domain,
            "company_domain": domain or None,
            "context": context,
            "source_url": source_url,
            "is_application_route": is_route,
        }
        current = found.get(email)
        if current is None or (CONFIDENCE_RANK[confidence], is_route) > (
                CONFIDENCE_RANK[current["confidence"]], current["is_application_route"]):
            found[email] = candidate

    return sorted(found.values(),
                  key=lambda item: (CONFIDENCE_RANK[item["confidence"]],
                                    item["is_application_route"]), reverse=True)


def best_route(routes: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    for route in routes:
        if route.get("is_application_route"):
            return route
    return None


def _job_company_domain(db: Database, job: dict[str, Any]) -> str:
    company = None
    if job.get("company_id"):
        row = db.one("SELECT domain, website FROM company WHERE id = ?", (job["company_id"],))
        company = dict(row) if row else None
    if company:
        found = normalise_domain(company.get("domain") or company.get("website"))
        if found:
            return found
    url = str(job.get("official_url") or job.get("source_url") or "")
    if url.startswith("manual:"):
        # A pasted hiring post carries no employer URL; the name check covers it.
        return ""
    return normalise_domain(url)


def record_routes(db: Database, job_id: str, routes: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Store extracted addresses against a job. Additive and idempotent."""
    row = db.one("SELECT id, company_name, company_id, source_url, official_url FROM job WHERE id = ?",
                 (job_id,))
    if not row:
        raise ValueError(f"job not found: {job_id}")
    job = dict(row)
    source_url = _job_company_domain_link(job)
    before = int(db.scalar(
        "SELECT COUNT(*) FROM recruiter_contact WHERE job_id = ? AND source_type = 'job posting'",
        (job_id,), default=0))
    routes = list(routes)
    for route in routes:
        if route.get("kind") == "non_application":
            continue
        verification = ("published in job posting" if route["is_application_route"]
                        else "mention without application instruction")
        db.execute(
            "INSERT INTO recruiter_contact(company_id, job_id, email, email_domain_ok, "
            "mailbox_verified, source_url, source_type, verification, confidence, retrieved_at, notes) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(job_id, email, source_url) DO UPDATE SET "
            "email_domain_ok = excluded.email_domain_ok, verification = excluded.verification, "
            "confidence = excluded.confidence, notes = excluded.notes, "
            "retrieved_at = excluded.retrieved_at",
            (job["company_id"], job_id, route["email"], 1 if route["domain_ok"] else 0, 0,
             source_url, "job posting", verification, route["confidence"], now_iso(),
             (route.get("context") or "")[:500]),
        )
    after = int(db.scalar(
        "SELECT COUNT(*) FROM recruiter_contact WHERE job_id = ? AND source_type = 'job posting'",
        (job_id,), default=0))
    db.audit("email_routes.extracted", "job", job_id,
             {"addresses": len(routes), "application_routes": sum(
                 1 for r in routes if r["is_application_route"])})
    return {"job_id": job_id, "addresses": len(routes), "recorded": after - before,
            "total_recorded": after, "routes": routes, "application_route": best_route(routes)}


def _job_company_domain_link(job: dict[str, Any]) -> str:
    return job.get("official_url") or job.get("source_url") or f"job:{job['id']}"


def scan_job(db: Database, job_id: str) -> dict[str, Any]:
    """Extract and record published application addresses for one stored job."""
    row = db.one("SELECT * FROM job WHERE id = ?", (job_id,))
    if not row:
        raise ValueError(f"job not found: {job_id}")
    job = dict(row)
    text = "\n".join(part for part in (job.get("title"), job.get("description")) if part)
    routes = extract_routes(text, company_domain=_job_company_domain(db, dict(job)),
                            source_url=job.get("official_url") or job.get("source_url"),
                            company_name=job.get("company_name"))
    return record_routes(db, job_id, routes)


def verified_route(db: Database, job_id: str) -> dict[str, Any] | None:
    """Best published application route for a job, or None."""
    row = db.one(
        "SELECT * FROM recruiter_contact WHERE job_id = ? AND source_type = 'job posting' "
        "AND verification = 'published in job posting' AND email IS NOT NULL "
        "ORDER BY CASE confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id LIMIT 1",
        (job_id,),
    )
    return dict(row) if row else None
