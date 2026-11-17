"""Typed records used across CareerPilot.

DiscoveredJob is the connector output. Job is the normalised, stored record.
Unknown values are None, never invented.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class DiscoveredJob:
    """Raw-ish job as returned by a connector, before normalisation."""
    source_platform: str
    source_url: str
    company_name: str
    title: str
    description: str = ""
    location: str = ""
    department: str = ""
    employment_type: str = ""
    published_date: str | None = None
    updated_date: str | None = None
    official_url: str | None = None
    application_url: str | None = None
    source_job_ref: str | None = None
    salary_text: str = ""
    company_domain: str | None = None
    work_mode: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class NormalizedJob:
    id: str
    company_id: str | None
    company_name: str
    title: str
    department: str | None
    location: str | None
    country: str | None
    work_mode: str | None
    employment_type: str | None
    exp_min: float | None
    exp_max: float | None
    exp_basis: str | None
    education_requirement: str | None
    description: str
    responsibilities: str | None
    published_date: str | None
    deadline: str | None
    salary_min: float | None
    salary_max: float | None
    salary_currency: str | None
    salary_period: str | None
    official_url: str | None
    application_url: str | None
    source_platform: str
    source_url: str | None
    source_job_ref: str | None
    discovered_at: str
    last_verified_at: str | None
    status: str
    dedupe_key: str
    fingerprint: str
    injection_flags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def to_row(self) -> dict[str, Any]:
        data = asdict(self)
        data["injection_flags_json"] = json.dumps(self.injection_flags, ensure_ascii=False)
        data["raw_json"] = json.dumps(self.raw, ensure_ascii=False)[:200000]
        data.pop("injection_flags")
        data.pop("raw")
        return data

    @classmethod
    def from_row(cls, row) -> "NormalizedJob":
        data = dict(row)
        data["injection_flags"] = json.loads(data.pop("injection_flags_json") or "[]")
        data["raw"] = json.loads(data.pop("raw_json") or "{}")
        allowed = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in allowed})


@dataclass
class CandidateEvidence:
    """Minimum candidate projection used for matching. Never contains contact data."""
    source: str
    revision: str
    skills: list[str] = field(default_factory=list)
    skill_categories: dict[str, list[str]] = field(default_factory=dict)
    titles: list[str] = field(default_factory=list)
    certifications: list[str] = field(default_factory=list)
    projects: list[dict[str, Any]] = field(default_factory=list)
    experience: list[dict[str, Any]] = field(default_factory=list)
    internships: list[dict[str, Any]] = field(default_factory=list)
    education: list[dict[str, Any]] = field(default_factory=list)
    total_experience_months: int = 0
    internship_months: int = 0
    has_degree_in_progress: bool = False
    generated_at: str | None = None

    def all_skill_tokens(self) -> set[str]:
        tokens: set[str] = set()
        for s in self.skills:
            tokens.update(_skill_variants(s))
        for items in self.skill_categories.values():
            for s in items:
                tokens.update(_skill_variants(s))
        for proj in self.projects:
            for s in proj.get("technologies", []) or []:
                tokens.update(_skill_variants(s))
        for exp in self.experience + self.internships:
            for s in exp.get("technologies", []) or []:
                tokens.update(_skill_variants(s))
        for cert in self.certifications:
            tokens.update(_skill_variants(cert))
        return tokens


# Aliases so a JD that says "pentest" matches a profile skill "Penetration testing".
SKILL_ALIASES: dict[str, set[str]] = {
    "penetration testing": {"penetration testing", "pentest", "penetration tester", "vapt", "ethical hacking"},
    "vapt": {"vapt", "penetration testing", "vulnerability assessment", "penetration tester"},
    "vulnerability assessment": {"vulnerability assessment", "vapt", "vulnerability management"},
    "network security": {"network security", "firewall", "network security engineer"},
    "firewall": {"firewall", "firewall rules", "network security"},
    "soc": {"soc", "security operations", "soc analyst", "siem"},
    "siem": {"siem", "soc", "security information and event management"},
    "incident response": {"incident response", "incident handling", "dfir"},
    "ai security": {"ai security", "artificial intelligence security", "machine learning security", "llm security"},
    "red team": {"red team", "red teaming", "offensive security", "adversary simulation"},
    "python": {"python", "python3"},
    "linux": {"linux", "unix", "bash"},
    "n8n": {"n8n", "workflow automation"},
    "wireshark": {"wireshark", "packet analysis", "network analysis"},
    "burp suite": {"burp suite", "burp", "web application testing"},
    "metasploit": {"metasploit", "exploitation"},
    "nmap": {"nmap", "network enumeration", "port scanning"},
    "active directory": {"active directory", "ad", "windows server"},
    "cloud security": {"cloud security", "aws security", "azure security", "gcp security"},
}


def _skill_variants(skill: str) -> set[str]:
    low = (skill or "").strip().lower()
    variants = {low}
    for canonical, aliases in SKILL_ALIASES.items():
        if low == canonical or low in aliases:
            variants.update(aliases)
    return {v for v in variants if v}


def skill_matches(profile_tokens: set[str], requirement: str) -> tuple[bool, bool]:
    """Return (direct_match, transferable_match) for a job requirement."""
    req = (requirement or "").strip().lower()
    if not req:
        return False, False
    req_variants = _skill_variants(req)
    if req_variants & profile_tokens:
        return True, False
    # Partial token containment is transferable, not direct.
    req_words = {w for w in req.replace("/", " ").replace("-", " ").split() if len(w) > 3}
    for token in profile_tokens:
        token_words = {w for w in token.replace("/", " ").replace("-", " ").split() if len(w) > 3}
        if req_words and token_words and req_words <= token_words:
            return False, True
    return False, False
