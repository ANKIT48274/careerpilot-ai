"""Greenhouse public job board connector.

Endpoint (public, no auth):
  https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=false
  https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{id}
"""
from __future__ import annotations

from typing import Any

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from .base import BaseConnector, ConnectorHealth, FetchError, title_matches

BASE = "https://boards-api.greenhouse.io/v1/boards"


class GreenhouseConnector(BaseConnector):
    kind = "greenhouse"
    requires_company_token = True

    def _list(self, token: str) -> list[dict[str, Any]]:
        data = self.get_json(f"{BASE}/{token}/jobs?content=false")
        if not isinstance(data, dict):
            raise FetchError("unexpected Greenhouse payload")
        return data.get("jobs", []) or []

    def _detail(self, token: str, job_id: Any) -> dict[str, Any]:
        data = self.get_json(f"{BASE}/{token}/jobs/{job_id}")
        if not isinstance(data, dict):
            raise FetchError("unexpected Greenhouse detail payload")
        return data

    def fetch(self, company: dict[str, Any], *, limit: int = 200,
              roles: list[str] | None = None, exclude_tokens: list[str] | None = None) -> list[DiscoveredJob]:
        token = (company.get("ats_token") or "").strip()
        if not token:
            raise FetchError("company has no Greenhouse board token")
        exclude_tokens = exclude_tokens or []
        listings = self._list(token)
        selected = [
            item for item in listings
            if not roles or title_matches(item.get("title", ""), roles, exclude_tokens)
        ][: max(1, limit)]

        jobs: list[DiscoveredJob] = []
        for item in selected:
            job_id = item.get("id")
            detail: dict[str, Any] = {}
            try:
                detail = self._detail(token, job_id) if job_id is not None else {}
            except FetchError:
                detail = {}
            content_html = detail.get("content") or item.get("content") or ""
            location = (
                (detail.get("location") or {}).get("name")
                or (item.get("location") or {}).get("name")
                or ", ".join(o.get("name", "") for o in (detail.get("offices") or item.get("offices") or []) if o.get("name"))
            )
            departments = detail.get("departments") or item.get("departments") or []
            department = ", ".join(d.get("name", "") for d in departments if d.get("name")) if departments else ""
            metadata = detail.get("metadata") or item.get("metadata") or []
            experience_text = ""
            salary_text = ""
            for meta in metadata:
                name = (meta.get("name") or "").lower()
                value = meta.get("value") or ""
                if isinstance(value, (list, tuple)):
                    value = ", ".join(str(v) for v in value)
                if "experience" in name:
                    experience_text = str(value)
                if any(k in name for k in ("salary", "compensation", "pay range", "ctc")):
                    salary_text = str(value)
            jobs.append(
                DiscoveredJob(
                    source_platform=self.kind,
                    source_url=detail.get("absolute_url") or item.get("absolute_url") or "",
                    official_url=detail.get("absolute_url") or item.get("absolute_url"),
                    application_url=detail.get("absolute_url") or item.get("absolute_url"),
                    company_name=company.get("name") or token,
                    company_domain=company.get("domain"),
                    title=sanitize_text(detail.get("title") or item.get("title") or "", 300),
                    description=html_to_text(content_html, 20000),
                    location=sanitize_text(location, 240),
                    department=sanitize_text(department, 200),
                    employment_type="",
                    published_date=item.get("first_published") or item.get("updated_at"),
                    updated_date=item.get("updated_at"),
                    source_job_ref=str(job_id) if job_id is not None else None,
                    salary_text=salary_text,
                    extra={"experience_text": experience_text, "board": token},
                )
            )
        return jobs

    def test(self, company: dict[str, Any]) -> ConnectorHealth:
        token = (company.get("ats_token") or "").strip()
        if not token:
            return ConnectorHealth(False, "no board token")
        try:
            listings = self._list(token)
            return ConnectorHealth(
                True,
                f"Greenhouse board '{token}' reachable, {len(listings)} listing(s)",
                jobs_seen=len(listings),
                endpoint=f"{BASE}/{token}/jobs",
            )
        except Exception as exc:  # noqa: BLE001 - health check reports the error
            return ConnectorHealth(False, f"Greenhouse '{token}' failed: {exc}")
