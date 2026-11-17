"""Requirement extraction: only catalogue evidence, never invented skills."""
from __future__ import annotations

from careerpilot.requirements import (
    Requirements,
    extract_requirements,
    load_requirements,
    save_requirements,
)


class TestExtraction:
    def test_mandatory_and_preferred_are_separated(self):
        req = extract_requirements(
            "Requirements:\n- Python and Linux are required\n"
            "Preferred qualifications:\n- AWS and Docker are a plus\n"
        )
        assert "Linux administration" in req.mandatory
        assert "Python" in req.mandatory
        assert "AWS" in req.preferred
        assert "Containers" in req.preferred

    def test_certifications_are_recognised(self):
        req = extract_requirements("Must hold OSCP or CEH certification.")
        assert "OSCP" in req.certifications
        assert "CEH" in req.certifications

    def test_years_are_extracted(self):
        req = extract_requirements("You need 2-4 years of security experience.")
        assert req.years_min == 2 and req.years_max == 4

    def test_single_year_is_extracted(self):
        req = extract_requirements("Minimum 3 years of SOC experience.")
        assert req.years_min == 3 and req.years_max is None

    def test_title_keywords_are_included(self):
        req = extract_requirements("Build things.", title="AI Security Engineer")
        assert "AI security" in req.mandatory

    def test_unknown_words_are_not_guessed(self):
        req = extract_requirements("Familiarity with Zorblax telemetry systems.")
        assert "Zorblax telemetry" not in req.mandatory + req.preferred

    def test_preferred_duplicates_are_removed(self):
        req = extract_requirements("Requirements:\n- Python required\nPreferred:\n- Python\n")
        assert req.mandatory.count("Python") == 1
        assert "Python" not in req.preferred


class TestPersistence:
    def test_round_trip(self, db, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        outcome = store_job(db, normalize_job(make_job()))
        original = Requirements(mandatory=["Python"], preferred=["AWS"], certifications=["OSCP"])
        save_requirements(db, outcome["job_id"], original)
        loaded = load_requirements(db, outcome["job_id"])
        assert loaded.mandatory == ["Python"]
        assert loaded.preferred == ["AWS"]
        assert loaded.certifications == ["OSCP"]
