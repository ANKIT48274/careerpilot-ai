"""Email-application workflow with explicit automation modes.

Modes (stored in the ``apply_policy`` preference):

* ``draft_only`` - prepare drafts; sending is refused here.
* ``approval_required`` - the default: every send needs an approved draft and an
  explicitly approved application.
* ``rule_based`` - only after the candidate activates the policy with named role
  families, a daily limit and duplicate prevention. It still requires one
  explicit CLI invocation per queue run; it never runs on a timer.

Nothing here submits an application through an ATS API. Published-email routes
are the only automated path, and the destination must be an address that
literally appears in the posting.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import roles as role_taxonomy
from .db import Database, now_iso
from .delivery import PROVIDERS, resolve_provider
from .email_routes import verified_route
from .matching import stored_match
from .outreach import approve_draft, draft_outreach, get_draft, update_draft
from .tracker import create_application, transition

MODES = ("draft_only", "approval_required", "rule_based")
DEFAULT_MODE = "approval_required"

DEFAULT_POLICY: dict[str, Any] = {
    "mode": DEFAULT_MODE,
    "enabled": False,
    "allowed_families": [],
    "min_match_score": 45.0,
    "daily_limit": 10,
    "require_published_email": True,
    "signature_name": "",
    "contact_lookback_days": 30,
    "template_kind": "application_email",
}

AUTO_ENABLE_PHRASE = "ENABLE AUTO APPLY"

# A rule-based send is only allowed when the posting itself can be verified.
# Alert emails ship a truncated excerpt, so they must never qualify.
JD_PARTIAL_MARKERS = (
    "partial listing",
    "alert excerpt",
    "open the original posting",
    "imported from a indeed job-alert",
    "imported from a linkedin job-alert",
    "imported from a foundit job-alert",
)
JD_MIN_CHARS = 600
JD_MIN_REQUIREMENTS = 2
JOB_CLOSED_STATUSES = {"closed", "expired", "removed", "archived", "filled"}
JOB_VERIFIED_MAX_AGE_DAYS = 30

RESUME_SUFFIXES = {".pdf"}
MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024


def get_policy(db: Database) -> dict[str, Any]:
    from .store import get_preference

    stored = get_preference(db, "apply_policy") or {}
    policy = dict(DEFAULT_POLICY)
    policy.update({key: value for key, value in stored.items() if key in DEFAULT_POLICY})
    if policy["mode"] not in MODES:
        policy["mode"] = DEFAULT_MODE
    return policy


def set_policy(db: Database, patch: dict[str, Any], *, confirm: str | None = None) -> dict[str, Any]:
    from .store import set_preference

    current = get_policy(db)
    upcoming = dict(current)
    unknown = set(patch) - set(DEFAULT_POLICY)
    if unknown:
        raise ValueError(f"Unknown policy key(s): {', '.join(sorted(unknown))}")
    upcoming.update({k: v for k, v in patch.items() if k is not None})

    if upcoming["mode"] not in MODES:
        raise ValueError(f"Unknown mode: {upcoming['mode']}. Allowed: {', '.join(MODES)}.")
    try:
        upcoming["min_match_score"] = float(upcoming["min_match_score"])
    except (TypeError, ValueError) as exc:
        raise ValueError("min_match_score must be a number.") from exc
    if not 0 <= upcoming["min_match_score"] <= 100:
        raise ValueError("min_match_score must be between 0 and 100.")
    try:
        upcoming["daily_limit"] = int(upcoming["daily_limit"])
    except (TypeError, ValueError) as exc:
        raise ValueError("daily_limit must be a whole number.") from exc
    if not 0 <= upcoming["daily_limit"] <= 100:
        raise ValueError("daily_limit must be between 0 and 100.")

    families = upcoming.get("allowed_families") or []
    if isinstance(families, str):
        families = [item.strip() for item in families.split(",") if item.strip()]
    upcoming["allowed_families"] = list(families)

    if upcoming["mode"] == "rule_based":
        if confirm != AUTO_ENABLE_PHRASE:
            raise ValueError(
                f"Rule-based mode requires confirm='{AUTO_ENABLE_PHRASE}', named allowed "
                "families and enabled=true."
            )
        if not upcoming["allowed_families"]:
            raise ValueError("Rule-based mode requires at least one allowed role family.")
        if not upcoming.get("enabled"):
            raise ValueError("Rule-based mode requires enabled=true.")
        if not upcoming.get("signature_name"):
            raise ValueError(
                "Rule-based mode requires a signature_name (the public name used to sign "
                "application emails). Contact details stay out of CareerPilot."
            )
        upcoming["enabled"] = True
    else:
        upcoming["enabled"] = bool(upcoming.get("enabled"))

    set_preference(db, "apply_policy", upcoming, actor="apply")
    db.audit("apply.policy_changed", "preference", "apply_policy",
             {"mode": upcoming["mode"], "enabled": upcoming["enabled"]})
    return upcoming


def _recent_contact(db: Database, email: str, days: int) -> dict[str, Any] | None:
    since = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)).isoformat()
    row = db.one(
        "SELECT d.id, d.status, d.sent_at, d.subject FROM outreach_draft d "
        "WHERE lower(d.recipient_email) = lower(?) AND d.sent_at IS NOT NULL AND d.sent_at >= ? "
        "ORDER BY d.sent_at DESC LIMIT 1",
        (email, since),
    )
    return dict(row) if row else None


def _daily_sent_count(db: Database) -> int:
    today = date.today().isoformat()
    return int(db.scalar(
        "SELECT COUNT(*) FROM communication_log WHERE direction = 'outbound' "
        "AND channel = 'email' AND substr(at, 1, 10) = ?", (today,), default=0))


def _job_is_active(job: dict[str, Any]) -> tuple[bool, str]:
    status = str(job.get("status") or "").strip().lower()
    if status in JOB_CLOSED_STATUSES:
        return False, f"posting status is {status}"
    stamp = str(job.get("last_verified_at") or "").strip()
    if not stamp:
        return False, "posting was never verified against the source"
    try:
        checked = datetime.fromisoformat(stamp)
    except ValueError:
        return False, f"unreadable verification timestamp: {stamp}"
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - checked
    if age.days > JOB_VERIFIED_MAX_AGE_DAYS:
        return False, f"posting last verified {age.days} days ago"
    return True, f"status {status or 'unknown'}, verified {str(stamp)[:10]}"


def _jd_completeness(db: Database, job: dict[str, Any]) -> tuple[bool, str]:
    text = " ".join(
        part for part in (job.get("description"), job.get("responsibilities")) if part
    ).strip()
    low = text.lower()
    source_url = str(job.get("source_url") or "")
    if (source_url.startswith("manual://")
            or str(job.get("source_platform") or "") == "hiring_post"):
        # A hiring post reaches the store only when the candidate pasted it and
        # confirmed the import, so there is no alert excerpt to guard against.
        if len(text) < 120:
            return False, f"pasted post is only {len(text)} chars"
        return True, f"candidate-supplied hiring post ({len(text)} chars)"
    for marker in JD_PARTIAL_MARKERS:
        if marker in low:
            return False, (
                "posting is an alert excerpt, not the full description "
                f"(found {marker!r}); open the original posting first"
            )
    if len(text) < JD_MIN_CHARS:
        return False, f"description is only {len(text)} chars; cannot verify the real JD"
    tail = text.rstrip()
    if tail.endswith(("…", "...")) or len(tail.splitlines()[-1]) > 300:
        return False, "description looks truncated mid-sentence or mid-URL"
    reqs = int(db.scalar(
        "SELECT COUNT(*) FROM job_requirement WHERE job_id = ?", (job["id"],), default=0))
    if reqs < JD_MIN_REQUIREMENTS:
        return False, f"only {reqs} requirement(s) extracted from the JD"
    return True, f"full description ({len(text)} chars, {reqs} requirements)"


def resume_attachment(application: dict[str, Any]) -> tuple[Path | None, str]:
    """Return the tailored resume file to attach, or an explanation why not."""
    ref = str(application.get("resume_ref") or "").strip()
    if not ref:
        return None, "no tailored resume is attached (resume_ref is empty)"
    path = Path(ref).expanduser()
    if not path.is_absolute():
        return None, f"resume reference is not a file path: {ref}"
    if not path.exists():
        return None, f"resume file does not exist: {ref}"
    if not path.is_file():
        return None, f"resume path is not a regular file: {ref}"
    if path.suffix.lower() not in RESUME_SUFFIXES:
        return None, f"resume is not a PDF: {ref}"
    try:
        size = path.stat().st_size
    except OSError as exc:
        return None, f"resume file is unreadable: {exc}"
    if size == 0:
        return None, f"resume file is empty: {ref}"
    if size > MAX_ATTACHMENT_BYTES:
        return None, f"resume file is larger than {MAX_ATTACHMENT_BYTES} bytes: {size}"
    if not os.access(path, os.R_OK):
        return None, f"resume file is not readable: {ref}"
    head = path.open("rb").read(5)
    if head != b"%PDF-":
        return None, f"resume file is not a valid PDF (bad header): {ref}"
    return path, f"{path.name} ({size} bytes, PDF header ok)"


def _resume_library(settings) -> dict[str, str]:
    raw = settings.get("apply.resume_library") or {}
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items() if value}


def library_resume(settings, family: str | None) -> Path | None:
    """Return the saved role-family resume, else the configured fallback.

    The library holds resumes the candidate already built and reviewed through
    the resume harness. Nothing is generated or invented here.
    """
    refs: list[str] = []
    if family:
        ref = _resume_library(settings).get(family)
        if ref:
            refs.append(ref)
    fallback = settings.get("apply.resume_fallback")
    if fallback:
        refs.append(str(fallback))
    for ref in refs:
        path = Path(ref).expanduser()
        if path.is_absolute() and path.is_file() and path.suffix.lower() in RESUME_SUFFIXES:
            return path
    return None


def form_answers(settings) -> dict[str, str]:
    """Truthful answers to recurring application questions, never guessed.

    The candidate supplies each value in ``apply.answers`` (for example the
    current CTC); anything not supplied is simply absent, so a form question
    without an answer stays a question for the candidate.
    """
    raw = settings.get("apply.answers", {}) or {}
    answers: dict[str, str] = {}
    for key, value in dict(raw).items():
        text = str(value or "").strip()
        if text:
            answers[str(key)] = text
    return answers


def certifications(settings) -> list[str]:
    """Certifications the candidate actually holds.

    A form asking "which of the following do you have?" only ever has these
    ticked. An empty list means nothing is ticked at all.
    """
    raw = settings.get("apply.certifications", []) or []
    if isinstance(raw, str):
        raw = [item.strip() for item in raw.split(",")]
    return [str(item).strip() for item in raw if str(item).strip()]


def job_resume(settings, job_id: str | None) -> Path | None:
    """A resume built for this exact job, if one has been exported.

    The file lives in ``apply.resume_jobs_dir`` and is named after the job id,
    so the resume harness output for one posting can never be attached to
    another.
    """
    raw = settings.get("apply.resume_jobs_dir")
    if not raw or not job_id:
        return None
    folder = Path(str(raw)).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        return None
    for suffix in RESUME_SUFFIXES:
        path = folder / f"{job_id}{suffix}"
        if path.is_file():
            return path
    return None


def resume_for_job(db: Database, settings, job_id: str,
                   family: str | None) -> tuple[Path | None, str]:
    """Resume for one application: built-for-this-job, attached, then family.

    ``apply.tailored_resume_required`` (default on) means the family library is
    only a starting point: without a resume built for this job the application
    is blocked instead of going out with a generic file.
    """
    application = db.one("SELECT * FROM application WHERE job_id = ?", (job_id,))
    if application:
        path, reason = resume_attachment(dict(application))
        if path is not None:
            return path, reason
    built = job_resume(settings, job_id)
    if built is not None:
        return built, f"{built.name} (built for this job)"
    if bool(settings.get("apply.tailored_resume_required", True)):
        return None, ("no resume built for this job yet; run: careerpilot resume prepare "
                      "<application-id>, then careerpilot resume generate <application-id>")
    fallback = library_resume(settings, family)
    if fallback is None:
        return None, "no reviewed resume for this family"
    return fallback, f"{fallback.name} (role-family library)"


def attach_library_resume(db: Database, settings, application: dict[str, Any],
                          family: str | None) -> tuple[Path | None, str]:
    """Attachment for an application, honouring the tailored-resume rule."""
    path, reason = resume_attachment(application)
    if path is not None:
        return path, reason
    built = job_resume(settings, application.get("job_id"))
    if built is not None and built.is_file():
        db.execute(
            "UPDATE application SET resume_ref = ?, updated_at = ? WHERE id = ?",
            (str(built), now_iso(), application["id"]))
        updated = dict(db.one("SELECT * FROM application WHERE id = ?", (application["id"],)))
        return resume_attachment(updated)
    if bool(settings.get("apply.tailored_resume_required", True)):
        return None, ("no resume built for this job yet; build it in the resume harness "
                      "and export it, then retry")
    fallback = library_resume(settings, family)
    if fallback is None:
        return None, reason
    db.execute(
        "UPDATE application SET resume_ref = ?, updated_at = ? WHERE id = ?",
        (str(fallback), now_iso(), application["id"]))
    updated = dict(db.one("SELECT * FROM application WHERE id = ?", (application["id"],)))
    return resume_attachment(updated)


def evaluate(db: Database, settings, job_id: str, *, strict: bool = False) -> dict[str, Any]:
    """Decide whether a job may become an automated email application.

    ``strict=True`` adds the gates that a rule-based (no per-email approval)
    send must satisfy: a live, recently verified posting, a complete job
    description, and a published, verifiable recipient.
    """
    policy = get_policy(db)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, *, blocking: bool = True) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail, "blocking": blocking})

    job = db.one("SELECT * FROM job WHERE id = ?", (job_id,))
    if not job:
        add("job", False, f"job not found: {job_id}")
        return {"job_id": job_id, "eligible": False, "checks": checks,
                "family": None, "score": None, "route": None}
    job = dict(job)

    family = role_taxonomy.classify_title(job["title"], settings)
    add("role_family", family is not None,
        f"classified as {family}" if family else "title does not match an approved family")

    allowed = policy.get("allowed_families") or []
    if allowed:
        add("family_allowed", family in allowed,
            f"family {family} allowed" if family in allowed
            else f"family {family or 'unknown'} is not in the approved list")
    else:
        add("family_allowed", True, "no family restriction configured", blocking=False)

    match = stored_match(db, job_id)
    score = float(match["score"]) if match and match.get("score") is not None else None
    if score is None:
        add("match_score", False, "no stored match yet; run: careerpilot jobs analyze --limit 1")
    else:
        add("match_score", score >= policy["min_match_score"],
            f"score {score:.1f} vs minimum {policy['min_match_score']:.1f}")

    injection = job.get("injection_flags_json") or "[]"
    add("injection_flags", injection in ("", "[]", "null"),
        "no instruction-injection flags" if injection in ("", "[]", "null")
        else "posting contains instruction-like text; review manually")

    existing = db.one("SELECT * FROM application WHERE job_id = ?", (job_id,))
    prior_applied = bool(existing and (existing["applied_on"] or existing["status"] in
                                       {"APPLIED", "OFFER", "TECHNICAL_ROUND", "HR_ROUND",
                                        "INTERVIEW", "FOLLOW_UP"}))
    add("duplicate_application", not prior_applied,
        "no prior application" if not prior_applied else "this job was already applied to")

    route = verified_route(db, job_id)
    if route is None:
        add("published_email", not policy["require_published_email"],
            "no published application email" if policy["require_published_email"]
            else "no published application email; policy allows other routes",
            blocking=bool(policy["require_published_email"]))
    else:
        add("published_email", True,
            f"{route['email']} ({route['confidence']} confidence, "
            f"{'company domain' if route['email_domain_ok'] else 'different domain'})")
        recent = _recent_contact(db, route["email"], int(policy["contact_lookback_days"]))
        add("recipient_history", recent is None,
            "recipient not contacted recently" if recent is None
            else f"already contacted {route['email']} on {str(recent['sent_at'])[:10]}")
        if strict:
            domain_ok = bool(route.get("email_domain_ok"))
            add("recipient_affiliation", domain_ok,
                "published on the employer domain" if domain_ok
                else "published address is not on the employer domain; verify the agency manually")
            confidence_ok = str(route.get("confidence") or "").lower() in {"high", "medium"}
            add("recipient_confidence", confidence_ok,
                f"route confidence {route.get('confidence')}")

    if strict:
        ok, detail = _job_is_active(job)
        add("job_active", ok, detail)
        ok, detail = _jd_completeness(db, job)
        add("full_jd", ok, detail)

    blocking_failures = [c for c in checks if c["blocking"] and not c["ok"]]
    return {
        "job_id": job_id,
        "eligible": not blocking_failures,
        "checks": checks,
        "family": family,
        "score": score,
        "route": route,
        "policy": policy,
        "blocking_failures": [c["check"] for c in blocking_failures],
    }


def _apply_signature(policy: dict[str, Any], subject: str, body: str) -> tuple[str, str, bool]:
    """Fill only the public name; contact details are never stored or invented."""
    name = (policy.get("signature_name") or "").strip()
    if not name:
        return subject, body, False
    cleaned = body.replace("{{NAME}}", name)
    # The contact placeholder is removed rather than guessed.
    cleaned = "\n".join(line for line in cleaned.splitlines() if "{{CONTACT}}" not in line).strip()
    cleaned = cleaned.replace("{{RECIPIENT_NAME}}", "Hiring Team")
    return subject.replace("{{NAME}}", name), cleaned, True


def prepare(db: Database, settings, job_id: str) -> dict[str, Any]:
    """Create or refresh the application record and its email draft."""
    decision = evaluate(db, settings, job_id)
    if not decision["eligible"]:
        return {"prepared": False, "reason": "not eligible",
                "blocking": decision["blocking_failures"], "decision": decision}

    policy = decision["policy"]
    route = decision["route"]
    if route is None:
        return {"prepared": False, "reason": "no published application email",
                "decision": decision}

    created = create_application(db, job_id, notes=f"Prepared from {route['email']}")
    application = created["application"]
    app_id = application["id"]

    db.execute(
        "UPDATE application SET application_route = 'email', application_email = ?, updated_at = ? "
        "WHERE id = ?", (route["email"], now_iso(), app_id))
    if application["status"] == "DISCOVERED":
        transition(db, app_id, "SHORTLISTED", note="Eligible for a published email application.")
    if application["status"] == "SHORTLISTED":
        transition(db, app_id, "APPLICATION_READY",
                   note=f"Application prepared for {route['email']}.")

    existing_draft = db.one(
        "SELECT * FROM outreach_draft WHERE application_id = ? AND kind = ? "
        "AND status IN ('draft','approved') ORDER BY created_at DESC LIMIT 1",
        (app_id, policy["template_kind"]))
    if existing_draft:
        draft_id = existing_draft["id"]
    else:
        draft = draft_outreach(db, settings, app_id, policy["template_kind"],
                               recipient_email=route["email"],
                               recipient_name="Hiring Team",
                               channel="email")
        draft_id = draft["id"]

    draft = get_draft(db, draft_id)
    subject, body, signed = _apply_signature(policy, draft["subject"], draft["body"])
    if (subject, body) != (draft["subject"], draft["body"]):
        draft = update_draft(db, draft_id, subject=subject, body=body)

    db.audit("apply.prepared", "application", app_id,
             {"job_id": job_id, "email": route["email"], "signed": signed})
    return {
        "prepared": True,
        "application": dict(db.one("SELECT * FROM application WHERE id = ?", (app_id,))),
        "draft": draft,
        "route": route,
        "signed": signed,
        "needs_signature": not signed,
        "decision": decision,
    }


def approve(db: Database, application_id: str, *, confirm: str) -> dict[str, Any]:
    if confirm != "APPROVE":
        raise ValueError("Approval requires confirm='APPROVE'.")
    app = db.one("SELECT * FROM application WHERE id = ?", (application_id,))
    if not app:
        raise ValueError(f"application not found: {application_id}")
    if app["status"] not in {"APPLICATION_READY", "USER_APPROVED"}:
        raise ValueError(f"Application is {app['status']}; prepare it first.")
    result = transition(db, application_id, "USER_APPROVED",
                        note="Candidate approved the prepared application.",
                        confirmation=None)
    db.audit("apply.approved", "application", application_id, {})
    return {**result, "application": dict(db.one(
        "SELECT * FROM application WHERE id = ?", (application_id,)))}


def _policy_allows_send(db: Database, policy: dict[str, Any],
                        application: dict[str, Any], *, queue: bool) -> None:
    mode = policy["mode"]
    if mode == "draft_only":
        raise ValueError("Policy mode is draft_only: sending is disabled. Use outreach export.")
    if mode == "rule_based":
        if not policy.get("enabled"):
            raise ValueError("Rule-based mode is not enabled. Run: careerpilot apply policy --enable")
        sent_today = _daily_sent_count(db)
        daily_cap = int(policy["daily_limit"])
        if daily_cap > 0 and sent_today >= daily_cap:
            raise ValueError(
                f"Daily limit reached ({sent_today}/{policy['daily_limit']}). Nothing was sent.")
        if application["status"] not in {"APPLICATION_READY", "USER_APPROVED"}:
            raise ValueError("Application is not prepared for sending.")
    elif mode == "approval_required":
        if application["status"] != "USER_APPROVED":
            raise ValueError(
                "Application must be approved first: careerpilot apply approve APP_ID --confirm APPROVE")
        if queue:
            raise ValueError("approval_required mode sends one application at a time, not a queue.")


def send(db: Database, settings, application_id: str, *, confirm: str,
         provider: str | None = None, queue: bool = False,
         client: Any | None = None,
         attachment_path: Path | None = None) -> dict[str, Any]:
    """Send one prepared email application. Every gate must pass."""
    if confirm != "SEND":
        raise ValueError("Sending requires confirm='SEND'.")
    app = db.one("SELECT * FROM application WHERE id = ?", (application_id,))
    if not app:
        raise ValueError(f"application not found: {application_id}")
    app = dict(app)
    if app["applied_on"]:
        raise ValueError("This application already has a submission record; refusing to send again.")
    if app["status"] not in {"USER_APPROVED", "APPLICATION_READY"}:
        raise ValueError(f"Application is {app['status']} and cannot be sent.")
    policy = get_policy(db)
    _policy_allows_send(db, policy, app, queue=queue)

    attachment = attachment_path
    if policy["mode"] == "rule_based":
        # No human reviews this email, so the resume must be real and on disk.
        if attachment is None:
            job_row = db.one("SELECT title FROM job WHERE id = ?", (app["job_id"],))
            title = (dict(job_row) or {}).get("title") if job_row else ""
            family = role_taxonomy.classify_title(str(title or ""), settings)
            attachment, reason = attach_library_resume(db, settings, app, family)
            if attachment is None:
                raise ValueError(f"Automatic send blocked: {reason}.")

    email = (app.get("application_email") or "").strip()
    if not email:
        raise ValueError("No application email is recorded; prepare the application first.")
    route = verified_route(db, app["job_id"])
    if route is None or route["email"].lower() != email.lower():
        raise ValueError("The recorded email is no longer a verified published route.")
    draft = db.one(
        "SELECT * FROM outreach_draft WHERE application_id = ? AND status IN ('draft','approved') "
        "ORDER BY created_at DESC LIMIT 1", (application_id,))
    if not draft:
        raise ValueError("No email draft is attached; run: careerpilot apply prepare JOB_ID")
    draft = dict(draft)
    if draft["status"] != "approved":
        raise ValueError("Draft must be approved before sending (careerpilot outreach approve).")

    selected = (provider or (resolve_provider() if policy["mode"] != "rule_based"
                             else "") or "").strip().lower()
    if not selected:
        selected = "gmail_api" if policy["mode"] == "rule_based" else "none"
    if selected not in PROVIDERS:
        raise ValueError(f"Unknown provider: {selected}")
    if selected == "none":
        raise ValueError("No email provider is configured; connect Gmail or configure SMTP.")
    if selected == "smtp":
        from .outreach import send_approved as smtp_send

        if attachment is not None:
            raise ValueError(
                "Resume attachments are only supported through the Gmail API provider; "
                "select --provider gmail_api.")
        result = smtp_send(db, draft["id"], confirm="SEND")
        message_id = None
    else:
        from .gmail.send import send_draft

        result = send_draft(db, settings, draft["id"], confirm="SEND", client=client,
                            attachment_path=attachment)
        message_id = result.get("message_id")

    confirmation = f"gmail:{message_id}" if message_id else "smtp:sent"
    now = now_iso()
    db.execute(
        "UPDATE application SET status = 'APPLIED', applied_on = COALESCE(applied_on, ?), "
        "gmail_message_id = ?, submission_confirmation = ?, confirmation_evidence = ?, "
        "updated_at = ? WHERE id = ?",
        (date.today().isoformat(), message_id, confirmation,
         f"Sent to {email} via {selected}", now, application_id))
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (application_id, now, "applied", f"Email application sent to {email} via {selected}"))
    if message_id:
        db.execute("UPDATE gmail_message SET category = 'application_sent' WHERE message_id = ?",
                   (message_id,))
    db.audit("apply.sent", "application", application_id,
             {"job_id": app["job_id"], "company": app.get("company"),
              "title": app.get("title"), "source_url": app.get("job_url"),
              "email": email, "provider": selected, "message_id": message_id,
              "resume_ref": app.get("resume_ref"),
              "resume_attached": attachment.name if attachment else None,
              "score": (stored_match(db, app["job_id"]) or {}).get("score")})
    return {
        "application": dict(db.one("SELECT * FROM application WHERE id = ?", (application_id,))),
        "provider": selected,
        "message_id": message_id,
        "confirmation": confirmation,
        "draft_id": draft["id"],
        "attachment": attachment.name if attachment else None,
    }


def apply_one(db: Database, settings, job_id: str, *, confirm: str) -> dict[str, Any]:
    """Prepare, approve and send one job under the active rule-based policy.

    Used when a single posting is supplied directly (for example an imported
    hiring post) instead of waiting for the next queue run.
    """
    if confirm != "SEND":
        raise ValueError("Sending requires confirm='SEND'.")
    policy = get_policy(db)
    if policy["mode"] != "rule_based" or not policy.get("enabled"):
        raise ValueError("apply_one requires an enabled rule_based policy.")
    decision = evaluate(db, settings, job_id, strict=True)
    if not decision["eligible"]:
        return {"sent": False, "job_id": job_id,
                "blocking": decision["blocking_failures"]}
    prepared = prepare(db, settings, job_id)
    if not prepared.get("prepared"):
        return {"sent": False, "job_id": job_id,
                "blocking": [prepared.get("reason")]}
    app_id = prepared["application"]["id"]
    attachment, reason = attach_library_resume(
        db, settings, prepared["application"], decision.get("family"))
    if attachment is None:
        return {"sent": False, "job_id": job_id, "blocking": [f"resume: {reason}"]}
    approve_draft(db, prepared["draft"]["id"], approver="rule_based_policy",
                  confirm="APPROVE")
    transition(db, app_id, "USER_APPROVED",
               note="Rule-based policy approved the prepared application.")
    outcome = send(db, settings, app_id, confirm="SEND", queue=True,
                   attachment_path=attachment)
    return {"sent": True, "job_id": job_id, "application_id": app_id, **outcome}


def queue(db: Database, settings, *, confirm: str | None = None,
          dry_run: bool = False) -> dict[str, Any]:
    """Rule-based queue: evaluate eligible jobs, prepare, approve and send them.

    One explicit invocation is the human authorisation for the bounded batch.
    ``dry_run=True`` only reports what would happen; it never prepares, approves
    or sends anything.
    """
    if not dry_run and confirm != "SEND":
        raise ValueError("A queue run requires confirm='SEND'.")
    policy = get_policy(db)
    if policy["mode"] != "rule_based":
        raise ValueError("Queue mode requires rule_based policy.")
    if not policy.get("enabled"):
        raise ValueError("Rule-based mode is not enabled.")
    # Only the newest match row per job. Joining every revision let a stale,
    # higher score from an older profile revision select a job for the queue
    # while the gate (stored_match) read the current, lower score.
    rows = db.query(
        "SELECT j.id, j.company_name, j.title, m.score FROM job j "
        "LEFT JOIN job_match m ON m.id = ("
        "  SELECT m2.id FROM job_match m2 WHERE m2.job_id = j.id "
        "  ORDER BY m2.created_at DESC, m2.id DESC LIMIT 1) "
        "WHERE j.ignored = 0 AND (j.saved = 1 OR j.status = 'shortlisted' OR m.score >= ?) "
        "ORDER BY COALESCE(m.score, 0) DESC LIMIT 50",
        (float(policy["min_match_score"]),),
    )
    if dry_run:
        report = []
        for row in rows:
            decision = evaluate(db, settings, row["id"], strict=True)
            report.append({
                "job_id": row["id"],
                "company": row["company_name"],
                "title": row["title"],
                "score": row["score"],
                "eligible": decision["eligible"],
                "blocking": decision["blocking_failures"],
            })
        return {"candidates": len(rows), "dry_run": True,
                "eligible": sum(1 for item in report if item["eligible"]),
                "jobs": report, "policy": policy}
    sent, blocked = [], []
    for row in rows:
        decision = evaluate(db, settings, row["id"], strict=True)
        if not decision["eligible"]:
            blocked.append({"job_id": row["id"], "reasons": decision["blocking_failures"]})
            continue
        prepared = prepare(db, settings, row["id"])
        if not prepared.get("prepared"):
            blocked.append({"job_id": row["id"], "reasons": [prepared.get("reason")]})
            continue
        app_id = prepared["application"]["id"]
        attachment, reason = attach_library_resume(
            db, settings, prepared["application"], decision.get("family"))
        if attachment is None:
            blocked.append({"job_id": row["id"], "reasons": [f"resume: {reason}"]})
            continue
        try:
            # The rule-based policy is the approval for this bounded batch, so the
            # prepared draft is approved here; send() refuses an unapproved draft.
            approve_draft(db, prepared["draft"]["id"], approver="rule_based_policy",
                          confirm="APPROVE")
            transition(db, app_id, "USER_APPROVED",
                       note="Rule-based policy approved the prepared application.")
            outcome = send(db, settings, app_id, confirm="SEND", queue=True,
                           attachment_path=attachment)
            sent.append({"job_id": row["id"], "application_id": app_id,
                         "message_id": outcome.get("message_id")})
        except ValueError as exc:
            blocked.append({"job_id": row["id"], "reasons": [str(exc)]})
    return {"candidates": len(rows), "sent": sent, "blocked": blocked, "policy": policy}
