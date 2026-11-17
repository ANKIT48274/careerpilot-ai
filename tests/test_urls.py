"""SSRF validation and URL canonicalisation."""
from __future__ import annotations

import pytest

from careerpilot.urls import (
    UnsafeURLError,
    canonicalize_url,
    is_safe_import_url,
    validate_public_url,
)


def _fake_dns(monkeypatch, mapping: dict[str, str]):
    import socket

    def fake(host, port, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror("not found")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (mapping[host], port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


class TestSSRF:
    def test_public_https_allowed(self, monkeypatch):
        _fake_dns(monkeypatch, {"boards.greenhouse.io": "104.18.1.1"})
        result = validate_public_url("https://boards.greenhouse.io/acme/jobs/1")
        assert result.host == "boards.greenhouse.io"

    def test_private_ip_rejected(self):
        with pytest.raises(UnsafeURLError):
            validate_public_url("http://127.0.0.1/admin")

    def test_metadata_ip_rejected(self):
        with pytest.raises(UnsafeURLError):
            validate_public_url("http://169.254.169.254/latest/meta-data")

    def test_localhost_rejected(self):
        with pytest.raises(UnsafeURLError):
            validate_public_url("http://localhost:8000")

    def test_hostname_resolving_to_private_rejected(self, monkeypatch):
        _fake_dns(monkeypatch, {"evil.example.com": "10.0.0.5"})
        with pytest.raises(UnsafeURLError):
            validate_public_url("https://evil.example.com/jobs")

    def test_non_http_scheme_rejected(self):
        with pytest.raises(UnsafeURLError):
            validate_public_url("file:///etc/passwd")

    def test_credentials_in_url_rejected(self, monkeypatch):
        _fake_dns(monkeypatch, {"example.com": "93.184.216.34"})
        with pytest.raises(UnsafeURLError):
            validate_public_url("https://user:pass@example.com/jobs")

    def test_unusual_port_rejected(self):
        with pytest.raises(UnsafeURLError):
            validate_public_url("https://example.com:8443/jobs")

    def test_import_guard(self):
        assert is_safe_import_url("http://127.0.0.1/job") is False


class TestCanonicalisation:
    def test_tracking_params_removed(self):
        a = canonicalize_url("https://Example.com/jobs/1/?utm_source=x&gh_jid=42")
        b = canonicalize_url("https://example.com/jobs/1?gh_jid=42")
        assert a == b

    def test_trailing_slash_and_fragment(self):
        assert canonicalize_url("https://example.com/jobs/1/#apply") == "https://example.com/jobs/1"

    def test_different_jobs_stay_different(self):
        assert canonicalize_url("https://example.com/jobs/1") != canonicalize_url("https://example.com/jobs/2")

    def test_indeed_posting_id_is_kept(self):
        first = "https://in.indeed.com/rc/clk/dl?jk=4b68e0ef&from=ja&qd=tokenone"
        second = "https://in.indeed.com/rc/clk/dl?jk=e084b9ca&from=ja&qd=tokentwo"
        assert canonicalize_url(first) != canonicalize_url(second)
        assert "jk=4b68e0ef" in canonicalize_url(first)

    def test_indeed_tracking_outside_the_id_is_ignored(self):
        a = "https://in.indeed.com/rc/clk/dl?jk=4b68e0ef&from=ja&qd=one"
        b = "https://in.indeed.com/rc/clk/dl?jk=4b68e0ef&from=ja&qd=two"
        assert canonicalize_url(a) == canonicalize_url(b)
