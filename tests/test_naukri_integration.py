"""Naukri account integration: imports, full JD, notifications, Easy Apply prep."""
from __future__ import annotations

import base64
import json

import pytest

from careerpilot import naukri
from careerpilot.db import now_iso
from careerpilot.gmail import naukri_status
from careerpilot.gmail.auth import _save_metadata
from careerpilot.models import DiscoveredJob
from careerpilot.normalize import normalize_job
from careerpilot.requirements import extract_requirements, save_requirements
from careerpilot.store import get_job, set_preference, store_job
from careerpilot.tracker import get_application, import_application

ACCOUNT = "candidate@example.test"
NAUKRI_URL = "https://www.naukri.com/job-listings-soc-analyst-acme-mumbai-1-3-years-281026033478"
JOB_REF = "281026033478"

FULL_JD = """\
SOC Analyst L1
Acme Security Pvt Ltd — Mumbai, Maharashtra
Job ID: 281026033478

About the role
Acme Security is hiring a SOC Analyst L1 for its Mumbai monitoring centre.
You will triage alerts, investigate incidents and document findings.

Requirements
- 1-3 years of experience in security operations
- Python and Linux
- Familiarity with SIEM tooling
- Clear written communication

Employment type: Full-time
"""


def _naukri_job(db, **overrides) -> str:
    payload = {
        "source_platform": "naukri",
        "source_url": NAUKRI_URL,
        "application_url": NAUKRI_URL,
        "company_name": "Acme Security",
        "title": "SOC Analyst L1",
        "location": "Mumbai, Maharashtra",
        "description": (
            "Imported from a Naukri job-alert email. This is a partial listing; "
            "open the original posting to confirm the full description."
        ),
        "source_job_ref": JOB_REF,
    }
    payload.update(overrides)
    discovered = DiscoveredJob(**payload)
    outcome = store_job(db, normalize_job(discovered))
    save_requirements(db, outcome["job_id"],
                      extract_requirements(discovered.description, discovered.title))
    return outcome["job_id"]


def _seed_profile(db) -> None:
    set_preference(db, "profile_cache", {
        "fetched_at": now_iso(),
        "evidence": {
            "source": "resume_harness", "revision": "rev-test",
            "skills": ["Python", "Linux", "SIEM"],
            "titles": ["Security Analyst"],
            "projects": [{"title": "Home SOC lab", "technologies": ["Python", "Linux"]}],
            "total_experience_months": 18,
        },
    }, actor="test")


# ------------------------------------------------------------------ report
class TestIntegrationReport:
    def test_no_candidate_api_is_claimed(self):
        report = naukri.integration_report()
        assert report["candidate_api"] == "none documented"
        assert report["candidate_oauth"] == "none documented"
        assert report["credentials_stored"] is False
        assert any("employer" in report["employer_api"] for _ in [0])

    def test_open_page_uses_the_candidate_browser(self):
        opened: list[str] = []

        def opener(url: str) -> bool:
            opened.append(url)
            return True

        result = naukri.open_page("account", opener=opener)
        assert opened == [naukri.OFFICIAL_PAGES["account"]]
        assert result["opened"] is True
        assert "never requests" in result["note"]

    def test_unknown_page_is_rejected(self):
        with pytest.raises(ValueError, match="unknown page"):
            naukri.open_page("admin")


