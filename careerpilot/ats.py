"""ATS auto-apply: fill and submit public application forms, truthfully.

What this covers
----------------
Greenhouse, Lever and Ashby job boards publish the application form itself, with
no account needed. Those can be filled and submitted in a real browser. Email
routes (a published ``jobs@`` address) are handled by :mod:`careerpilot.apply`.

What this does not cover
------------------------
Naukri, LinkedIn Easy Apply, Indeed and Workday accounts need a signed-in
session. Automating them is out of scope (account risk), so those postings stay
manual links in the daily message.

Gate order for one attempt
--------------------------
job active -> role family allowed -> not already applied -> score floor ->
resume on disk -> contact details known -> daily limit -> cooldown ->
form filled -> captcha check -> submit -> confirmation recorded.

The policy switch is ``apply.ats``; when ``apply.ats.submit`` is false the form
is filled and left alone (useful for a dry run). Nothing is ever marked APPLIED
without a confirmation from the employer's page.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import roles as role_taxonomy
from .apply import get_policy, resume_for_job
from .contact import load_contact, missing_contact
from .db import Database, new_id, now_iso
from .focus import is_focus_title
from .matching import stored_match
from .tracker import create_application, transition

from .ats_browser import (DEFAULT_PROVIDERS, SUPPORTED, apply_url, detect_provider,
                          fill_and_maybe_submit)

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "submit": False,
    "providers": list(DEFAULT_PROVIDERS),
    "min_score": 55.0,
    "focus_min_score": 45.0,
    "daily_limit": 10,
    "cooldown_hours": 12,
    "headless": True,
    "handoff_seconds": 0,
    "timeout_seconds": 90,
}

JOB_CLOSED = {"closed", "expired", "removed", "archived", "filled"}
APPLIED_STATUSES = {"APPLIED", "FOLLOW_UP", "INTERVIEW", "TECHNICAL_ROUND", "HR_ROUND", "OFFER"}


def ats_config(settings) -> dict[str, Any]:
    raw = settings.get("apply.ats", {}) or {}
    config = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        for key, value in raw.items():
            if value is not None:
                config[key] = value
    config["enabled"] = bool(config["enabled"])
    config["submit"] = bool(config["submit"])
    config["headless"] = bool(config["headless"])
    config["handoff_seconds"] = max(0, int(config["handoff_seconds"]))
    config["providers"] = [str(p) for p in (config.get("providers") or []) if str(p) in SUPPORTED]
    for key in ("min_score", "focus_min_score"):
        config[key] = float(config[key])
    config["daily_limit"] = max(0, int(config["daily_limit"]))  # 0 = no cap
    config["cooldown_hours"] = int(config["cooldown_hours"])
    config["timeout_seconds"] = int(config["timeout_seconds"])
    return config


def _limit_reached(db: Database, config: dict[str, Any]) -> bool:
    today = date.today().isoformat()
    sent = int(db.scalar(
        "SELECT COUNT(*) FROM ats_attempt WHERE status = 'submitted' AND date(created_at) = ?",
        (today,), default=0))
    limit = int(config["daily_limit"])
    if limit <= 0:
        return False          # 0 disables the cap; the other gates still apply
    return sent >= limit


def _cooling_down(db: Database, job_id: str, hours: int) -> tuple[bool, str]:
    last = db.one("SELECT * FROM ats_attempt WHERE job_id = ? AND status <> 'failed' "
                  "ORDER BY created_at DESC, id DESC LIMIT 1", (job_id,))
    last = dict(last) if last else None
    if not last:
        return False, ""
    try:
        created = datetime.fromisoformat(str(last["created_at"]))
    except ValueError:
        return False, ""
    age = datetime.now(created.tzinfo) - created
    if age < timedelta(hours=hours):
        return True, f"attempted {age.total_seconds() / 3600:.1f}h ago"
    return False, ""


def evaluate(db: Database, settings, job_id: str, *, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Whether an ATS form may be filled (and submitted) for this job."""
    config = config or ats_config(settings)
    policy = get_policy(db)
    from .store import candidate_preferences

    prefs = candidate_preferences(db)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, *, blocking: bool = True) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail, "blocking": blocking})

    job = db.one("SELECT * FROM job WHERE id = ?", (job_id,))
    if not job:
        add("job", False, f"job not found: {job_id}")
        return {"job_id": job_id, "eligible": False, "checks": checks,
                "family": None, "score": None, "provider": None, "url": None}
    job = dict(job)

    url = job.get("application_url") or job.get("official_url") or ""
    provider = detect_provider(url)
    add("form_provider", provider in config["providers"],
        f"{provider} public form" if provider in config["providers"]
        else f"{provider or 'no public form'} (not an enabled ATS)")

    add("job_active", str(job.get("status") or "").lower() not in JOB_CLOSED
        and not job.get("ignored"), f"status {job.get('status')}")
    family = role_taxonomy.classify_title(job["title"], settings)
    add("role_family", family is not None,
        f"classified as {family}" if family else "title does not match an approved family")
    allowed = policy.get("allowed_families") or []
    add("family_allowed", not allowed or family in allowed,
        "family allowed" if not allowed or family in allowed
        else f"family {family or 'unknown'} is not in the approved list")

    existing = db.one("SELECT * FROM application WHERE job_id = ?", (job_id,))
    prior = bool(existing and (existing["applied_on"] or existing["status"] in APPLIED_STATUSES))
    add("duplicate_application", not prior,
        "no prior application" if not prior else "this job was already applied to")

    match = stored_match(db, job_id)
    score = float(match["score"]) if match and match.get("score") is not None else None
    focus = is_focus_title(str(job.get("title") or ""), settings, prefs)
    floor = config["focus_min_score"] if focus else config["min_score"]
    if score is None:
        add("match_score", False, "no stored match yet; run: careerpilot jobs analyze")
    else:
        add("match_score", score >= floor,
            f"score {score:.1f} vs minimum {floor:.1f}"
            + (" (focus role)" if focus and floor != config["min_score"] else ""))

    resume, resume_reason = resume_for_job(db, settings, job_id, family)
    add("resume", resume is not None,
        f"resume ready: {resume.name}" if resume else resume_reason)

    missing = missing_contact(settings, db)
    add("contact", not missing,
        "contact details complete" if not missing
        else "contact details incomplete: " + ", ".join(missing))

    add("daily_limit", not _limit_reached(db, config),
        f"daily limit {config['daily_limit']}")

    cooling, detail = _cooling_down(db, job_id, config["cooldown_hours"])
    add("cooldown", not cooling, detail or "no recent attempt")

    blocking = [c for c in checks if c["blocking"] and not c["ok"]]
    return {
        "job_id": job_id,
        "eligible": not blocking,
        "checks": checks,
        "family": family,
        "score": score,
        "focus": focus,
        "provider": provider,
        "url": apply_url(url, provider) if provider else url,
        "blocking_failures": [c["check"] for c in blocking],
    }


