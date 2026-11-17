"""Shared HTTP and connector primitives.

Every outbound request is validated (SSRF guard), size-capped, and redirect
hops are checked individually. Connectors are pure fetchers: they return
DiscoveredJob records and never write to the database themselves.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import urljoin

import httpx

from ..config import get_settings
from ..models import DiscoveredJob
from ..urls import UnsafeURLError, validate_public_url


class FetchError(RuntimeError):
    pass


@dataclass
class FetchResponse:
    url: str
    status_code: int
    text: str
    headers: dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except json.JSONDecodeError as exc:
            raise FetchError(f"invalid JSON from {self.url}: {exc}") from exc


class PublicHTTPClient:
    """Small HTTP client with SSRF-safe redirect handling."""

    def __init__(
        self,
        *,
        user_agent: str | None = None,
        timeout: float | None = None,
        max_bytes: int | None = None,
        transport: httpx.BaseTransport | None = None,
        allow_private: bool = False,
        max_redirects: int = 3,
    ):
        cfg = get_settings()
        self.user_agent = user_agent or cfg.get(
            "company_research.user_agent", "CareerPilotAI/1.0 (personal job-search)"
        )
        self.timeout = timeout or float(cfg.get("company_research.request_timeout_seconds", 15))
        self.max_bytes = max_bytes or int(cfg.get("security.max_response_bytes", 30_000_000))
        self.allow_private = allow_private
        self.max_redirects = max_redirects
        self._client = httpx.Client(
            follow_redirects=False,
            timeout=httpx.Timeout(self.timeout, connect=min(8.0, self.timeout)),
            headers={"User-Agent": self.user_agent, "Accept": "*/*"},
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "PublicHTTPClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _read(self, url: str) -> FetchResponse:
        try:
            validate_public_url(url, allow_private_networks=self.allow_private)
        except UnsafeURLError as exc:
            raise FetchError(f"blocked URL ({exc})") from exc
        with self._client.stream("GET", url) as response:
            if response.is_redirect:
                location = response.headers.get("location", "")
                return FetchResponse(url=url, status_code=response.status_code, text="",
                                     headers={"location": location})
            if response.status_code >= 400:
                return FetchResponse(url=url, status_code=response.status_code, text="")
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > self.max_bytes:
                    raise FetchError(f"response exceeds {self.max_bytes} bytes")
                chunks.append(chunk)
            raw = b"".join(chunks)
            encoding = response.encoding or "utf-8"
            try:
                text = raw.decode(encoding, errors="replace")
            except LookupError:
                text = raw.decode("utf-8", errors="replace")
            return FetchResponse(url=str(response.url), status_code=response.status_code,
                                 text=text, headers=dict(response.headers))

    def get(self, url: str, *, retries: int = 1, backoff: float = 1.0) -> FetchResponse:
        current = url
        for attempt in range(retries + 1):
            try:
                for _hop in range(self.max_redirects + 1):
                    response = self._read(current)
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location", "")
                        if not location:
                            raise FetchError("redirect without location")
                        current = urljoin(current, location)
                        continue
                    return response
                raise FetchError("too many redirects")
            except (httpx.HTTPError, FetchError) as exc:
                if attempt >= retries:
                    if isinstance(exc, FetchError):
                        raise
                    raise FetchError(f"request failed: {exc}") from exc
                time.sleep(backoff * (attempt + 1))
        raise FetchError("unreachable")

    def get_json(self, url: str, *, retries: int = 1) -> Any:
        response = self.get(url, retries=retries)
        if response.status_code >= 400:
            raise FetchError(f"HTTP {response.status_code} from {url}")
        return response.json()

    def get_text(self, url: str, *, retries: int = 1) -> str:
        response = self.get(url, retries=retries)
        if response.status_code >= 400:
            raise FetchError(f"HTTP {response.status_code} from {url}")
        return response.text


@dataclass
class ConnectorHealth:
    ok: bool
    message: str
    jobs_seen: int = 0
    checked_at: str | None = None
    endpoint: str | None = None


class BaseConnector:
    kind = "base"
    requires_company_token = False

    def __init__(self, client: PublicHTTPClient | None = None):
        self.client = client or PublicHTTPClient()
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- interface --
    def fetch(self, company: dict[str, Any], *, limit: int = 200) -> list[DiscoveredJob]:
        raise NotImplementedError

    def test(self, company: dict[str, Any]) -> ConnectorHealth:
        raise NotImplementedError

    # -- helpers --
    def get_json(self, url: str) -> Any:
        return self.client.get_json(url, retries=1)

    def get_text(self, url: str) -> str:
        response = self.client.get(url, retries=1)
        if response.status_code >= 400:
            raise FetchError(f"HTTP {response.status_code} from {url}")
        return response.text


def title_matches(title: str, roles: Iterable[str], exclude_tokens: Iterable[str]) -> bool:
    """Role-title gate used to avoid downloading irrelevant detail pages.

    Matching is word-boundary based and domain-specific. A generic "Engineer"
    title is not enough, and "associate" must never match "soc".
    """
    low = " ".join((title or "").lower().split())
    if not low:
        return False
    # "SoC" (system on a chip) is not a security-operations role.
    if re.search(r"\bSoC\b", title or ""):
        return False

    def has_phrase(phrase: str) -> bool:
        phrase = " ".join(phrase.lower().split())
        return bool(phrase) and re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", low) is not None

    if any(has_phrase(tok) for tok in exclude_tokens if tok and tok.strip()):
        return False

    roles = list(roles)
    for role in roles:
        if has_phrase(role):
            return True

    role_text = " ".join(roles).lower()
    want_security = any(word in role_text for word in ("security", "vapt", "penetration", "soc", "red team", "analyst"))
    want_network = "network" in role_text
    want_infra = "infrastructure" in role_text

    security_re = (
        r"\b(cyber\s*security|cybersecurity|infosec|security|soc|appsec|devsecops|vapt|"
        r"penetration|pentest(ing|er)?|red\s*team|offensive\s*security|threat|vulnerability|"
        r"incident\s*response|malware|forensics)\b"
    )
    if want_security and re.search(security_re, low):
        return True

    engineer_re = r"\b(engineer|engineering|administrator|admin|specialist|technician|analyst|consultant|operations|ops|support)\b"
    if want_network and re.search(r"\bnetwork(s|ing)?\b", low) and re.search(engineer_re, low):
        return True
    if (
        want_infra
        and re.search(r"\binfrastructure\b", low)
        and re.search(engineer_re, low)
        and not re.search(r"\b(software|data|ml|machine|ai|product|manufacturing|supply|storage|gpu|hpc|research)\b", low)
    ):
        return True
    return False
