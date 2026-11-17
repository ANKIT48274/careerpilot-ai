"""End-to-end pipeline over mock jobs (spec cases A-R).

No network, no real Gmail account and no real application. Every external hop is
a fake that records what CareerPilot would have sent.
"""
from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from careerpilot import apply as workflow
from careerpilot import connections, email_routes, whatsapp
from careerpilot import roles as taxonomy
from careerpilot.gmail import auth as gmail_auth
from careerpilot.gmail.alerts import sync_alerts
from careerpilot.gmail.replies import sync_replies
from careerpilot.hiring_posts import parse_post, record_post
from careerpilot.matching import analyze_job
from careerpilot.models import CandidateEvidence
from careerpilot.normalize import normalize_job
from careerpilot.outreach import approve_draft
from careerpilot.scheduler import run_daily
from careerpilot.security import COOKIE_NAME
from careerpilot.store import store_job
from careerpilot.tracker import get_application
from careerpilot.web import app as webapp
from integrations.resume_harness.handoff import create_handoff

ACCOUNT = "candidate@example.test"
SIGNATURE = "Ankit Patidar"

JOBS = {
    "offsec_intern": dict(
        title="VAPT Intern",
        description=("VAPT internship. Requirements:\n- Python and Linux\n- Burp Suite and Nmap\n"
                     "- Web application penetration testing\n"
                     "Send your resume to careers@acmesecurity.test by 30 November 2026.\n"),
        company_name="Acme Security", location="Pune, India", employment_type="internship",
        source_url="https://boards.greenhouse.io/acmesecurity/jobs/9",
    ),
    "offsec_fulltime": dict(
        title="Penetration Tester",
        description=("Full-time penetration testing role. Python, Linux, Burp Suite, Nmap, "
                     "web application security.\nSend your CV to jobs@vertices.test."),
        company_name="Vertex Labs", location="Bengaluru, India", employment_type="full-time",
        source_url="https://jobs.lever.co/vertex/abc-123",
    ),
    "web_api": dict(
        title="Application Security Intern",
        description=("Application security internship. API testing with Burp Suite, OWASP API "
                     "Top 10, Python. Email your resume to security-hiring@bluewave.test."),
        company_name="Bluewave", location="Hyderabad, India", employment_type="internship",
        source_url="https://jobs.ashbyhq.com/bluewave/1",
    ),
    "network": dict(
        title="Network Penetration Tester",
        description=("Network penetration testing. Nmap, Wireshark, TCP/IP, DNS, Linux, "
                     "Active Directory. Apply by emailing HR at hr@netshield.test."),
        company_name="NetShield", location="Noida, India", employment_type="full-time",
        source_url="https://boards.greenhouse.io/netshield/jobs/2",
    ),
    "soc": dict(
        title="SOC Analyst L1",
        description=("SOC Analyst L1 internship. Alert triage and log review. "
                     "Send your resume to soc-hiring@sentryops.test."),
        company_name="SentryOps", location="Indore, India", employment_type="internship",
        source_url="https://boards.greenhouse.io/sentryops/jobs/3",
    ),
    "ai_security": dict(
        title="AI Security Intern",
        description=("AI security internship. LLM testing, Python, prompt-injection research. "
                     "Send your resume to ai-security@neuralguard.test."),
        company_name="NeuralGuard", location="Remote, India", employment_type="internship",
        source_url="https://boards.greenhouse.io/neuralguard/jobs/4",
    ),
}


def _evidence() -> CandidateEvidence:
    return CandidateEvidence(
        source="manual",
        revision="e2e-rev-1",
        skills=["Python", "Linux", "Burp Suite", "Nmap", "Wireshark", "Penetration testing",
                "Web application security", "API security", "OWASP Top 10", "TCP/IP", "DNS",
                "Active Directory", "Windows"],
        projects=[{"title": "ShadowAI", "technologies": ["Python", "LLM"]},
                  {"title": "autorecon-ai", "technologies": ["Python", "Nmap"]}],
        certifications=["HTB Certified Offensive AI Expert (COAE)"],
        total_experience_months=8,
        internship_months=8,
    )