def candidates(db: Database, settings, *, config: dict[str, Any] | None = None,
               limit: int | None = None) -> list[dict[str, Any]]:
    """Form-bearing active jobs, focus first, then score, with eligibility."""
    config = config or ats_config(settings)
    rows = db.query(
        "SELECT j.id, j.title, j.company_name, j.application_url, j.official_url, "
        "m.score AS score FROM job j "
        "LEFT JOIN job_match m ON m.id = ("
        "  SELECT m2.id FROM job_match m2 WHERE m2.job_id = j.id "
        "  ORDER BY m2.created_at DESC, m2.id DESC LIMIT 1) "
        "WHERE j.ignored = 0 AND lower(j.status) NOT IN "
        "('closed','expired','removed','archived','filled') "
        "ORDER BY COALESCE(m.score, 0) DESC")
    from .store import candidate_preferences

    prefs = candidate_preferences(db)
    out: list[dict[str, Any]] = []
    for row in rows:
        row = dict(row)
        url = row.get("application_url") or row.get("official_url") or ""
        provider = detect_provider(url)
        if provider not in config["providers"]:
            continue
        decision = evaluate(db, settings, row["id"], config=config)
        out.append({
            "job_id": row["id"], "company": row["company_name"], "title": row["title"],
            "score": row["score"], "provider": provider, "url": decision["url"],
            "focus": is_focus_title(str(row["title"] or ""), settings, prefs),
            "eligible": decision["eligible"],
            "blocking": decision["blocking_failures"],
        })
    out.sort(key=lambda item: (0 if item["focus"] else 1, -(item["score"] or 0)))
    return out[:limit] if limit else out


