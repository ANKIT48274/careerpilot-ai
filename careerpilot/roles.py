"""India-first role taxonomy.

Discovery gating uses a flat title list (``search.roles``), but titles grouped by
family are more useful for coverage reporting and for the evidence gates that
SOC and IT-infrastructure roles need.

The taxonomy comes from ``config/roles.yaml``. Nothing here invents candidate
evidence: a family lists what evidence it *requires*, and the caller compares
that with the verified projection.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

CHECK_LIMIT = 200


def families(settings) -> dict[str, dict[str, Any]]:
    raw = getattr(settings, "roles", None) or {}
    return dict(raw.get("families") or {})


def family(settings, family_id: str) -> dict[str, Any] | None:
    return families(settings).get(family_id)


def all_titles(settings) -> list[str]:
    titles: list[str] = []
    for data in families(settings).values():
        for title in data.get("titles") or []:
            if title and title not in titles:
                titles.append(title)
    return titles


def _phrase_in(phrase: str, haystack: str) -> bool:
    phrase = " ".join(phrase.lower().split())
    return bool(phrase) and re.search(
        rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", haystack) is not None


def classify_title(title: str, settings=None) -> str | None:
    """Return the family id for a job title, or None when it is not a match.

    The longest matching title wins, so "Junior VAPT Engineer" classifies as
    offsec rather than being shadowed by a shorter phrase. "SoC" (system on a
    chip) never classifies as a security-operations role.
    """
    low = " ".join((title or "").lower().split())
    if not low or re.search(r"\bSoC\b", title or ""):
        return None
    table = families(settings) if settings is not None else _default_families()
    best: tuple[int, str] | None = None
    for family_id, data in table.items():
        for candidate in data.get("titles") or []:
            if _phrase_in(candidate, low):
                length = len(candidate)
                if best is None or length > best[0]:
                    best = (length, family_id)
    return best[1] if best else None


def evidence_requirements(settings, family_id: str) -> list[str]:
    data = family(settings, family_id) or {}
    return list(data.get("evidence") or [])


def _evidence_blob(evidence: Any) -> str:
    """Flatten a projection or a skill list into searchable text."""
    if evidence is None:
        return ""
    if isinstance(evidence, str):
        return evidence.lower()
    if isinstance(evidence, (list, tuple, set)):
        return " ".join(_evidence_blob(item) for item in evidence)
    if isinstance(evidence, dict):
        return " ".join(_evidence_blob(value) for value in evidence.values())
    return str(evidence).lower()


def evidence_gaps(settings, family_id: str, evidence: Any) -> list[str]:
    """Requirements with no matching evidence text. Never auto-satisfied."""
    blob = _evidence_blob(evidence)
    missing = []
    for requirement in evidence_requirements(settings, family_id):
        if not _phrase_in(requirement, blob):
            missing.append(requirement)
    return missing


def coverage(settings) -> dict[str, Any]:
    """Coverage summary used by reports and the CLI."""
    table = families(settings)
    return {
        "families": len(table),
        "titles": len(all_titles(settings)),
        "by_family": {family_id: len((data.get("titles") or []))
                      for family_id, data in table.items()},
        "evidence_gates": {family_id: list(data.get("evidence") or [])
                           for family_id, data in table.items() if data.get("evidence")},
    }


def titles_with_family(settings) -> list[dict[str, str]]:
    rows = []
    for family_id, data in families(settings).items():
        for title in data.get("titles") or []:
            rows.append({"title": title, "family": family_id, "family_name": data.get("name", "")})
    return rows


def merge_into(existing: Iterable[str], settings) -> list[str]:
    """Add missing taxonomy titles to an existing role list, preserving order."""
    merged = [title for title in existing if title]
    for title in all_titles(settings):
        if title not in merged:
            merged.append(title)
    return merged


def _default_families() -> dict[str, dict[str, Any]]:
    """Fallback taxonomy for callers without a settings object."""
    from .config import get_settings

    return families(get_settings())
