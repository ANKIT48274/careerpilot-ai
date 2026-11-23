"""Outreach assistant: grounded drafts, explicit approval, safe export.

Default mode is draft-only. Nothing is sent without explicit approval of the
recipient, subject, message and attachments; SMTP is optional and unconfigured
by default, so the supported path is a generated .eml file for manual sending.
"""
from __future__ import annotations

import json
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from .db import new_id, now_iso
from .matching import stored_match
from .profile import load_evidence
from .requirements import load_requirements
from .store import get_job
from .tracker import add_note

KINDS = {
    "application_email", "hr_intro", "referral_request", "follow_up",
    "interview_confirmation", "availability", "thank_you", "linkedin_note",
}

KIND_LABELS = {
    "application_email": "Job application email",
    "hr_intro": "HR introduction email",
    "referral_request": "Referral request",
    "follow_up": "Follow-up email",
    "interview_confirmation": "Interview confirmation",
    "availability": "Interview availability",
    "thank_you": "Post-interview thank-you",
    "linkedin_note": "LinkedIn connection note (text only)",
}


def _signature() -> str:
    return "\n\nBest regards,\n{{NAME}}\n{{CONTACT}}"


def _evidence_highlights(evidence, req) -> list[str]:
    if evidence is None:
        return []
    tokens = evidence.all_skill_tokens()
    from .models import skill_matches
    highlights = [s for s in req.mandatory if skill_matches(tokens, s)[0]][:3]
    return highlights


def _grounded_paragraph(company: str, title: str, evidence, req) -> str:
    highlights = _evidence_highlights(evidence, req)
    project_names = [p.get("title", "") for p in (evidence.projects if evidence else [])][:1]
    certs = [c for c in (evidence.certifications if evidence else [])][:1]
    parts = [f"I am writing about the {title} role at {company}."]
    if highlights:
        parts.append(f"My verified background covers {', '.join(highlights)}.")
    if project_names:
        parts.append(f"I have applied this in a project called {project_names[0]}.")
    if certs:
        parts.append(f"I also hold {certs[0]}.")
    return " ".join(parts)


