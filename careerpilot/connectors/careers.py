"""Official company career page connector.

Parses schema.org JobPosting JSON-LD when websites publish it, plus a bounded
anchor-link fallback. JavaScript-only pages yield no jobs and are reported as
such rather than guessed.
"""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from .base import BaseConnector, ConnectorHealth, FetchError, title_matches

MAX_DETAIL_FETCHES = 8


def _jobpostings_from_jsonld(obj: Any, out: list[dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        types = obj.get("@type")
        if types == "JobPosting" or (isinstance(types, list) and "JobPosting" in types):
            out.append(obj)
        for value in obj.values():
            if isinstance(value, (dict, list)):
                _jobpostings_from_jsonld(value, out)
    elif isinstance(obj, list):
        for item in obj:
            _jobpostings_from_jsonld(item, out)


def extract_jsonld_jobpostings(markup: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(markup, "lxml")
    found: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        _jobpostings_from_jsonld(data, found)
    return found


def _location_text(posting: dict[str, Any]) -> str:
    loc = posting.get("jobLocation")
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    if not isinstance(loc, dict):
        return ""
    address = loc.get("address") or {}
    if isinstance(address, str):
        return address
    parts = [
        address.get("addressLocality"), address.get("addressRegion"),
        address.get("addressCountry") if isinstance(address.get("addressCountry"), str)
        else (address.get("addressCountry") or {}).get("name") if isinstance(address.get("addressCountry"), dict) else None,
    ]
    text = ", ".join(str(p) for p in parts if p)
    if not text and posting.get("jobLocationType") == "TELECOMMUTE":
        text = "Remote"
    return text


def _salary_text(posting: dict[str, Any]) -> str:
    salary = posting.get("baseSalary") or posting.get("estimatedSalary")
    if isinstance(salary, list):
        salary = salary[0] if salary else None
    if not isinstance(salary, dict):
        return ""
    value = salary.get("value") or {}
    if isinstance(value, dict):
        lo, hi = value.get("minValue"), value.get("maxValue")
        unit = value.get("unitText") or ""
        currency = salary.get("currency") or ""
        if lo or hi:
            return f"{currency} {lo or ''} - {hi or ''} {unit}".strip()
    if isinstance(value, (int, float)):
        return f"{salary.get('currency', '')} {value} {salary.get('unitText', '')}".strip()
    return ""


def jobposting_to_discovered(posting: dict[str, Any], *, company_name: str, company_domain: str | None,
                             page_url: str, platform: str = "company_careers") -> DiscoveredJob:
    org = posting.get("hiringOrganization") or {}
    org_name = org.get("name") if isinstance(org, dict) else None
    url = posting.get("url") or page_url
    description = posting.get("description") or ""
    if "<" in description:
        description = html_to_text(description, 20000)
    employment = posting.get("employmentType")
    if isinstance(employment, list):
        employment = ", ".join(str(e) for e in employment)
    return DiscoveredJob(
        source_platform=platform,
        source_url=page_url,
        official_url=url,
        application_url=url,
        company_name=sanitize_text(org_name or company_name, 200),
        company_domain=company_domain,
        title=sanitize_text(posting.get("title", ""), 300),
        description=sanitize_text(description, 20000),
        location=sanitize_text(_location_text(posting), 240),
        department=sanitize_text(posting.get("occupationalCategory") or "", 200),
        employment_type=sanitize_text(employment or "", 80),
        published_date=posting.get("datePosted"),
        work_mode="remote" if posting.get("jobLocationType") == "TELECOMMUTE" else None,
        salary_text=_salary_text(posting),
        extra={"valid_through": posting.get("validThrough"), "source": "jsonld"},
    )


class CareersPageConnector(BaseConnector):
    kind = "careers_page"

    def fetch(self, company: dict[str, Any], *, limit: int = 200,
              roles: list[str] | None = None, exclude_tokens: list[str] | None = None) -> list[DiscoveredJob]:
        careers_url = (company.get("careers_url") or company.get("website") or "").strip()
        if not careers_url:
            raise FetchError("company has no careers URL")
        markup = self.get_text(careers_url)
        postings = extract_jsonld_jobpostings(markup)
        jobs: list[DiscoveredJob] = []
        seen_urls: set[str] = set()

        for posting in postings:
            title = posting.get("title", "")
            if roles and not title_matches(title, roles, exclude_tokens or []):
                continue
            url = posting.get("url") or careers_url
            if url in seen_urls:
                continue
            seen_urls.add(url)
            jobs.append(jobposting_to_discovered(
                posting,
                company_name=company.get("name", ""),
                company_domain=company.get("domain"),
                page_url=url,
            ))
            if len(jobs) >= limit:
                return jobs

        if jobs:
            return jobs

        # Bounded anchor fallback for pages without JSON-LD.
        soup = BeautifulSoup(markup, "lxml")
        candidates: list[tuple[str, str]] = []
        for anchor in soup.find_all("a", href=True):
            text = sanitize_text(anchor.get_text(" "), 200)
            href = urljoin(careers_url, anchor["href"])
            if not text or urlsplit(href).scheme not in ("http", "https"):
                continue
            if roles and not title_matches(text, roles, exclude_tokens or []):
                continue
            if not any(key in href.lower() for key in ("job", "career", "position", "opening", "vacan")):
                continue
            if href not in {c[0] for c in candidates}:
                candidates.append((href, text))

        for href, link_text in candidates[:MAX_DETAIL_FETCHES]:
            try:
                detail_markup = self.get_text(href)
            except FetchError:
                continue
            detail_postings = extract_jsonld_jobpostings(detail_markup)
            matched = False
            for posting in detail_postings:
                if roles and not title_matches(posting.get("title", ""), roles, exclude_tokens or []):
                    continue
                jobs.append(jobposting_to_discovered(
                    posting,
                    company_name=company.get("name", ""),
                    company_domain=company.get("domain"),
                    page_url=href,
                ))
                matched = True
                break
            if not matched:
                title = _og_meta(detail_markup, "og:title") or link_text
                description = _og_meta(detail_markup, "og:description") or ""
                body_text = html_to_text(detail_markup, 12000)
                jobs.append(DiscoveredJob(
                    source_platform=self.kind,
                    source_url=href,
                    official_url=href,
                    application_url=href,
                    company_name=company.get("name", ""),
                    company_domain=company.get("domain"),
                    title=sanitize_text(title, 300),
                    description=sanitize_text(description or body_text[:6000], 20000),
                    location="",
                    extra={"source": "anchor_fallback", "verified": False},
                ))
        return jobs[:limit]

    def test(self, company: dict[str, Any]) -> ConnectorHealth:
        url = (company.get("careers_url") or company.get("website") or "").strip()
        if not url:
            return ConnectorHealth(False, "no careers URL")
        try:
            markup = self.get_text(url)
            postings = extract_jsonld_jobpostings(markup)
            return ConnectorHealth(
                True,
                f"careers page reachable ({len(markup)} bytes, {len(postings)} JSON-LD JobPosting)",
                jobs_seen=len(postings),
                endpoint=url,
            )
        except Exception as exc:  # noqa: BLE001
            return ConnectorHealth(False, f"careers page failed: {exc}")


def _og_meta(markup: str, prop: str) -> str | None:
    soup = BeautifulSoup(markup, "lxml")
    node = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    if node and node.get("content"):
        return node["content"]
    if prop == "og:title" and soup.title and soup.title.string:
        return soup.title.string
    return None