class FakeGmail:
    """Records raw messages; never touches the network."""

    def __init__(self):
        self.sent: list[str] = []
        self.threads: dict[str, dict] = {}
        self.search_results: list[str] = []
        self.messages: dict[str, dict] = {}

    def send_raw(self, raw: str) -> dict:
        self.sent.append(raw)
        return {"id": "msg-e2e-1", "threadId": "thread-e2e-1"}

    def search_message_ids(self, query: str, *, max_results: int = 20) -> list[str]:
        return self.search_results[:max_results]

    def get_message(self, message_id: str) -> dict:
        return self.messages[message_id]

    def get_thread(self, thread_id: str) -> dict:
        return self.threads.get(thread_id, {})


@pytest.fixture()
def jobs(db, make_job):
    stored = {}
    for key, overrides in JOBS.items():
        overrides = dict(overrides)
        overrides.setdefault("official_url", overrides["source_url"])
        overrides.setdefault("application_url", overrides["source_url"])
        outcome = store_job(db, normalize_job(make_job(**overrides)))
        email_routes.scan_job(db, outcome["job_id"])
        analyze_job(db, outcome["job_id"], _evidence())
        stored[key] = outcome["job_id"]
    return stored


class TestDiscovery:
    def test_a_vapt_internship_is_discovered_and_classified(self, db, settings, jobs):
        job = dict(db.one("SELECT * FROM job WHERE id = ?", (jobs["offsec_intern"],)))
        assert job["title"] == "VAPT Intern"
        assert job["country"] == "India"
        assert job["employment_type"] == "internship"
        assert taxonomy.classify_title(job["title"], settings) == "offsec"

    def test_b_penetration_testing_full_time(self, db, settings, jobs):
        job = dict(db.one("SELECT * FROM job WHERE id = ?", (jobs["offsec_fulltime"],)))
        assert job["employment_type"] == "full-time"
        assert taxonomy.classify_title(job["title"], settings) == "offsec"

    def test_c_web_api_role_matches(self, db, settings, jobs):
        decision = workflow.evaluate(db, settings, jobs["web_api"])
        assert decision["family"] == "web_api"
        assert decision["score"] and decision["score"] > 0

    def test_d_network_pentest_role_matches(self, db, settings, jobs):
        decision = workflow.evaluate(db, settings, jobs["network"])
        assert decision["family"] in {"network_security", "offsec"}

    def test_e_soc_internship_has_a_skill_gap_warning(self, db, settings, jobs):
        job = dict(db.one("SELECT * FROM job WHERE id = ?", (jobs["soc"],)))
        assert taxonomy.classify_title(job["title"], settings) == "soc"
        gaps = taxonomy.evidence_gaps(settings, "soc", _evidence())
        assert "SIEM" in gaps, "the profile has no SIEM evidence; the gap must be reported"

    def test_f_ai_security_internship(self, db, settings, jobs):
        job = dict(db.one("SELECT * FROM job WHERE id = ?", (jobs["ai_security"],)))
        assert taxonomy.classify_title(job["title"], settings) == "ai_security"

    def test_every_mock_job_is_stored_once(self, db, jobs):
        assert db.count("job") == len(JOBS)


