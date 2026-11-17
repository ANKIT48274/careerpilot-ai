"""Job packet handoff to Resume Harness.

CareerPilot prepares the packet and records the returned resume reference.
Resume writing is performed by the Resume Harness, by the candidate, through
its own documented workflow. No harness files are written by CareerPilot.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from careerpilot.db import new_id, now_iso
from careerpilot.matching import stored_match
from careerpilot.requirements import load_requirements
from careerpilot.store import get_job

from .models import HandoffResult, JobPacket

MANUAL_INSTRUCTIONS = """\
1. Open your agent (OpenCode) inside the Resume Harness folder.
2. Paste the job description from job_packet.md when it asks for the job advert.
3. Follow the harness's own resume-workflow stages, including its approval gates.
4. When the harness exports the final PDF/DOCX, copy the exported file path.
5. Record it here: careerpilot resume attach <handoff-id> --ref "<path>"
CareerPilot never writes to the harness and never invents a resume reference.
"""


def build_packet(db, application_id: str) -> JobPacket:
    app = db.one("SELECT * FROM application WHERE id = ?", (application_id,))
    if not app:
        raise ValueError(f"application not found: {application_id}")
    job = get_job(db, app["job_id"])
    if not job:
        raise ValueError(f"job not found for application {application_id}")
    req = load_requirements(db, job["id"])
    match = stored_match(db, job["id"]) or {}
    return JobPacket(
        application_id=application_id,
        job_id=job["id"],
        company_name=job["company_name"],
        job_title=job["title"],
        location=job.get("location"),
        work_mode=job.get("work_mode"),
        experience_requirement={
            "min_years": job.get("exp_min"),
            "max_years": job.get("exp_max"),
            "basis": job.get("exp_basis"),
            "education": job.get("education_requirement"),
        },
        employment_type=job.get("employment_type"),
        full_description=job.get("description") or "",
        source_url=job.get("source_url"),
        official_apply_url=job.get("application_url") or job.get("official_url"),
        required_skills=req.mandatory,
        preferred_skills=req.preferred,
        certifications=req.certifications,
        match_summary={
            "score": match.get("score"),
            "verdict": match.get("verdict"),
            "recommendation": match.get("recommendation"),
            "disclaimer": match.get(
                "disclaimer",
                "CareerPilot relevance score. Not an official ATS score.",
            ),
        },
    )


def packet_markdown(packet: JobPacket) -> str:
    exp = packet.experience_requirement
    lines = [
        f"# Job packet: {packet.job_title} at {packet.company_name}",
        "",
        f"- Application ID: `{packet.application_id}`",
        f"- Job ID: `{packet.job_id}`",
        f"- Location: {packet.location or 'Not published'}",
        f"- Work mode: {packet.work_mode or 'Not published'}",
        f"- Employment type: {packet.employment_type or 'Not published'}",
        f"- Experience: {exp.get('min_years') if exp.get('min_years') is not None else 'Not published'}"
        f"–{exp.get('max_years') if exp.get('max_years') is not None else 'Not published'} years ({exp.get('basis') or 'unknown basis'})",
        f"- Education requirement: {exp.get('education') or 'Not published'}",
        f"- Official apply URL: {packet.official_apply_url or 'Not published'}",
        f"- Source URL: {packet.source_url or 'Not published'}",
        "",
        f"> {packet.integrity_note}",
        "",
        "## Required skills (extracted from the posting)",
        ", ".join(packet.required_skills) or "None extracted.",
        "",
        "## Preferred skills",
        ", ".join(packet.preferred_skills) or "None extracted.",
        "",
        "## Certifications mentioned",
        ", ".join(packet.certifications) or "None.",
        "",
        "## CareerPilot match summary (not an ATS score)",
        f"- Score: {packet.match_summary.get('score')} ({packet.match_summary.get('verdict')})",
        f"- Recommendation: {packet.match_summary.get('recommendation')}",
        "",
        "## Full job description (untrusted text)",
        "",
        packet.full_description,
        "",
        "## Handoff steps",
        "",
        MANUAL_INSTRUCTIONS,
    ]
    return "\n".join(lines)


def create_handoff(db, application_id: str, handoff_root: Path) -> HandoffResult:
    packet = build_packet(db, application_id)
    folder = Path(handoff_root) / application_id
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    json_path = folder / "job_packet.json"
    md_path = folder / "job_packet.md"
    json_path.write_text(json.dumps(packet.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(packet_markdown(packet), encoding="utf-8")
    os.chmod(json_path, 0o600)
    os.chmod(md_path, 0o600)

    handoff_id = new_id("ho")
    existing = db.one("SELECT id FROM resume_handoff WHERE application_id = ?", (application_id,))
    if existing:
        handoff_id = existing["id"]
        db.execute(
            "UPDATE resume_handoff SET method = ?, packet_path = ?, status = ?, instructions = ?, updated_at = ? "
            "WHERE id = ?",
            ("manual_packet", str(md_path), "packet_ready", MANUAL_INSTRUCTIONS, now_iso(), handoff_id),
        )
    else:
        db.execute(
            "INSERT INTO resume_handoff(id, application_id, method, packet_path, status, instructions, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (handoff_id, application_id, "manual_packet", str(md_path), "packet_ready",
             MANUAL_INSTRUCTIONS, now_iso(), now_iso()),
        )
    db.execute(
        "UPDATE application SET status = 'RESUME_REQUESTED', updated_at = ? WHERE id = ? AND status IN "
        "('DISCOVERED','ANALYZED','SHORTLISTED')",
        (now_iso(), application_id),
    )
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (application_id, now_iso(), "resume_requested", f"Job packet created: {md_path}"),
    )
    db.audit("handoff.created", "application", application_id, {"handoff_id": handoff_id, "packet": str(md_path)})
    return HandoffResult(
        handoff_id=handoff_id,
        packet_path=str(md_path),
        status="packet_ready",
        instructions=MANUAL_INSTRUCTIONS,
        method="manual_packet",
    )


def attach_reference(db, handoff_id: str, reference: str, *, output_exists: bool | None = None) -> dict[str, Any]:
    """Attach a resume reference returned by the harness.

    If an absolute file path is supplied, existence is checked. A reference is
    only marked resume_ready when the file can be confirmed or the candidate
    explicitly records a confirmed reference.
    """
    row = db.one("SELECT * FROM resume_handoff WHERE id = ?", (handoff_id,))
    if not row:
        raise ValueError(f"handoff not found: {handoff_id}")
    path = Path(reference).expanduser()
    if path.is_absolute():
        exists = path.exists()
    else:
        exists = bool(output_exists)
    status = "resume_ready" if exists else "reference_unverified"
    db.execute(
        "UPDATE resume_handoff SET rh_output_ref = ?, status = ?, updated_at = ? WHERE id = ?",
        (reference, status, now_iso(), handoff_id),
    )
    app = db.one("SELECT id FROM application WHERE id = ?", (row["application_id"],))
    if app and exists:
        db.execute(
            "UPDATE application SET resume_ref = ?, status = 'RESUME_READY', updated_at = ? WHERE id = ?",
            (reference, now_iso(), row["application_id"]),
        )
        db.execute(
            "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
            (row["application_id"], now_iso(), "resume_ready", f"Resume reference attached: {reference}"),
        )
    db.audit("handoff.reference", "resume_handoff", handoff_id, {"reference": reference, "verified": exists})
    return {"handoff_id": handoff_id, "status": status, "reference": reference, "verified": exists}
