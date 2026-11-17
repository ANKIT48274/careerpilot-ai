"""Ashby public job board connector.

Endpoint (public, no auth):
  https://api.ashbyhq.com/posting-api/job-board/{token}
"""
from __future__ import annotations

from typing import Any

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from .base import BaseConnector, ConnectorHealth, FetchError, title_matches

BASE = "https://api.ashbyhq.com/posting-api/job-board"


class AshbyConnector(BaseConnector):
    kind = "ashby"
    requires_company_token = True

    def _jobs(self, token: str) -> list[dict[str, Any]]:
        data = self.get_json(f"{BASE}/{token}")
        if not isinstance(data, dict):
            raise FetchError("unexpected Ashby payload")
        return data.get("jobs", []) or []

    def fetch(self, company: dict[str, Any], *, limit: int = 200,
              roles: list[str] | None = None, exclude_tokens: list[str] | None = None) -> list[DiscoveredJob]:
        token = (company.get("ats_token") or "").strip()
        if not token:
            raise FetchError("company has no Ashby board token")
        exclude_tokens = exclude_tokens or []
        listings = self._jobs(token)
        selected = [
            item for item in listings
            if not roles or title_matches(item.get("title", ""), roles, exclude_tokens)
        ][: max(1, limit)]

        jobs: list[DiscoveredJob] = []
        for item in selected:
            location = item.get("location") or ""
            if not location and isinstance(item.get("address"), dict):
                address = item["address"]
                location = ", ".join(
                    str(address.get(k)) for k in ("postalAddress", "addressLocality", "addressRegion", "addressCountry")
                    if address.get(k)
                )
            description = item.get("descriptionPlain") or html_to_text(item.get("descriptionHtml", ""), 20000)
            compensation = item.get("compensation") or {}
            salary_text = ""
            if isinstance(compensation, dict):
                summary = compensation.get("compensationTierSummary") or compensation.get("scrapeableCompensationSalarySummary")
                if isinstance(summary, str):
                    salary_text = summary
            jobs.append(
                DiscoveredJob(
                    source_platform=self.kind,
                    source_url=item.get("jobUrl") or "",
                    official_url=item.get("jobUrl"),
                    application_url=item.get("applyUrl") or item.get("jobUrl"),
                    company_name=company.get("name") or token,
                    company_domain=company.get("domain"),
                    title=sanitize_text(item.get("title", ""), 300),
                    description=sanitize_text(description, 20000),
                    location=sanitize_text(location, 240),
                    department=sanitize_text(item.get("department") or item.get("team") or "", 200),
                    employment_type=sanitize_text(item.get("employmentType") or "", 80),
                    published_date=item.get("publishedAt"),
                    source_job_ref=str(item.get("id")) if item.get("id") else None,
                    work_mode="remote" if item.get("isRemote") else None,
                    salary_text=salary_text,
                    extra={"board": token, "team": item.get("team")},
                )
            )
        return jobs

    def test(self, company: dict[str, Any]) -> ConnectorHealth:
        token = (company.get("ats_token") or "").strip()
        if not token:
            return ConnectorHealth(False, "no board token")
        try:
            listings = self._jobs(token)
            return ConnectorHealth(
                True,
                f"Ashby board '{token}' reachable, {len(listings)} posting(s)",
                jobs_seen=len(listings),
                endpoint=f"{BASE}/{token}",
            )
        except Exception as exc:  # noqa: BLE001
            return ConnectorHealth(False, f"Ashby '{token}' failed: {exc}")
