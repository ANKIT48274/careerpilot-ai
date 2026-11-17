"""Daily digest and monthly reports, generated from stored data only."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .db import Database, now_iso
from .matching import best_matches
from .notify import create_notification, desktop_notify
from .skills import monthly_report
from .tracker import due_follow_ups, list_applications


def overview(db: Database) -> dict[str, Any]:
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    return {
        "new_jobs": int(db.scalar(
            "SELECT COUNT(*) FROM job WHERE discovered_at >= ?", (yesterday,), 0)),
        "total_jobs": int(db.scalar("SELECT COUNT(*) FROM job", default=0)),
        "active_jobs": int(db.scalar(
            "SELECT COUNT(*) FROM job WHERE status IN ('new','active')", default=0)),
        "high_match": int(db.scalar(
            "SELECT COUNT(*) FROM (SELECT job_id, MAX(score) AS s FROM job_match GROUP BY job_id) WHERE s >= 75",
            default=0)),
        "shortlisted": int(db.scalar("SELECT COUNT(*) FROM application WHERE status IN "
                                     "('SHORTLISTED','RESUME_REQUESTED','RESUME_READY','APPLICATION_READY','USER_APPROVED')",
                                     default=0)),
        "resumes_ready": int(db.scalar("SELECT COUNT(*) FROM resume_handoff WHERE status = 'resume_ready'", default=0)),
        "applied": int(db.scalar("SELECT COUNT(*) FROM application WHERE status IN "
                                 "('APPLIED','FOLLOW_UP','INTERVIEW','TECHNICAL_ROUND','HR_ROUND','OFFER')", default=0)),
        "interviews": int(db.scalar("SELECT COUNT(*) FROM interview WHERE scheduled_at IS NOT NULL", default=0)),
        "follow_ups_due": len(due_follow_ups(db, within_days=0)),
        "source_errors": int(db.scalar(
            "SELECT COUNT(*) FROM scan_history WHERE status = 'error' AND started_at >= ?", (yesterday,), 0)),
        "companies": int(db.scalar("SELECT COUNT(*) FROM company", default=0)),
        "recruiters": int(db.scalar(
            "SELECT COUNT(*) FROM recruiter_contact WHERE email IS NOT NULL AND verification != 'not publicly available'",
            default=0)),
        "reports": int(db.scalar("SELECT COUNT(*) FROM daily_report", default=0)),
    }


def daily_digest(db: Database, settings, *, report_date: str | None = None,
                 notify: bool = True) -> dict[str, Any]:
    report_date = report_date or date.today().isoformat()
    since = (date.fromisoformat(report_date) - timedelta(days=1)).isoformat()
    new_jobs = [dict(r) for r in db.query(
        "SELECT * FROM job WHERE discovered_at >= ? ORDER BY discovered_at DESC LIMIT 50", (since,)
    )]
    matches = best_matches(db, limit=10, min_score=float(settings.get("matching.recommendation_thresholds.consider", 55)))
    errors = [dict(r) for r in db.query(
        "SELECT source_id, error, started_at FROM scan_history WHERE status = 'error' "
        "AND started_at >= ? ORDER BY started_at DESC LIMIT 10", (since,)
    )]
    followups = due_follow_ups(db, within_days=7)
    handoffs = [dict(r) for r in db.query(
        "SELECT h.id, h.status, a.company, a.title FROM resume_handoff h "
        "JOIN application a ON a.id = h.application_id ORDER BY h.updated_at DESC LIMIT 10"
    )]
    contacts = [dict(r) for r in db.query(
        "SELECT company_id, email, confidence FROM recruiter_contact WHERE email IS NOT NULL "
        "AND verification != 'not publicly available' AND retrieved_at >= ? LIMIT 10", (since,)
    )]
    stats = overview(db)
    summary = {
        "date": report_date, "stats": stats, "new_jobs": new_jobs, "best_matches": matches,
        "source_errors": errors, "follow_ups": followups, "handoffs": handoffs,
        "public_contacts": contacts,
    }
    markdown = _digest_markdown(summary)
    out_dir = Path(settings.data_dir) / "reports"
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = out_dir / f"daily-{report_date}.md"
    path.write_text(markdown, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    db.execute(
        "INSERT INTO daily_report(report_date, created_at, path, summary_json) VALUES (?,?,?,?) "
        "ON CONFLICT(report_date) DO UPDATE SET created_at=excluded.created_at, path=excluded.path, "
        "summary_json=excluded.summary_json",
        (report_date, now_iso(), str(path), json.dumps(summary, ensure_ascii=False, default=str)),
    )
    if notify:
        create_notification(db, "digest", f"Daily digest {report_date}",
                            f"{len(new_jobs)} new job(s), {len(matches)} match(es), {len(followups)} follow-up(s).",
                            link="/reports")
        desktop_notify(f"CareerPilot digest {report_date}",
                       f"{len(new_jobs)} new jobs, {len(matches)} matches")
    return {"report_date": report_date, "path": str(path), "markdown": markdown, "summary": summary}


def _digest_markdown(summary: dict[str, Any]) -> str:
    stats = summary["stats"]
    lines = [
        f"# CareerPilot daily digest — {summary['date']}",
        "",
        "## Overview (database facts only)",
        f"- New jobs discovered: {stats['new_jobs']}",
        f"- Active jobs tracked: {stats['active_jobs']}",
        f"- High-match jobs (score >= 75): {stats['high_match']}",
        f"- Applications in progress: {stats['shortlisted']}",
        f"- Applications submitted: {stats['applied']}",
        f"- Follow-ups due: {stats['follow_ups_due']}",
        f"- Source errors in the last day: {stats['source_errors']}",
        "",
        "## New jobs",
    ]
    if summary["new_jobs"]:
        for job in summary["new_jobs"][:20]:
            salary = ""
            if job.get("salary_min"):
                salary = f" | {job.get('salary_currency') or ''} {job['salary_min']:g} ({job.get('salary_period') or 'period unknown'})"
            lines.append(
                f"- **{job['title']}** at {job['company_name']} — {job.get('location') or 'location not published'}"
                f" | {job.get('work_mode') or 'mode unknown'} | experience "
                f"{job.get('exp_min') if job.get('exp_min') is not None else 'not published'}"
                f" | source: {job.get('source_platform')}{salary}"
            )
            if job.get("application_url"):
                lines.append(f"  - Apply: {job['application_url']}")
    else:
        lines.append("- No new jobs in this window.")

    lines += ["", "## Best matches (CareerPilot relevance, not an ATS score)"]
    if summary["best_matches"]:
        for m in summary["best_matches"]:
            lines.append(f"- {m['score']:.1f} — **{m['title']}** at {m['company_name']} ({m['verdict']})")
            lines.append(f"  - {m['recommendation']}")
            if m.get("missing"):
                lines.append(f"  - Gaps: {'; '.join(m['missing'][:3])}")
    else:
        lines.append("- No scored matches yet. Run `careerpilot jobs analyze` after a scan.")

    lines += ["", "## Follow-ups due"]
    lines += [f"- {f['company']} — {f['title']} (due {f['next_follow_up']})" for f in summary["follow_ups"]] or ["- None."]
    lines += ["", "## Resume handoffs"]
    lines += [f"- {h['company']} — {h['title']}: {h['status']}" for h in summary["handoffs"]] or ["- None."]
    lines += ["", "## Publicly sourced contacts added"]
    lines += [f"- {c['email']} ({c['confidence']})" for c in summary["public_contacts"]] or ["- None."]
    lines += ["", "## Source errors"]
    lines += [f"- {e['source_id']}: {e['error']}" for e in summary["source_errors"]] or ["- None."]
    lines += ["", "---", "Salary is shown only when publicly published. Missing values stay blank."]
    return "\n".join(lines)


def monthly_skill_report(db: Database, settings) -> dict[str, Any]:
    data = monthly_report(db, settings)
    month = data["month"]
    out_dir = Path(settings.data_dir) / "reports"
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = out_dir / f"skills-{month}.md"
    lines = [f"# Skill demand — {month}", "", "## Most requested", ""]
    for item in data["top_required"]:
        lines.append(f"- {item['skill']}: {item['required']} required, {item['demand']} total")
    lines += ["", "## Emerging / preferred", ""]
    for item in data["emerging"]:
        lines.append(f"- {item['skill']}: {item['preferred']} preferred")
    lines += ["", "## Certifications mentioned", ""]
    for cert in data["certifications"]:
        lines.append(f"- {cert['certification']}: {cert['n']} posting(s)")
    lines += ["", "## Recommendations", ""]
    for rec in data["recommendations"]:
        lines.append(f"- {rec['skill']} ({rec['type']}): {rec['action']}")
    path.write_text("\n".join(lines), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return {"path": str(path), **data}
