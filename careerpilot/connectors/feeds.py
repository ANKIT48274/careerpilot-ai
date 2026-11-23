"""Permission-based ingestion of candidate-supplied job alert feeds (RSS/Atom).

The user subscribes to alerts on a platform and gives CareerPilot the private
feed URL. No login, scraping or CAPTCHA bypass is involved.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import feedparser

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from ..urls import UnsafeURLError, validate_public_url
from .base import BaseConnector, ConnectorHealth, FetchError


def _validated_feed_url(feed_url: str) -> str:
    """Validate a feed URL before any network request.

    The seeded ``feeds`` source row is a placeholder and carries no URL, so an
    empty value here is a configuration state, not a transport failure. Return
    a plain, actionable message instead of feeding it to the HTTP client, which
    would report the confusing ``blocked URL (empty URL)``.
    """
    url = (feed_url or "").strip()
    if not url:
        raise FetchError(
            "feed URL is empty: add the private alert feed URL with "
            "careerpilot sources feed add --name \"<name>\" --url <https feed URL>"
        )
    try:
        validate_public_url(url)
    except UnsafeURLError as exc:
        raise FetchError(f"invalid feed URL: {exc}") from exc
    return url


def _entry_date(entry: Any) -> str | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    try:
        return datetime(*parsed[:6], tzinfo=timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return None


def _company_from_entry(entry: Any, feed_title: str) -> str:
    source = entry.get("source") or {}
    if isinstance(source, dict) and source.get("title"):
        return sanitize_text(source["title"], 200)
    title = entry.get("title", "")
    for pattern in (r"\bat\s+(.+)$", r"\s[-–|]\s*(.+)$", r"@\s*(.+)$"):
        m = re.search(pattern, title, re.I)
        if m:
            return sanitize_text(m.group(1).strip(" .-"), 200)
    return sanitize_text(feed_title or "Unknown company", 200)


class FeedConnector(BaseConnector):
    kind = "feed"

    def fetch_feed(self, feed_url: str, feed_title: str = "", *, limit: int = 100) -> list[DiscoveredJob]:
        feed_url = _validated_feed_url(feed_url)
        text = self.get_text(feed_url)
        parsed = feedparser.parse(text)
        if parsed.bozo and not parsed.entries:
            raise FetchError(f"feed could not be parsed: {getattr(parsed, 'bozo_exception', 'unknown')}")
        jobs: list[DiscoveredJob] = []
        for entry in parsed.entries[: max(1, limit)]:
            title = sanitize_text(entry.get("title", ""), 300)
            if not title:
                continue
            content = ""
            if entry.get("content"):
                content = "\n".join(c.get("value", "") for c in entry["content"])
            description = html_to_text(content or entry.get("summary", ""), 12000)
            link = entry.get("link") or ""
            jobs.append(DiscoveredJob(
                source_platform=self.kind,
                source_url=link,
                official_url=link,
                application_url=link,
                company_name=_company_from_entry(entry, feed_title or parsed.feed.get("title", "")),
                title=title,
                description=sanitize_text(description, 20000),
                published_date=_entry_date(entry),
                source_job_ref=entry.get("id"),
                extra={"feed_url": feed_url, "feed_title": feed_title},
            ))
        return jobs

    def fetch(self, company: dict[str, Any], *, limit: int = 200, roles=None, exclude_tokens=None):
        feed_url = company.get("feed_url") or company.get("ats_token") or ""
        if not feed_url:
            raise FetchError("no feed URL")
        return self.fetch_feed(feed_url, company.get("name", ""), limit=limit)

    def test(self, company: dict[str, Any]) -> ConnectorHealth:
        feed_url = company.get("feed_url") or company.get("ats_token") or ""
        try:
            jobs = self.fetch_feed(feed_url, company.get("name", ""), limit=5)
            return ConnectorHealth(True, f"feed reachable, {len(jobs)} sample entries", jobs_seen=len(jobs), endpoint=feed_url)
        except Exception as exc:  # noqa: BLE001
            return ConnectorHealth(False, f"feed failed: {exc}")