class TestHiringPosts:
    POST = ("Hiring: VAPT Intern at Acme Security, Pune. 0-1 years. Freshers welcome.\n"
            "Send your resume to careers@acmesecurity.test by 30 November 2026.\n"
            "Recruiter: Priya Sharma\nPosted on 12 Nov 2026\n")

    def test_g_candidate_supplied_post_is_parsed(self, settings):
        post = parse_post(self.POST, settings=settings,
                          source_url="https://www.linkedin.com/posts/acme-123")
        assert post.title == "VAPT Intern"
        assert post.company == "Acme Security"
        assert post.application_email == "careers@acmesecurity.test"
        assert post.family == "offsec"
        assert post.untrusted is True

    def test_g_restricted_portal_is_never_crawled(self, settings):
        from careerpilot.connectors import ManualImportConnector, RestrictedPlatformError

        connector = ManualImportConnector()
        try:
            with pytest.raises(RestrictedPlatformError, match="LinkedIn"):
                connector.import_url("https://www.linkedin.com/jobs/view/123")
        finally:
            connector.close()

    def test_g_post_becomes_a_job_with_its_route(self, db, settings):
        post = parse_post(self.POST, settings=settings,
                          source_url="https://www.linkedin.com/posts/acme-123")
        result = record_post(db, settings, post)
        assert result["action"] == "new"
        assert result["application_route"]["email"] == "careers@acmesecurity.test"
        row = db.one("SELECT source_platform FROM job WHERE id = ?", (result["job_id"],))
        assert row["source_platform"] == "hiring_post"

    def test_post_without_company_is_refused(self, db, settings):
        post = parse_post("Hiring: VAPT Intern. Send your resume to careers@x.test.",
                          settings=settings)
        with pytest.raises(ValueError, match="not guessed"):
            record_post(db, settings, post)


class TestPublishedRoute:
    def test_h_email_is_extracted(self, db, jobs):
        route = email_routes.verified_route(db, jobs["offsec_intern"])
        assert route["email"] == "careers@acmesecurity.test"

    def test_i_domain_and_source_are_verified(self, db, jobs):
        route = email_routes.verified_route(db, jobs["offsec_intern"])
        assert route["confidence"] in {"high", "medium"}
        assert route["verification"] == "published in job posting"
        assert route["source_url"] == JOBS["offsec_intern"]["source_url"]

    def test_i_matching_company_domain_raises_confidence(self, db, settings, make_job):
        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern",
            description="Send your resume to careers@acmesecurity.test by 30 November.",
            company_name="Acme Security", location="Indore, India",
            source_url="https://acmesecurity.test/careers/vapt-intern",
            official_url="https://acmesecurity.test/careers/vapt-intern",
            application_url="https://acmesecurity.test/careers/vapt-intern")))
        email_routes.scan_job(db, outcome["job_id"])
        route = email_routes.verified_route(db, outcome["job_id"])
        assert route["confidence"] == "high"
        assert route["email_domain_ok"] == 1

    def test_i_no_route_when_post_has_no_instruction(self, db, settings, make_job):
        outcome = store_job(db, normalize_job(make_job(
            title="Security Analyst",
            description="Apply through the portal. Our team email is hello@acme.test.",
            source_url="https://acme.test/jobs/55", official_url="https://acme.test/jobs/55",
            application_url="https://acme.test/jobs/55")))
        email_routes.scan_job(db, outcome["job_id"])
        assert email_routes.verified_route(db, outcome["job_id"]) is None