def _audit_dir(settings, job_id: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path(settings.data_dir) / "apply-audit" / f"{stamp}-{job_id}"


def _record(db: Database, job_id: str, outcome, *, application_id: str | None = None) -> str:
    attempt_id = new_id("ats")
    now = now_iso()
    shots = [p for p in outcome.screenshots if p]
    db.execute(
        "INSERT INTO ats_attempt(id, job_id, application_id, provider, url, status, reason, "
        "fields_json, unanswered_json, confirmation, screenshot_path, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (attempt_id, job_id, application_id, outcome.provider, outcome.url,
         outcome.status, outcome.reason[:500],
         json.dumps(outcome.filled, ensure_ascii=False),
         json.dumps(outcome.unanswered, ensure_ascii=False),
         outcome.confirmation, shots[-1] if shots else None, now, now))
    db.audit("ats.attempt", "job", job_id,
             {"provider": outcome.provider, "status": outcome.status,
              "fields": len(outcome.filled), "unanswered": len(outcome.unanswered)})
    return attempt_id


def _mark_applied(db: Database, settings, job: dict[str, Any], *, provider: str,
                  confirmation: str, attempt_id: str) -> str:
    created = create_application(
        db, job["id"],
        notes=f"ATS application via {provider} (attempt {attempt_id}).")
    app_id = created["application"]["id"]
    app = created["application"]
    if app["status"] != "APPLIED":
        try:
            transition(db, app_id, "APPLIED",
                       confirmation=f"ats:{provider}:{confirmation}"[:300],
                       note=f"Submitted on the employer's {provider} form.")
        except ValueError:
            db.execute("UPDATE application SET status = 'APPLIED', applied_on = ?, updated_at = ? "
                       "WHERE id = ?", (date.today().isoformat(), now_iso(), app_id))
    now = now_iso()
    db.execute(
        "UPDATE application SET application_route = 'ats', application_email = NULL, "
        "submission_confirmation = ?, confirmation_evidence = ?, updated_at = ? WHERE id = ?",
        (f"ats:{provider}:{confirmation}"[:300],
         f"Confirmed on the {provider} form: {confirmation}"[:500], now, app_id))
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (app_id, now, "applied",
         f"ATS form submitted via {provider}: {confirmation}"))
    db.execute("UPDATE ats_attempt SET application_id = ? WHERE id = ?", (app_id, attempt_id))
    return app_id


