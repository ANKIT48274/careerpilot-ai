"""LinkedIn job discovery through the public guest search pages.

LinkedIn serves a login-free HTML fragment for job search, and the public job
detail page carries the full description. No account, cookie, token or CAPTCHA
bypass is involved: only what a signed-out visitor can see.

Discovery only. Applying stays with the published employer email or the link in
the daily WhatsApp message; nothing is submitted from here.
"""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import quote

from bs4 import BeautifulSoup

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text
from .base import BaseConnector, FetchError, title_matches

SEARCH_URL = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
              "?keywords={keywords}&location={location}&start={start}")
CARD_LINK = "a.base-card__full-link"
JOB_ID = re.compile(r"(?:/jobs/view/|[-/])(\d{6,})")


def clean_job_url(href: str) -> str:
    """Strip the tracking query so the stored link is short and stable."""
    base = (href or "").split("?")[0]
    return base.replace("http://", "https://")


def job_id(href: str) -> str | None:
    match = JOB_ID.search(href or "")
    return match.group(1) if match else None


def parse_cards(markup: str, *, keywords: str = "") -> list[dict[str, Any]]:
    """Parse one guest search page into plain dicts (no network)."""
    soup = BeautifulSoup(markup or "", "lxml")
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for li in soup.select("li"):
        link = li.select_one(CARD_LINK)
        title_el = li.select_one(".base-search-card__title")
        if link is None or title_el is None:
            continue
        url = clean_job_url(link.get("href") or "")
        ref = job_id(url)
        title = sanitize_text(title_el.get_text(" ", strip=True), 300)
        company_el = li.select_one(".base-search-card__subtitle")
        location_el = li.select_one(".job-search-card__location")
        time_el = li.select_one("time")
        key = ref or url
        if not (url and title) or key in seen:
            continue
        seen.add(key)
        cards.append({
            "source_url": url,
            "source_job_ref": ref,
            "title": title,
            "company_name": sanitize_text(
                (company_el.get_text(" ", strip=True) if company_el else ""), 200),
            "location": sanitize_text(
                (location_el.get_text(" ", strip=True) if location_el else ""), 200),
            "published_date": (time_el.get("datetime") if time_el else None),
            "keywords": keywords,
        })
    return cards


def parse_detail(markup: str) -> dict[str, Any]:
    """Description, company site and apply link from one public detail page."""
    soup = BeautifulSoup(markup or "", "lxml")
    desc_el = (soup.select_one("div.show-more-less-html__markup")
               or soup.select_one("div.description__text")
               or soup.select_one("section.description"))
    description = html_to_text(desc_el.get_text("\n", strip=True), 40000) if desc_el else ""
    company_link = soup.select_one("a.topcard__org-name-link")
    apply_el = soup.select_one("code#applyUrl")
    title_el = soup.select_one("h2.top-card-layout__title, h1")
    return {
        "description": description,
        "company_url": (company_link.get("href") or "").split("?")[0] if company_link else "",
        "apply_url": (apply_el.get_text(strip=True) if apply_el else ""),
        "title": sanitize_text(title_el.get_text(" ", strip=True), 300) if title_el else "",
    }


class LinkedInGuestConnector(BaseConnector):
    kind = "linkedin_guest"

    def search_cards(self, keywords: Iterable[str], location: str, *,
                     pages: int = 1) -> list[dict[str, Any]]:
        seen: set[str] = set()
        cards: list[dict[str, Any]] = []
        for keyword in keywords:
            for page in range(max(0, pages)):
                url = SEARCH_URL.format(keywords=quote(keyword), location=quote(location),
                                        start=page * 25)
                markup = self._get(url)
                for card in parse_cards(markup, keywords=keyword):
                    key = card.get("source_job_ref") or card["source_url"]
                    if key in seen:
                        continue
                    seen.add(key)
                    cards.append(card)
        return cards

    def detail(self, url: str) -> dict[str, Any]:
        return parse_detail(self._get(url))

    def _get(self, url: str) -> str:
        """GET with a browser user agent; guest pages need one to render."""
        text = self.client.get_text(url)
        if not text.strip():
            raise FetchError(f"empty response from {url}")
        return text

    def fetch(self, company, *, limit: int = 50, roles: Iterable[str] = (),
              exclude_tokens: Iterable[str] = ()) -> list[DiscoveredJob]:
        """Board-shaped entry point, used when a search is configured as a company."""
        keywords = [company.get("ats_token") or company.get("name") or ""]
        location = company.get("location") or "India"
        jobs: list[DiscoveredJob] = []
        for card in self.search_cards([k for k in keywords if k], location):
            if not title_matches(card["title"], roles or keywords, exclude_tokens):
                continue
            jobs.append(DiscoveredJob(
                source_platform="linkedin",
                source_url=card["source_url"],
                company_name=card["company_name"] or "LinkedIn employer",
                title=card["title"],
                location=card["location"],
                published_date=card["published_date"],
                official_url=card["source_url"],
                application_url=card["source_url"],
                source_job_ref=card["source_job_ref"],
            ))
        return jobs[:limit]
