"""Application tracker (CRM) with an explicit lifecycle."""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from .db import new_id, now_iso
from .store import get_job

STATUSES = [
    "DISCOVERED", "ANALYZED", "SHORTLISTED", "RESUME_REQUESTED", "RESUME_READY",
    "APPLICATION_READY", "USER_APPROVED", "APPLIED", "FOLLOW_UP", "INTERVIEW",
    "TECHNICAL_ROUND", "HR_ROUND", "OFFER", "REJECTED", "WITHDRAWN", "CLOSED",
]
KANBAN_COLUMNS = [
    "SHORTLISTED", "RESUME_REQUESTED", "RESUME_READY", "APPLICATION_READY",
    "USER_APPROVED", "APPLIED", "FOLLOW_UP", "INTERVIEW", "TECHNICAL_ROUND", "HR_ROUND", "OFFER",
]
TERMINAL = {"REJECTED", "WITHDRAWN", "CLOSED"}

# Forward-only transitions. ANY -> terminal is always allowed.
TRANSITIONS = {
    "DISCOVERED": {"ANALYZED", "SHORTLISTED"},
    "ANALYZED": {"SHORTLISTED"},
    "SHORTLISTED": {"RESUME_REQUESTED", "APPLICATION_READY"},
    "RESUME_REQUESTED": {"RESUME_READY", "SHORTLISTED"},
    "RESUME_READY": {"APPLICATION_READY"},
    "APPLICATION_READY": {"USER_APPROVED", "APPLIED"},
    "USER_APPROVED": {"APPLIED"},
    "APPLIED": {"FOLLOW_UP", "INTERVIEW", "REJECTED", "WITHDRAWN", "OFFER"},
    "FOLLOW_UP": {"INTERVIEW", "REJECTED", "WITHDRAWN", "OFFER"},
    "INTERVIEW": {"TECHNICAL_ROUND", "HR_ROUND", "REJECTED", "WITHDRAWN", "OFFER"},
    "TECHNICAL_ROUND": {"HR_ROUND", "REJECTED", "WITHDRAWN", "OFFER"},
    "HR_ROUND": {"OFFER", "REJECTED", "WITHDRAWN"},
    "OFFER": {"CLOSED", "WITHDRAWN"},
    "REJECTED": set(),
    "WITHDRAWN": set(),
    "CLOSED": set(),
}


def create_application(db, job_id: str, *, notes: str | None = None) -> dict[str, Any]:
    existing = db.one("SELECT * FROM application WHERE job_id = ?", (job_id,))
    if existing:
        return {"created": False, "existing": True, "application": dict(existing),
                "warning": "An application already exists for this job. Duplicate prevented."}
    job = get_job(db, job_id)
    if not job:
        raise ValueError(f"job not found: {job_id}")
    app_id = new_id("app")
    db.execute(
        "INSERT INTO application(id, job_id, company, title, job_url, deadline, status, notes, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (app_id, job_id, job["company_name"], job["title"], job.get("application_url") or job.get("official_url"),
         job.get("deadline"), "SHORTLISTED", notes, now_iso(), now_iso()),
    )
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (app_id, now_iso(), "shortlisted", "Application created from a shortlisted job."),
    )
    db.audit("application.created", "application", app_id, {"job_id": job_id})
    return {"created": True, "existing": False, "application": get_application(db, app_id)}


def get_application(db, application_id: str) -> dict[str, Any] | None:
    row = db.one(
        "SELECT a.*, j.location, j.work_mode, j.source_platform, j.exp_min, j.exp_max, "
        "m.score AS match_score, m.verdict AS match_verdict "
        "FROM application a JOIN job j ON j.id = a.job_id "
        "LEFT JOIN job_match m ON m.id = ("
        "  SELECT id FROM job_match WHERE job_id = a.job_id ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ") "
        "WHERE a.id = ?",
        (application_id,),
    )
    return dict(row) if row else None


def transition(db, application_id: str, new_status: str, *, note: str | None = None,
               confirmation: str | None = None, actor: str = "user") -> dict[str, Any]:
    new_status = new_status.upper()
    if new_status not in STATUSES:
        raise ValueError(f"unknown status: {new_status}")
    app = db.one("SELECT * FROM application WHERE id = ?", (application_id,))
    if not app:
        raise ValueError(f"application not found: {application_id}")
    current = app["status"]
    if current == new_status:
        return {"changed": False, "status": current}
    if new_status not in TERMINAL and new_status not in TRANSITIONS.get(current, set()):
        raise ValueError(f"Cannot move from {current} to {new_status}.")
    if new_status in {"APPLIED"} and not (confirmation or app["submission_confirmation"]):
        raise ValueError("APPLIED requires a reliable submission confirmation. Nothing was marked as applied.")

    sets = ["status = ?", "updated_at = ?"]
    params: list[Any] = [new_status, now_iso()]
    if new_status == "APPLIED":
        sets.append("applied_on = COALESCE(applied_on, ?)")
        params.append(date.today().isoformat())
        if confirmation:
            sets.append("submission_confirmation = ?")
            params.append(confirmation)
    if new_status in {"REJECTED", "WITHDRAWN", "CLOSED"}:
        sets.append("next_follow_up = NULL")
    params.append(application_id)
    db.execute(f"UPDATE application SET {', '.join(sets)} WHERE id = ?", params)  # noqa: S608 - fixed set clauses
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (application_id, now_iso(), new_status.lower(), note or f"Status changed {current} -> {new_status}"),
    )
    db.audit("application.status", "application", application_id,
             {"from": current, "to": new_status, "confirmation": confirmation}, actor=actor)
    return {"changed": True, "from": current, "status": new_status}


