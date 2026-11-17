"""Advanced job filters: employment type, posted date and any/all skill matching."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from careerpilot.cli import main
from careerpilot.normalize import normalize_job
from careerpilot.store import ensure_company, search_jobs, store_job


@pytest.fixture()
def jobs(db, make_job):
    """Three stored jobs with controlled employment type and publish dates."""
    created = {}

    def add(key, **overrides):
        payload = {
            "official_url": f"https://93.184.216.34/jobs/{key}",
            "application_url": f"https://93.184.216.34/jobs/{key}",
            "location": "Indore, India",
        }
        payload.update(overrides)
        job = normalize_job(make_job(**payload))
        job.company_id = ensure_company(db, job.company_name)
        created[key] = store_job(db, job)["job_id"]
        return created[key]

    today = date.today()
    add("soc", title="SOC Analyst L1", employment_type="Full-time",
        published_date=today.isoformat(), description="Python Linux Splunk fresher role.")
    add("vapt", title="VAPT Engineer", employment_type="Internship",
        published_date=(today - timedelta(days=45)).isoformat(),
        description="Web application testing internship. Burp Suite.")
    add("net", title="Network Engineer", employment_type="Contract",
        published_date=(today - timedelta(days=200)).isoformat(),
        description="Routing and switching.")
    return created


def _add_requirements(db, job_id: str, skills: list[str]) -> None:
    for skill in skills:
        db.execute("INSERT INTO job_requirement(job_id, kind, skill) VALUES (?,?,?)",
                   (job_id, "mandatory", skill))


class TestEmploymentType:
    def test_partial_match_is_case_insensitive(self, db, jobs):
        rows = search_jobs(db, employment_type="full")
        assert [row["title"] for row in rows] == ["SOC Analyst L1"]

    def test_internship_filter(self, db, jobs):
        rows = search_jobs(db, employment_type="intern")
        assert [row["title"] for row in rows] == ["VAPT Engineer"]

    def test_absent_filter_returns_all(self, db, jobs):
        assert len(search_jobs(db)) == 3


class TestPostedSince:
    def test_recent_window_excludes_old_postings(self, db, jobs):
        since = (date.today() - timedelta(days=30)).isoformat()
        rows = search_jobs(db, posted_since=since)
        assert [row["title"] for row in rows] == ["SOC Analyst L1"]

    def test_wide_window_includes_middle_posting(self, db, jobs):
        since = (date.today() - timedelta(days=60)).isoformat()
        titles = {row["title"] for row in search_jobs(db, posted_since=since)}
        assert titles == {"SOC Analyst L1", "VAPT Engineer"}

    def test_jobs_without_a_date_are_excluded(self, db, make_job):
        job = normalize_job(make_job(official_url="https://93.184.216.34/jobs/nodate",
                                     application_url="https://93.184.216.34/jobs/nodate",
                                     location="Indore, India", published_date=None))
        job.company_id = ensure_company(db, job.company_name)
        store_job(db, job)
        rows = search_jobs(db, posted_since="2000-01-01")
        assert rows == []


class TestSkillMatching:
    def test_any_mode_matches_one_skill(self, db, jobs):
        _add_requirements(db, jobs["soc"], ["Python", "Linux", "Splunk"])
        _add_requirements(db, jobs["vapt"], ["Burp Suite", "OWASP"])
        rows = search_jobs(db, skills=["Python", "Burp Suite"], skill_mode="any")
        assert {row["title"] for row in rows} == {"SOC Analyst L1", "VAPT Engineer"}

    def test_all_mode_requires_every_skill(self, db, jobs):
        _add_requirements(db, jobs["soc"], ["Python", "Linux", "Splunk"])
        _add_requirements(db, jobs["vapt"], ["Python", "Burp Suite"])
        rows = search_jobs(db, skills=["Python", "Linux"], skill_mode="all")
        assert [row["title"] for row in rows] == ["SOC Analyst L1"]

    def test_single_skill_argument_still_works(self, db, jobs):
        _add_requirements(db, jobs["soc"], ["Splunk"])
        rows = search_jobs(db, skill="splunk")
        assert [row["title"] for row in rows] == ["SOC Analyst L1"]

    def test_invalid_mode_is_rejected(self, db, jobs):
        with pytest.raises(ValueError, match="skill_mode"):
            search_jobs(db, skills=["Python"], skill_mode="some")


class TestCombinedFilters:
    def test_employment_type_and_freshness_together(self, db, jobs):
        since = (date.today() - timedelta(days=60)).isoformat()
        rows = search_jobs(db, employment_type="intern", posted_since=since)
        assert [row["title"] for row in rows] == ["VAPT Engineer"]


class TestFiltersCli:
    def test_list_parses_advanced_flags(self, db, jobs, capsys):
        _add_requirements(db, jobs["soc"], ["Python", "Linux"])
        _add_requirements(db, jobs["vapt"], ["Burp Suite"])
        code = main(["jobs", "list", "--employment-type", "full", "--posted-within-days", "30",
                     "--skill", "python", "--skill", "linux", "--skill-mode", "all", "--json"])
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert [job["title"] for job in payload["jobs"]] == ["SOC Analyst L1"]

    def test_posted_within_days_excludes_old_jobs(self, db, jobs, capsys):
        assert main(["jobs", "list", "--posted-within-days", "30", "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert [job["title"] for job in payload["jobs"]] == ["SOC Analyst L1"]

    def test_invalid_mode_is_an_argparse_error(self):
        with pytest.raises(SystemExit):
            main(["jobs", "list", "--skill-mode", "some"])