class TestEmailApplication:
    def _prepare(self, db, settings, job_id):
        workflow.set_policy(db, {"signature_name": SIGNATURE})
        prepared = workflow.prepare(db, settings, job_id)
        assert prepared["prepared"] is True, prepared
        approve_draft(db, prepared["draft"]["id"], approver="tester", confirm="APPROVE")
        workflow.approve(db, prepared["application"]["id"], confirm="APPROVE")
        return prepared

    def test_j_harness_handoff_packet(self, db, settings, jobs, tmp_path):
        workflow.set_policy(db, {"signature_name": SIGNATURE})
        prepared = workflow.prepare(db, settings, jobs["offsec_intern"])
        handoff = create_handoff(db, prepared["application"]["id"], tmp_path)
        assert handoff.status == "packet_ready"
        from pathlib import Path

        packet = Path(handoff.packet_path)
        assert packet.is_file()
        assert packet.stat().st_mode & 0o777 == 0o600

    def test_k_gmail_draft_is_prepared_without_sending(self, db, settings, jobs, monkeypatch):
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        prepared = self._prepare(db, settings, jobs["offsec_intern"])
        draft = prepared["draft"]
        assert draft["recipient_email"] == "careers@acmesecurity.test"
        assert draft["status"] == "draft"
        assert "{{" not in draft["body"]
        assert SIGNATURE in draft["body"]
        assert prepared["application"]["status"] == "APPLICATION_READY"

    def test_l_send_in_a_controlled_test_account(self, db, settings, jobs, monkeypatch):
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        gmail_auth._save_metadata(db, account=ACCOUNT, scopes=list(gmail_auth.SCOPES))
        prepared = self._prepare(db, settings, jobs["offsec_intern"])
        client = FakeGmail()
        result = workflow.send(db, settings, prepared["application"]["id"],
                              confirm="SEND", client=client)
        assert result["provider"] == "gmail_api"
        assert len(client.sent) == 1
        raw = base64.urlsafe_b64decode(client.sent[0].encode()).decode("utf-8")
        assert "careers@acmesecurity.test" in raw
        assert "VAPT Intern" in raw
        assert SIGNATURE in raw

    def test_m_n_duplicate_blocked_and_message_id_recorded(self, db, settings, jobs, monkeypatch):
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        gmail_auth._save_metadata(db, account=ACCOUNT)
        prepared = self._prepare(db, settings, jobs["offsec_intern"])
        app_id = prepared["application"]["id"]
        client = FakeGmail()
        workflow.send(db, settings, app_id, confirm="SEND", client=client)

        application = get_application(db, app_id)
        assert application["gmail_message_id"] == "msg-e2e-1"
        assert application["application_email"] == "careers@acmesecurity.test"
        row = db.one("SELECT category FROM gmail_message WHERE message_id = ?",
                     ("msg-e2e-1",))
        assert row["category"] == "application_sent"

        with pytest.raises(ValueError, match="already"):
            workflow.send(db, settings, app_id, confirm="SEND", client=client)
        assert len(client.sent) == 1

        again = workflow.evaluate(db, settings, jobs["offsec_intern"])
        assert again["eligible"] is False
        assert "duplicate_application" in again["blocking_failures"]

    def test_unapproved_application_cannot_send(self, db, settings, jobs, monkeypatch):
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        gmail_auth._save_metadata(db, account=ACCOUNT)
        workflow.set_policy(db, {"signature_name": SIGNATURE})
        prepared = workflow.prepare(db, settings, jobs["offsec_intern"])
        approve_draft(db, prepared["draft"]["id"], approver="tester", confirm="APPROVE")
        with pytest.raises(ValueError, match="must be approved"):
            workflow.send(db, settings, prepared["application"]["id"],
                          confirm="SEND", client=FakeGmail())