def record_submitted(db: Database, settings, job_id: str, *, provider: str,
                     confirmation: str, evidence: str = "",
                     screenshot: str | None = None) -> dict[str, Any]:
    """Record a submission confirmed outside the automated run.

    Used when the candidate (or an audit screenshot) proves the form went
    through but the confirmation wording was not recognised. The evidence is
    kept verbatim; nothing is marked APPLIED without it.
    """
    job = db.one("SELECT * FROM job WHERE id = ?", (job_id,))
    if not job:
        raise ValueError(f"job not found: {job_id}")
    if not (confirmation or "").strip():
        raise ValueError("a confirmation is required to mark an application as applied")
    attempt_id = new_id("ats")
    now = now_iso()
    db.execute(
        "INSERT INTO ats_attempt(id, job_id, provider, url, status, reason, confirmation, "
        "screenshot_path, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (attempt_id, job_id, provider, (dict(job).get("application_url") or ""),
         "submitted", evidence[:400], confirmation[:300], screenshot, now, now))
    app_id = _mark_applied(db, settings, dict(job), provider=provider,
                           confirmation=confirmation, attempt_id=attempt_id)
    return {"job_id": job_id, "application_id": app_id, "provider": provider,
            "confirmation": confirmation}


def _profile_dir(settings) -> Path | None:
    """One reusable Chrome profile, so boards see the same person each run."""
    raw = str(settings.get("apply.ats.profile_dir", "") or "").strip()
    if raw.lower() in {"off", "none", "false"}:
        return None
    path = Path(raw).expanduser() if raw else Path(settings.data_dir) / "browser-profile"
    return path


def attempt_one(db: Database, settings, job_id: str, *,
                submit: bool | None = None, config: dict[str, Any] | None = None,
                force: bool = False) -> dict[str, Any]:
    """Fill (and optionally submit) one job's public form."""
    config = config or ats_config(settings)
    decision = evaluate(db, settings, job_id, config=config)
    if not decision["eligible"]:
        if force:
            hard = [name for name in decision["blocking_failures"]
                    if name != "cooldown"]
            if hard:
                return {"job_id": job_id, "status": "skipped",
                        "blocking": decision["blocking_failures"]}
        else:
            return {"job_id": job_id, "status": "skipped",
                    "blocking": decision["blocking_failures"]}

    job = dict(db.one("SELECT * FROM job WHERE id = ?", (job_id,)))
    contact = load_contact(settings, db)
    from .apply import certifications, form_answers

    answers = form_answers(settings)
    resume, _ = resume_for_job(db, settings, job_id, decision.get("family"))
    audit = _audit_dir(settings, job_id)
    wants_submit = bool(config["submit"] if submit is None else submit)
    code_fetcher = None
    if wants_submit:
        from .gmail.auth import connection_metadata

        if (connection_metadata(db).get("account") or "").strip():
            started_ms = int(time.time() * 1000) - 60_000

            def code_fetcher() -> str | None:
                from .gmail.verify_code import fetch_application_code

                return fetch_application_code(settings, since_ms=started_ms, timeout=120)
    outcome = fill_and_maybe_submit(
        decision["url"], contact=contact, answers=answers, resume=resume,
        submit=wants_submit,
        headless=bool(config["headless"]), audit_dir=audit,
        timeout_ms=int(config["timeout_seconds"]) * 1000,
        code_fetcher=code_fetcher, profile_dir=_profile_dir(settings),
        handoff_seconds=int(config["handoff_seconds"]),
        certifications=certifications(settings))
    attempt_id = _record(db, job_id, outcome)
    if outcome.status == "closed":
        db.execute("UPDATE job SET status = 'closed', updated_at = ? WHERE id = ?",
                   (now_iso(), job_id))
    result: dict[str, Any] = {
        "job_id": job_id, "company": job["company_name"], "title": job["title"],
        "provider": outcome.provider, "status": outcome.status,
        "reason": outcome.reason, "filled": len(outcome.filled),
        "unanswered": outcome.unanswered, "confirmation": outcome.confirmation,
        "attempt_id": attempt_id, "audit": str(audit),
    }
    if outcome.status == "submitted":
        result["application_id"] = _mark_applied(
            db, settings, job, provider=outcome.provider,
            confirmation=outcome.confirmation, attempt_id=attempt_id)
    return result