# ------------------------------------------------------------ profile import
class TestProfileImport:
    def test_json_export_is_imported_privately(self, db, tmp_path):
        export = tmp_path / "profile.json"
        export.write_text(json.dumps({
            "name": "Ankit Candidate",
            "headline": "Cyber Security Analyst",
            "experience": "1 year 6 months",
            "current_company": "Acme Security",
            "key skills": ["Python", "Linux", "Burp Suite"],
            "location": "Indore, Madhya Pradesh",
        }), encoding="utf-8")
        result = naukri.import_profile_export(db, export, confirm="IMPORT")
        assert result["imported"] is True
        assert result["field_count"] >= 5
        assert "password" not in result
        stored = naukri.imported_profile_fields(db)
        assert stored["name"] == "Ankit Candidate"
        assert stored["skills"] == "Python, Linux, Burp Suite"

    def test_credentials_are_redacted(self, db, tmp_path):
        export = tmp_path / "profile.json"
        export.write_text(json.dumps({
            "name": "Ankit Candidate",
            "skills": "Python",
            "password": "should-never-be-stored",
            "otp": "123456",
        }), encoding="utf-8")
        result = naukri.import_profile_export(db, export, confirm="IMPORT")
        assert set(result["redacted"]) >= {"password", "otp"}
        assert "should-never-be-stored" not in json.dumps(
            naukri.imported_profile_fields(db))

    def test_confirmation_is_required(self, db, tmp_path):
        export = tmp_path / "profile.json"
        export.write_text('{"name": "X", "skills": "Python"}', encoding="utf-8")
        with pytest.raises(naukri.NaukriImportError, match="confirm='IMPORT'"):
            naukri.import_profile_export(db, export, confirm="yes")

    def test_text_labels_are_parsed(self):
        parsed = naukri.parse_profile_document(
            "Full Name: Ankit Candidate\n"
            "Key Skills: Python, Linux\n"
            "Current Company: Acme Security\n"
            "Total Experience: 1 year 6 months\n"
        )
        assert parsed["fields"]["name"] == "Ankit Candidate"
        assert parsed["fields"]["skills"] == "Python, Linux"
        assert parsed["fields"]["current_company"] == "Acme Security"

    def test_insufficient_export_is_rejected(self, db, tmp_path):
        export = tmp_path / "profile.txt"
        export.write_text("Name: X\n", encoding="utf-8")
        with pytest.raises(naukri.NaukriImportError, match="not contain enough"):
            naukri.import_profile_export(db, export, confirm="IMPORT")


# ------------------------------------------------------- application import
class TestApplicationImport:
    def test_csv_import_creates_job_and_application(self, db, tmp_path):
        export = tmp_path / "applied.csv"
        export.write_text(
            "Company,Job Title,Job URL,Job ID,Status,Applied On\n"
            f"Acme Security,SOC Analyst L1,{NAUKRI_URL},{JOB_REF},Applied,2026-11-10\n",
            encoding="utf-8",
        )
        result = naukri.import_applications_export(db, export, confirm="IMPORT")
        assert len(result["created"]) == 1
        app = get_application(db, result["created"][0]["application"]["id"])
        assert app["status"] == "APPLIED"
        assert app["applied_on"] == "2026-11-10"
        assert "candidate-supplied" in app["submission_confirmation"]

    def test_dry_run_writes_nothing(self, db, tmp_path):
        export = tmp_path / "applied.csv"
        export.write_text(
            "Company,Job Title,Job URL,Status\n"
            f"Acme Security,SOC Analyst L1,{NAUKRI_URL},Applied\n", encoding="utf-8")
        result = naukri.import_applications_export(
            db, export, confirm="IMPORT", dry_run=True)
        assert result["dry_run"] is True
        assert db.count("application") == 0
        assert db.count("job") == 0

    def test_reimport_does_not_duplicate(self, db, tmp_path):
        job_id = _naukri_job(db)
        import_application(db, job_id, status="APPLIED", source="test",
                           confirmation="test export")
        export = tmp_path / "applied.csv"
        export.write_text(
            "Company,Job Title,Job URL,Status\n"
            f"Acme Security,SOC Analyst L1,{NAUKRI_URL},Applied\n", encoding="utf-8")
        first = naukri.import_applications_export(db, export, confirm="IMPORT")
        assert first["created"] == []
        assert db.count("application") == 1

    def test_html_table_import(self, db, tmp_path):
        export = tmp_path / "applied.html"
        export.write_text(
            "<html><body><table>"
            "<tr><th>Company</th><th>Job Title</th><th>Job URL</th><th>Status</th></tr>"
            f"<tr><td>Acme Security</td><td>SOC Analyst L1</td><td>{NAUKRI_URL}</td>"
            "<td>Shortlisted</td></tr></table></body></html>", encoding="utf-8")
        result = naukri.import_applications_export(db, export, confirm="IMPORT")
        assert len(result["created"]) == 1
        assert result["created"][0]["status"] == "SHORTLISTED"

    def test_row_without_link_or_ref_is_skipped(self, db, tmp_path):
        export = tmp_path / "applied.csv"
        export.write_text("Company,Job Title,Status\nAcme,SOC Analyst,Applied\n",
                          encoding="utf-8")
        result = naukri.import_applications_export(db, export, confirm="IMPORT")
        assert result["skipped"][0]["reason"].startswith("job could not be matched")
        assert db.count("application") == 0

    def test_row_without_status_or_date_needs_explicit_assumption(self, db, tmp_path):
        export = tmp_path / "saved.csv"
        export.write_text(
            "Company,Job Title,Job URL\n"
            f"Acme Security,SOC Analyst L1,{NAUKRI_URL}\n", encoding="utf-8")
        result = naukri.import_applications_export(db, export, confirm="IMPORT")
        assert result["skipped"][0]["reason"].startswith("row states neither")
        assert db.count("application") == 0
        assumed = naukri.import_applications_export(
            db, export, confirm="IMPORT", assume_applied=True)
        assert len(assumed["created"]) == 1


