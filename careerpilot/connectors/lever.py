"""Lever public postings connector.

Endpoint (public, no auth):
  https://api.lever.co/v0/postings/{token}?mode=json
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from .base import BaseConnector, ConnectorHealth, FetchError, title_matches

BASE = "https://api.lever.co/v0/postings"


class LeverConnector(BaseConnector):
    kind = "lever"
    requires_company_token = True

    def _postings(self, token: str) -> list[dict[str, Any]]:
        data = self.get_json(f"{BASE}/{token}?mode=json")
        if not isinstance(data, list):
            raise FetchError("unexpected Lever payload")
        return data

    @staticmethod
    def _published(created_ms: Any) -> str | None:
        try:
            ts = int(created_ms) / 1000
            return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
        except (TypeError, ValueError, OSError):
            return None

    def fetch(self, company: dict[str, Any], *, limit: int = 200,
              roles: list[str] | None = None, exclude_tokens: list[str] | None = None) -> list[DiscoveredJob]:
        token = (company.get("ats_token") or "").strip()
        if not token:
            raise FetchError("company has no Lever board token")
        exclude_tokens = exclude_tokens or []
        postings = self._postings(token)
        selected = [
            p for p in postings
            if not roles or title_matches(p.get("text", ""), roles, exclude_tokens)
        ][: max(1, limit)]

        jobs: list[DiscoveredJob] = []
        for posting in selected:
            categories = posting.get("categories") or {}
            lists = posting.get("lists") or []
            list_text = "\n".join(
                f"{item.get('text', '')}\n{html_to_text(item.get('content', ''), 4000)}" for item in lists
            )
            description = (posting.get("descriptionPlain") or "") + "\n" + list_text
            if not description.strip():
                description = html_to_text(posting.get("description", ""), 20000)
            jobs.append(
                DiscoveredJob(
                    source_platform=self.kind,
                    source_url=posting.get("hostedUrl") or "",
                    official_url=posting.get("hostedUrl"),
                    application_url=posting.get("applyUrl") or posting.get("hostedUrl"),
                    company_name=company.get("name") or token,
                    company_domain=company.get("domain"),
                    title=sanitize_text(posting.get("text", ""), 300),
                    description=sanitize_text(description, 20000),
                    location=sanitize_text(categories.get("location", ""), 240),
                    department=sanitize_text(categories.get("team", ""), 200),
                    employment_type=sanitize_text(categories.get("commitment", ""), 80),
                    published_date=self._published(posting.get("createdAt")),
                    updated_date=self._published(posting.get("updatedAt")),
                    source_job_ref=str(posting.get("id")) if posting.get("id") else None,
                    salary_text=posting.get("salaryRange", "") if isinstance(posting.get("salaryRange"), str) else "",
                    extra={"board": token, "workplace_type": posting.get("workplaceType")},
                )
            )
        return jobs

    def test(self, company: dict[str, Any]) -> ConnectorHealth:
        token = (company.get("ats_token") or "").strip()
        if not token:
            return ConnectorHealth(False, "no board token")
        try:
            postings = self._postings(token)
            return ConnectorHealth(
                True,
                f"Lever board '{token}' reachable, {len(postings)} posting(s)",
                jobs_seen=len(postings),
                endpoint=f"{BASE}/{token}",
            )
        except Exception as exc:  # noqa: BLE001
            return ConnectorHealth(False, f"Lever '{token}' failed: {exc}")
