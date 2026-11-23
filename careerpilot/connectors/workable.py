"""Workable public job search connector.

Endpoint (public, no auth, the same one the jobs.workable.com site uses):

    https://jobs.workable.com/api/v1/jobs?query=<keyword>&location=India

Workable boards publish the application form itself, so every job found here
carries an ``application_url`` that :mod:`careerpilot.ats_browser` can fill
without an account. The search is keyword based, so no company token is needed.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from .base import BaseConnector, ConnectorHealth, FetchError, title_matches

BASE = "https://jobs.workable.com/api/v1/jobs"


def _location_text(job: dict[str, Any]) -> str:
    location = job.get("location") or {}
    parts = [location.get("city"), location.get("subregion"), location.get("countryName")]
    text = ", ".join(str(part) for part in parts if part)
    workplace = (job.get("workplace") or "").strip()
    if workplace and workplace.lower() not in {"on_site", "onsite"}:
        text = f"{text} ({workplace.replace('_', ' ')})" if text else workplace.replace("_", " ")
    return text


def job_to_discovered(job: dict[str, Any]) -> DiscoveredJob:
    description = " ".join(
        part for part in (job.get("description"), job.get("requirementsSection"))
        if isinstance(part, str) and part.strip())
    if "<" in description:
        description = html_to_text(description, 20000)
    company = job.get("company") or {}
    url = job.get("url") or ""
    return DiscoveredJob(
        source_platform="workable",
        source_url=url,
        official_url=url,
        application_url=url,
        company_name=sanitize_text(company.get("title") or "", 200),
        company_domain=None,
        title=sanitize_text(job.get("title") or "", 300),
        description=sanitize_text(description, 20000),
        location=sanitize_text(_location_text(job), 240),
        department=sanitize_text(job.get("department") or "", 200),
        employment_type=sanitize_text(job.get("employmentType") or "", 80),
        published_date=str(job.get("created") or "")[:10] or None,
        work_mode="remote" if (job.get("workplace") or "") == "remote" else None,
    )


class WorkableConnector(BaseConnector):
    kind = "workable"
    requires_company_token = False

    PAGE_SIZE = 20          # the API rejects anything larger
    MAX_PAGES = 3

    def search(self, keyword: str, location: str = "India",
               limit: int = 50) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        token: str | None = None
        for _ in range(self.MAX_PAGES):
            params = {"query": keyword, "location": location,
                      "limit": min(self.PAGE_SIZE, max(1, limit - len(jobs)))}
            if token:
                params["pageToken"] = token
            payload = self.get_json(f"{BASE}?{urlencode(params)}")
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                raise FetchError("unexpected Workable payload")
            jobs.extend(payload["jobs"])
            token = payload.get("nextPageToken") or None
            if not token or len(jobs) >= limit:
                break
        return jobs[:limit]

    def fetch(self, company: dict[str, Any], *, limit: int = 200,
              roles: list[str] | None = None,
              exclude_tokens: list[str] | None = None) -> list[DiscoveredJob]:
        keywords = [str(role) for role in (roles or []) if str(role).strip()]
        if not keywords:
            raise FetchError("no search keywords for the Workable connector")
        location = str(company.get("location") or "India")
        seen: set[str] = set()
        out: list[DiscoveredJob] = []
        for keyword in keywords:
            for job in self.search(keyword, location=location, limit=limit):
                title = str(job.get("title") or "")
                url = str(job.get("url") or "")
                if not url or url in seen:
                    continue
                if not title_matches(title, keywords, exclude_tokens or []):
                    continue
                seen.add(url)
                out.append(job_to_discovered(job))
                if len(out) >= limit:
                    return out
        return out

    def test(self, company: dict[str, Any]) -> ConnectorHealth:
        try:
            jobs = self.search("penetration tester", location="India", limit=2)
            return ConnectorHealth(True, f"search reachable ({len(jobs)} sample jobs)",
                                   jobs_seen=len(jobs), endpoint=BASE)
        except Exception as exc:  # noqa: BLE001
            return ConnectorHealth(False, f"search failed: {exc}")
