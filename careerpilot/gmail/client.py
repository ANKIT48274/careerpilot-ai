"""Thin Gmail API wrapper.

Only the calls CareerPilot needs are wrapped: profile, send, thread metadata.
The wrapper exists so tests can inject a fake and so the rest of the package
never touches the discovery client directly.
"""
from __future__ import annotations

from typing import Any

GMAIL_SCOPES = {
    "send": "https://www.googleapis.com/auth/gmail.send",
    "readonly": "https://www.googleapis.com/auth/gmail.readonly",
}


class GmailClient:
    def __init__(self, service: Any):
        self.service = service

    def profile_email(self) -> str | None:
        data = self.service.users().getProfile(userId="me").execute()
        email = (data or {}).get("emailAddress")
        return str(email).strip() if email else None

    def send_raw(self, raw: str) -> dict[str, Any]:
        return self.service.users().messages().send(
            userId="me", body={"raw": raw}).execute() or {}

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        return self.service.users().threads().get(
            userId="me", id=thread_id, format="metadata",
            metadataHeaders=["From", "To", "Subject", "Date"],
        ).execute() or {}

    def search_message_ids(self, query: str, *, max_results: int = 20) -> list[str]:
        data = self.service.users().messages().list(
            userId="me", q=query, maxResults=max_results,
        ).execute() or {}
        return [str(item["id"]) for item in data.get("messages") or [] if item.get("id")]

    def get_message(self, message_id: str) -> dict[str, Any]:
        return self.service.users().messages().get(
            userId="me", id=message_id, format="full",
        ).execute() or {}


def build_client(credentials: Any) -> GmailClient:
    from googleapiclient.discovery import build

    service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
    return GmailClient(service)
