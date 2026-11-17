"""Application tracker lifecycle and safeguards."""
from __future__ import annotations

import pytest

from careerpilot.normalize import normalize_job
from careerpilot.store import store_job
from careerpilot.tracker import (
    add_note,
    create_application,
    due_follow_ups,
    events,
    get_application,
    kanban,
    list_applications,
    schedule_follow_up,
    tracker_stats,
    transition,
)


@pytest.fixture()
def application(db, make_job):
    outcome = store_job(db, normalize_job(make_job()))
    created = create_application(db, outcome["job_id"], notes="shortlisted from scan")
    return created["application"]


class TestCreation:
    def test_application_is_created_shortlisted(self, db, application):
        assert application["status"] == "SHORTLISTED"
        assert application["job_url"].startswith("https://")
        assert get_application(db, application["id"])["company"] == "Acme Security"

    def test_duplicate_application_is_prevented(self, db, application):
        second = create_application(db, application["job_id"])
        assert second["existing"] is True
        assert second["application"]["id"] == application["id"]
        assert "Duplicate prevented" in second["warning"]

    def test_unknown_job_is_rejected(self, db):
        with pytest.raises(ValueError):
            create_application(db, "job_does_not_exist")


class TestTransitions:
    def test_forward_transition_records_event(self, db, application):
        result = transition(db, application["id"], "APPLICATION_READY")
        assert result["changed"] and result["status"] == "APPLICATION_READY"
        kinds = [e["kind"] for e in events(db, application["id"])]
        assert "application_ready" in kinds

    def test_applied_requires_confirmation(self, db, application):
        transition(db, application["id"], "APPLICATION_READY")
        with pytest.raises(ValueError):
            transition(db, application["id"], "APPLIED")
        result = transition(db, application["id"], "APPLIED", confirmation="email from recruiter")
        assert result["status"] == "APPLIED"
        assert get_application(db, application["id"])["applied_on"]

    def test_invalid_backwards_transition_is_rejected(self, db, application):
        transition(db, application["id"], "APPLICATION_READY")
        with pytest.raises(ValueError):
            transition(db, application["id"], "SHORTLISTED")

    def test_terminal_status_always_allowed(self, db, application):
        assert transition(db, application["id"], "REJECTED")["status"] == "REJECTED"

    def test_unknown_status_is_rejected(self, db, application):
        with pytest.raises(ValueError):
            transition(db, application["id"], "HIRED")


class TestOrganisation:
    def test_notes_follow_ups_and_stats(self, db, application):
        add_note(db, application["id"], "Recruiter asked for notice period")
        schedule_follow_up(db, application["id"], "2026-11-20")
        app = get_application(db, application["id"])
        assert app["next_follow_up"] == "2026-11-20"
        assert any(item["id"] == application["id"] for item in due_follow_ups(db, within_days=30))
        stats = tracker_stats(db)
        assert stats["counts"]["SHORTLISTED"] == 1
        assert len(list_applications(db, text="Acme")) == 1
        assert len(kanban(db)["SHORTLISTED"]) == 1

    def test_invalid_follow_up_date(self, db, application):
        with pytest.raises(ValueError):
            schedule_follow_up(db, application["id"], "next week")
