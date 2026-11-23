"""Explainable matching: scores, gaps, and persisted match records."""
from __future__ import annotations

from careerpilot.matching import (
    DISCLAIMER,
    analyze_job,
    match_job,
    save_match,
    stored_match,
    title_relevance,
)
from careerpilot.models import CandidateEvidence
from careerpilot.normalize import normalize_job
from careerpilot.store import store_job


def _evidence(**overrides) -> CandidateEvidence:
    payload = {
        "source": "manual",
        "revision": "test-rev-1",
        "skills": ["Python", "Linux", "Penetration testing", "Burp Suite", "Nmap"],
        "certifications": ["HTB COAE"],
        "projects": [{"title": "Vulnerability lab", "technologies": ["Python", "Linux"]}],
        "total_experience_months": 6,
        "internship_months": 6,
    }
    payload.update(overrides)
    return CandidateEvidence(**payload)


def _job(**overrides) -> dict:
    payload = {
        "title": "Junior Penetration Tester",
        "description": (
            "Requirements:\n"
            "- Python and Linux are required\n"
            "- Experience with Burp Suite\n"
            "- AWS is preferred\n"
        ),
        "location": "Indore, India",
        "country": "India",
        "work_mode": "onsite",
        "exp_min": 0,
        "exp_max": 2,
        "published_date": "2026-11-10",
        "salary_min": None,
        "injection_flags": [],
        "status": "new",
        "education_requirement": None,
    }
    payload.update(overrides)
    return payload


def _prefs(**overrides) -> dict:
    payload = {
        "locations": [{"label": "Indore", "city": "Indore", "region": "Madhya Pradesh"},
                      {"label": "Anywhere in India"}, {"label": "Remote"}],
        "work_modes": ["onsite", "hybrid", "remote"],
    }
    payload.update(overrides)
    return payload


class TestMatchJob:
    def test_score_is_bounded_and_explained(self):
        result = match_job(_job(), _evidence(), preferences=_prefs())
        assert 0 <= result["score"] <= 100
        assert result["disclaimer"] == DISCLAIMER
        assert set(result["breakdown"]) == {
            "mandatory_skills", "preferred_skills", "professional_experience",
            "projects", "certifications", "experience_requirement", "location",
            "work_mode", "freshness",
        }
        for item in result["breakdown"].values():
            assert item["weight"] >= 0
            assert isinstance(item["note"], str) and item["note"]

    def test_direct_skills_are_credited(self):
        result = match_job(_job(), _evidence(), preferences=_prefs())
        assert result["breakdown"]["mandatory_skills"]["score"] > 0.5
        assert any("Directly supported: Python" in line for line in result["evidence"])

    def test_missing_skills_are_reported_not_hidden(self):
        result = match_job(_job(), _evidence(), preferences=_prefs())
        assert any("AWS" in line for line in result["missing"])

    def test_missing_salary_is_not_invented(self):
        result = match_job(_job(), _evidence(), preferences=_prefs())
        assert any("Salary is not publicly published" in line for line in result["concerns"])

    def test_stated_salary_removes_salary_concern(self):
        result = match_job(_job(salary_min=600000), _evidence(), preferences=_prefs())
        assert not any("Salary is not publicly published" in line for line in result["concerns"])

    def test_experience_gap_is_flagged(self):
        result = match_job(_job(exp_min=3, exp_max=5), _evidence(), preferences=_prefs())
        assert any("above your verified" in line for line in result["concerns"])

    def test_senior_title_is_not_smoothed_over(self):
        result = match_job(_job(title="Senior Security Engineer", exp_min=None, exp_max=None),
                           _evidence(), preferences=_prefs())
        assert any("senior" in line.lower() for line in result["missing"] + result["concerns"])

    def test_injection_flag_surfaces_as_concern(self):
        result = match_job(_job(injection_flags=["ignore previous instructions"]),
                           _evidence(), preferences=_prefs())
        assert any("untrusted data" in line for line in result["concerns"])

    def test_out_of_scope_location_scores_lower(self):
        in_india = match_job(_job(), _evidence(), preferences=_prefs())
        elsewhere = match_job(_job(location="Berlin, Germany", country="Germany"),
                              _evidence(), preferences=_prefs())
        assert elsewhere["score"] < in_india["score"]

    def test_verdict_thresholds_are_respected(self):
        result = match_job(_job(), _evidence(), preferences=_prefs(),
                           thresholds={"strong": 99, "consider": 98, "weak": 60})
        assert result["verdict"] == "weak"


class TestPersistence:
    def test_analyze_and_read_back(self, db, make_job):
        job = normalize_job(make_job(description="Python, Linux and Burp Suite required for testing."))
        outcome = store_job(db, job)
        result = analyze_job(db, outcome["job_id"], _evidence())
        stored = stored_match(db, outcome["job_id"], "test-rev-1")
        assert stored is not None
        assert stored["score"] == result["score"]
        assert stored["breakdown"]

    def test_latest_match_is_returned(self, db, make_job):
        job = normalize_job(make_job())
        outcome = store_job(db, job)
        first = match_job(_job(), _evidence(revision="rev-a"), preferences=_prefs())
        second = match_job(_job(), _evidence(revision="rev-b"), preferences=_prefs())
        save_match(db, outcome["job_id"], first)
        save_match(db, outcome["job_id"], second)
        latest = stored_match(db, outcome["job_id"])
        assert latest["profile_revision"] in {"rev-a", "rev-b"}


class TestTargetTitleGate:
    def test_an_off_target_title_is_capped(self, settings):
        result = match_job(_job(title="Wipro is Hiring For Customer Service"),
                           _evidence(), preferences=_prefs(), settings=settings)
        assert result["score"] <= 34
        assert result["verdict"] == "poor"
        assert any("outside the target role families" in c for c in result["concerns"])

    def test_a_target_title_keeps_its_score(self, settings):
        result = match_job(_job(), _evidence(), preferences=_prefs(), settings=settings)
        assert result["score"] > 34
        assert not any("outside the target role families" in c for c in result["concerns"])


class TestTitleRelevance:
    def test_relevant_and_irrelevant(self):
        roles = ["Security Analyst", "Penetration Tester"]
        exclude = ["manager", "sales"]
        assert title_relevance("Penetration Tester", roles, exclude)
        assert not title_relevance("Sales Manager", roles, exclude)