def draft_outreach(db, settings, application_id: str, kind: str, *,
                   recipient_email: str | None = None, recipient_name: str | None = None,
                   channel: str = "email") -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unknown outreach kind: {kind}")
    app = db.one("SELECT * FROM application WHERE id = ?", (application_id,))
    if not app:
        raise ValueError(f"application not found: {application_id}")
    job = get_job(db, app["job_id"])
    if not job:
        raise ValueError("job not found for application")
    req = load_requirements(db, job["id"])
    match = stored_match(db, job["id"]) or {}
    evidence, profile_status = load_evidence(db, settings)
    company = job["company_name"]
    title = job["title"]

    # Resolve a publicly sourced recruiter contact only if one exists.
    contact = None
    if not recipient_email:
        row = db.one(
            "SELECT * FROM recruiter_contact WHERE company_id = ? AND email IS NOT NULL "
            "AND verification != 'not publicly available' ORDER BY "
            "CASE confidence WHEN 'officially published' THEN 0 WHEN 'public professional source' THEN 1 ELSE 2 END, "
            "retrieved_at DESC LIMIT 1",
            (job.get("company_id"),),
        )
        if row:
            contact = dict(row)
            recipient_email = contact["email"]
            recipient_name = recipient_name or contact.get("name")

    greeting = f"Dear {recipient_name}," if recipient_name else "Hello,"

    if kind == "thank_you":
        interview = db.one(
            "SELECT * FROM interview WHERE application_id = ? ORDER BY created_at DESC LIMIT 1",
            (application_id,),
        )
        if not interview:
            raise ValueError("A thank-you note requires a recorded interview for this application.")
    if kind == "follow_up":
        prior = db.one(
            "SELECT * FROM communication_log WHERE application_id = ? AND direction = 'outbound' LIMIT 1",
            (application_id,),
        )
        applied = app["applied_on"]
        if not prior and not applied:
            kind = "hr_intro"  # no prior contact: never imply one

    body_parts: list[str] = [greeting]
    if kind == "application_email":
        subject = f"Application: {title} — {{{{NAME}}}}"
        body_parts.append(
            f"{_grounded_paragraph(company, title, evidence, req)}\n\n"
            f"I have attached my resume for the role and would be glad to discuss how my verified experience fits your requirements."
        )
    elif kind == "hr_intro":
        subject = f"Interest in {title} at {company}"
        body_parts.append(
            f"{_grounded_paragraph(company, title, evidence, req)}\n\n"
            f"I would like to be considered for current or upcoming junior security roles at {company}. "
            f"My resume is attached."
        )
    elif kind == "referral_request":
        subject = f"Question about the {title} role at {company}"
        body_parts.append(
            f"I am reaching out because {company} has an opening for {title}. "
            f"I am not assuming we have spoken before. If you are open to it, I would be grateful for guidance "
            f"on the correct application route, or a referral if you think my background is a fit.\n\n"
            f"{_grounded_paragraph(company, title, evidence, req)}"
        )
    elif kind == "follow_up":
        subject = f"Following up: {title} at {company}"
        if app["applied_on"]:
            body_parts.append(
                f"I applied for the {title} role on {app['applied_on']} and wanted to follow up on my application. "
                f"I remain interested and can share any additional information you need."
            )
        else:
            body_parts.append(
                f"I wanted to follow up on my interest in the {title} role and confirm the best application route."
            )
    elif kind == "interview_confirmation":
        subject = f"Interview confirmation: {title} at {company}"
        body_parts.append(
            "Thank you for the interview invitation. I confirm my availability and look forward to speaking with your team. "
            "Please let me know if you need anything from me beforehand."
        )
    elif kind == "availability":
        subject = f"Availability for {title} interview"
        body_parts.append(
            "Thank you for reaching out. I am available for the interview and can adjust to your preferred time slot. "
            "Please share the proposed times and I will confirm."
        )
    elif kind == "thank_you":
        subject = f"Thank you — {title} interview"
        body_parts.append(
            f"Thank you for the conversation about the {title} role at {company}. "
            f"I appreciated the discussion and remain very interested in the opportunity."
        )
    else:  # linkedin_note
        subject = "LinkedIn connection note"
        body_parts.append(
            f"Hello, I am interested in the {title} role at {company} and would like to connect. "
            f"My background covers {', '.join(_evidence_highlights(evidence, req)) or 'security fundamentals'}. Thank you."
        )

    if kind != "linkedin_note":
        body_parts.append(_signature())
    body = "\n\n".join(body_parts)
    if kind == "linkedin_note":
        body = _trim_note(body, 280)

    draft_id = new_id("dr")
    refs = {
        "job_id": job["id"],
        "application_id": application_id,
        "required_skills_matched": _evidence_highlights(evidence, req),
        "match_verdict": match.get("verdict"),
        "profile_source": profile_status.get("source"),
        "recruiter_contact_id": contact["id"] if contact else None,
        "contact_confidence": contact["confidence"] if contact else None,
    }
    db.execute(
        "INSERT INTO outreach_draft(id, application_id, kind, recipient_name, recipient_email, subject, body, "
        "channel, status, created_at, source_refs_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (draft_id, application_id, kind, recipient_name, recipient_email, subject, body, channel,
         "draft", now_iso(), json.dumps(refs, ensure_ascii=False)),
    )
    db.audit("outreach.drafted", "outreach_draft", draft_id, {"kind": kind})
    return get_draft(db, draft_id)


