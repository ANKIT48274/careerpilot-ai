"""Company research from official public sources.

Facts are stored one row per field with source URL, retrieval date and
confidence. Third-party commentary is never mixed with confirmed facts, and
numbers are only stored when the company publishes them.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .connectors.base import PublicHTTPClient
from .db import now_iso
from .textutil import extract_emails, extract_phones, html_to_text, sanitize_text
from .urls import UnsafeURLError, validate_public_url

MAX_TEXT = 4000


def _meta(soup: BeautifulSoup, *names: str) -> str | None:
    for name in names:
        node = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if node and node.get("content"):
            return sanitize_text(node["content"], 1000)
    return None


def _org_jsonld(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                types = item.get("@type")
                if types == "Organization" or (isinstance(types, list) and "Organization" in types):
                    return item
                stack.extend(v for v in item.values() if isinstance(v, (dict, list)))
            elif isinstance(item, list):
                stack.extend(item)
    return {}


def _store_fact(db, company_id: str, field: str, value: str | None, source_url: str,
                confidence: str, title: str | None = None) -> None:
    if not value:
        return
    existing = db.one(
        "SELECT id, value FROM company_research WHERE company_id = ? AND field = ? ORDER BY retrieved_at DESC LIMIT 1",
        (company_id, field),
    )
    if existing and existing["value"] == value:
        db.execute("UPDATE company_research SET last_verified_at = ? WHERE id = ?", (now_iso(), existing["id"]))
        return
    db.execute(
        "INSERT INTO company_research(company_id, source_url, source_title, retrieved_at, last_verified_at, "
        "field, value, confidence, notes) VALUES (?,?,?,?,?,?,?,?,?)",
        (company_id, source_url, title, now_iso(), now_iso(), field, value, confidence, None),
    )


def research_company(db, settings, company_id: str, client: PublicHTTPClient | None = None) -> dict[str, Any]:
    company = db.one("SELECT * FROM company WHERE id = ?", (company_id,))
    if not company:
        raise ValueError(f"company not found: {company_id}")
    company = dict(company)
    if not settings.get("company_research.enabled", True):
        return {"company_id": company_id, "status": "disabled", "facts": 0}

    owns_client = client is None
    client = client or PublicHTTPClient()
    started_facts = int(db.scalar("SELECT COUNT(*) FROM company_research WHERE company_id = ?", (company_id,), 0))
    errors: list[str] = []
    pages_checked = 0
    official_domain = (company.get("domain") or "").lower().replace("www.", "")

    urls: list[str] = []
    for candidate in (company.get("website"), company.get("careers_url")):
        if candidate and candidate not in urls:
            urls.append(candidate)

    # Ensure the website scheme is present.
    urls = [u if u.startswith(("http://", "https://")) else "https://" + u for u in urls]
    urls = urls[: int(settings.get("company_research.max_pages_per_company", 2))]

    for url in urls:
        try:
            validate_public_url(url)
        except UnsafeURLError as exc:
            errors.append(f"blocked {url}: {exc}")
            continue
        try:
            markup = client.get_text(url)
        except Exception as exc:  # noqa: BLE001 - report per-page errors
            errors.append(f"{url}: {exc}")
            continue
        pages_checked += 1
        soup = BeautifulSoup(markup, "lxml")
        title = sanitize_text(soup.title.string, 200) if soup.title and soup.title.string else None
        host = (urlsplit(url).hostname or "").lower().replace("www.", "")
        official = bool(official_domain and (host == official_domain or host.endswith("." + official_domain)))
        confidence = "officially published" if official else "third-party sourced"

        org = _org_jsonld(soup)
        _store_fact(db, company_id, "official_name", org.get("legalName") or org.get("name") or _meta(soup, "og:site_name"),
                    url, confidence, title)
        _store_fact(db, company_id, "description", _meta(soup, "og:description", "description"), url, confidence, title)
        _store_fact(db, company_id, "industry", org.get("industry") or _meta(soup, "og:type"), url, confidence, title)
        _store_fact(db, company_id, "website", org.get("url") or url, url, confidence, title)
        same_as = org.get("sameAs")
        if isinstance(same_as, list):
            for link in same_as[:5]:
                if isinstance(link, str) and "linkedin.com/company" in link:
                    _store_fact(db, company_id, "linkedin", link, url, confidence, title)
        address = org.get("address")
        if isinstance(address, dict):
            parts = [address.get(k) for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry")]
            if isinstance(address.get("addressCountry"), dict):
                parts[-1] = address["addressCountry"].get("name")
            _store_fact(db, company_id, "headquarters", ", ".join(str(p) for p in parts if p), url, confidence, title)
        employees = org.get("numberOfEmployees")
        if isinstance(employees, dict):
            employees = employees.get("value")
        if isinstance(employees, (int, str)) and str(employees).strip():
            _store_fact(db, company_id, "employee_count", str(employees), url, confidence, title)

        text = html_to_text(markup, 6000)
        for email in extract_emails(text):
            if official_domain and email.endswith("@" + official_domain):
                _store_fact(db, company_id, "public_email", email, url, "officially published", title)
        # Corporate switchboard numbers only when the page labels them.
        for phone in extract_phones(text):
            context_idx = text.find(phone)
            context = text[max(0, context_idx - 60): context_idx + len(phone)].lower()
            if any(k in context for k in ("phone", "tel", "call", "contact")):
                _store_fact(db, company_id, "public_phone", phone, url, confidence, title)

        for anchor in soup.find_all("a", href=True):
            href = urljoin(url, anchor["href"])
            label = sanitize_text(anchor.get_text(" "), 80).lower()
            if "contact" in label and "http" in href:
                _store_fact(db, company_id, "contact_page", href, url, confidence, title)
            if "career" in label and "http" in href and not company.get("careers_url"):
                _store_fact(db, company_id, "careers_page", href, url, confidence, title)

    facts = int(db.scalar("SELECT COUNT(*) FROM company_research WHERE company_id = ?", (company_id,), 0)) - started_facts
    db.audit("company.researched", "company", company_id, {"facts_added": facts, "pages": pages_checked})
    if owns_client:
        client.close()
    return {"company_id": company_id, "status": "ok", "facts_added": facts, "pages_checked": pages_checked,
            "errors": errors}


def research_for_jobs(db, settings, *, job_ids: list[str], limit_companies: int = 5) -> dict[str, Any]:
    company_ids: list[str] = []
    for job_id in job_ids:
        row = db.one("SELECT company_id FROM job WHERE id = ?", (job_id,))
        if row and row["company_id"] and row["company_id"] not in company_ids:
            company_ids.append(row["company_id"])
    results = []
    for company_id in company_ids[:limit_companies]:
        try:
            results.append(research_company(db, settings, company_id))
        except Exception as exc:  # noqa: BLE001
            results.append({"company_id": company_id, "status": "error", "error": str(exc)})
    return {"researched": len(results), "results": results}


def company_facts(db, company_id: str) -> list[dict[str, Any]]:
    return [dict(r) for r in db.query(
        "SELECT * FROM company_research WHERE company_id = ? ORDER BY field, retrieved_at DESC",
        (company_id,),
    )]


def company_profile(db, company_id: str) -> dict[str, Any]:
    company = db.one("SELECT * FROM company WHERE id = ?", (company_id,))
    if not company:
        return {}
    facts = company_facts(db, company_id)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for fact in facts:
        grouped.setdefault(fact["field"], []).append(fact)
    return {"company": dict(company), "facts": grouped}
