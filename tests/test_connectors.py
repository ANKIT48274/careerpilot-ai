"""Connector parsing with mocked HTTP transports (no live network)."""
from __future__ import annotations

import httpx
import pytest

from careerpilot.connectors import (
    AshbyConnector,
    CareersPageConnector,
    GreenhouseConnector,
    LeverConnector,
    ManualImportConnector,
    RestrictedPlatformError,
    detect_restricted_platform,
)
from careerpilot.connectors.base import PublicHTTPClient, title_matches
from careerpilot.urls import ValidatedURL


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(
        "careerpilot.connectors.base.validate_public_url",
        lambda url, **kwargs: ValidatedURL(url=url, host="example.com", scheme="https"),
    )
    return PublicHTTPClient(transport=httpx.MockTransport(lambda request: httpx.Response(404)))


def _connector(cls, handler, monkeypatch):
    monkeypatch.setattr(
        "careerpilot.connectors.base.validate_public_url",
        lambda url, **kwargs: ValidatedURL(url=url, host="example.com", scheme="https"),
    )
    transport = httpx.MockTransport(handler)
    return cls(client=PublicHTTPClient(transport=transport))


class TestGreenhouse:
    def test_fetch_list_and_detail(self, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/jobs"):
                return httpx.Response(200, json={"jobs": [
                    {"id": 1, "title": "Security Analyst", "absolute_url": "https://x.test/1",
                     "location": {"name": "Bengaluru, India"}},
                    {"id": 2, "title": "Sales Director", "absolute_url": "https://x.test/2"},
                ]})
            return httpx.Response(200, json={
                "id": 1, "title": "Security Analyst", "content": "<p>Python and Linux</p>",
                "absolute_url": "https://x.test/1", "location": {"name": "Bengaluru, India"},
                "metadata": [{"name": "Salary", "value": "6-9 LPA"}],
            })

        connector = _connector(GreenhouseConnector, handler, monkeypatch)
        company = {"name": "Acme", "ats_token": "acme", "domain": "acme.test"}
        jobs = connector.fetch(company, roles=["Security Analyst"], exclude_tokens=["director"])
        assert len(jobs) == 1
        assert jobs[0].title == "Security Analyst"
        assert "Python" in jobs[0].description
        assert jobs[0].salary_text == "6-9 LPA"


class TestLever:
    def test_fetch(self, monkeypatch):
        payload = [{
            "id": "abc", "text": "SOC Analyst L1", "hostedUrl": "https://jobs.lever.co/x/abc",
            "applyUrl": "https://jobs.lever.co/x/abc/apply",
            "categories": {"location": "Pune, India", "team": "Security", "commitment": "Full-time"},
            "descriptionPlain": "Monitor SIEM alerts.",
            "lists": [], "createdAt": 1700000000000,
        }]

        connector = _connector(LeverConnector, lambda request: httpx.Response(200, json=payload), monkeypatch)
        jobs = connector.fetch({"name": "Acme", "ats_token": "acme"})
        assert jobs[0].title == "SOC Analyst L1"
        assert jobs[0].location == "Pune, India"
        assert jobs[0].published_date == "2023-11-14"


class TestAshby:
    def test_fetch(self, monkeypatch):
        payload = {"jobs": [{
            "id": "j1", "title": "AI Security Engineer", "location": "Remote",
            "jobUrl": "https://jobs.ashbyhq.com/acme/j1", "applyUrl": "https://jobs.ashbyhq.com/acme/j1/apply",
            "descriptionPlain": "Secure LLM systems.", "isRemote": True,
            "department": "Security", "publishedAt": "2026-11-01",
        }]}

        connector = _connector(AshbyConnector, lambda request: httpx.Response(200, json=payload), monkeypatch)
        jobs = connector.fetch({"name": "Acme", "ats_token": "acme"})
        assert jobs[0].work_mode == "remote"
        assert jobs[0].title == "AI Security Engineer"


class TestCareersPage:
    def test_jsonld_is_parsed(self, monkeypatch):
        html = """
        <html><head><script type="application/ld+json">
        {"@context":"https://schema.org","@type":"JobPosting","title":"VAPT Engineer",
         "description":"<p>Test web apps.</p>","datePosted":"2026-11-01",
         "jobLocation":{"@type":"Place","address":{"addressLocality":"Indore","addressCountry":"India"}},
         "hiringOrganization":{"@type":"Organization","name":"Acme"},
         "url":"https://acme.test/jobs/1"}
        </script></head><body></body></html>
        """

        connector = _connector(CareersPageConnector, lambda request: httpx.Response(200, text=html), monkeypatch)
        jobs = connector.fetch({"name": "Acme", "careers_url": "https://acme.test/careers"})
        assert len(jobs) == 1
        assert jobs[0].title == "VAPT Engineer"
        assert "Indore" in jobs[0].location

    def test_javascript_only_page_returns_nothing(self, monkeypatch):
        connector = _connector(
            CareersPageConnector,
            lambda request: httpx.Response(200, text="<html><body><div id='app'></div></body></html>"),
            monkeypatch,
        )
        assert connector.fetch({"name": "Acme", "careers_url": "https://acme.test/careers"}) == []


class TestManualImport:
    def test_restricted_platform_is_refused(self):
        assert detect_restricted_platform("https://www.linkedin.com/jobs/view/123") is not None
        connector = ManualImportConnector(client=object())
        with pytest.raises(RestrictedPlatformError):
            connector.import_url("https://www.linkedin.com/jobs/view/123")

    def test_structured_payload(self):
        connector = ManualImportConnector(client=object())
        job = connector.import_payload({
            "company_name": "Acme", "title": "Penetration Tester",
            "description": "Web app testing", "location": "Remote",
        })
        assert job.title == "Penetration Tester"
        assert job.source_platform == "manual"

    def test_payload_requires_core_fields(self):
        connector = ManualImportConnector(client=object())
        with pytest.raises(ValueError):
            connector.import_payload({"title": "Analyst"})


class TestTitleGate:
    ROLES = ["VAPT Engineer", "Penetration Tester", "Network Security Engineer",
             "AI Security Engineer", "AI Red Team Engineer", "Network Engineer",
             "SOC Analyst L1", "Security Analyst", "IT Infrastructure Engineer"]
    EXCLUDE = ["director", "manager", "sales", "marketing", "soc engineer", "staff"]

    @pytest.mark.parametrize("title", [
        "Security Analyst", "SOC Analyst L1", "Network Security Engineer",
        "Penetration Tester", "AI Red Team Operator", "IT Infrastructure Engineer",
        "Vulnerability Management Engineer",
    ])
    def test_relevant_titles_pass(self, title):
        assert title_matches(title, self.ROLES, self.EXCLUDE)

    @pytest.mark.parametrize("title", [
        "Field Marketing Associate", "Account Executive", "Product Manager",
        "Senior Software Engineer", "SoC Engineer", "Sales Engineer",
        "Mechanical Engineer", "Director of Security",
    ])
    def test_irrelevant_titles_fail(self, title):
        assert not title_matches(title, self.ROLES, self.EXCLUDE)
