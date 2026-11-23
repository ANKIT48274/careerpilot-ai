"""Explainable job matching.

This is a CareerPilot relevance score, NOT an official ATS score. Every point
is traceable to a category, and every missing requirement is reported as a gap
instead of being smoothed over.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from .connectors.base import title_matches
from .db import now_iso
from .models import CandidateEvidence, skill_matches
from .requirements import Requirements, extract_requirements, load_requirements, save_requirements
from .store import get_job


def _is_target_title(job: dict[str, Any], settings) -> bool:
    """Reuse the discovery title gate so matching cannot drift from scanning.

    Without this gate the skill, location and freshness points alone lift an
    unrelated posting ("Wipro Customer Service") into the 70s, which is
    dangerous once rule-based auto-apply is on.
    """
    search = settings.section("search") if settings is not None else {}
    return title_matches(
        job.get("title") or "",
        search.get("roles") or [],
        search.get("title_exclude_tokens") or [],
    )

DEFAULT_WEIGHTS = {
    "mandatory_skills": 30,
    "preferred_skills": 10,
    "professional_experience": 15,
    "projects": 10,
    "certifications": 10,
    "experience_requirement": 10,
    "location": 8,
    "work_mode": 4,
    "freshness": 3,
}

DISCLAIMER = (
    "CareerPilot relevance score. Not an official ATS score and not a prediction of an employer decision."
)


def _ratio(covered: float, total: int) -> float:
    if total <= 0:
        return 0.0
    return max(0.0, min(1.0, covered / total))


def _candidate_years(evidence: CandidateEvidence) -> float:
    months = max(evidence.total_experience_months, evidence.internship_months)
    return round(months / 12.0, 2)


def _location_score(job: dict[str, Any], prefs: dict[str, Any]) -> tuple[float, str]:
    locations = prefs.get("locations", []) or []
    pref_labels = " ".join(str(loc.get("label", "") if isinstance(loc, dict) else loc) for loc in locations).lower()
    job_location = (job.get("location") or "").lower()
    work_mode = (job.get("work_mode") or "").lower()

    if not job_location:
        return 0.5, "Job location not published."
    if "remote" in job_location:
        country = (job.get("country") or "").strip()
        if country and country.lower() != "india":
            return 0.35, f"Remote role appears limited to {country}; verify work authorization before applying."
        if "remote" in pref_labels or not pref_labels:
            return 1.0, "Remote role matches the remote preference."
    if "india" in pref_labels or "anywhere in india" in pref_labels:
        if job.get("country") == "India" or "india" in job_location:
            for loc in locations:
                city = (loc.get("city") or "").lower() if isinstance(loc, dict) else ""
                region = (loc.get("region") or "").lower() if isinstance(loc, dict) else ""
                if city and city in job_location:
                    return 1.0, f"Location matches preferred city {loc.get('label')}."
                if region and region in job_location:
                    return 0.9, f"Location matches preferred region {loc.get('label')}."
            return 0.75, "Role is in India, a preferred country."
        if work_mode == "remote":
            return 0.9, "Remote work accepted by preferences."
        return 0.25, f"Location '{job.get('location')}' outside preferred Indian locations."
    if job.get("country") is None:
        return 0.5, "Country not detected; location needs verification."
    return 0.4, f"Location '{job.get('location')}' not in the preferred list."


def _work_mode_score(job: dict[str, Any], prefs: dict[str, Any]) -> tuple[float, str]:
    modes = [m.lower() for m in prefs.get("work_modes", []) or []]
    mode = (job.get("work_mode") or "").lower()
    if not modes:
        return 0.6, "No work-mode preference set."
    if not mode:
        return 0.5, "Work mode not published."
    if mode in modes:
        return 1.0, f"{mode.title()} work is in the preferred modes."
    return 0.2, f"{mode.title()} work is not among preferred modes ({', '.join(modes)})."


def _freshness_score(job: dict[str, Any]) -> tuple[float, str]:
    published = job.get("published_date")
    if not published:
        return 0.5, "Published date not available."
    try:
        days = (date.today() - date.fromisoformat(published[:10])).days
    except ValueError:
        return 0.5, "Published date could not be parsed."
    if days < 0:
        return 0.7, "Published date is in the future; verify the posting."
    if days <= 14:
        return 1.0, f"Posted {days} day(s) ago."
    if days <= 30:
        return 0.8, f"Posted {days} days ago."
    if days <= 60:
        return 0.6, f"Posted {days} days ago."
    return 0.3, f"Posted {days} days ago; freshness is low."


def _experience_score(job: dict[str, Any], evidence: CandidateEvidence) -> tuple[float, str, list[str]]:
    years = _candidate_years(evidence)
    lo, hi = job.get("exp_min"), job.get("exp_max")
    title_low = (job.get("title") or "").lower()
    senior_title = bool(re.search(r"\b(senior|sr\.?|lead)\b", title_low))
    if lo is None:
        if senior_title:
            return 0.35, "Title indicates a senior/lead role; the verified profile is early-career.", [
                "Seniority signal in the title; requirement is not stated, so verify before applying."
            ]
        return 0.6, "No explicit experience requirement found.", []
    concerns: list[str] = []
    if years >= float(lo):
        if hi is not None and years > float(hi) + 2:
            return 0.9, f"Your {years} year(s) exceed the stated {lo}-{hi} range; over-qualification is possible but not disqualifying.", []
        return 1.0, f"Your {years} year(s) of verified experience meet the {lo:g}+ requirement.", []
    gap = float(lo) - years
    if gap <= 1:
        return 0.7, f"Close to the {lo:g} year requirement; your verified experience is {years} year(s).", [
            f"Posting asks for {lo:g}+ year(s); verified experience is {years} year(s)."
        ]
    score = max(0.15, 1.0 - (gap / max(1.0, float(lo))))
    concerns.append(f"Experience gap: posting asks for {lo:g}+ year(s); verified experience is {years} year(s).")
    return score, f"Below the stated minimum of {lo:g} year(s).", concerns


def _project_score(evidence: CandidateEvidence, req: Requirements) -> tuple[float, list[str], list[str]]:
    wanted = set(req.mandatory) | set(req.preferred)
    if not evidence.projects:
        return 0.0, [], ["No verified project evidence in the profile projection."]
    if not wanted:
        return 0.5, [p.get("title", "") for p in evidence.projects[:3]], []
    supported: list[str] = []
    for project in evidence.projects:
        text = " ".join(
            [project.get("title", ""), project.get("description", "")]
            + list(project.get("technologies", []))
            + list(project.get("bullets", []))
        ).lower()
        hits = [w for w in wanted if w.lower() in text]
        for tech in project.get("technologies", []):
            tl = tech.lower()
            hits.extend([w for w in wanted if tl in w.lower() or w.lower() in tl])
        if hits:
            supported.append(f"{project.get('title', 'project')}: {', '.join(sorted(set(hits))[:4])}")
    return _ratio(len(supported), max(1, len(evidence.projects))), supported, []


def _cert_score(evidence: CandidateEvidence, req: Requirements) -> tuple[float, list[str], list[str]]:
    profile_certs = [c.lower() for c in evidence.certifications]
    if not req.certifications:
        return (0.6 if evidence.certifications else 0.4), evidence.certifications[:4], []
    matched = []
    missing = []
    for cert in req.certifications:
        cl = cert.lower()
        if any(cl in pc or pc in cl for pc in profile_certs):
            matched.append(cert)
        else:
            missing.append(cert)
    score = _ratio(len(matched), len(req.certifications))
    return score, matched, [f"Certification requested but not in the verified profile: {m}" for m in missing]


def _experience_evidence(evidence: CandidateEvidence, req: str) -> str | None:
    """Find a verified experience/internship/project bullet that mentions a skill."""
    needle = req.lower()
    for item in evidence.experience + evidence.internships:
        blob = " ".join([item.get("title", ""), item.get("organization", "")] + list(item.get("technologies", [])) + list(item.get("bullets", []))).lower()
        if needle in blob:
            return f"{item.get('title')} at {item.get('organization')} ({item.get('months', 0)} months)"
    for project in evidence.projects:
        blob = " ".join([project.get("title", ""), project.get("description", "")] + list(project.get("technologies", [])) + list(project.get("bullets", []))).lower()
        if needle in blob:
            return f"Project {project.get('title')}"
    return None


def match_job(
    job: dict[str, Any],
    evidence: CandidateEvidence,
    req: Requirements | None = None,
    *,
    weights: dict[str, float] | None = None,
    preferences: dict[str, Any] | None = None,
    thresholds: dict[str, float] | None = None,
    settings=None,
) -> dict[str, Any]:
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    preferences = preferences or {}
    thresholds = thresholds or {"strong": 75, "consider": 55, "weak": 35}
    req = req or extract_requirements(job.get("description", ""), job.get("title", ""))
    profile_tokens = evidence.all_skill_tokens()

    direct, transferable, missing = [], [], []
    for skill in req.mandatory:
        is_direct, is_transferable = skill_matches(profile_tokens, skill)
        if is_direct:
            direct.append(skill)
        elif is_transferable:
            transferable.append(skill)
        else:
            missing.append(skill)
    preferred_direct = []
    preferred_missing = []
    for skill in req.preferred:
        is_direct, _ = skill_matches(profile_tokens, skill)
        (preferred_direct if is_direct else preferred_missing).append(skill)

    mandatory_score = _ratio(len(direct) + 0.5 * len(transferable), len(req.mandatory)) if req.mandatory else 0.7
    preferred_score = _ratio(len(preferred_direct), len(req.preferred)) if req.preferred else 0.6

    proj_score, proj_support, proj_notes = _project_score(evidence, req)
    cert_score, cert_matched, cert_missing = _cert_score(evidence, req)
    exp_score, exp_reason, exp_concerns = _experience_score(job, evidence)
    loc_score, loc_reason = _location_score(job, preferences)
    mode_score, mode_reason = _work_mode_score(job, preferences)
    fresh_score, fresh_reason = _freshness_score(job)

    exp_months = max(evidence.total_experience_months, evidence.internship_months)
    professional_score = 1.0 if exp_months >= 12 else (0.75 if exp_months >= 3 else (0.4 if exp_months else 0.0))

    breakdown = {
        "mandatory_skills": (mandatory_score, weights["mandatory_skills"], f"{len(direct)} direct, {len(transferable)} transferable, {len(missing)} missing of {len(req.mandatory)} mandatory."),
        "preferred_skills": (preferred_score, weights["preferred_skills"], f"{len(preferred_direct)} of {len(req.preferred)} preferred skills supported."),
        "professional_experience": (professional_score, weights["professional_experience"], f"{exp_months} month(s) of verified professional/internship experience."),
        "projects": (proj_score, weights["projects"], f"{len(proj_support)} project(s) support the requirements."),
        "certifications": (cert_score, weights["certifications"], f"{len(cert_matched)} relevant certification(s) matched."),
        "experience_requirement": (exp_score, weights["experience_requirement"], exp_reason),
        "location": (loc_score, weights["location"], loc_reason),
        "work_mode": (mode_score, weights["work_mode"], mode_reason),
        "freshness": (fresh_score, weights["freshness"], fresh_reason),
    }
    total_weight = sum(w for _, w, _ in breakdown.values()) or 1
    raw = sum(score * weight for score, weight, _ in breakdown.values())
    score = round(100.0 * raw / total_weight, 1)

    off_target = settings is not None and not _is_target_title(job, settings)
    if off_target:
        # Skill, location and freshness points can carry an unrelated posting
        # above the auto-apply threshold. Cap it instead of letting the score
        # hide the fact that the title is not a target role.
        score = min(score, float(thresholds.get("weak", 35)) - 1.0)

    reasons = [reason for _, _, reason in breakdown.values()]
    evidence_lines = [f"Directly supported: {s}" for s in direct]
    for skill in transferable:
        where = _experience_evidence(evidence, skill)
        evidence_lines.append(f"Transferable: {skill}" + (f" (related evidence: {where})" if where else " (no direct evidence)"))
    evidence_lines.extend(f"Project evidence: {line}" for line in proj_support[:4])
    evidence_lines.extend(f"Certification: {c}" for c in cert_matched[:4])
    if not direct and not transferable:
        evidence_lines.append("No verified skill evidence matched the extracted requirements.")

    missing_lines = [f"Missing mandatory skill: {s}" for s in missing]
    missing_lines.extend(f"Missing preferred skill: {s}" for s in preferred_missing[:8])
    missing_lines.extend(cert_missing)
    missing_lines.extend(exp_concerns)
    missing_lines.extend(n for n in proj_notes if n not in missing_lines)

    concerns = []
    if off_target:
        concerns.append(
            "Title is outside the target role families; the score is capped and this job must not be auto-applied."
        )
    years = _candidate_years(evidence)
    if job.get("exp_min") is not None and float(job["exp_min"]) > years + 1:
        concerns.append(
            f"Eligibility check: the posting asks for {float(job['exp_min']):g}+ years, above your verified {years} year(s)."
        )
    edu_req = job.get("education_requirement") or ""
    if edu_req and any(k in edu_req.lower() for k in ("bachelor", "b.tech", "degree", "bca")) and not evidence.education:
        concerns.append("Education requirement present but no verified education entry was projected.")
    if job.get("injection_flags"):
        concerns.append("The job description contains instruction-like text; it was treated as untrusted data only.")
    if job.get("status") == "expired":
        concerns.append("This posting is past its deadline or stale; verify it is still open before applying.")
    if not job.get("salary_min"):
        concerns.append("Salary is not publicly published; no figure was inferred.")

    met_ratio = _ratio(len(direct), len(req.mandatory)) if req.mandatory else 0.7
    if score >= thresholds.get("strong", 75) and met_ratio >= 0.5:
        verdict, recommendation = "strong", "Apply, after verifying the missing items listed."
    elif score >= thresholds.get("consider", 55):
        verdict, recommendation = "consider", "Consider applying; address gaps or verify transferable evidence first."
    elif score >= thresholds.get("weak", 35):
        verdict, recommendation = "weak", "Low alignment. Apply only if the role is strategically useful."
    else:
        verdict, recommendation = "poor", "Not recommended on current verified evidence."

    return {
        "score": score,
        "verdict": verdict,
        "recommendation": recommendation,
        "disclaimer": DISCLAIMER,
        "profile_revision": evidence.revision,
        "profile_source": evidence.source,
        "candidate_years": years,
        "breakdown": {k: {"score": round(v[0], 3), "weight": v[1], "points": round(v[0] * v[1], 2), "note": v[2]} for k, v in breakdown.items()},
        "reasons": reasons,
        "evidence": evidence_lines,
        "missing": missing_lines,
        "transferable": transferable,
        "concerns": concerns,
        "requirements": req.to_dict(),
        "weights": weights,
    }


def save_match(db, job_id: str, result: dict[str, Any]) -> None:
    db.execute(
        "INSERT INTO job_match(job_id, profile_revision, score, verdict, recommendation, reasons_json, "
        "evidence_json, missing_json, transferable_json, concerns_json, weights_json, breakdown_json, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(job_id, profile_revision) DO UPDATE SET score=excluded.score, verdict=excluded.verdict, "
        "recommendation=excluded.recommendation, reasons_json=excluded.reasons_json, "
        "evidence_json=excluded.evidence_json, missing_json=excluded.missing_json, "
        "transferable_json=excluded.transferable_json, concerns_json=excluded.concerns_json, "
        "weights_json=excluded.weights_json, breakdown_json=excluded.breakdown_json, created_at=excluded.created_at",
        (
            job_id, result["profile_revision"], result["score"], result["verdict"], result["recommendation"],
            json.dumps(result["reasons"], ensure_ascii=False),
            json.dumps(result["evidence"], ensure_ascii=False),
            json.dumps(result["missing"], ensure_ascii=False),
            json.dumps(result["transferable"], ensure_ascii=False),
            json.dumps(result["concerns"], ensure_ascii=False),
            json.dumps(result["weights"], ensure_ascii=False),
            json.dumps(result.get("breakdown", {}), ensure_ascii=False),
            now_iso(),
        ),
    )


def stored_match(db, job_id: str, profile_revision: str | None = None) -> dict[str, Any] | None:
    if profile_revision:
        row = db.one("SELECT * FROM job_match WHERE job_id = ? AND profile_revision = ?", (job_id, profile_revision))
    else:
        row = db.one("SELECT * FROM job_match WHERE job_id = ? ORDER BY created_at DESC LIMIT 1", (job_id,))
    if not row:
        return None
    data = dict(row)
    for key in ("reasons", "evidence", "missing", "transferable", "concerns", "weights", "breakdown"):
        raw = data.pop(f"{key}_json", None)
        data[key] = json.loads(raw) if raw else ([] if key != "breakdown" else {})
    return data


def analyze_job(db, job_id: str, evidence: CandidateEvidence, *, weights=None, preferences=None,
                thresholds=None, settings=None) -> dict[str, Any]:
    job = get_job(db, job_id)
    if not job:
        raise ValueError(f"job not found: {job_id}")
    req = load_requirements(db, job_id)
    if not req.mandatory and not req.preferred:
        req = extract_requirements(job.get("description", ""), job.get("title", ""))
        save_requirements(db, job_id, req)
    result = match_job(job, evidence, req, weights=weights, preferences=preferences,
                       thresholds=thresholds, settings=settings)
    save_match(db, job_id, result)
    return result


def best_matches(db, *, limit: int = 20, min_score: float = 0, revision: str | None = None) -> list[dict[str, Any]]:
    clauses = ["j.status IN ('new','active','unverified')", "m.score >= ?"]
    params: list[Any] = [min_score]
    if revision:
        clauses.append("m.profile_revision = ?")
        params.append(revision)
    sql = (
        "SELECT j.*, m.score, m.verdict, m.recommendation, m.missing_json, m.created_at AS matched_at "
        "FROM job j JOIN job_match m ON m.job_id = j.id WHERE "
        + " AND ".join(clauses)
        + " ORDER BY m.score DESC LIMIT ?"
    )
    params.append(int(limit))
    rows = []
    for row in db.query(sql, params):
        data = dict(row)
        data["missing"] = json.loads(data.pop("missing_json") or "[]")
        rows.append(data)
    return rows


def title_relevance(title: str, roles: list[str], exclude_tokens: list[str]) -> bool:
    return title_matches(title, roles, exclude_tokens)
