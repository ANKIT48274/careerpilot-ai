"""Candidate profile projection loader (minimum data for matching only)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import now_iso
from .models import CandidateEvidence
from .store import get_preference, set_preference

CACHE_KEY = "profile_cache"


def _evidence_to_dict(ev: CandidateEvidence) -> dict[str, Any]:
    return {
        "source": ev.source, "revision": ev.revision, "skills": ev.skills,
        "skill_categories": ev.skill_categories, "titles": ev.titles,
        "certifications": ev.certifications, "projects": ev.projects,
        "experience": ev.experience, "internships": ev.internships,
        "education": ev.education, "total_experience_months": ev.total_experience_months,
        "internship_months": ev.internship_months,
        "has_degree_in_progress": ev.has_degree_in_progress,
        "generated_at": ev.generated_at,
    }


def _evidence_from_dict(data: dict[str, Any]) -> CandidateEvidence:
    allowed = set(CandidateEvidence.__dataclass_fields__)
    return CandidateEvidence(**{k: v for k, v in data.items() if k in allowed})


def load_evidence(db, settings, *, force: bool = False) -> tuple[CandidateEvidence | None, dict[str, Any]]:
    """Load the candidate projection via the configured source.

    Priority: configured source (resume_harness) -> cached projection -> manual
    projection file -> none. Returns (evidence, status).
    """
    cache = get_preference(db, CACHE_KEY)
    max_age_hours = float(settings.get("matching_profile.max_age_hours", 24))
    status: dict[str, Any] = {"source": None, "error": None, "cached": False}
    person = settings.get("matching_profile.person_slug") or settings.resume_harness_person

    if cache and not force:
        fetched = cache.get("fetched_at")
        if fetched:
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(fetched)).total_seconds() / 3600
            except ValueError:
                age = max_age_hours + 1
            if age <= max_age_hours and cache.get("evidence"):
                status.update(source=cache["evidence"].get("source"), cached=True, fetched_at=fetched)
                return _evidence_from_dict(cache["evidence"]), status

    source = settings.get("matching_profile.source", "resume_harness")
    if source == "resume_harness":
        try:
            from integrations.resume_harness import ResumeHarnessConnector
            connector = ResumeHarnessConnector(person=person or None)
            evidence = connector.evidence()
            set_preference(db, CACHE_KEY, {"evidence": _evidence_to_dict(evidence), "fetched_at": now_iso()},
                           actor="connector")
            status.update(source="resume_harness", fetched_at=now_iso())
            return evidence, status
        except Exception as exc:  # noqa: BLE001 - fall back with a clear reason
            status["error"] = f"resume_harness projection unavailable: {exc}"

    manual_path = Path(settings.data_dir) / "profile_projection.json"
    if manual_path.exists():
        try:
            from integrations.resume_harness import load_manual_projection
            evidence = load_manual_projection(manual_path)
            status.update(source="manual", path=str(manual_path))
            return evidence, status
        except Exception as exc:  # noqa: BLE001
            status["error"] = f"manual projection invalid: {exc}"

    if cache and cache.get("evidence"):
        status.update(source=cache["evidence"].get("source"), cached=True, stale=True)
        return _evidence_from_dict(cache["evidence"]), status

    return None, status


def revision_of(evidence: CandidateEvidence | None) -> str:
    return evidence.revision if evidence else "none"
