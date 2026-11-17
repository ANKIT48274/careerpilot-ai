"""Candidate-supplied job link import (manual, permission-based)."""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from ..urls import UnsafeURLError, validate_public_url
from .base import BaseConnector, FetchError
from .careers import extract_jsonld_jobpostings, jobposting_to_discovered


class RestrictedPlatformError(ValueError):
    """Raised for platforms whose terms prohibit automated access."""


RESTRICTED_HOSTS: dict[str, tuple[str, str]] = {
    "linkedin.com": ("LinkedIn", "Paste the job URL into the dashboard after copying it, or use LinkedIn job-alert emails. Automated LinkedIn access is not used."),
    "naukri.com": ("Naukri", "Subscribe to a Naukri job alert and add the alert email/feed, or paste the job details manually."),
    "indeed.com": ("Indeed", "Use Indeed alert emails or import the job manually. Automated Indeed access is not used."),
    "foundit.in": ("Foundit", "Use job-alert emails or manual import."),
    "instahyre.com": ("Instahyre", "Use manual import with the job details."),
    "cutshort.io": ("Cutshort", "Use manual import with the job details."),
    "wellfound.com": ("Wellfound", "Use manual import with the job details."),
}


def detect_restricted_platform(url: str) -> tuple[str, str] | None:
    host = (urlsplit(url).hostname or "").lower()
    for domain, info in RESTRICTED_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return info
    return None


def _meta(soup: BeautifulSoup, prop: str) -> str | None:
    node = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    if node and node.get("content"):
        return sanitize_text(node["content"], 2000)
    return None


class ManualImportConnector(BaseConnector):
    kind = "manual"

    def import_url(self, url: str) -> list[DiscoveredJob]:
        restricted = detect_restricted_platform(url)
        if restricted:
            name, guidance = restricted
            raise RestrictedPlatformError(f"{name} cannot be automated. {guidance}")
        try:
            validate_public_url(url)
        except UnsafeURLError as exc:
            raise FetchError(f"unsafe URL: {exc}") from exc
        markup = self.get_text(url)
        soup = BeautifulSoup(markup, "lxml")
        postings = extract_jsonld_jobpostings(markup)
        if postings:
            return [
                jobposting_to_discovered(
                    posting,
                    company_name=_meta(soup, "og:site_name") or urlsplit(url).hostname or "",
                    company_domain=urlsplit(url).hostname,
                    page_url=url,
                    platform=self.kind,
                )
                for posting in postings
            ]

        title = _meta(soup, "og:title") or (soup.title.string if soup.title and soup.title.string else "")
        description = _meta(soup, "og:description") or ""
        body = html_to_text(markup, 12000)
        company = _meta(soup, "og:site_name") or (urlsplit(url).hostname or "").replace("www.", "")
        return [DiscoveredJob(
            source_platform=self.kind,
            source_url=url,
            official_url=url,
            application_url=url,
            company_name=sanitize_text(company, 200),
            company_domain=urlsplit(url).hostname,
            title=sanitize_text(title or "Imported job", 300),
            description=sanitize_text(description or body[:8000], 20000),
            extra={"source": "manual_url", "verified": bool(description)},
        )]

    def import_payload(self, payload: dict[str, Any]) -> DiscoveredJob:
        """Import a structured job supplied by the candidate (JSON)."""
        required = ("company_name", "title")
        missing = [k for k in required if not payload.get(k)]
        if missing:
            raise ValueError(f"missing required fields: {', '.join(missing)}")
        return DiscoveredJob(
            source_platform="manual",
            source_url=payload.get("official_url") or payload.get("source_url") or "",
            official_url=payload.get("official_url"),
            application_url=payload.get("application_url") or payload.get("official_url"),
            company_name=sanitize_text(payload["company_name"], 200),
            company_domain=payload.get("company_domain"),
            title=sanitize_text(payload["title"], 300),
            description=sanitize_text(payload.get("description", ""), 20000),
            location=sanitize_text(payload.get("location", ""), 240),
            department=sanitize_text(payload.get("department", ""), 200),
            employment_type=sanitize_text(payload.get("employment_type", ""), 80),
            published_date=payload.get("published_date"),
            salary_text=payload.get("salary_text", ""),
            work_mode=payload.get("work_mode"),
            extra={"source": "manual_json"},
        )

    def import_file(self, path: str) -> list[DiscoveredJob]:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data = data.get("jobs", [data])
        return [self.import_payload(item) for item in data]
