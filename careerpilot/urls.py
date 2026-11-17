"""URL validation and SSRF protection.

Company websites, job pages and imported job descriptions are UNTRUSTED data.
Every outbound fetch goes through validate_public_url(), and redirects are
followed manually so each hop is validated.
"""
from __future__ import annotations

import ipaddress
import socket
import urllib.parse
from dataclasses import dataclass


class UnsafeURLError(ValueError):
    """Raised when a URL fails validation."""


ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {None, 80, 443}
# Social/CDN link shorteners are not needed for fetching.
BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "metadata.google.internal",
    "169.254.169.254",
}


@dataclass(frozen=True)
class ValidatedURL:
    url: str
    host: str
    scheme: str


def _is_public_ip(ip: ipaddress._BaseAddress) -> bool:
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or getattr(ip, "is_site_local", False)
    )


def validate_public_url(url: str, *, allow_private_networks: bool = False) -> ValidatedURL:
    """Validate a URL for outbound fetching. Raises UnsafeURLError."""
    if not isinstance(url, str) or not url.strip():
        raise UnsafeURLError("empty URL")
    url = url.strip()
    if len(url) > 2048:
        raise UnsafeURLError("URL too long")

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError(f"scheme not allowed: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise UnsafeURLError("credentials in URL are not allowed")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeURLError("missing host")
    if host in BLOCKED_HOSTS:
        raise UnsafeURLError("host is blocked")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeURLError("invalid port") from exc
    if port not in ALLOWED_PORTS:
        raise UnsafeURLError(f"port not allowed: {port}")

    if allow_private_networks:
        return ValidatedURL(url=url, host=host, scheme=parsed.scheme.lower())

    # Literal IP?
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        if not _is_public_ip(literal_ip):
            raise UnsafeURLError("private or reserved IP address")
    else:
        if host.endswith(".local") or host.endswith(".internal") or host.endswith(".home.arpa"):
            raise UnsafeURLError("internal hostname")
        try:
            infos = socket.getaddrinfo(host, port or 443, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise UnsafeURLError(f"cannot resolve host: {host}") from exc
        if not infos:
            raise UnsafeURLError("host did not resolve")
        for info in infos:
            addr = info[4][0]
            try:
                ip = ipaddress.ip_address(addr)
            except ValueError:
                raise UnsafeURLError("invalid resolved address")
            if not _is_public_ip(ip):
                raise UnsafeURLError(f"host resolves to non-public address: {addr}")
    return ValidatedURL(url=url, host=host, scheme=parsed.scheme.lower())


def canonicalize_url(url: str) -> str:
    """Canonical form used for duplicate detection (no network access)."""
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port
    if port in (80, 443, None):
        netloc = host
    else:
        netloc = f"{host}:{port}"
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    # Drop tracking params, keep meaningful ones (gh_jid, id, jobId).
    # ``jk``/``vjk`` are Indeed posting ids: every alert redirect shares the
    # path ``/rc/clk/dl``, so without them all postings collapse into one job.
    keep = {"gh_jid", "id", "jobid", "job_id", "ashby_jid", "lever-source", "jk", "vjk"}
    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    kept = sorted((k, v) for k, v in pairs if k.lower() in keep)
    query = urllib.parse.urlencode(kept)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def is_safe_import_url(url: str) -> bool:
    try:
        validate_public_url(url)
        return True
    except UnsafeURLError:
        return False
