"""Read-only projection of the Resume Harness CLI output."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from integrations.resume_harness.connector import (
    _months_between,
    load_manual_projection,
    project_profile,
)
from integrations.resume_harness.interface_discovery import is_read_only_command


def _profile() -> dict:
    return {
        "person": "me",
        "updated": "2026-11-10T10:00:00+05:30",
        "email": "private@example.com",
        "phone": "+91 00000 00000",
        "entries": [
            {"id": "s1", "section": "skill", "name": "Penetration testing", "category": "offensive"},
            {"id": "s2", "section": "skill", "name": "Python", "category": "programming"},
            {"id": "c1", "section": "certification", "title": "HTB Certified Offensive AI Expert (COAE)"},
            {"id": "p1", "section": "project", "title": "LLM red-team lab",
             "description": "Tested prompt injection defences.", "technologies": ["Python"]},
            {"id": "e1", "section": "experience", "title": "Security Intern",
             "organization": "Acme", "start": "Jan 2026", "end": "Jun 2026",
             "technologies": ["Linux"]},
            {"id": "i1", "section": "internship", "title": "SOC Intern",
             "organization": "Beta", "start": "Jul 2025", "end": "Sep 2025"},
            {"id": "ed1", "section": "education", "degree": "Bachelor of Computer Applications",
             "organization": "Devi Ahilya Vishwavidyalaya", "end": "2027"},
        ],
    }


class TestProjection:
    def test_sections_are_projected(self):
        evidence = project_profile(_profile(), today=date(2026, 11, 17))
        assert evidence.source == "resume_harness"
        assert evidence.revision.startswith("rh-")
        assert "Python" in evidence.skills
        assert "Penetration testing" in evidence.skills
        assert evidence.certifications == ["HTB Certified Offensive AI Expert (COAE)"]
        assert evidence.projects[0]["title"] == "LLM red-team lab"
        assert evidence.education[0]["degree"].startswith("Bachelor")
        assert evidence.has_degree_in_progress is True

    def test_experience_months_are_counted(self):
        evidence = project_profile(_profile(), today=date(2026, 11, 17))
        assert evidence.total_experience_months == 5
        assert evidence.internship_months == 2

    def test_contact_fields_are_not_projected(self):
        from integrations.resume_harness.connector import _strip_contact_fields

        cleaned = _strip_contact_fields(_profile())
        assert "email" not in cleaned
        assert "phone" not in cleaned
        evidence = project_profile(cleaned)
        assert "private@example.com" not in str(evidence.__dict__)

    def test_revision_is_stable(self):
        first = project_profile(_profile(), today=date(2026, 11, 17)).revision
        second = project_profile(_profile(), today=date(2026, 11, 17)).revision
        assert first == second


class TestMonthMaths:
    @pytest.mark.parametrize("start,end,expected", [
        ("Jan 2026", "Jun 2026", 5),
        ("Jan 2026", "Present", 0),  # placeholder replaced below
        ("Bogus", "2026", 0),
        (None, None, 0),
    ])
    def test_months(self, start, end, expected):
        if end == "Present":
            expected = (date(2026, 11, 1).year - 2026) * 12 + (date(2026, 11, 1).month - 1)
        assert _months_between(start, end, date(2026, 11, 1)) == expected

    def test_closed_range(self):
        assert _months_between("Jan 2025", "Mar 2025", date(2026, 1, 1)) == 2


class TestManualProjection:
    def test_contact_fields_are_ignored(self, tmp_path: Path):
        path = tmp_path / "projection.json"
        path.write_text(
            '{"source": "manual", "skills": ["Python"], "email": "nope@example.com"}',
            encoding="utf-8",
        )
        evidence = load_manual_projection(path)
        assert evidence.skills == ["Python"]
        assert evidence.source == "manual"


class TestReadOnlyGuard:
    def test_read_commands_allowed(self):
        assert is_read_only_command(["person", "list"])
        assert is_read_only_command(["profile", "show", "me", "--json"])

    def test_write_commands_refused(self):
        for command in (["profile", "set", "me"], ["apply", "submit"], ["resume", "build"],
                        ["person", "delete", "me"]):
            assert not is_read_only_command(command)
