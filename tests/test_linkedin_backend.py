"""The Python backend link: read-only, allow-listed and secret-free."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from careerpilot import connections, linkedin, linkedin_backend as backend
from careerpilot.store import get_preference

KEY = "ak_test_1234567890abcdef"


def _accounts(items):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == KEY
        return httpx.Response(200, json={"items": items})
    return handler


def _router(requests: list[httpx.Request], *, accounts=None, execute_status=200,
            execute_body=None):
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/connected_accounts"):
            return httpx.Response(200, json={"items": accounts or []})
        if "LINKEDIN_WHO_AM_I" in request.url.path:
            if execute_body is not None:
                return httpx.Response(execute_status, json=execute_body)
            return httpx.Response(200, json={
                "successful": True, "error": None,
                "data": {"email": "candidate@example.com", "name": "Test Candidate",
                         "sub": "sub_1"}})
        return httpx.Response(200, json={"successful": True, "error": None,
                                         "data": {"firstName": "Test",
                                                  "headline": "Security analyst"}})
    return handler


ACTIVE = [{"id": "ca_active", "status": "ACTIVE", "toolkit": {"slug": "linkedin"}}]


class TestCredentials:
    def test_no_key_means_not_configured(self, db):
        state = backend.status(db)
        assert state["state"] == "NOT_CONFIGURED"
        assert state["configured"] is False

    def test_key_file_is_read_and_masked(self, db, tmp_path, monkeypatch):
        path = tmp_path / "key"
        path.write_text(KEY + "\n", encoding="utf-8")
        monkeypatch.setenv(backend.ENV_KEY_FILE, str(path))
        assert backend.api_key() == KEY
        assert backend.key_source() == "file"
        assert KEY not in backend.mask_secret(KEY)

    def test_environment_key_wins(self, db, tmp_path, monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, KEY)
        assert backend.api_key() == KEY
        assert backend.key_source() == "env"


class TestAllowList:
    def test_write_slug_is_refused_before_any_request(self, db):
        calls: list[httpx.Request] = []

        def handler(request):  # pragma: no cover - must never run
            calls.append(request)
            raise AssertionError("no HTTP request may be made for a write slug")

        with pytest.raises(backend.BackendError):
            backend.execute("LINKEDIN_CREATE_LINKED_IN_POST", {}, key=KEY,
                            transport=httpx.MockTransport(handler))
        assert calls == []

    def test_paid_job_tool_is_not_in_the_allow_list(self, db):
        with pytest.raises(backend.BackendError):
            backend.execute("JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS", {}, key=KEY)

    def test_unknown_slug_is_refused(self, db):
        with pytest.raises(backend.BackendError):
            backend.execute("LINKEDIN_SOMETHING_ELSE", {}, key=KEY)

    def test_legacy_consumer_key_is_routed_to_mcp(self, db):
        assert backend.key_kind("ck_workspace_key") == backend.AUTH_MCP
        assert backend.key_kind("ak_project_key") == backend.AUTH_REST

    def test_user_key_is_refused_with_guidance(self, db):
        with pytest.raises(backend.BackendError) as err:
            backend.execute("LINKEDIN_WHO_AM_I", {}, key="uak_user_key")
        assert "ak_" in str(err.value) and "ck_" in str(err.value)


class TestConnect:
    def test_connect_discovers_the_account_and_never_stores_the_key(
            self, db, monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, KEY)
        requests: list[httpx.Request] = []
        result = backend.connect(db, transport=httpx.MockTransport(
            _router(requests, accounts=ACTIVE)))
        assert result["connected"] is True
        assert result["account_id"] == "ca_active"
        assert result["identity"]["email"] == "candidate@example.com"
        stored = json.dumps(get_preference(db, backend.PREFERENCE_KEY))
        assert KEY not in stored
        assert "ca_active" in stored
        assert backend.status(db)["state"] == "CONNECTED"

    def test_connect_without_an_active_account_is_refused(self, db, monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, KEY)
        with pytest.raises(backend.BackendError):
            backend.connect(db, transport=httpx.MockTransport(_router([], accounts=[])))

    def test_connect_needs_a_key(self, db):
        with pytest.raises(backend.BackendError) as err:
            backend.connect(db, transport=httpx.MockTransport(_router([])))
        assert "Composio key" in str(err.value)

    def test_a_401_error_never_echoes_the_key(self, db, monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, KEY)
        body = {"error": f"invalid key {KEY}"}
        with pytest.raises(backend.BackendError) as err:
            backend.connect(db, transport=httpx.MockTransport(
                _router([], accounts=ACTIVE, execute_status=401, execute_body=body)))
        assert KEY not in str(err.value)
        assert "***" in str(err.value)

    def test_backend_status_makes_no_network_call(self, db, monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, KEY)
        backend.connect(db, transport=httpx.MockTransport(
            _router([], accounts=ACTIVE)))
        monkeypatch.setenv(backend.ENV_BASE, "http://127.0.0.1:9")
        state = backend.status(db)
        assert state["state"] == "CONNECTED"
        assert state["identity"]["email"] != "candidate@example.com"
        assert "***" in state["identity"]["email"]


class TestMcpTransport:
    CK = "ck_workspace_test_key"

    def _handler(self, requests, *, fail=False):
        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            body = json.loads(request.content)
            method = body.get("method")
            if method == "initialize":
                message = {"jsonrpc": "2.0", "id": body["id"], "result": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mock", "version": "1"}}}
                return httpx.Response(
                    200, headers={"content-type": "text/event-stream"},
                    text=f"event: message\ndata: {json.dumps(message)}\n\n")
            if method == "notifications/initialized":
                return httpx.Response(202)
            if method == "tools/call":
                assert body["params"]["name"] == "COMPOSIO_MULTI_EXECUTE_TOOL"
                inner = {
                    "successful": not fail,
                    "error": "boom" if fail else None,
                    "data": {"results": [{
                        "tool_slug": "LINKEDIN_WHO_AM_I",
                        "response": {
                            "successful": not fail,
                            "data": {"email": "candidate@example.com",
                                     "name": "Test Candidate", "sub": "sub_1"},
                            "error": "no permission" if fail else None}}]},
                    "log_id": "log_mock"}
                message = {"jsonrpc": "2.0", "id": body["id"],
                           "result": {"content": [{"type": "text",
                                                   "text": json.dumps(inner)}],
                                      "isError": False}}
                return httpx.Response(
                    200, headers={"content-type": "text/event-stream"},
                    text=f"event: message\ndata: {json.dumps(message)}\n\n")
            raise AssertionError(f"unexpected method {method}")
        return handler

    def test_consumer_key_connects_over_mcp(self, db, monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, self.CK)
        requests: list[httpx.Request] = []
        result = backend.connect(db, transport=httpx.MockTransport(
            self._handler(requests)))
        assert result["auth"] == backend.AUTH_MCP
        assert result["identity"]["email"] == "candidate@example.com"
        assert all(r.headers.get("x-consumer-api-key") == self.CK for r in requests)
        assert all("x-api-key" not in r.headers for r in requests)
        stored = json.dumps(get_preference(db, backend.PREFERENCE_KEY))
        assert self.CK not in stored
        assert backend.status(db)["state"] == "CONNECTED"
        assert "consumer key" in backend.human_line(backend.status(db))

    def test_mcp_tool_error_is_not_a_success(self, db, monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, self.CK)
        with pytest.raises(backend.BackendError) as err:
            backend.connect(db, transport=httpx.MockTransport(
                self._handler([], fail=True)))
        assert "no permission" in str(err.value)

    def test_write_slug_never_reaches_the_mcp_server(self, db):
        requests: list[httpx.Request] = []
        with pytest.raises(backend.BackendError):
            backend.execute("LINKEDIN_CREATE_LINKED_IN_POST", {},
                            key=self.CK,
                            transport=httpx.MockTransport(self._handler(requests)))
        assert requests == []


class TestDashboard:
    def test_connected_backend_is_visible_on_both_rows(self, db, settings, tmp_path,
                                                       monkeypatch):
        monkeypatch.setenv(backend.ENV_KEY, KEY)
        monkeypatch.setenv(linkedin.ENV_CONFIG, str(tmp_path / "missing.json"))
        backend.connect(db, transport=httpx.MockTransport(_router([], accounts=ACTIVE)))
        rows = {row["id"]: row for row in
                connections.build(settings, db, probe_harness=False)["rows"]}
        assert rows["linkedin"]["state"] == "PARTIALLY_AVAILABLE"
        assert rows["linkedin"]["linkedin"]["backend_detail"]["connected"] is True
        assert "REST API" in rows["linkedin"]["linkedin"]["backend"]
        assert rows["composio"]["capabilities"]["backend_mcp_calls"] is False
        assert rows["composio"]["capabilities"]["backend_rest_calls"] is True

    def test_linkedin_report_names_the_backend_state(self, db, tmp_path):
        report = linkedin.status(db, config_path=tmp_path / "missing.json")
        assert report["backend_detail"]["state"] == "NOT_CONFIGURED"
        assert "no Composio key" in report["backend"]
