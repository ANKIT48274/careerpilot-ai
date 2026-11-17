"""Resume Harness connector: read-only profile projection.

The connector never writes to the harness and never reads private files
(contact.json, contact-form.txt, generated documents). It uses the documented
CLI projection `rh.py profile show <person> --json`.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date
from pathlib import Path
from typing import Any

from careerpilot.models import CandidateEvidence
from careerpilot.textutil import sanitize_text

from .interface_discovery import (
    InterfaceDiscoveryError,
    discover_interface,
    profile_projection,
)
from .models import InterfaceReport

MONTHS = {m.lower(): i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1
)}

SENSITIVE_KEYS = {"email", "phone", "mobile", "address", "contact", "linkedin", "github", "website"}


class ResumeHarnessConnector:
    def __init__(self, harness_dir: Path | None = None, python: str | None = None, person: str | None = None):
        self.harness_dir = Path(
            harness_dir or os.environ.get("RESUME_HARNESS_DIR", Path.home() / "resume-harness")
        ).expanduser()
        self.python = python or os.environ.get("RESUME_HARNESS_PYTHON", "python3")
        self.person = person or os.environ.get("RESUME_HARNESS_PERSON", "")

    def discover(self) -> InterfaceReport:
        return discover_interface(self.harness_dir, self.python)

    def resolve_person(self, report: InterfaceReport | None = None) -> str:
        if self.person:
            return self.person
        report = report or self.discover()
        if report.person_slug:
            self.person = report.person_slug
            return self.person
        raise InterfaceDiscoveryError(
            "Could not determine a single Resume Harness person. Set RESUME_HARNESS_PERSON."
        )

    def read_projection(self) -> dict[str, Any]:
        person = self.resolve_person()
        data = profile_projection(self.harness_dir, person, self.python)
        return _strip_contact_fields(data)

    def evidence(self) -> CandidateEvidence:
        return project_profile(self.read_projection())

    def health(self) -> dict[str, Any]:
        report = self.discover()
        return report.to_dict()


def _strip_contact_fields(profile: dict[str, Any]) -> dict[str, Any]:
    """Defensive: drop any contact-like keys if a future harness version adds them."""
    def clean(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: clean(v) for k, v in obj.items() if k.lower() not in SENSITIVE_KEYS}
        if isinstance(obj, list):
            return [clean(v) for v in obj]
        return obj
    return clean(profile)


def _months_between(start: str | None, end: str | None, today: date | None = None) -> int:
    if not start:
        return 0
    today = today or date.today()
    try:
        smonth_s, syear_s = start.replace(",", "").split()
        smonth = MONTHS[smonth_s[:3].lower()]
        syear = int(syear_s)
    except (ValueError, KeyError, IndexError):
        return 0
    if not end or end.strip().lower() in {"present", "current", "now"}:
        eyear, emonth = today.year, today.month
    else:
        try:
            emonth_s, eyear_s = end.replace(",", "").split()
            emonth = MONTHS[emonth_s[:3].lower()]
            eyear = int(eyear_s)
        except (ValueError, KeyError, IndexError):
            return 0
    months = (eyear - syear) * 12 + (emonth - smonth)
    return max(0, months)


def _revision(profile: dict[str, Any]) -> str:
    relevant = {
        "updated": profile.get("updated"),
        "counters": profile.get("counters"),
        "entries": [
            {k: e.get(k) for k in ("id", "section", "title", "name", "degree", "organization", "status", "date", "end")}
            for e in profile.get("entries", [])
        ],
    }
    payload = json.dumps(relevant, sort_keys=True, ensure_ascii=False).encode()
    return "rh-" + hashlib.sha256(payload).hexdigest()[:16]


def project_profile(profile: dict[str, Any], *, today: date | None = None) -> CandidateEvidence:
    """Map the harness profile projection to the minimum matching evidence."""
    entries = profile.get("entries", []) or []
    skills: list[str] = []
    categories: dict[str, list[str]] = {}
    titles: list[str] = []
    certifications: list[str] = []
    projects: list[dict[str, Any]] = []
    experience: list[dict[str, Any]] = []
    internships: list[dict[str, Any]] = []
    education: list[dict[str, Any]] = []
    total_months = 0
    intern_months = 0

    for entry in entries:
        section = entry.get("section")
        if section == "skill" and entry.get("name"):
            name = sanitize_text(entry["name"], 120)
            skills.append(name)
            cat = entry.get("category") or "other"
            categories.setdefault(cat, []).append(name)
        elif section == "certification" and entry.get("title"):
            certifications.append(sanitize_text(entry["title"], 200))
        elif section == "project":
            projects.append({
                "title": sanitize_text(entry.get("title", ""), 200),
                "description": sanitize_text(entry.get("description", ""), 1000),
                "technologies": [sanitize_text(t, 80) for t in entry.get("technologies", []) or []],
                "bullets": [sanitize_text(b, 400) for b in entry.get("bullets", []) or []],
            })
        elif section == "experience":
            titles.append(sanitize_text(entry.get("title", ""), 200))
            months = _months_between(entry.get("start"), entry.get("end"), today)
            total_months += months
            experience.append({
                "title": sanitize_text(entry.get("title", ""), 200),
                "organization": sanitize_text(entry.get("organization", ""), 200),
                "months": months,
                "technologies": [sanitize_text(t, 80) for t in entry.get("technologies", []) or []],
                "bullets": [sanitize_text(b, 400) for b in entry.get("bullets", []) or []],
            })
        elif section == "internship":
            titles.append(sanitize_text(entry.get("title", ""), 200))
            months = _months_between(entry.get("start"), entry.get("end"), today)
            intern_months += months
            internships.append({
                "title": sanitize_text(entry.get("title", ""), 200),
                "organization": sanitize_text(entry.get("organization", ""), 200),
                "months": months,
                "technologies": [sanitize_text(t, 80) for t in entry.get("technologies", []) or []],
                "bullets": [sanitize_text(b, 400) for b in entry.get("bullets", []) or []],
            })
        elif section == "education":
            education.append({
                "degree": sanitize_text(entry.get("degree", ""), 200),
                "organization": sanitize_text(entry.get("organization", ""), 200),
                "end": entry.get("end"),
            })

    degree_in_progress = False
    current_year = (today or date.today()).year
    for edu in education:
        end = str(edu.get("end") or "")
        if end.isdigit() and int(end) >= current_year:
            degree_in_progress = True

    return CandidateEvidence(
        source="resume_harness",
        revision=_revision(profile),
        skills=sorted(set(skills)),
        skill_categories=categories,
        titles=sorted(set(t for t in titles if t)),
        certifications=sorted(set(certifications)),
        projects=projects,
        experience=experience,
        internships=internships,
        education=education,
        total_experience_months=total_months,
        internship_months=intern_months,
        has_degree_in_progress=degree_in_progress,
        generated_at=profile.get("updated"),
    )


def load_manual_projection(path: Path) -> CandidateEvidence:
    """Fallback projection explicitly supplied by the candidate.

    Expected JSON keys mirror CandidateEvidence. Contact fields are ignored.
    """
    with Path(path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    data = _strip_contact_fields(data)
    allowed = set(CandidateEvidence.__dataclass_fields__)
    data.setdefault("source", "manual")
    data.setdefault("revision", "manual-" + hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12])
    return CandidateEvidence(**{k: v for k, v in data.items() if k in allowed})