class TestRepliesAndTracking:
    def _applied(self, db, settings, jobs, monkeypatch):
        monkeypatch.setenv(gmail_auth.SEND_FLAG, "true")
        monkeypatch.setenv("CAREERPILOT_EMAIL_PROVIDER", "gmail_api")
        gmail_auth._save_metadata(db, account=ACCOUNT)
        workflow.set_policy(db, {"signature_name": SIGNATURE})
        prepared = workflow.prepare(db, settings, jobs["offsec_intern"])
        approve_draft(db, prepared["draft"]["id"], approver="tester", confirm="APPROVE")
        workflow.approve(db, prepared["application"]["id"], confirm="APPROVE")
        workflow.send(db, settings, prepared["application"]["id"],
                      confirm="SEND", client=FakeGmail())
        return prepared

    def test_o_recruiter_reply_is_identified(self, db, settings, jobs, monkeypatch):
        prepared = self._applied(db, settings, jobs, monkeypatch)
        reply_body = base64.urlsafe_b64encode(
            b"Thanks for applying. Can you interview on Monday?").decode("ascii")
        client = FakeGmail()
        client.threads = {"thread-e2e-1": {"messages": [{
            "id": "reply-e2e-1",
            "threadId": "thread-e2e-1",
            "snippet": "Thanks for applying. Can you interview on Monday?",
            "payload": {"headers": [
                {"name": "From", "value": "hiring@acmesecurity.test"},
                {"name": "To", "value": ACCOUNT},
                {"name": "Subject", "value": "Re: Application - VAPT Intern"},
                {"name": "Date", "value": "2026-11-17T10:00:00+05:30"},
            ], "body": {"data": reply_body}},
        }]}}

        result = sync_replies(db, settings, client=client)
        assert result["threads"] == 1
        assert result["new_messages"] == 1
        reply = db.one("SELECT * FROM gmail_message WHERE message_id = 'reply-e2e-1'")
        assert reply["direction"] == "inbound"
        assert reply["from_addr"] == "hiring@acmesecurity.test"
        assert reply["draft_id"] == prepared["draft"]["id"]
        assert reply["application_id"] == prepared["application"]["id"]
        assert reply["category"] == "reply"

        draft = db.one("SELECT status FROM outreach_draft WHERE id = ?",
                       (prepared["draft"]["id"],))
        assert draft["status"] == "replied"

    def test_o_own_messages_are_not_counted_as_replies(self, db, settings, jobs, monkeypatch):
        self._applied(db, settings, jobs, monkeypatch)
        client = FakeGmail()
        client.threads = {"thread-e2e-1": {"messages": [{
            "id": "own-e2e-2",
            "threadId": "thread-e2e-1",
            "snippet": "Following up",
            "payload": {"headers": [{"name": "From", "value": ACCOUNT},
                                    {"name": "Subject", "value": "Re: Application"}]},
        }]}}
        result = sync_replies(db, settings, client=client)
        assert result["new_messages"] == 0

    def test_p_application_tracker_is_updated(self, db, settings, jobs, monkeypatch):
        prepared = self._applied(db, settings, jobs, monkeypatch)
        app_id = prepared["application"]["id"]
        application = get_application(db, app_id)
        assert application["status"] == "APPLIED"
        assert application["applied_on"]
        assert application["application_route"] == "email"
        assert application["submission_confirmation"].startswith("gmail:")
        events = [row["kind"] for row in db.query(
            "SELECT kind FROM application_event WHERE application_id = ? ORDER BY id", (app_id,))]
        assert "applied" in events
        log = db.one("SELECT direction FROM communication_log WHERE application_id = ? "
                     "AND direction = 'outbound'", (app_id,))
        assert log is not None


class TestNotificationsAndDashboard:
    def test_q_whatsapp_reports_disabled(self, monkeypatch):
        for name in (whatsapp.ENABLED_FLAG, whatsapp.PHONE_ID, whatsapp.TOKEN,
                     whatsapp.RECIPIENT):
            monkeypatch.delenv(name, raising=False)
        state = whatsapp.status()
        assert state["enabled"] is False
        assert state["transport"] == "meta_cloud_api"
        assert state["web_automation"] is False

    def test_r_dashboard_renders_for_the_signed_in_candidate(self, settings, jobs, monkeypatch):
        monkeypatch.setattr(webapp, "settings", settings)
        webapp.LOGIN_ATTEMPTS.clear()
        with TestClient(webapp.app, follow_redirects=False) as client:
            login = client.post("/login", data={"username": "tester",
                                                "password": "a-long-test-password"})
            assert login.status_code == 303
            cookie = login.cookies.get(COOKIE_NAME)
            for path in ("/", "/jobs", "/applications"):
                response = client.get(path, cookies={COOKIE_NAME: cookie})
                assert response.status_code == 200, path
                assert ACCOUNT not in response.text


class TestAlertIngestionInPipeline:
    def test_job_alert_email_feeds_the_same_pipeline(self, db, settings, jobs):
        gmail_auth._save_metadata(db, account=ACCOUNT)
        body = "New job: VAPT Intern - https://www.naukri.com/job-listings-123\n"
        encoded = base64.urlsafe_b64encode(body.encode()).decode("ascii")
        client = FakeGmail()
        client.search_results = ["alert-1"]
        client.messages = {"alert-1": {
            "id": "alert-1", "threadId": "t-alert",
            "snippet": body[:120],
            "payload": {"headers": [
                {"name": "From", "value": "alerts@naukri.com"},
                {"name": "To", "value": ACCOUNT},
                {"name": "Subject", "value": "Job alert"},
            ], "body": {"data": encoded}},
        }}
        result = sync_alerts(db, settings, client=client)
        assert result["messages"] == 1
        assert result["imported"] == []
        assert any(item["kind"] == "restricted" for item in result["manual_actions"])


