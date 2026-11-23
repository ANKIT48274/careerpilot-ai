"""Read an employer's application security code from the candidate's Gmail.

Greenhouse (and some other ATS forms) verify a submission by emailing an
8-character code to the address in the form. The mailbox belongs to the
candidate and the code is the employer's own check, so reading it back is the
intended flow — not a captcha bypass.

The code itself is returned to the caller and never logged or printed.
"""
from __future__ import annotations

import html
import re
import time
from typing import Any

from .alerts import message_text
from .auth import connected_client

QUERY = ('newer_than:1d (from:greenhouse OR from:greenhouse-mail.io '
         'OR subject:("security code" OR "verification code" OR "confirm your application"))')

H1_CODE = re.compile(r"<h1[^>]*>\s*([A-Za-z0-9]{6,10})\s*</h1>", re.IGNORECASE)
NEAR_CODE = re.compile(
    r"(?:security|verification)\s*code\b.{0,60}?\b([A-Za-z0-9]{6,10})\b",
    re.IGNORECASE | re.DOTALL)
STANDALONE = re.compile(r"\b([A-Z0-9]{6,10})\b")
CODE_STOPWORDS = {"application", "applications", "resubmit", "security", "greenhouse",
                  "verification", "candidate", "submitted", "password"}


def extract_code(text: str, *, digits: int = 8) -> str | None:
    """Pull the verification code out of an email body."""
    if not text:
        return None
    plain = html.unescape(re.sub(r"<[^>]+>", " ", text))
    for pattern in (H1_CODE, NEAR_CODE):
        for match in pattern.finditer(text):
            code = match.group(1)
            if code.lower() in CODE_STOPWORDS:
                continue
            return code
    # Last resort: a lone 8-character upper-case token on its own line.
    for line in plain.splitlines():
        token = line.strip()
        if STANDALONE.fullmatch(token) and len(token) == digits:
            return token
    return None


def fetch_application_code(settings, *, since_ms: int | None = None,
                           digits: int = 8, timeout: float = 120.0,
                           poll: float = 5.0,
                           client: Any | None = None) -> str | None:
    """Wait for the newest matching email and return its code.

    ``since_ms`` is the epoch-millisecond time of the submit click; older mail is
    ignored so a previous application's code is never reused.
    """
    client = client or connected_client(settings)
    deadline = time.monotonic() + max(timeout, 0)
    while True:
        try:
            ids = client.search_message_ids(QUERY, max_results=10)
        except Exception:  # noqa: BLE001 - a Gmail hiccup must not kill the form
            ids = []
        for message_id in ids:
            try:
                message = client.get_message(message_id)
            except Exception:  # noqa: BLE001
                continue
            internal = int(message.get("internalDate") or 0)
            if since_ms and internal and internal < since_ms:
                continue
            code = extract_code(message_text(message), digits=digits)
            if code:
                return code
        if time.monotonic() >= deadline:
            return None
        time.sleep(poll)