# ---------------------------------------------------------------- full JD
class TestFullJDImport:
    def test_verified_full_jd_updates_and_rescores(self, db, tmp_path):
        job_id = _naukri_job(db)
        _seed_profile(db)
        doc = tmp_path / "jd.txt"
        doc.write_text(FULL_JD, encoding="utf-8")
        result = naukri.import_full_jd(db, job_id=job_id, path=doc, confirm="IMPORT")
        job = get_job(db, job_id)
        assert "partial listing" not in (job["description"] or "").lower()
        assert "triage alerts" in job["description"]
        assert job["status"] == "active"
        assert result["requirements"]["mandatory"] >= 1
        assert result["match"] is not None
        assert result["match"]["score"] is not None

    def test_wrong_company_is_rejected(self, db, tmp_path):
        job_id = _naukri_job(db)
        doc = tmp_path / "jd.txt"
        doc.write_text(FULL_JD.replace("Acme Security", "Other Corp"), encoding="utf-8")
        with pytest.raises(naukri.NaukriImportError, match="company"):
            naukri.import_full_jd(db, job_id=job_id, path=doc, confirm="IMPORT")

    def test_wrong_location_is_rejected(self, db, tmp_path):
        job_id = _naukri_job(db)
        doc = tmp_path / "jd.txt"
        doc.write_text(FULL_JD.replace("Mumbai", "Pune"), encoding="utf-8")
        with pytest.raises(naukri.NaukriImportError, match="location"):
            naukri.import_full_jd(db, job_id=job_id, path=doc, confirm="IMPORT")

    def test_mismatched_job_id_is_rejected(self, db, tmp_path):
        job_id = _naukri_job(db)
        doc = tmp_path / "jd.txt"
        doc.write_text(FULL_JD.replace(JOB_REF, "999999999999"), encoding="utf-8")
        with pytest.raises(naukri.NaukriImportError, match="does not match"):
            naukri.import_full_jd(db, job_id=job_id, path=doc, confirm="IMPORT")

    def test_confirm_is_required(self, db):
        job_id = _naukri_job(db)
        with pytest.raises(naukri.NaukriImportError, match="confirm='IMPORT'"):
            naukri.import_full_jd(db, job_id=job_id, text=FULL_JD, confirm="ok")

    def test_alert_excerpt_is_never_accepted_as_full(self, db):
        job_id = _naukri_job(db)
        with pytest.raises(ValueError, match="alert excerpt"):
            naukri.import_full_jd(
                db, job_id=job_id,
                text=FULL_JD + "\nThis is a partial listing.", confirm="IMPORT")

    def test_non_naukri_job_is_refused(self, db, make_job):
        outcome = store_job(db, normalize_job(make_job()))
        with pytest.raises(naukri.NaukriImportError, match="not a Naukri"):
            naukri.import_full_jd(db, job_id=outcome["job_id"], text=FULL_JD,
                                  confirm="IMPORT")


# ---------------------------------------------------------- notifications
def _message(message_id: str, *, subject: str, body: str,
             sender: str = "info@naukri.com") -> dict:
    encoded = base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii")
    return {
        "id": message_id, "threadId": "t-" + message_id, "snippet": body[:120],
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "To", "value": ACCOUNT},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": "2026-11-17T09:00:00+05:30"},
            ],
            "mimeType": "text/plain", "body": {"data": encoded},
        },
    }


class FakeClient:
    def __init__(self, messages):
        self.messages = {m["id"]: m for m in messages}
        self.queries: list[str] = []

    def search_message_ids(self, query: str, *, max_results: int = 20) -> list[str]:
        self.queries.append(query)
        return list(self.messages)[:max_results]

    def get_message(self, message_id: str) -> dict:
        return self.messages[message_id]


