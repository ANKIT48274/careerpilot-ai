"""LinkedIn over Composio MCP: only verified reads are reported as working."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from careerpilot import connections, hiring_posts, linkedin
from careerpilot.db import Database
from careerpilot.store import get_preference, set_preference


def _config(tmp_path: Path, *, duplicate: bool = False, disabled: bool = False) -> Path:
    server = {"type": "remote", "url": "https://connect.composio.dev/mcp"}
    if disabled:
        server["disabled"] = True
    servers = {"composio": server}
    if duplicate:
        servers["composio-two"] = dict(server)
    path = tmp_path / "opencode.json"
    path.write_text(json.dumps({"mcp": {"servers": servers}}), encoding="utf-8")
    return path


CATALOG = {
    "source": "COMPOSIO_SEARCH_TOOLS",
    "tools": [
        {"slug": "LINKEDIN_WHO_AM_I", "toolkit": "linkedin", "kind": "read",
         "capabilities": ["identity"], "description": "Return the connected identity."},
        {"slug": "LINKEDIN_GET_MY_INFO", "toolkit": "linkedin", "kind": "read",
         "capabilities": ["identity", "profile"], "description": "Profile of the member."},
        {"slug": "LINKEDIN_GET_POST_CONTENT", "toolkit": "linkedin", "kind": "read",
         "capabilities": ["posts"], "description": "Read one post by URN."},
        {"slug": "LINKEDIN_CREATE_LINKED_IN_POST", "toolkit": "linkedin", "kind": "write",
         "capabilities": ["posts"], "description": "Publish a post."},
        {"slug": "LINKEDIN_DELETE_POST", "toolkit": "linkedin", "kind": "write",
         "capabilities": ["posts"], "description": "Delete a post."},
    ],
}

CONNECTION = {
    "composio": {
        "authenticated_at": "2026-11-18T12:00:00+05:30",
        "server": "composio",
        "url": "https://connect.composio.dev/mcp",
        "access_token": "must-not-be-stored",
    },
    "linkedin": {
        "authorized_at": "2026-11-18T12:05:00+05:30",
        "account_id": "linkedin_test",
        "scopes": ["openid", "profile", "email"],
    },
    "identity": {
        "verified": True,
        "verified_at": "2026-11-18T12:06:00+05:30",
        "tool": "LINKEDIN_WHO_AM_I",
        "name": "Test Candidate",
        "email": "candidate@example.com",
        "headline": "Security analyst",
    },
}


class TestOpenCodeConfig:
    def test_v2_server_is_found(self, tmp_path):
        state = linkedin.opencode_mcp(_config(tmp_path))
        assert state["valid"] is True
        assert state["composio"]["name"] == "composio"
        assert state["duplicates"] == 0

    def test_a_second_composio_server_is_counted(self, tmp_path):
        state = linkedin.opencode_mcp(_config(tmp_path, duplicate=True))
        assert state["duplicates"] == 1

    def test_disabled_server_is_not_active(self, db, tmp_path):
        state = linkedin.opencode_mcp(_config(tmp_path, disabled=True))
        assert state["composio"]["disabled"] is True
        report = linkedin.status(db, config_path=_config(tmp_path, disabled=True))
        gateway = next(item for item in report["states"] if item["id"] == "composio_mcp")
        assert gateway["state"] == "BLOCKED"

    def test_invalid_json_is_reported_not_crashed(self, tmp_path):
        path = tmp_path / "opencode.json"
        path.write_text("{not json", encoding="utf-8")
        state = linkedin.opencode_mcp(path)
        assert state["valid"] is False
        assert state["error"]


class TestNothingIsClaimedWithoutEvidence:
    def test_empty_state_is_partially_available(self, db, tmp_path):
        report = linkedin.status(db, config_path=_config(tmp_path))
        states = {item["id"]: item["state"] for item in report["states"]}
        assert states["composio_mcp"] == "CONFIGURED"
        assert states["linkedin_oauth"] == "BLOCKED"
        assert states["account_identity"] == "BLOCKED"
        assert states["profile_retrieval"] == "NOT_AVAILABLE"
        assert states["job_discovery"] == "NOT_AVAILABLE"
        assert states["recruiter_messaging"] == "NOT_AVAILABLE"
        assert states["application_submission"] == "NOT_AVAILABLE"
        assert linkedin.overall_state(report) == "PARTIALLY_AVAILABLE"
        assert report["missing"]

    def test_connection_row_never_claims_connected_without_oauth(self, db, settings, tmp_path,
                                                                 monkeypatch):
        monkeypatch.setenv(linkedin.ENV_CONFIG, str(_config(tmp_path)))
        row = next(item for item in connections.build(settings, db, probe_harness=False)["rows"]
                   if item["id"] == "linkedin")
        assert row["state"] == "PARTIALLY_AVAILABLE"
        assert row["connected"] is False
        assert row["authorized"] is False
        assert row["missing"]
        assert row["capabilities"]["LinkedIn OAuth"]["state"] == "BLOCKED"


class TestCatalog:
    def test_catalogue_is_stored_with_read_and_write_lists(self, db):
        result = linkedin.record_catalog(db, CATALOG, confirm="RECORD")
        assert result["counts"] == {"read": 3, "write": 2, "unknown": 0}
        assert "LINKEDIN_GET_MY_INFO" in result["read_slugs"]
        assert "LINKEDIN_DELETE_POST" in result["write_slugs"]

    def test_a_write_slug_cannot_be_labelled_read(self, db):
        payload = {"tools": [{"slug": "LINKEDIN_CREATE_LINKED_IN_POST",
                              "toolkit": "linkedin", "kind": "read",
                              "capabilities": ["posts"]}]}
        with pytest.raises(linkedin.LinkedInError):
            linkedin.record_catalog(db, payload, confirm="RECORD")

    def test_company_and_media_tags_are_valid(self, db):
        result = linkedin.record_catalog(db, {"tools": [
            {"slug": "LINKEDIN_GET_COMPANY_INFO", "toolkit": "linkedin",
             "kind": "read", "capabilities": ["company"]},
            {"slug": "LINKEDIN_GET_IMAGES", "toolkit": "linkedin",
             "kind": "read", "capabilities": ["media"]},
        ]}, confirm="RECORD")
        assert result["counts"]["read"] == 2

    def test_empty_catalogue_is_refused(self, db):
        with pytest.raises(linkedin.LinkedInError):
            linkedin.record_catalog(db, {"tools": []}, confirm="RECORD")

    def test_confirmation_is_required(self, db):
        with pytest.raises(linkedin.LinkedInError):
            linkedin.record_catalog(db, CATALOG, confirm="yes")


class TestConnectionRecord:
    def test_secrets_are_dropped_before_storage(self, db):
        result = linkedin.record_connection(db, CONNECTION, confirm="RECORD")
        assert result["redacted"]
        stored = json.dumps(get_preference(db, linkedin.PREFERENCE_KEY))
        assert "must-not-be-stored" not in stored

    def test_identity_before_authorization_is_refused(self, db):
        payload = {"identity": {"verified": True, "tool": "LINKEDIN_WHO_AM_I"}}
        with pytest.raises(linkedin.LinkedInError):
            linkedin.record_connection(db, payload, confirm="RECORD")

    def test_authorized_account_verifies_identity(self, db, tmp_path):
        linkedin.record_catalog(db, CATALOG, confirm="RECORD")
        linkedin.record_connection(db, CONNECTION, confirm="RECORD")
        report = linkedin.status(db, config_path=_config(tmp_path))
        states = {item["id"]: item["state"] for item in report["states"]}
        assert report["oauth"]["authorized"] is True
        assert states["account_identity"] == "LIVE_TESTED"
        assert states["profile_retrieval"] == "AUTHORIZED"
        assert states["post_retrieval"] == "AUTHORIZED"
        assert report["account"]["email"] != "candidate@example.com"
        assert "***" in report["account"]["email"]

    def test_connection_row_agrees_with_the_states(self, db, settings, tmp_path, monkeypatch):
        monkeypatch.setenv(linkedin.ENV_CONFIG, str(_config(tmp_path)))
        linkedin.record_catalog(db, CATALOG, confirm="RECORD")
        linkedin.record_connection(db, CONNECTION, confirm="RECORD")
        row = next(item for item in connections.build(settings, db, probe_harness=False)["rows"]
                   if item["id"] == "linkedin")
        # The identity read is a real call, but post and job rows are not live.
        assert row["state"] == "PARTIALLY_AVAILABLE"
        assert row["connected"] is True
        assert row["authorized"] is True
        assert row["live_tested"] is True
        assert row["capabilities"]["Profile retrieval"]["state"] == "AUTHORIZED"


class TestLiveTests:
    def _ready(self, db):
        linkedin.record_catalog(db, CATALOG, confirm="RECORD")
        linkedin.record_connection(db, CONNECTION, confirm="RECORD")

    def test_a_read_call_is_recorded_and_promotes_the_capability(self, db, tmp_path):
        self._ready(db)
        linkedin.record_live_test(db, {
            "capability": "profile_retrieval",
            "tool": "LINKEDIN_GET_MY_INFO",
            "ok": True,
            "evidence": "returned name and headline",
            "observed_fields": ["name", "headline"],
        }, confirm="RECORD")
        report = linkedin.status(db, config_path=_config(tmp_path))
        states = {item["id"]: item["state"] for item in report["states"]}
        assert states["profile_retrieval"] == "LIVE_TESTED"
        # No job tool in this catalogue, so the platform row stays partial.
        assert linkedin.overall_state(report) == "PARTIALLY_AVAILABLE"

    def test_a_tool_outside_the_catalogue_is_refused(self, db):
        self._ready(db)
        with pytest.raises(linkedin.LinkedInError):
            linkedin.record_live_test(db, {
                "capability": "post_retrieval",
                "tool": "LINKEDIN_GET_POST_CONTENT_V2",
                "ok": True, "evidence": "x"}, confirm="RECORD")

    def test_a_write_tool_is_never_a_test(self, db):
        self._ready(db)
        with pytest.raises(linkedin.LinkedInError):
            linkedin.record_live_test(db, {
                "capability": "post_retrieval",
                "tool": "LINKEDIN_CREATE_LINKED_IN_POST",
                "ok": True, "evidence": "posted"}, confirm="RECORD")

    def test_success_needs_evidence(self, db):
        self._ready(db)
        with pytest.raises(linkedin.LinkedInError):
            linkedin.record_live_test(db, {
                "capability": "profile_retrieval",
                "tool": "LINKEDIN_GET_MY_INFO",
                "ok": True}, confirm="RECORD")

    def test_a_job_tool_is_reported_but_never_called_here(self, db, tmp_path):
        linkedin.record_catalog(db, {"tools": [{
            "slug": "JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS",
            "toolkit": "job_search", "kind": "read",
            "capabilities": ["job_search"], "auth": "composio_instant",
            "paid": True,
        }]}, confirm="RECORD")
        linkedin.record_connection(db, CONNECTION, confirm="RECORD")
        report = linkedin.status(db, config_path=_config(tmp_path))
        state = next(item for item in report["states"] if item["id"] == "job_discovery")
        assert state["state"] == "CONNECTED"
        assert "third-party" in state["detail"]
        assert "paid" in state["detail"]

    def test_a_failed_read_call_blocks_the_row_with_its_reason(self, db, tmp_path):
        self._ready(db)
        linkedin.record_live_test(db, {
            "capability": "post_retrieval",
            "tool": "LINKEDIN_GET_POST_CONTENT",
            "ok": False,
            "evidence": "403 Forbidden: no permission to access this post",
        }, confirm="RECORD")
        report = linkedin.status(db, config_path=_config(tmp_path))
        state = next(item for item in report["states"] if item["id"] == "post_retrieval")
        assert state["state"] == "BLOCKED"
        assert "403" in state["detail"]
        assert any("403" in reason for reason in report["missing"])
        assert linkedin.overall_state(report) == "PARTIALLY_AVAILABLE"

    def test_a_paid_job_tool_that_refused_is_blocked_not_connected(self, db, tmp_path):
        linkedin.record_catalog(db, {"tools": [{
            "slug": "JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS",
            "toolkit": "job_search", "kind": "read",
            "capabilities": ["job_search"], "auth": "composio_instant",
            "paid": True,
        }]}, confirm="RECORD")
        linkedin.record_connection(db, CONNECTION, confirm="RECORD")
        linkedin.record_live_test(db, {
            "capability": "job_discovery",
            "tool": "JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS",
            "ok": False,
            "evidence": "wallet is out of credits, so Instant calls are paused",
        }, confirm="RECORD")
        report = linkedin.status(db, config_path=_config(tmp_path))
        state = next(item for item in report["states"] if item["id"] == "job_discovery")
        assert state["state"] == "BLOCKED"
        assert "credits" in state["detail"]

    def test_a_later_success_replaces_the_failure(self, db, tmp_path):
        self._ready(db)
        linkedin.record_live_test(db, {
            "capability": "post_retrieval", "tool": "LINKEDIN_GET_POST_CONTENT",
            "ok": False, "evidence": "403 Forbidden"}, confirm="RECORD")
        linkedin.record_live_test(db, {
            "capability": "post_retrieval", "tool": "LINKEDIN_GET_POST_CONTENT",
            "ok": True, "evidence": "returned text, author and created time",
            "observed_fields": ["text", "author", "createdAt"]}, confirm="RECORD")
        report = linkedin.status(db, config_path=_config(tmp_path))
        state = next(item for item in report["states"] if item["id"] == "post_retrieval")
        assert state["state"] == "LIVE_TESTED"


class TestImports:
    def test_hiring_post_is_stored_as_a_linkedin_job(self, db, settings):
        post = hiring_posts.parse_post(
            "Hiring SOC Analyst L1 at Acme Security in Bengaluru. "
            "Send your resume to jobs@acmesecurity.example",
            settings=settings,
            source_url="https://www.linkedin.com/posts/acme-hiring-soc-analyst")
        first = hiring_posts.record_post(db, settings, post, actor="test",
                                         source_platform="linkedin")
        assert db.count("job") == 1
        row = db.one("SELECT source_platform FROM job WHERE id = ?", (first["job_id"],))
        assert row["source_platform"] == "linkedin"
        second = hiring_posts.record_post(db, settings, post, actor="test",
                                          source_platform="linkedin")
        assert db.count("job") == 1

    def test_human_report_names_every_state(self, db, tmp_path):
        report = linkedin.status(db, config_path=_config(tmp_path))
        text = linkedin.human_report(report)
        for label in linkedin.CAPABILITY_LABELS.values():
            assert label in text
        assert "no Composio key" in report["backend"]
