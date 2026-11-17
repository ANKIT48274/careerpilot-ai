"""Application preparation assistant.

CareersPilot prepares the candidate for an official application: a checklist,
application questions with evidence-grounded answer outlines, and a list of
documents that still need to be produced. It never submits an application and
never invents an answer.

Everything here is deterministic and derived from stored records:
the job posting, extracted requirements, the saved match, the verified profile
projection, and the application record.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any

from .db import new_id, now_iso
from .profile import load_evidence
from .requirements import load_requirements
from .store import get_job, get_preference
from .tracker import get_application

PREP_STATUSES = ("prepared", "reviewed")

REVIEW_PHRASE = "REVIEWED"


def _skill_outline(skill: str, direct: bool, evidence) -> dict[str, Any]:
    """Answer outline for a requirement, grounded in verified evidence only."""
    if direct:
        projects = [p.get("title", "") for p in (evidence.projects if evidence else []) if p.get("title")]
        where = projects[0] if projects else None
        outline = (
            f"Verified profile evidence lists {skill}. Use one concrete example"
            + (f" from the project '{where}'" if where else "")
            + "; state exactly what you did and what the result was. Do not add numbers that are not recorded."
        )
        status = "answer_ready"
    else:
        outline = (
            f"The verified profile does not directly evidence {skill}. Do not claim it. "
            "Either give an honest adjacent example and name the gap, or plan to learn it before applying."
        )
        status = "needs_candidate_input"
    return {"skill": skill, "direct_evidence": direct, "status": status, "outline": outline}


def _build_checklist(db, application: dict[str, Any], job: dict[str, Any], req, match) -> list[dict[str, Any]]:
    official_url = job.get("application_url") or job.get("official_url")
    checklist = [
        {
            "item": "Official application URL recorded",
            "status": "ready" if official_url else "needs_action",
            "required": True,
            "detail": official_url or "No official application URL is stored. Do not apply through an unverified link.",
        },
        {
            "item": "Requirements extracted from the posting",
            "status": "ready" if (req.mandatory or req.preferred) else "verify",
            "required": True,
            "detail": (
                f"{len(req.mandatory)} mandatory and {len(req.preferred)} preferred requirement(s) extracted."
                if (req.mandatory or req.preferred) else "No catalogue requirement matched. Read the posting manually."
            ),
        },
        {
            "item": "Match analysis available",
            "status": "ready" if match else "needs_action",
            "required": True,
            "detail": (
                f"Score {match['score']} ({match['verdict']}); gaps are recorded."
                if match else "Run a match analysis before deciding to apply."
            ),
        },
        {
            "item": "Resume reference attached",
            "status": "ready" if application.get("resume_ref") else "needs_action",
            "required": True,
            "detail": application.get("resume_ref") or "Create the Resume Harness job packet and attach the returned resume reference.",
        },
    ]

    deadline = (application.get("deadline") or job.get("deadline") or "")[:10]
    if deadline:
        try:
            passed = deadline < date.today().isoformat()
        except ValueError:
            passed = False
        checklist.append({
            "item": "Application deadline",
            "status": "needs_action" if passed else "verify",
            "required": True,
            "detail": f"Deadline {deadline}" + (" has passed; verify the posting is still open." if passed else " — confirm it is still open before applying."),
        })
    else:
        checklist.append({
            "item": "Application deadline",
            "status": "verify",
            "required": False,
            "detail": "No deadline is published. Check the official page for a closing date.",
        })

    contact = db.one(
        "SELECT id FROM recruiter_contact WHERE job_id = ? AND email IS NOT NULL "
        "AND verification != 'not publicly available' LIMIT 1",
        (job["id"],),
    )
    if contact:
        checklist.append({
            "item": "Public recruiter contact",
            "status": "verify",
            "required": False,
            "detail": "A public contact is on file. Use a draft and obtain approval before any outreach.",
        })

    checklist.append({
        "item": "Human submission review",
        "status": "needs_action",
        "required": True,
        "detail": "CareerPilot does not submit applications. Review the official form and submit it yourself.",
    })
    return checklist


def _build_documents(job: dict[str, Any], application: dict[str, Any], req) -> list[dict[str, Any]]:
    documents = [{
        "document": "Resume",
        "status": "attached" if application.get("resume_ref") else "missing",
        "detail": application.get("resume_ref") or "Prepared by the Resume Harness and attached to this application.",
    }]
    description = (job.get("description") or "").lower()
    if "cover letter" in description:
        documents.append({
            "document": "Cover letter",
            "status": "attached" if application.get("cover_letter_ref") else "missing",
            "detail": application.get("cover_letter_ref") or "The posting mentions a cover letter. Write one only if the user requests it.",
        })
    if req.certifications:
        documents.append({
            "document": "Certification proof",
            "status": "verify",
            "detail": "The posting mentions: " + ", ".join(req.certifications) + ". Attach proof only for certifications actually held.",
        })
    documents.append({
        "document": "Portfolio or project links",
        "status": "optional",
        "detail": "Add only publicly shareable links that match verified profile projects.",
    })
    return documents


def _build_questions(job: dict[str, Any], req, match, evidence) -> list[dict[str, Any]]:
    direct = set((match or {}).get("evidence") or [])
    questions: list[dict[str, Any]] = []
    questions.append({
        "question": f"Why are you interested in the {job['title']} role at {job['company_name']}?",
        "status": "answer_ready" if evidence else "needs_candidate_input",
        "outline": (
            f"Connect the role to verified work: {', '.join(evidence.titles[:2]) or 'your recorded projects'}"
            f" and the company's published focus. Do not claim familiarity with people or teams you have not met."
            if evidence else "No verified profile projection is available. Answer from real experience only."
        ),
    })
    for skill in req.mandatory[:4]:
        questions.append({
            "question": f"Describe your experience with {skill}.",
            **_skill_outline(skill, any(f"Directly supported: {skill}" in line for line in direct), evidence),
        })
    for skill in req.preferred[:2]:
        questions.append({
            "question": f"Do you have experience with {skill}?",
            **_skill_outline(skill, any(f"Directly supported: {skill}" in line for line in direct), evidence),
        })
    questions.extend([
        {
            "question": "What is your notice period and earliest start date?",
            "status": "needs_candidate_input",
            "outline": "Candidate decision. CareerPilot has no verified notice-period data and will not guess it.",
        },
        {
            "question": "What are your salary expectations?",
            "status": "needs_candidate_input",
            "outline": (
                f"The posting publishes {job.get('salary_currency') or ''} {job.get('salary_min')}"
                f"{'–' + str(job.get('salary_max')) if job.get('salary_max') else ''} per {job.get('salary_period') or 'unknown period'}. Decide your response; do not invent a figure."
                if job.get("salary_min") else "No salary is published. Candidate decision; CareerPilot will not infer a number."
            ),
        },
        {
            "question": "Are you authorised to work in the job's location?",
            "status": "needs_candidate_input",
            "outline": "Candidate decision. Verify work authorisation; CareerPilot does not infer it.",
        },
    ])
    projects = [p.get("title", "") for p in (evidence.projects if evidence else []) if p.get("title")]
    if projects:
        questions.append({
            "question": "Walk us through a project relevant to this role.",
            "status": "answer_ready",
            "outline": f"Use the verified project '{projects[0]}' and describe only what is recorded.",
        })
    return questions


def prepare_application(db, settings, application_id: str) -> dict[str, Any]:
    application = get_application(db, application_id)
    if not application:
        raise ValueError(f"application not found: {application_id}")
    job = get_job(db, application["job_id"])
    if not job:
        raise ValueError("job not found for application")
    req = load_requirements(db, job["id"])
    from .matching import stored_match

    match = stored_match(db, job["id"])
    evidence, profile_status = load_evidence(db, settings)

    checklist = _build_checklist(db, application, job, req, match)
    documents = _build_documents(job, application, req)
    questions = _build_questions(job, req, match, evidence)

    now = now_iso()
    existing = db.one("SELECT id FROM application_prep WHERE application_id = ?", (application_id,))
    prep_id = existing["id"] if existing else new_id("prep")
    db.execute(
        "INSERT INTO application_prep(id, application_id, status, checklist_json, questions_json, "
        "missing_documents_json, notes, prepared_at, reviewed_at) VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(application_id) DO UPDATE SET status='prepared', checklist_json=excluded.checklist_json, "
        "questions_json=excluded.questions_json, missing_documents_json=excluded.missing_documents_json, "
        "prepared_at=excluded.prepared_at, reviewed_at=NULL",
        (
            prep_id, application_id, "prepared",
            json.dumps(checklist, ensure_ascii=False),
            json.dumps(questions, ensure_ascii=False),
            json.dumps(documents, ensure_ascii=False),
            None, now, None,
        ),
    )
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (application_id, now, "application_prepared",
         "Application checklist and questions prepared for manual review. Nothing was submitted."),
    )
    db.audit("application.prepared", "application", application_id,
             {"questions": len(questions), "profile_source": profile_status.get("source")})
    result = get_prep(db, application_id)
    result["profile_status"] = profile_status
    return result


def get_prep(db, application_id: str) -> dict[str, Any] | None:
    row = db.one("SELECT * FROM application_prep WHERE application_id = ?", (application_id,))
    if not row:
        return None
    data = dict(row)
    for key in ("checklist", "questions", "missing_documents"):
        raw = data.pop(f"{key}_json", None)
        data[key] = json.loads(raw) if raw else []
    return data


def mark_reviewed(db, application_id: str, *, confirm: str) -> dict[str, Any]:
    if confirm != REVIEW_PHRASE:
        raise ValueError("Review acknowledgement requires confirm='REVIEWED'.")
    prep = get_prep(db, application_id)
    if not prep:
        raise ValueError("Prepare the application before marking it reviewed.")
    if prep["status"] == "reviewed":
        return prep
    now = now_iso()
    db.execute(
        "UPDATE application_prep SET status = 'reviewed', reviewed_at = ? WHERE application_id = ?",
        (now, application_id),
    )
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (application_id, now, "application_reviewed",
         "Candidate acknowledged the application package for manual submission."),
    )
    db.audit("application.reviewed", "application", application_id, {})
    return get_prep(db, application_id)


def prep_markdown(prep: dict[str, Any], application: dict[str, Any]) -> str:
    lines = [
        f"# Application preparation: {application['title']} at {application['company']}",
        "",
        f"- Application: `{application['id']}`",
        f"- Status: **{prep['status']}**",
        f"- Prepared: {prep['prepared_at']}",
        "- CareerPilot does not submit applications. Submit through the official page yourself.",
        "",
        "## Checklist",
    ]
    for item in prep["checklist"]:
        mark = {"ready": "[x]", "needs_action": "[ ]", "verify": "[?]", "optional": "[ ]"}.get(item["status"], "[ ]")
        req = "required" if item.get("required") else "optional"
        lines.append(f"- {mark} {item['item']} ({req}): {item['detail']}")
    lines.append("")
    lines.append("## Documents")
    for doc in prep["missing_documents"]:
        lines.append(f"- {doc['document']} — {doc['status']}: {doc['detail']}")
    lines.append("")
    lines.append("## Likely application questions")
    for q in prep["questions"]:
        lines.append(f"### {q['question']}")
        lines.append(f"Status: {q['status']}")
        lines.append(q["outline"])
        lines.append("")
    return "\n".join(lines)
