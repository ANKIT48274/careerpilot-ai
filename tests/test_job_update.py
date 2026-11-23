"""Candidate-supplied job detail updates (alert stub -> full posting)."""
from __future__ import annotations

import pytest

from careerpilot.normalize import normalize_job
from careerpilot.store import store_job, update_job_details

FULL = """\
Junior Penetration Tester - Acme Security, Pune.

Requirements:
- Python and Linux
- Burp Suite
- Web application testing

Send your resume to careers@acme.test.
"""


@pytest.fixture()
def job_id(db, make_job):
    outcome = store_job(db, normalize_job(make_job(
        title="Junior Penetration Tester",
        description="Imported from a Indeed job-alert email. This is a partial listing.",
        company_name="Acme Security",
    )))
    return outcome["job_id"]


class TestUpdateJobDetails:
    def test_replaces_stub_and_marks_verified(self, db, job_id):
        result = update_job_details(db, job_id, {"description": FULL})
        assert result["updated_fields"] == ["description"]
        row = db.one("SELECT description, status, last_verified_at FROM job WHERE id = ?", (job_id,))
        assert row["description"] == FULL.strip()
        assert row["status"] == "active"
        assert row["last_verified_at"]

    def test_rejects_removed_marker(self, db, job_id):
        with pytest.raises(ValueError, match="alert excerpt"):
            update_job_details(db, job_id, {"description": FULL + "\nThis is a partial listing."})

    def test_rejects_empty_description(self, db, job_id):
        with pytest.raises(ValueError, match="must not be empty"):
            update_job_details(db, job_id, {"description": "   "})

    def test_rejects_unknown_field(self, db, job_id):
        with pytest.raises(ValueError, match="Unknown field"):
            update_job_details(db, job_id, {"match_score": 99})

    def test_unknown_job(self, db):
        with pytest.raises(ValueError, match="not found"):
            update_job_details(db, "job_missing", {"description": FULL})

    def test_audit_trail(self, db, job_id):
        update_job_details(db, job_id, {"description": FULL})
        row = db.one(
            "SELECT action, entity_id FROM audit_event WHERE action = 'job.details_updated' "
            "ORDER BY id DESC LIMIT 1")
        assert row and row["entity_id"] == job_id