def _trim_note(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"


def get_draft(db, draft_id: str) -> dict[str, Any]:
    row = db.one("SELECT * FROM outreach_draft WHERE id = ?", (draft_id,))
    if not row:
        raise ValueError(f"draft not found: {draft_id}")
    data = dict(row)
    data["source_refs"] = json.loads(data.pop("source_refs_json") or "{}")
    return data


def list_drafts(db, *, application_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    clauses, params = [], []
    if application_id:
        clauses.append("application_id = ?")
        params.append(application_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return [dict(r) for r in db.query(
        f"SELECT * FROM outreach_draft {where} ORDER BY created_at DESC", params  # noqa: S608
    )]


def update_draft(db, draft_id: str, *, subject: str | None = None, body: str | None = None,
                 recipient_email: str | None = None, recipient_name: str | None = None) -> dict[str, Any]:
    draft = get_draft(db, draft_id)
    if draft["status"] in {"sent", "approved"}:
        raise ValueError("Approved or sent drafts cannot be edited. Create a new draft.")
    db.execute(
        "UPDATE outreach_draft SET subject = ?, body = ?, recipient_email = ?, recipient_name = ? WHERE id = ?",
        (subject or draft["subject"], body or draft["body"], recipient_email or draft["recipient_email"],
         recipient_name or draft["recipient_name"], draft_id),
    )
    return get_draft(db, draft_id)


def approve_draft(db, draft_id: str, *, approver: str, confirm: str) -> dict[str, Any]:
    draft = get_draft(db, draft_id)
    if confirm != "APPROVE":
        raise ValueError("Approval requires confirm='APPROVE'.")
    if not draft.get("recipient_email") and draft.get("channel") == "email":
        raise ValueError("Recipient email is required before approval.")
    if not draft.get("subject") or not draft.get("body"):
        raise ValueError("Subject and body are required before approval.")
    db.execute(
        "UPDATE outreach_draft SET status = 'approved', approved_at = ?, approved_by = ? WHERE id = ?",
        (now_iso(), approver, draft_id),
    )
    db.audit("outreach.approved", "outreach_draft", draft_id, {"approver": approver})
    return get_draft(db, draft_id)


def export_eml(db, draft_id: str, out_dir: Path) -> str:
    draft = get_draft(db, draft_id)
    if not draft.get("recipient_email"):
        raise ValueError("Cannot export an email without a recipient.")
    msg = EmailMessage()
    msg["To"] = draft["recipient_email"]
    msg["Subject"] = draft["subject"]
    msg["From"] = "{{SENDER_EMAIL}}"
    msg.set_content(draft["body"])
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = Path(out_dir) / f"{draft_id}.eml"
    path.write_bytes(bytes(msg))
    os.chmod(path, 0o600)
    db.execute("UPDATE outreach_draft SET eml_path = ? WHERE id = ?", (str(path), draft_id))
    db.audit("outreach.eml_exported", "outreach_draft", draft_id, {"path": str(path)})
    return str(path)


def mark_sent_manually(db, draft_id: str, *, confirm: str, note: str | None = None) -> dict[str, Any]:
    if confirm != "SENT":
        raise ValueError("Manual send requires confirm='SENT'.")
    draft = get_draft(db, draft_id)
    if draft["status"] not in {"approved", "exported"}:
        raise ValueError("The draft must be approved before it can be marked as sent.")
    db.execute(
        "UPDATE outreach_draft SET status = 'sent', sent_at = ?, send_method = 'manual' WHERE id = ?",
        (now_iso(), draft_id),
    )
    db.execute(
        "INSERT INTO communication_log(application_id, draft_id, at, direction, channel, summary) VALUES (?,?,?,?,?,?)",
        (draft["application_id"], draft_id, now_iso(), "outbound", draft["channel"],
         note or f"Sent manually: {draft['subject']}"),
    )
    add_note(db, draft["application_id"], f"Outreach sent manually: {draft['subject']}", kind="outreach_sent")
    db.audit("outreach.sent_manual", "outreach_draft", draft_id, {})
    return get_draft(db, draft_id)


def record_reply(db, draft_id: str, summary: str) -> dict[str, Any]:
    draft = get_draft(db, draft_id)
    if draft["status"] != "sent":
        raise ValueError("Only sent drafts can receive a reply record.")
    db.execute("UPDATE outreach_draft SET status = 'replied' WHERE id = ?", (draft_id,))
    db.execute(
        "INSERT INTO communication_log(application_id, draft_id, at, direction, channel, summary) VALUES (?,?,?,?,?,?)",
        (draft["application_id"], draft_id, now_iso(), "inbound", draft["channel"], summary),
    )
    db.audit("outreach.reply", "outreach_draft", draft_id, {"summary": summary})
    return get_draft(db, draft_id)


def smtp_configured() -> bool:
    return all(os.environ.get(k) for k in ("CAREERPILOT_SMTP_HOST", "CAREERPILOT_SMTP_USER",
                                           "CAREERPILOT_SMTP_PASSWORD"))


def send_approved(db, draft_id: str, *, confirm: str) -> dict[str, Any]:
    """Send through SMTP only when it is explicitly configured and approved.

    Sending is blocked by default because no SMTP integration is configured.
    """
    if confirm != "SEND":
        raise ValueError("Sending requires confirm='SEND'.")
    draft = get_draft(db, draft_id)
    if draft["status"] != "approved":
        raise ValueError("Draft is not approved.")
    if not smtp_configured():
        raise ValueError(
            "Email sending is not configured. CareerPilot exported drafts only. "
            "Set CAREERPILOT_SMTP_* and obtain explicit approval before enabling sending."
        )
    host = os.environ["CAREERPILOT_SMTP_HOST"]
    port = int(os.environ.get("CAREERPILOT_SMTP_PORT", "587"))
    user = os.environ["CAREERPILOT_SMTP_USER"]
    password = os.environ["CAREERPILOT_SMTP_PASSWORD"]
    msg = EmailMessage()
    msg["To"] = draft["recipient_email"]
    msg["From"] = user
    msg["Subject"] = draft["subject"]
    msg.set_content(draft["body"])
    with smtplib.SMTP(host, port, timeout=20) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(msg)
    db.execute("UPDATE outreach_draft SET status = 'sent', sent_at = ?, send_method = 'smtp' WHERE id = ?",
               (now_iso(), draft_id))
    db.execute(
        "INSERT INTO communication_log(application_id, draft_id, at, direction, channel, summary) VALUES (?,?,?,?,?,?)",
        (draft["application_id"], draft_id, now_iso(), "outbound", "email", f"Sent via SMTP: {draft['subject']}"),
    )
    db.audit("outreach.sent_smtp", "outreach_draft", draft_id, {})
    return get_draft(db, draft_id)
