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

from datetime import date, datetime, timedelta, timezone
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


def evaluate(db: Database, settings, job_id: str) -> dict[str, Any]:
    """Decide whether a job may become an automated email application."""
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
        if sent_today >= int(policy["daily_limit"]):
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
         client: Any | None = None) -> dict[str, Any]:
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

    selected = (provider or resolve_provider()).strip().lower()
    if selected not in PROVIDERS:
        raise ValueError(f"Unknown provider: {selected}")
    if selected == "none":
        raise ValueError("No email provider is configured; connect Gmail or configure SMTP.")
    if selected == "smtp":
        from .outreach import send_approved as smtp_send

        result = smtp_send(db, draft["id"], confirm="SEND")
        message_id = None
    else:
        from .gmail.send import send_draft

        result = send_draft(db, settings, draft["id"], confirm="SEND", client=client)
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
             {"email": email, "provider": selected, "message_id": message_id})
    return {
        "application": dict(db.one("SELECT * FROM application WHERE id = ?", (application_id,))),
        "provider": selected,
        "message_id": message_id,
        "confirmation": confirmation,
        "draft_id": draft["id"],
    }


def queue(db: Database, settings, *, confirm: str) -> dict[str, Any]:
    """Rule-based queue: evaluate eligible jobs, prepare, approve and send them.

    One explicit invocation is the human authorisation for the bounded batch.
    """
    if confirm != "SEND":
        raise ValueError("A queue run requires confirm='SEND'.")
    policy = get_policy(db)
    if policy["mode"] != "rule_based":
        raise ValueError("Queue mode requires rule_based policy.")
    if not policy.get("enabled"):
        raise ValueError("Rule-based mode is not enabled.")
    rows = db.query(
        "SELECT DISTINCT j.id FROM job j "
        "LEFT JOIN job_match m ON m.job_id = j.id "
        "WHERE j.ignored = 0 AND (j.saved = 1 OR j.status = 'shortlisted' OR m.score >= ?) "
        "ORDER BY COALESCE(m.score, 0) DESC LIMIT 50",
        (float(policy["min_match_score"]),),
    )
    sent, blocked = [], []
    for row in rows:
        decision = evaluate(db, settings, row["id"])
        if not decision["eligible"]:
            blocked.append({"job_id": row["id"], "reasons": decision["blocking_failures"]})
            continue
        prepared = prepare(db, settings, row["id"])
        if not prepared.get("prepared"):
            blocked.append({"job_id": row["id"], "reasons": [prepared.get("reason")]})
            continue
        app_id = prepared["application"]["id"]
        try:
            transition(db, app_id, "USER_APPROVED",
                       note="Rule-based policy approved the prepared application.")
            outcome = send(db, settings, app_id, confirm="SEND", queue=True)
            sent.append({"job_id": row["id"], "application_id": app_id,
                         "message_id": outcome.get("message_id")})
        except ValueError as exc:
            blocked.append({"job_id": row["id"], "reasons": [str(exc)]})
    return {"candidates": len(rows), "sent": sent, "blocked": blocked, "policy": policy}