class TestClassification:
    @pytest.mark.parametrize("subject,body,signal", [
        ("Update on your application", "We regret to inform you that you were not shortlisted.", "rejected"),
        ("Application submitted", "Your application has been submitted successfully.", "submitted"),
        ("Your application was viewed", "A recruiter viewed your application for SOC Analyst L1.", "viewed"),
        ("You have been shortlisted", "You have been shortlisted for the next round.", "shortlisted"),
        ("Interview invitation", "We would like to schedule your interview.", "interview"),
        ("Assessment", "You are invited to complete the online assessment.", "assessment"),
        ("Your profile was viewed", "A recruiter viewed your profile.", "profile_viewed"),
        ("Naukri newsletter", "Top interview tips for this week.", "unknown"),
        ("✉️ Job | US IT Recruiter | Night Shift in Mohali",
         "We offer letter support and interview scheduling help.", "unknown"),
    ])
    def test_signals(self, subject, body, signal):
        assert naukri_status.classify_status(subject, body)["signal"] == signal

    def test_job_ref_is_read_from_the_link(self):
        result = naukri_status.classify_status(
            "Application viewed", f"Recruiter viewed your application {NAUKRI_URL}")
        assert JOB_REF in result["job_refs"]


class TestStatusSync:
    def _connected(self, db):
        _save_metadata(db, account=ACCOUNT)
        return db

    def test_rejection_updates_the_application(self, db, settings):
        db = self._connected(db)
        job_id = _naukri_job(db)
        app = import_application(db, job_id, status="APPLIED", source="test",
                                 confirmation="export evidence")["application"]
        client = FakeClient([_message(
            "m1", subject="Update on your application",
            body=f"We regret to inform you that you were not shortlisted.\n{NAUKRI_URL}")])
        result = naukri_status.sync_status(db, settings, client=client)
        assert result["messages"] == 1
        assert result["updated"][0]["status"] == "REJECTED"
        assert get_application(db, app["id"])["status"] == "REJECTED"

    def test_same_message_is_never_applied_twice(self, db, settings):
        db = self._connected(db)
        job_id = _naukri_job(db)
        import_application(db, job_id, status="APPLIED", source="test",
                           confirmation="export evidence")
        client = FakeClient([_message(
            "m2", subject="You have been shortlisted",
            body=f"You have been shortlisted for the next round.\n{NAUKRI_URL}")])
        naukri_status.sync_status(db, settings, client=client)
        second = naukri_status.sync_status(db, settings, client=client)
        assert len(second["duplicates"]) == 1
        assert second["updated"] == []

    def test_profile_view_is_not_application_evidence(self, db, settings):
        db = self._connected(db)
        client = FakeClient([_message(
            "m3", subject="Your profile was viewed",
            body="A recruiter viewed your profile.")])
        result = naukri_status.sync_status(db, settings, client=client)
        assert result["ignored"][0]["signal"] == "profile_viewed"
        assert result["updated"] == []

    def test_unmatched_notification_is_reported(self, db, settings):
        db = self._connected(db)
        client = FakeClient([_message(
            "m4", subject="Interview invitation",
            body="We would like to schedule your interview for the SOC Analyst role.")])
        result = naukri_status.sync_status(db, settings, client=client)
        assert result["unmatched"][0]["reason"].startswith("no stored application")

    def test_unknown_account_is_refused(self, db, settings):
        with pytest.raises(Exception, match="account is unknown"):
            naukri_status.sync_status(db, settings, client=FakeClient([]))


# --------------------------------------------------------------- easy apply
class TestEasyApply:
    def test_prepare_creates_manual_submission_package(self, db, settings):
        job_id = _naukri_job(db)
        result = naukri.prepare_easy_apply(db, settings, job_id)
        assert result["route"] == "naukri_easy_apply"
        assert "manual" in result["submission"]
        assert result["official_url"] == NAUKRI_URL
        assert result["questions"]
        app = get_application(db, result["application_id"])
        assert app["application_route"] == "naukri_easy_apply"

    def test_resume_is_not_claimed_when_not_requested(self, db, settings):
        job_id = _naukri_job(db)
        result = naukri.prepare_easy_apply(db, settings, job_id)
        assert result["resume"]["status"] == "not_requested"

    def test_record_applied_needs_evidence(self, db, settings):
        job_id = _naukri_job(db)
        result = naukri.prepare_easy_apply(db, settings, job_id)
        with pytest.raises(ValueError, match="submission confirmation"):
            naukri.record_outcome(db, result["application_id"], status="APPLIED")
        recorded = naukri.record_outcome(
            db, result["application_id"], status="APPLIED",
            evidence="Naukri confirmation page: application submitted")
        assert recorded["status"] == "APPLIED"

    def test_non_naukri_job_is_refused(self, db, settings, make_job):
        outcome = store_job(db, normalize_job(make_job()))
        with pytest.raises(ValueError, match="not a Naukri"):
            naukri.prepare_easy_apply(db, settings, outcome["job_id"])