class TestPortalAlertsAndOperations:
    """S-T: structured portal alerts, scheduler dry run and connection honesty."""

    ALERT = (
        "Your job alert for Cybersecurity\n\n"
        "Cybersecurity Analyst\nAcme Technologies Pvt Ltd\nMumbai, Maharashtra\n"
        "https://www.naukri.com/job-listings-cybersecurity-analyst-acme-1\n\n"
        "Penetration Testing Intern\nBeta Secure Labs\nBengaluru, India\n"
        "https://www.linkedin.com/jobs/view/9876543210/\n"
    )

    def _client(self, body: str) -> FakeGmail:
        encoded = base64.urlsafe_b64encode(body.encode()).decode("ascii")
        client = FakeGmail()
        client.search_results = ["alert-portal-1"]
        client.messages = {"alert-portal-1": {
            "id": "alert-portal-1", "threadId": "t-portal",
            "snippet": body[:120],
            "payload": {"headers": [
                {"name": "From", "value": "alerts@naukri.com"},
                {"name": "To", "value": ACCOUNT},
                {"name": "Subject", "value": "Job alert: cybersecurity"},
            ], "body": {"data": encoded}},
        }}
        return client

    def test_s_portal_alert_block_is_imported_as_jobs(self, db, settings):
        gmail_auth._save_metadata(db, account=ACCOUNT)
        result = sync_alerts(db, settings, client=self._client(self.ALERT))
        assert result["imported"] == []
        assert len(result["parsed_jobs"]) == 2
        stored = {row["source_platform"] for row in db.query("SELECT source_platform FROM job")}
        assert stored == {"naukri", "linkedin"}
        job = db.one("SELECT * FROM job WHERE source_platform = 'naukri'")
        assert job["company_name"] == "Acme Technologies Pvt Ltd"
        assert job["location"] == "Mumbai, Maharashtra"
        assert job["application_url"].startswith("https://www.naukri.com/")

    def test_s_second_sync_does_not_duplicate_portal_jobs(self, db, settings):
        gmail_auth._save_metadata(db, account=ACCOUNT)
        sync_alerts(db, settings, client=self._client(self.ALERT))
        second = sync_alerts(db, settings, client=self._client(self.ALERT))
        assert all(item["action"] == "duplicate" for item in second["parsed_jobs"])
        assert db.count("job") == 2

    def test_t_scheduler_dry_run_stores_nothing(self, db, settings, monkeypatch):
        seen: dict[str, object] = {}

        def fake_scan(db_, settings_, *, limit_per_source=None, dry_run=False):
            seen["dry_run"] = dry_run
            seen["limit"] = limit_per_source
            return {"sources": 0, "seen": 0, "new": 0, "updated": 0, "failed": 0}

        monkeypatch.setattr("careerpilot.scheduler.scan_jobs", fake_scan)
        before = db.count("job")
        report = run_daily(db, settings, dry_run=True, scan_limit=5)
        assert report["dry_run"] is True
        assert seen["dry_run"] is True
        assert db.count("job") == before

    def test_t_connection_matrix_matches_the_dry_run_state(self, db, settings):
        data = connections.build(settings, db, probe_harness=False)
        gmail = next(row for row in data["rows"] if row["id"] == "gmail")
        assert gmail["connected"] is False
        scheduler = next(row for row in data["rows"] if row["id"] == "scheduler")
        assert scheduler["capabilities"]["enabled"] is False
        assert all(row["state"] in data["status_legend"] for row in data["rows"])
