"""Primary role focus: the postings that must never be missed.

The candidate's focus is a search setting, not a qualification. It says which
titles are the main targets (junior penetration testing, VAPT and AI security,
jobs and internships). Every other role still runs, but these are always
included in the daily list and are listed first.

The saved value lives in the ``search`` preference (``focus`` key) so the daily
run reads exactly what the candidate saved; ``config/settings.yaml`` supplies
the default.
"""
from __future__ import annotations

import re
from typing import Any

DEFAULT_LABEL = "Junior Pentest / VAPT / AI Security"
DEFAULT_FAMILIES = ["offsec", "ai_security"]
DEFAULT_KEYWORDS = [
    "junior penetration tester", "penetration tester", "penetration testing",
    "pentest", "vapt", "vulnerability assessment", "ai security",
    "llm security", "ai red team", "genai security",
]


def focus_config(settings, prefs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return the focus block from saved preferences, else from settings."""
    saved = (prefs or {}).get("focus") if prefs is not None else None
    raw = saved if isinstance(saved, dict) and saved else settings.get("search.focus", {})
    raw = dict(raw or {})
    families = [str(f) for f in (raw.get("families") or DEFAULT_FAMILIES) if str(f).strip()]
    keywords = [str(k) for k in (raw.get("keywords") or DEFAULT_KEYWORDS) if str(k).strip()]
    return {
        "label": str(raw.get("label") or DEFAULT_LABEL),
        "families": families,
        "keywords": keywords,
    }


def _phrase_hit(phrase: str, title: str) -> bool:
    phrase = " ".join(phrase.lower().split())
    if not phrase:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", title) is not None


def is_focus_title(title: str, settings, prefs: dict[str, Any] | None = None) -> bool:
    """True when a job title is one of the candidate's primary targets."""
    from .roles import classify_title

    low = " ".join((title or "").lower().split())
    if not low:
        return False
    config = focus_config(settings, prefs)
    if any(_phrase_hit(keyword, low) for keyword in config["keywords"]):
        return True
    family = classify_title(title, settings)
    return bool(family and family in config["families"])


def focus_rank(title: str, settings, prefs: dict[str, Any] | None = None) -> int:
    """0 for a primary target, 1 for everything else (sort key)."""
    return 0 if is_focus_title(title, settings, prefs) else 1


ENTRY_LEVEL = re.compile(
    r"\b(intern|internship|trainee|fresher|entry[ -]level|graduate|junior|associate)\b")


def is_entry_level(title: str) -> bool:
    """True for internship and junior titles, which the candidate wants first."""
    return ENTRY_LEVEL.search(" ".join((title or "").lower().split())) is not None
