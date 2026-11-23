"""Job-alert email ingestion: read-only, dry-run safe, no portal fetching."""
from __future__ import annotations

import base64

import pytest

from careerpilot.gmail import alerts
from careerpilot.gmail.auth import GmailAuthError, _save_metadata
from careerpilot.models import DiscoveredJob

ACCOUNT = "candidate@example.test"

ALERT_BODY = """\
New jobs matching your alert.

VAPT Intern - https://boards.greenhouse.io/acmesecurity/jobs/9
Penetration Tester - https://jobs.lever.co/acme/abc-123
SOC Analyst L1 - https://www.naukri.com/job-listings-soc-analyst-1
"""


def _message(message_id: str, *, subject: str = "Job alert: cybersecurity",
             body: str = ALERT_BODY, sender: str = "alerts@naukri.com",
             thread: str = "thread-1") -> dict:
    encoded = base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii")
    return {
        "id": message_id,
        "threadId": thread,
        "snippet": body[:120],
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "To", "value": ACCOUNT},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": "2026-11-16T08:30:00+05:30"},
            ],
            "mimeType": "text/plain",
            "body": {"data": encoded},
        },
    }


class FakeAlertClient:
    def __init__(self, messages):
        self.messages = {m["id"]: m for m in messages}
        self.queries: list[str] = []
        self.fetched: list[str] = []

    def search_message_ids(self, query: str, *, max_results: int = 20) -> list[str]:
        self.queries.append(query)
        return list(self.messages)[:max_results]

    def get_message(self, message_id: str) -> dict:
        self.fetched.append(message_id)
        return self.messages[message_id]


@pytest.fixture()
def connected(db):
    _save_metadata(db, account=ACCOUNT)
    return db


def _discovered(url: str, *, email: str | None = None, title: str | None = None) -> DiscoveredJob:
    heading = title or ("Penetration Tester" if "lever" in url else "VAPT Intern")
    description = f"{heading}. Python and Linux. Apply through the employer site."
    if email:
        description += f"\nSend your resume to {email} by 30 November."
    return DiscoveredJob(
        source_platform="manual",
        source_url=url,
        official_url=url,
        application_url=url,
        title=heading,
        company_name="Acme Security",
        location="Pune, India",
        description=description,
    )


class TestGuards:
    def test_unknown_account_is_refused(self, db, settings):
        with pytest.raises(GmailAuthError, match="account is unknown"):
            alerts.sync_alerts(db, settings, client=FakeAlertClient([]))

    def test_nothing_is_fetched_when_no_alerts_match(self, connected, settings):
        client = FakeAlertClient([])
        result = alerts.sync_alerts(connected, settings, client=client)
        assert result["messages"] == 0
        assert result["imported"] == []
        assert client.fetched == []


class TestDryRun:
    def test_dry_run_writes_nothing(self, connected, settings):
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client, dry_run=True)
        assert result["dry_run"] is True
        assert result["messages"] == 1
        assert connected.count("gmail_message") == 0
        assert connected.count("job") == 0
        assert result["deferred_imports"]
        assert all(item["reason"] == "dry run" for item in result["deferred_imports"])

    def test_dry_run_still_reports_the_links(self, connected, settings):
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client, dry_run=True)
        kinds = {item["kind"] for item in result["deferred_imports"]}
        assert {"greenhouse", "lever"} <= kinds
        assert any(item["kind"] == "restricted" for item in result["manual_actions"])


