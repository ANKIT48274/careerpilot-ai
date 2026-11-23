"""Published application-email extraction: explicit cues only, never guessed."""
from __future__ import annotations

import pytest

from careerpilot.email_routes import (
    best_route,
    classify_email,
    extract_routes,
    name_matches_domain,
    normalise_domain,
    record_routes,
    scan_job,
    verified_route,
)
from careerpilot.normalize import normalize_job
from careerpilot.store import store_job

POSTING = """\
VAPT Intern at Acme Security, Pune.

Send your resume to careers@acme.test by 30 November.
For product questions write to support@acme.test.
Sales enquiries: sales@acme.test.
"""


class TestDomainHelpers:
    def test_normalise_strips_scheme_and_www(self):
        assert normalise_domain("https://www.Acme.test/jobs/1") == "acme.test"

    def test_normalise_handles_empty(self):
        assert normalise_domain(None) == ""


class TestExtraction:
    def test_careers_address_with_cue_is_a_route(self):
        routes = extract_routes(POSTING, company_domain="acme.test",
                                source_url="https://acme.test/jobs/1")
        route = best_route(routes)
        assert route is not None
        assert route["email"] == "careers@acme.test"
        assert route["confidence"] == "high"
        assert route["domain_ok"] is True

    def test_support_and_sales_are_not_routes(self):
        routes = {r["email"]: r for r in extract_routes(POSTING, company_domain="acme.test")}
        assert routes["support@acme.test"]["kind"] == "non_application"
        assert routes["sales@acme.test"]["kind"] == "non_application"
        assert not routes["support@acme.test"]["is_application_route"]

    def test_personal_address_needs_a_local_cue(self):
        text = "Reach priya@acme.test for anything."
        routes = extract_routes(text, company_domain="acme.test")
        assert routes[0]["kind"] == "unknown"
        assert routes[0]["is_application_route"] is False

    def test_personal_address_with_local_cue(self):
        text = "For this role send your CV to priya@acme.test."
        routes = extract_routes(text, company_domain="acme.test")
        assert routes[0]["kind"] == "application"
        assert routes[0]["is_application_route"] is True

    def test_no_address_in_posting_yields_nothing(self):
        assert extract_routes("No contact information here.", company_domain="acme.test") == []

    def test_missing_address_is_never_invented(self):
        routes = extract_routes("Apply through the portal.", company_domain="acme.test")
        assert routes == []

    def test_different_domain_is_medium_not_high(self):
        text = "Send your resume to careers@other.example."
        routes = extract_routes(text, company_domain="acme.test")
        assert routes[0]["confidence"] == "medium"
        assert routes[0]["domain_ok"] is False

    def test_dedupe_keeps_strongest_reading(self):
        text = ("Reach priya@acme.test for anything.\n"
                "For this role send your CV to priya@acme.test.")
        routes = extract_routes(text, company_domain="acme.test")
        assert len(routes) == 1
        assert routes[0]["confidence"] == "high"

    def test_apply_by_email_phrase(self):
        text = "Apply by emailing HR at hr@acme.test."
        route = best_route(extract_routes(text, company_domain="acme.test"))
        assert route is not None
        assert route["email"] == "hr@acme.test"

    def test_classify_support_address_directly(self):
        assert classify_email("support@acme.test", "anything") == "non_application"


@pytest.fixture()
def job(db, make_job):
    outcome = store_job(db, normalize_job(make_job(
        title="VAPT Intern",
        description=POSTING,
        company_name="Acme Security",
        source_url="https://boards.greenhouse.io/acmesecurity/jobs/9",
        official_url="https://boards.greenhouse.io/acmesecurity/jobs/9",
        application_url="https://boards.greenhouse.io/acmesecurity/jobs/9",
    )))
    return outcome["job_id"]


class TestRecording:
    def test_scan_records_route_and_is_idempotent(self, db, job):
        first = scan_job(db, job)
        assert first["application_route"]["email"] == "careers@acme.test"
        assert first["recorded"] >= 1
        second = scan_job(db, job)
        assert second["recorded"] == 0

    def test_verified_route_requires_published_cue(self, db, job):
        scan_job(db, job)
        route = verified_route(db, job)
        assert route is not None
        assert route["verification"] == "published in job posting"

    def test_mention_without_instruction_is_not_verified(self, db, make_job):
        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern",
            description="Our team email is hello@acme.test. No instructions here.",
            source_url="https://acme.test/jobs/2",
            official_url="https://acme.test/jobs/2",
            application_url="https://acme.test/jobs/2",
        )))
        scan_job(db, outcome["job_id"])
        assert verified_route(db, outcome["job_id"]) is None

    def test_unknown_job_is_rejected(self, db):
        with pytest.raises(ValueError):
            record_routes(db, "job_missing", [])


class TestNameMatch:
    def test_company_name_matches_its_domain(self):
        assert name_matches_domain("Hackizen Assessments", "hackizen.com")
        assert name_matches_domain("ConsultEdge.Global", "consultedge.global")
        assert name_matches_domain("9USRcraft", "9usrcraft.com")

    def test_unrelated_domain_is_rejected(self):
        assert not name_matches_domain("Acme Security", "gmail.com")
        assert not name_matches_domain(None, "acme.test")

    def test_hiring_post_route_gets_employer_domain_credit(self):
        post = "Hackizen is hiring\nSend your resume to krishna@hackizen.com"
        routes = extract_routes(post, source_url="manual://linkedin/abc",
                               company_name="Hackizen Assessments")
        route = best_route(routes)
        assert route is not None
        assert route["domain_ok"] is True
        assert route["confidence"] == "high"


class TestExplicitSupportInstruction:
    def test_explicit_send_resume_to_support_is_a_route(self):
        post = ("InfoHash is hiring a VAPT Intern. To apply, send your resume and "
                "profile links to support@infohash.in.")
        routes = extract_routes(post, company_name="InfoHash")
        route = best_route(routes)
        assert route is not None and route["email"] == "support@infohash.in"

    def test_plain_support_address_stays_non_application(self):
        assert classify_email("support@acme.test", "For product help write to support@acme.test.") == "non_application"
