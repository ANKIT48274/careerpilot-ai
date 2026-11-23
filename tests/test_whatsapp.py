"""WhatsApp notifications: disabled by default, template-only, never live in tests."""
from __future__ import annotations

import httpx
import pytest

from careerpilot import whatsapp

ENV = {
    whatsapp.ENABLED_FLAG: "true",
    whatsapp.PHONE_ID: "1234567890",
    whatsapp.TOKEN: "test-token-value",
    whatsapp.RECIPIENT: "+919800000000",
    whatsapp.TEMPLATE_DIGEST: "careerpilot_daily_digest",
    whatsapp.TEMPLATE_ALERT: "careerpilot_alert",
    whatsapp.TEMPLATE_LANG: "en",
}


@pytest.fixture()
def configured(monkeypatch):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    yield monkeypatch
    for key in ENV:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture()
def cleared(monkeypatch):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


class TestStatus:
    def test_disabled_by_default(self, cleared):
        state = whatsapp.status()
        assert state["enabled"] is False
        assert state["configured"] is False
        assert state["transport"] == "meta_cloud_api"
        assert state["web_automation"] is False

    def test_configured_reports_ready(self, configured):
        state = whatsapp.status()
        assert state["enabled"] is True
        assert state["configured"] is True
        assert state["missing"] == []
        assert state["issues"] == []
        assert state["ready_to_send"] is True
        assert state["templates"]["digest"] == "careerpilot_daily_digest"

    def test_malformed_recipient_is_reported_without_a_network_call(self, configured):
        configured.setenv(whatsapp.RECIPIENT, "98-0000")
        state = whatsapp.status()
        assert state["configured"] is True
        assert state["ready_to_send"] is False
        assert any("E.164" in issue for issue in state["issues"])

    def test_missing_templates_are_reported(self, configured):
        configured.delenv(whatsapp.TEMPLATE_DIGEST)
        configured.delenv(whatsapp.TEMPLATE_ALERT)
        state = whatsapp.status()
        assert state["ready_to_send"] is False
        assert any("template" in issue for issue in state["issues"])

    def test_status_never_contains_the_token(self, configured):
        serialized = repr(whatsapp.status())
        assert "test-token-value" not in serialized


class TestSendGates:
    def test_requires_confirmation(self, configured):
        with pytest.raises(ValueError, match="confirm='SEND'"):
            whatsapp.send_template("digest", ["1"], confirm="yes")

    def test_disabled_blocks_before_http(self, cleared):
        with pytest.raises(whatsapp.WhatsAppError, match="disabled"):
            whatsapp.send_template("digest", ["1"], confirm="SEND")

    def test_missing_credentials_block(self, configured):
        configured.delenv(whatsapp.PHONE_ID)
        with pytest.raises(whatsapp.WhatsAppError, match="not configured"):
            whatsapp.send_template("digest", ["1"], confirm="SEND")

    def test_missing_template_blocks(self, configured):
        configured.delenv(whatsapp.TEMPLATE_ALERT)
        with pytest.raises(whatsapp.WhatsAppError, match="template"):
            whatsapp.send_template("alert", ["1"], confirm="SEND")

    def test_unknown_kind_is_rejected(self, configured):
        with pytest.raises(whatsapp.WhatsAppError, match="Unknown template"):
            whatsapp.send_template("marketing", ["1"], confirm="SEND")


class TestTransport:
    def test_payload_is_a_template_message(self):
        payload = whatsapp.build_payload("+919800000000", "careerpilot_daily_digest", "en",
                                         ["3", "1", "2"])
        assert payload["messaging_product"] == "whatsapp"
        assert payload["type"] == "template"
        assert payload["template"]["name"] == "careerpilot_daily_digest"
        params = payload["template"]["components"][0]["parameters"]
        assert [p["text"] for p in params] == ["3", "1", "2"]

    def test_successful_send_records_notification(self, configured, db):
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            seen["body"] = request.read().decode()
            return httpx.Response(200, json={"messages": [{"id": "wamid.test"}]})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        result = whatsapp.send_template("digest", ["3", "1", "2"], confirm="SEND",
                                        db=db, client=client)
        assert result["message_id"] == "wamid.test"
        assert "graph.facebook.com" in seen["url"]
        assert seen["auth"] == "Bearer test-token-value"
        assert "careerpilot_daily_digest" in seen["body"]
        row = db.one("SELECT * FROM notification WHERE channel = 'whatsapp'")
        assert row is not None
        assert db.one("SELECT 1 FROM audit_event WHERE action = 'whatsapp.sent'")

    def test_api_error_is_reported(self, configured):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": {"message": "bad template"}})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(whatsapp.WhatsAppError, match="HTTP 400"):
            whatsapp.send_template("digest", ["1"], confirm="SEND", client=client)
