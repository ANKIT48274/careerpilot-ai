"""Public recruiter / HR contact sourcing.

Only already-published professional contact details are recorded. Emails are
never guessed, personal mobile numbers are ignored, and "mailbox verified" is
never claimed — only syntax and company-domain checks are performed.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .connectors.base import PublicHTTPClient
from .db import now_iso
from .textutil import (
    detect_instruction_injection,
    email_domain,
    extract_emails,
    extract_phones,
    html_to_text,
    is_corporate_email,
    is_freemail,
    sanitize_text,
)
from .urls import UnsafeURLError, validate_public_url

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}$")

RECRUITER_LINE = re.compile(
    r"(recruiter|talent acquisition|hiring manager|hr contact|contact person|for queries|reach out to)\s*[:\-–]\s*"
    r"(?P<name>[A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){0,2})",
)
DESIGNATION_LINE = re.compile(
    r"(recruiter|talent acquisition (?:specialist|partner|lead|manager)?|hr (?:manager|executive|specialist)|"
    r"hiring manager|people operations)",
    re.I,
)
APPLY_EMAIL = re.compile(
    r"(?:send|email|share|forward)[^.\n]{0,60}?(?:resume|cv|application)[^.\n]{0,40}?"
    r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24})",
    re.I,
)


def _valid_syntax(email: str) -> bool:
    return bool(EMAIL_RE.match(email)) and len(email) <= 254


def _official_host(url: str, domain: str | None) -> bool:
    host = (urlsplit(url).hostname or "").lower().replace("www.", "")
    domain = (domain or "").lower().replace("www.", "")
    return bool(domain and (host == domain or host.endswith("." + domain)))


def _confidence_for(source_url: str, domain: str | None, email: str | None) -> tuple[str, str, str]:
    """Return (verification, confidence, source_type)."""
    official = _official_host(source_url, domain)
    if email and domain and is_corporate_email(email, domain):
        if official:
            return "officially published", "officially published", "official_page"
        return "public professional source", "public professional source", "job_posting"
    if official:
        return "officially published", "officially published", "official_page"
    return "unverified", "unverified", "job_posting"


def _save_contact(db, *, company_id: str | None, job_id: str | None, name: str | None,
                  designation: str | None, email: str | None, phone: str | None,
                  source_url: str, domain: str | None, notes: str | None = None) -> bool:
    if email and not _valid_syntax(email):
        return False
    if email and is_freemail(email):
        # Personal freemail addresses are not corporate recruiting contacts.
        return False
    domain_ok = 1 if (email and domain and is_corporate_email(email, domain)) else 0
    verification, confidence, source_type = _confidence_for(source_url, domain, email)
    if email and domain and not domain_ok:
        confidence = "unverified"
        verification = "domain mismatch"
    existing = db.one(
        "SELECT id FROM recruiter_contact WHERE job_id IS ? AND email IS ? AND source_url = ?",
        (job_id, email, source_url),
    )
    if existing:
        return False
    db.execute(
        "INSERT INTO recruiter_contact(company_id, job_id, name, designation, department, email, "
        "email_domain_ok, mailbox_verified, phone, profile_url, contact_page, source_url, source_type, "
        "verification, confidence, retrieved_at, last_verified_at, notes) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (company_id, job_id, name, designation, None, email, domain_ok, 0, phone, None, None,
         source_url, source_type, verification, confidence, now_iso(), now_iso(), notes),
    )
    return True


def discover_for_job(db, settings, job_id: str, client: PublicHTTPClient | None = None) -> dict[str, Any]:
    job = db.one("SELECT * FROM job WHERE id = ?", (job_id,))
    if not job:
        raise ValueError(f"job not found: {job_id}")
    job = dict(job)
    company = db.one("SELECT * FROM company WHERE id = ?", (job.get("company_id"),)) if job.get("company_id") else None
    company = dict(company) if company else {}
    domain = company.get("domain") or job.get("company_domain")
    if not settings.get("recruiter.enabled", True):
        return {"job_id": job_id, "found": 0, "status": "disabled"}

    owns_client = client is None
    client = client or PublicHTTPClient()
    found = 0
    sources_checked: list[str] = []
    notes: list[str] = []

    description = job.get("description") or ""
    if detect_instruction_injection(description):
        notes.append("Job description contained instruction-like text and was treated as untrusted data.")

    # 1. Contact details published inside the job posting itself.
    for email in extract_emails(description):
        if domain and is_corporate_email(email, domain):
            if _save_contact(db, company_id=job.get("company_id"), job_id=job_id, name=None,
                             designation=None, email=email, phone=None,
                             source_url=job.get("official_url") or job.get("source_url") or "",
                             domain=domain, notes="Email published in the job posting."):
                found += 1
    m = APPLY_EMAIL.search(description)
    if m:
        email = m.group(1)
        if domain and is_corporate_email(email, domain):
            if _save_contact(db, company_id=job.get("company_id"), job_id=job_id, name=None,
                             designation="Application contact (from posting)", email=email, phone=None,
                             source_url=job.get("official_url") or job.get("source_url") or "",
                             domain=domain, notes="Posting asks applications to be sent to this address."):
                found += 1
    name_match = RECRUITER_LINE.search(description)
    recruiter_name = name_match.group("name") if name_match else None
    designation = None
    for line in description.splitlines():
        if DESIGNATION_LINE.search(line) and len(line) < 200:
            designation = sanitize_text(line.strip(), 200)
            break

    # 2. Official careers / contact pages (from company research facts).
    page_urls: list[str] = []
    if job.get("company_id"):
        for row in db.query(
            "SELECT field, value FROM company_research WHERE company_id = ? AND field IN "
            "('contact_page','careers_page','public_email','public_phone') ORDER BY retrieved_at DESC",
            (job["company_id"],),
        ):
            value = row["value"]
            if row["field"] in ("contact_page", "careers_page") and value not in page_urls:
                page_urls.append(value)
            elif row["field"] == "public_email":
                if _save_contact(db, company_id=job["company_id"], job_id=None, name=None, designation=None,
                                 email=value, phone=None, source_url=row["value"], domain=domain,
                                 notes="Corporate contact published on the official website."):
                    found += 1
            elif row["field"] == "public_phone":
                if _save_contact(db, company_id=job["company_id"], job_id=None, name=None, designation=None,
                                 email=None, phone=value, source_url=row["value"] if row["value"].startswith("http") else "",
                                 domain=domain, notes="Corporate phone published on the official website."):
                    found += 1
    if not page_urls and company.get("careers_url"):
        page_urls.append(company["careers_url"])

    for url in page_urls[:2]:
        try:
            validate_public_url(url)
        except UnsafeURLError as exc:
            notes.append(f"blocked contact page {url}: {exc}")
            continue
        try:
            markup = client.get_text(url)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"contact page failed {url}: {exc}")
            continue
        sources_checked.append(url)
        text = html_to_text(markup, 8000)
        official = _official_host(url, domain)
        for email in extract_emails(text):
            if domain and is_corporate_email(email, domain) and _valid_syntax(email):
                if _save_contact(db, company_id=job.get("company_id"), job_id=None,
                                 name=None, designation="Recruitment contact page",
                                 email=email, phone=None, source_url=url, domain=domain,
                                 notes=("Published on the official contact/careers page." if official
                                        else "Published on a page outside the official domain.")):
                    found += 1
        if official:
            for phone in extract_phones(text)[:3]:
                idx = text.find(phone)
                context = text[max(0, idx - 80): idx + len(phone)].lower()
                if any(k in context for k in ("recruit", "career", "hr", "talent", "contact")):
                    if _save_contact(db, company_id=job.get("company_id"), job_id=None, name=None,
                                     designation="Recruitment contact page", email=None, phone=phone,
                                     source_url=url, domain=domain,
                                     notes="Corporate phone labelled for recruitment/contact."):
                        found += 1
        soup = BeautifulSoup(markup, "lxml")
        for anchor in soup.find_all("a", href=True):
            label = sanitize_text(anchor.get_text(" "), 60).lower()
            if "recruit" in label or "talent" in label:
                href = anchor["href"]
                if href.startswith("mailto:"):
                    email = href.split(":", 1)[1].split("?")[0].strip()
                    if domain and is_corporate_email(email, domain) and _valid_syntax(email):
                        if _save_contact(db, company_id=job.get("company_id"), job_id=None,
                                         name=None, designation="Recruitment mailbox", email=email,
                                         phone=None, source_url=url, domain=domain,
                                         notes="mailto recruitment link on the official page."):
                            found += 1

    if found == 0:
        saved_none = db.one(
            "SELECT id FROM recruiter_contact WHERE job_id = ? AND verification = 'not publicly available'",
            (job_id,),
        )
        if not saved_none:
            db.execute(
                "INSERT INTO recruiter_contact(company_id, job_id, name, designation, department, email, "
                "email_domain_ok, mailbox_verified, phone, profile_url, contact_page, source_url, source_type, "
                "verification, confidence, retrieved_at, last_verified_at, notes) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job.get("company_id"), job_id, recruiter_name, designation, None, None, 0, 0, None,
                 None, None, job.get("official_url") or job.get("source_url") or "no-source",
                 "none", "not publicly available", "unverified", now_iso(), now_iso(),
                 "No public recruiter contact was found. Nothing was guessed."),
            )
    db.audit("recruiter.researched", "job", job_id, {"found": found, "sources": sources_checked})
    if owns_client:
        client.close()
    return {"job_id": job_id, "found": found, "sources_checked": sources_checked, "notes": notes,
            "status": "ok" if found else "not publicly available"}


def list_contacts(db, *, job_id: str | None = None, company_id: str | None = None,
                  include_unavailable: bool = False) -> list[dict[str, Any]]:
    clauses = []
    params: list[Any] = []
    if job_id:
        clauses.append("job_id = ?")
        params.append(job_id)
    if company_id:
        clauses.append("company_id = ?")
        params.append(company_id)
    if not include_unavailable:
        clauses.append("verification != 'not publicly available'")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return [dict(r) for r in db.query(
        f"SELECT * FROM recruiter_contact {where} ORDER BY confidence, retrieved_at DESC",  # noqa: S608 - fixed clauses
        params,
    )]