def run(db: Database, settings, *, submit: bool | None = None,
        job_ids: list[str] | None = None, limit: int | None = None,
        confirm: str | None = None, force: bool = False,
        dry_run: bool = False, headless: bool | None = None,
        handoff_seconds: int | None = None) -> dict[str, Any]:
    """Fill the eligible ATS queue.

    ``dry_run`` only reports. ``submit`` defaults to ``apply.ats.submit``; a real
    submit requires ``confirm='SEND'`` (the same one-run authorisation the email
    queue uses).
    """
    config = ats_config(settings)
    if headless is not None:
        config["headless"] = bool(headless)
    if handoff_seconds is not None:
        config["handoff_seconds"] = max(0, int(handoff_seconds))
    wants_submit = bool(config["submit"] if submit is None else submit)
    if wants_submit and not dry_run and confirm != "SEND":
        raise ValueError("Submitting ATS forms requires confirm='SEND'.")
    if not config["enabled"] and not (job_ids or dry_run):
        return {"status": "skipped", "reason": "apply.ats.enabled is off"}

    if job_ids:
        plan = []
        for job_id in job_ids:
            row = db.one("SELECT company_name, title FROM job WHERE id = ?", (job_id,))
            decision = evaluate(db, settings, job_id, config=config)
            plan.append({
                "job_id": job_id,
                "company": (dict(row) or {}).get("company_name", ""),
                "title": (dict(row) or {}).get("title", ""),
                "provider": decision["provider"], "url": decision["url"],
                "score": decision["score"], "focus": decision["focus"],
                "eligible": decision["eligible"], "blocking": decision["blocking_failures"],
                "checks": decision["checks"],
            })
    else:
        plan = candidates(db, settings, config=config, limit=limit)

    if dry_run:
        return {"dry_run": True, "submit": wants_submit, "candidates": len(plan),
                "eligible": sum(1 for item in plan if item["eligible"]),
                "jobs": plan, "config": config}

    outcomes: list[dict[str, Any]] = []
    for item in plan:
        hard_block = [name for name in item.get("blocking", []) if name != "cooldown"]
        if not item["eligible"] and not (force and not hard_block):
            continue
        if _limit_reached(db, config):
            outcomes.append({"job_id": item["job_id"], "status": "skipped",
                             "blocking": ["daily_limit"]})
            break
        outcomes.append(attempt_one(db, settings, item["job_id"], submit=wants_submit,
                                    config=config, force=force))
    submitted = [o for o in outcomes if o.get("status") == "submitted"]
    blocked = [o for o in outcomes if o.get("status") in {"blocked", "failed", "skipped"}]
    return {
        "status": "ok", "submit": wants_submit, "candidates": len(plan),
        "attempted": len(outcomes), "submitted": len(submitted),
        "blocked": len(blocked), "outcomes": outcomes, "config": config,
    }


def pending(db: Database, *, days: int = 3, limit: int = 10) -> list[dict[str, Any]]:
    """Recent attempts the candidate should finish by hand (captcha, no confirm)."""
    rows = db.query(
        "SELECT a.job_id, a.status, a.reason, a.url, a.created_at, "
        "j.company_name, j.title, j.application_url, j.official_url "
        "FROM ats_attempt a JOIN job j ON j.id = a.job_id "
        "WHERE a.status IN ('blocked','failed') AND a.created_at >= ? "
        "AND a.id = (SELECT a2.id FROM ats_attempt a2 WHERE a2.job_id = a.job_id "
        "            ORDER BY a2.created_at DESC, a2.id DESC LIMIT 1) "
        "AND lower(j.status) NOT IN ('closed','expired','removed','archived','filled') "
        "AND NOT EXISTS (SELECT 1 FROM application p WHERE p.job_id = a.job_id "
        "  AND (p.applied_on IS NOT NULL OR p.status = 'APPLIED')) "
        "ORDER BY a.created_at DESC LIMIT ?",
        ((datetime.now().astimezone() - timedelta(days=days)).isoformat(), limit))
    return [dict(row) for row in rows]
