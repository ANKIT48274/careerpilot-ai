"""Duplicate detection: canonical keys, URLs, and fuzzy identity."""
from __future__ import annotations

from careerpilot.dedupe import find_duplicate
from careerpilot.normalize import normalize_job
from careerpilot.store import store_job


def _stored(db, job):
    return store_job(db, normalize_job(job))


class TestDuplicates:
    def test_exact_key(self, db, make_job):
        outcome = _stored(db, make_job())
        candidate = normalize_job(make_job())
        result = find_duplicate(db, candidate)
        assert result.duplicate and result.reason == "canonical_key"
        assert result.existing_id == outcome["job_id"]

    def test_canonical_url_ignores_tracking(self, db, make_job):
        outcome = _stored(db, make_job(
            source_url="https://boards.greenhouse.io/acme/jobs/1?utm_source=x",
            official_url="https://boards.greenhouse.io/acme/jobs/1?utm_source=x",
        ))
        candidate = normalize_job(make_job(
            source_url="https://boards.greenhouse.io/acme/jobs/1",
            official_url="https://boards.greenhouse.io/acme/jobs/1",
            title="Security Analyst II",
        ))
        result = find_duplicate(db, candidate)
        assert result.duplicate
        assert result.reason in {"canonical_key", "canonical_url"}
        assert result.existing_id == outcome["job_id"]

    def test_same_company_title_location(self, db, make_job):
        outcome = _stored(db, make_job())
        candidate = normalize_job(make_job(
            source_url="https://jobs.example.com/other/9",
            official_url="https://jobs.example.com/other/9",
            description="A completely different description with no shared tokens.",
        ))
        result = find_duplicate(db, candidate)
        assert result.duplicate and result.reason == "company_title_location"
        assert result.existing_id == outcome["job_id"]

    def test_similar_description_under_different_title(self, db, make_job):
        base = (
            "We need a security analyst with Python and Linux experience to monitor alerts, "
            "investigate incidents, write reports, and support the security team across offices."
        )
        outcome = _stored(db, make_job(description=base))
        candidate = normalize_job(make_job(
            title="Security Operations Analyst",
            location="Pune, India",
            source_url="https://jobs.example.com/other/9",
            official_url="https://jobs.example.com/other/9",
            description=base + " Today.",
        ))
        result = find_duplicate(db, candidate)
        assert result.duplicate
        assert result.reason.startswith("description_similarity")
        assert result.existing_id == outcome["job_id"]

    def test_different_company_is_not_a_duplicate(self, db, make_job):
        _stored(db, make_job())
        candidate = normalize_job(make_job(
            company_name="Other Corp",
            source_url="https://jobs.example.com/other/9",
            official_url="https://jobs.example.com/other/9",
        ))
        assert find_duplicate(db, candidate).duplicate is False

    def test_two_alert_jobs_without_description_at_one_company_stay_distinct(self, db, make_job):
        # Alert imports carry no description, so an empty fingerprint must not
        # make the second posting look like the first one (real Indeed alerts
        # list several roles from the same employer).
        _stored(db, make_job(
            company_name="Acme Corp",
            title="SOC Analyst",
            location="Pune, Maharashtra",
            description="",
        ))
        second = normalize_job(make_job(
            company_name="Acme Corp",
            title="VAPT Intern",
            location="Noida, Uttar Pradesh",
            source_url="https://in.indeed.com/rc/clk/dl?jk=second",
            official_url="https://in.indeed.com/rc/clk/dl?jk=second",
            description="",
        ))
        assert find_duplicate(db, second).duplicate is False

    def test_two_indeed_alert_links_are_separate_jobs(self, db, make_job):
        first = _stored(db, make_job(
            source_url="https://in.indeed.com/rc/clk/dl?jk=first&from=ja&qd=one",
            official_url="https://in.indeed.com/rc/clk/dl?jk=first&from=ja&qd=one",
            company_name="Alpha Ltd",
            title="Security Engineer",
            location="Pune, Maharashtra",
            description="",
        ))
        second = _stored(db, make_job(
            source_url="https://in.indeed.com/rc/clk/dl?jk=second&from=ja&qd=two",
            official_url="https://in.indeed.com/rc/clk/dl?jk=second&from=ja&qd=two",
            company_name="Beta Ltd",
            title="Penetration Tester",
            location="Bhopal, Madhya Pradesh",
            description="",
        ))
        assert first["action"] == "new"
        assert second["action"] == "new"
        assert first["job_id"] != second["job_id"]