def schedule_follow_up(db, application_id: str, when: str, *, note: str | None = None) -> dict[str, Any]:
    try:
        date.fromisoformat(when)
    except ValueError as exc:
        raise ValueError("follow-up date must be YYYY-MM-DD") from exc
    db.execute("UPDATE application SET next_follow_up = ?, updated_at = ? WHERE id = ?",
               (when, now_iso(), application_id))
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (application_id, now_iso(), "follow_up_scheduled", note or f"Follow-up on {when}"),
    )
    return {"application_id": application_id, "next_follow_up": when}


def add_note(db, application_id: str, note: str, kind: str = "note") -> None:
    db.execute(
        "INSERT INTO application_event(application_id, at, kind, note) VALUES (?,?,?,?)",
        (application_id, now_iso(), kind, note),
    )


def events(db, application_id: str) -> list[dict[str, Any]]:
    return [dict(r) for r in db.query(
        "SELECT * FROM application_event WHERE application_id = ? ORDER BY at DESC, id DESC",
        (application_id,),
    )]


def list_applications(db, *, status: str | None = None, text: str | None = None,
                      limit: int = 200) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("a.status = ?")
        params.append(status.upper())
    if text:
        clauses.append("(a.company LIKE ? OR a.title LIKE ?)")
        params.extend([f"%{text}%", f"%{text}%"])
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    return [dict(r) for r in db.query(
        "SELECT a.*, j.location, j.work_mode, m.score AS match_score FROM application a "
        "JOIN job j ON j.id = a.job_id LEFT JOIN job_match m ON m.id = ("
        "  SELECT id FROM job_match WHERE job_id = a.job_id ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ") "
        f"{where} ORDER BY a.updated_at DESC LIMIT ?",  # noqa: S608 - fixed clauses
        params,
    )]


def kanban(db) -> dict[str, list[dict[str, Any]]]:
    board = {column: [] for column in KANBAN_COLUMNS}
    for app in list_applications(db, limit=500):
        if app["status"] in board:
            board[app["status"]].append(app)
    return board


def due_follow_ups(db, within_days: int = 7) -> list[dict[str, Any]]:
    limit = (date.today() + timedelta(days=within_days)).isoformat()
    return [dict(r) for r in db.query(
        "SELECT * FROM application WHERE next_follow_up IS NOT NULL AND next_follow_up <= ? "
        "AND status NOT IN ('REJECTED','WITHDRAWN','CLOSED','OFFER') ORDER BY next_follow_up",
        (limit,),
    )]


def calendar_items(db, start: str, end: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in db.query(
        "SELECT id, company, title, deadline FROM application WHERE deadline BETWEEN ? AND ?", (start, end)
    ):
        items.append({"date": row["deadline"], "kind": "deadline", "title": f"{row['company']}: {row['title']}",
                      "application_id": row["id"]})
    for row in db.query(
        "SELECT id, company, title, next_follow_up FROM application WHERE next_follow_up BETWEEN ? AND ?",
        (start, end),
    ):
        items.append({"date": row["next_follow_up"], "kind": "follow_up",
                      "title": f"Follow up: {row['company']}", "application_id": row["id"]})
    for row in db.query(
        "SELECT i.id, i.round, i.scheduled_at, a.company, a.title, i.application_id FROM interview i "
        "JOIN application a ON a.id = i.application_id WHERE i.scheduled_at BETWEEN ? AND ?", (start, end)
    ):
        items.append({"date": row["scheduled_at"], "kind": "interview",
                      "title": f"{row['company']} {row['round']} interview", "application_id": row["application_id"]})
    return sorted(items, key=lambda x: x["date"])


def tracker_stats(db) -> dict[str, Any]:
    counts = {r["status"]: r["n"] for r in db.query(
        "SELECT status, COUNT(*) AS n FROM application GROUP BY status"
    )}
    interviews = int(db.scalar("SELECT COUNT(*) FROM interview WHERE scheduled_at IS NOT NULL", default=0))
    offers = counts.get("OFFER", 0)
    applied = sum(counts.get(s, 0) for s in ("APPLIED", "FOLLOW_UP", "INTERVIEW", "TECHNICAL_ROUND", "HR_ROUND", "OFFER"))
    return {"counts": counts, "interviews": interviews, "offers": offers, "applied": applied,
            "follow_ups_due": len(due_follow_ups(db, within_days=0))}


def rejection_analysis(db, limit: int = 20) -> dict[str, Any]:
    rows = db.query(
        "SELECT a.id, a.company, a.title, m.missing_json FROM application a "
        "LEFT JOIN job_match m ON m.id = ("
        "  SELECT id FROM job_match WHERE job_id = a.job_id ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ") WHERE a.status = 'REJECTED' LIMIT ?", (limit,)
    )
    gaps: dict[str, int] = {}
    for row in rows:
        for item in json.loads(row["missing_json"] or "[]"):
            key = item.replace("Missing mandatory skill: ", "").replace("Missing preferred skill: ", "")
            gaps[key] = gaps.get(key, 0) + 1
    return {"rejected_count": len(rows), "common_gaps": sorted(gaps.items(), key=lambda kv: -kv[1])[:10]}