class TestIngestion:
    def test_alert_message_is_stored_as_job_alert(self, connected, settings, monkeypatch):
        monkeypatch.setattr(alerts.ManualImportConnector, "import_url",
                            lambda self, url: [_discovered(url)], raising=True)
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client)
        assert result["new_messages"] == 1
        row = connected.one("SELECT * FROM gmail_message WHERE message_id = 'm1'")
        assert row["category"] == "job_alert"
        assert row["direction"] == "inbound"
        assert row["account"] == ACCOUNT
        assert row["from_addr"] == "alerts@naukri.com"
        assert len(row["snippet"]) <= alerts.SNIPPET_LIMIT

    def test_ats_links_become_jobs(self, connected, settings, monkeypatch):
        monkeypatch.setattr(alerts.ManualImportConnector, "import_url",
                            lambda self, url: [_discovered(url)], raising=True)
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client)
        assert len(result["imported"]) == 2  # greenhouse + lever
        assert connected.count("job") == 2
        assert all(item["application_email"] is None for item in result["imported"])

    def test_published_email_is_recorded_at_import(self, connected, settings, monkeypatch):
        monkeypatch.setattr(
            alerts.ManualImportConnector, "import_url",
            lambda self, url: [_discovered(url, email="careers@acme.test")], raising=True)
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client)
        assert result["imported"][0]["application_email"] == "careers@acme.test"
        assert connected.count("recruiter_contact") >= 1

    def test_restricted_portal_is_never_fetched(self, connected, settings, monkeypatch):
        def explode(self, url):
            raise AssertionError(f"should not fetch {url}")

        monkeypatch.setattr(alerts.ManualImportConnector, "import_url", explode, raising=True)
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client)
        restricted = [item for item in result["manual_actions"] if item["kind"] == "restricted"]
        assert restricted
        assert "naukri" in restricted[0]["url"]

    def test_import_cap_is_enforced(self, connected, settings, monkeypatch):
        monkeypatch.setattr(alerts.ManualImportConnector, "import_url",
                            lambda self, url: [_discovered(url)], raising=True)
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client, max_imports=1)
        capped = [item for item in result["deferred_imports"]
                  if item["reason"] == "import cap reached"]
        assert capped
        assert len(result["imported"]) == 1

    def test_two_listings_in_one_indeed_alert_become_two_jobs(self, connected, settings):
        body = (
            "Indeed Job Alert\n"
            "2 new jobs\n\n"
            "Penetration Tester\n"
            "Acme Innovations - Pune, Maharashtra\n"
            "Rs 30,000 - Rs 50,000 a month\n"
            "https://in.indeed.com/rc/clk/dl?jk=aaaa1111&from=ja&qd=one\n\n"
            "SOC Analyst\n"
            "Beta Systems - Bhopal, Madhya Pradesh\n"
            "https://in.indeed.com/rc/clk/dl?jk=bbbb2222&from=ja&qd=two\n"
        )
        client = FakeAlertClient([_message("m1", body=body,
                                           sender="Indeed <donotreply@jobalert.indeed.com>")])
        result = alerts.sync_alerts(connected, settings, client=client, max_imports=10)
        stored = result["parsed_jobs"]
        assert len(stored) == 2
        assert {item["action"] for item in stored} == {"new"}
        assert len({item["job_id"] for item in stored}) == 2

    def test_import_failure_does_not_abort_the_run(self, connected, settings, monkeypatch):
        def flaky(self, url):
            if "lever" in url:
                raise RuntimeError("temporary failure")
            return [_discovered(url)]

        monkeypatch.setattr(alerts.ManualImportConnector, "import_url", flaky, raising=True)
        client = FakeAlertClient([_message("m1")])
        result = alerts.sync_alerts(connected, settings, client=client)
        assert len(result["imported"]) == 1
        assert any("temporary failure" in item["reason"] for item in result["manual_actions"])

    def test_second_sync_does_not_duplicate_the_message(self, connected, settings, monkeypatch):
        monkeypatch.setattr(alerts.ManualImportConnector, "import_url",
                            lambda self, url: [_discovered(url)], raising=True)
        client = FakeAlertClient([_message("m1")])
        alerts.sync_alerts(connected, settings, client=client)
        second = alerts.sync_alerts(connected, settings, client=client)
        assert second["new_messages"] == 0
        assert connected.count("gmail_message") == 1

    def test_sync_is_audited(self, connected, settings, monkeypatch):
        monkeypatch.setattr(alerts.ManualImportConnector, "import_url",
                            lambda self, url: [_discovered(url)], raising=True)
        alerts.sync_alerts(connected, settings, client=FakeAlertClient([_message("m1")]))
        assert connected.one(
            "SELECT 1 FROM audit_event WHERE action = 'gmail.alerts_synced'")

    def test_custom_query_is_passed_through(self, connected, settings):
        client = FakeAlertClient([])
        result = alerts.sync_alerts(connected, settings, client=client,
                                    query="from:cutshort newer_than:2d")
        assert result["query"] == "from:cutshort newer_than:2d"
        assert client.queries == ["from:cutshort newer_than:2d"]

    def test_default_query_is_narrow(self):
        assert "newer_than:7d" in alerts.DEFAULT_QUERY
        assert "naukri" in alerts.DEFAULT_QUERY
        assert "subject:" in alerts.DEFAULT_QUERY

    def test_a_digest_is_not_capped_to_five_jobs(self, connected, settings):
        body = "Indeed Job Alert\n10 new jobs\n\n" + "\n\n".join(
            f"Penetration Tester {n}\nAcme Innovations - Pune, Maharashtra\n"
            f"https://in.indeed.com/rc/clk/dl?jk=job{n:04d}&from=ja&qd=t{n}"
            for n in range(1, 11)
        )
        client = FakeAlertClient([_message("m1", body=body,
                                           sender="Indeed <donotreply@jobalert.indeed.com>")])
        result = alerts.sync_alerts(connected, settings, client=client)
        assert len(result["parsed_jobs"]) == 10
        assert connected.count("job") == 10
        assert not [item for item in result["deferred_imports"]
                    if item["reason"] == "import cap reached"]

    def test_duplicates_do_not_consume_the_import_budget(self, connected, settings):
        # Structured alert listings only: the body carries title, company and
        # location, so nothing is fetched over the network. A second sync of the
        # same digest must re-detect every posting as a duplicate without
        # spending the per-message import budget on them.
        body = "Indeed Job Alert\n3 new jobs\n\n" + "\n\n".join(
            f"Penetration Tester {n}\nAcme Innovations - Pune, Maharashtra\n"
            f"https://in.indeed.com/rc/clk/dl?jk=job{n:04d}&from=ja&qd=t{n}"
            for n in range(1, 4)
        )
        client = FakeAlertClient([_message("m1", body=body,
                                           sender="Indeed <donotreply@jobalert.indeed.com>")])
        alerts.sync_alerts(connected, settings, client=client)
        second = alerts.sync_alerts(connected, settings, client=client, max_imports=1)
        assert connected.count("job") == 3
        assert [item["action"] for item in second["parsed_jobs"]] == ["duplicate"] * 3
        assert not [item for item in second["deferred_imports"]
                    if item["reason"] == "import cap reached"]


