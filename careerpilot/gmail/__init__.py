"""Gmail integration: OAuth, sending and reply detection.

Importing this package performs no network calls and reads no secrets. Every
function requires an explicit call.
"""
from .auth import (
    SCOPES,
    SEND_FLAG,
    GmailAuthError,
    GmailError,
    GmailNotConfigured,
    client_file_path,
    connect,
    connected_client,
    connection_metadata,
    load_credentials,
    revoke,
    status,
    token_path,
)
from .replies import sync_replies
from .send import build_raw_message, send_draft, send_flag_enabled

__all__ = [
    "SCOPES",
    "SEND_FLAG",
    "GmailError",
    "GmailAuthError",
    "GmailNotConfigured",
    "client_file_path",
    "connect",
    "connected_client",
    "connection_metadata",
    "load_credentials",
    "revoke",
    "status",
    "token_path",
    "sync_replies",
    "build_raw_message",
    "send_draft",
    "send_flag_enabled",
]