class TestParsing:
    def test_headers_are_lowercased(self):
        headers = alerts._headers(_message("m1"))
        assert headers["subject"] == "Job alert: cybersecurity"
        assert headers["from"] == "alerts@naukri.com"

    def test_links_are_extracted_and_trimmed(self):
        links = alerts.extract_links("See https://jobs.lever.co/acme/abc, and https://x.test/a.")
        assert links == ["https://jobs.lever.co/acme/abc", "https://x.test/a"]

    def test_body_text_is_decoded(self):
        assert "VAPT Intern" in alerts.message_text(_message("m1"))

    def test_html_parts_are_walked(self):
        encoded = base64.urlsafe_b64encode(b"<b>Naukri</b>").decode("ascii")
        message = {
            "payload": {
                "mimeType": "multipart/alternative",
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": ""}},
                    {"mimeType": "text/html", "body": {"data": encoded}},
                ],
            }
        }
        assert "Naukri" in alerts.message_text(message)

    def test_classify_link_uses_config_hosts(self, settings):
        sources = settings.sources
        assert alerts.classify_link("https://boards.greenhouse.io/acme/jobs/1", sources) \
            == "greenhouse"
        assert alerts.classify_link("https://www.naukri.com/job/1", sources) == "restricted"
        assert alerts.classify_link("https://example.test/job/1", sources) == "other"


class TestAlertQuery:
    """The Gmail search must match job alerts, not newsletters."""

    def test_newsletter_senders_are_excluded(self):
        query = alerts.DEFAULT_QUERY
        assert "-from:(newsletters-noreply@linkedin.com" in query
        assert "messaging-digest-noreply@linkedin.com" in query

    def test_real_alert_senders_are_included(self):
        query = alerts.DEFAULT_QUERY
        assert "jobalert.indeed.com" in query
        assert "match.indeed.com" in query
        assert "jobalerts-noreply@linkedin.com" in query
        assert "naukri" in query

    def test_it_stays_inside_the_seven_day_window(self):
        assert alerts.DEFAULT_QUERY.startswith("newer_than:7d")
