"""CareerPilot local dashboard (FastAPI, server-rendered, session-authenticated)."""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..backup import create_backup, export_data
from ..application_assistant import get_prep, mark_reviewed, prepare_application
from ..companies import company_profile, research_company
from ..config import PROJECT_ROOT, get_settings
from ..connectors import detect_restricted_platform
from ..db import Database, ensure_data_dirs, now_iso
from ..gmail import auth as gmail_auth
from ..gmail.replies import sync_replies as sync_gmail_replies
from ..interviews import generate_preparation, save_answer
from ..matching import analyze_job, best_matches, stored_match
from ..notify import mark_read, unread
from ..outreach import (
    approve_draft, draft_outreach, export_eml, get_draft, list_drafts,
    mark_sent_manually, record_reply, update_draft,
)
from ..profile import load_evidence
from ..recruiters import discover_for_job, list_contacts
from ..reports import daily_digest, monthly_skill_report, overview
from ..requirements import load_requirements
from ..scan import analyze_jobs, scan_feed, scan_jobs, test_feed
from ..scheduler import disable as scheduler_disable
from ..scheduler import enable as scheduler_enable
from ..scheduler import install_units, run_daily, status as scheduler_status
from ..security import (
    COOKIE_NAME, AuthError, SessionData, SessionManager, check_password_strength,
    verify_password,
)
from ..skills import gap_analysis, save_gap_snapshot
from ..store import (
    add_feed, candidate_preferences, get_job, list_companies, list_feeds, remove_feed,
    save_search_preferences, search_jobs, seed_companies, seed_preferences, seed_sources,
    set_feed_enabled, set_job_flags, set_preference, get_preference,
)
from ..urls import UnsafeURLError, validate_public_url
from ..tracker import (
    KANBAN_COLUMNS, STATUSES, add_note, calendar_items, create_application,
    due_follow_ups, events, get_application, kanban, list_applications,
    rejection_analysis, schedule_follow_up, tracker_stats, transition,
)
from ..whatsapp import status as whatsapp_status
from ..companies import company_facts

settings = get_settings()
templates = Jinja2Templates(directory=str(PROJECT_ROOT / "careerpilot" / "web" / "templates"))
templates.env.filters["from_json"] = lambda value: json.loads(value) if value else []
app = FastAPI(title="CareerPilot AI", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(PROJECT_ROOT / "careerpilot" / "web" / "static")), name="static")

LOGIN_ATTEMPTS: dict[str, list[float]] = {}
MAX_ATTEMPTS = 6
WINDOW_SECONDS = 300


def _session_manager() -> SessionManager | None:
    try:
        return SessionManager(settings.session_secret,
                              max_age_hours=int(settings.get("security.session_hours", 12)))
    except AuthError:
        return None


def _db() -> Database:
    ensure_data_dirs(settings.data_dir)
    db = Database(settings.db_path)
    db.initialize()
    seed_sources(db, settings)
    seed_companies(db, settings)
    seed_preferences(db, settings)
    return db


def _session(request: Request) -> SessionData | None:
    manager = _session_manager()
    if manager is None:
        return None
    return manager.load(request.cookies.get(COOKIE_NAME, ""))


def _require(request: Request) -> SessionData:
    session = _session(request)
    if not session:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return session


def _check_csrf(session: SessionData, token: str | None) -> None:
    if not SessionManager.csrf_ok(session, token):
        raise HTTPException(status_code=400, detail="Invalid or missing CSRF token.")


def _render(request: Request, name: str, session: SessionData, **context: Any) -> HTMLResponse:
    base = {
        "request": request,
        "csrf": session.csrf,
        "user": session.user,
        "now": now_iso(),
    }
    base.update(context)
    return templates.TemplateResponse(request, name, base)


def _ctx(db: Database) -> dict[str, Any]:
    return {
        "overview": overview(db),
        "notifications": unread(db, 5),
        "followups": due_follow_ups(db, within_days=7),
    }


# ------------------------------------------------------------------ auth
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    manager = _session_manager()
    message = None
    if manager is None:
        message = "Dashboard authentication is not configured. Set CAREERPILOT_SESSION_SECRET in .env."
    return templates.TemplateResponse(request, "login.html", {"request": request, "message": message,
                                                             "csrf": "", "user": None})


@app.post("/login")
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    manager = _session_manager()
    if manager is None:
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "message": "Authentication is not configured.", "csrf": "", "user": None,
        }, status_code=503)
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    attempts = [t for t in LOGIN_ATTEMPTS.get(ip, []) if now - t < WINDOW_SECONDS]
    if len(attempts) >= MAX_ATTEMPTS:
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "message": "Too many attempts. Wait five minutes.", "csrf": "", "user": None,
        }, status_code=429)
    expected_user = settings.dashboard_user
    password_ok = verify_password(password, _cached_hash())
    if username != expected_user or not password_ok:
        attempts.append(now)
        LOGIN_ATTEMPTS[ip] = attempts
        return templates.TemplateResponse(request, "login.html", {
            "request": request, "message": "Invalid username or password.", "csrf": "", "user": None,
        }, status_code=401)
    token, data = manager.issue(username)
    db = _db()
    db.audit("auth.login", "session", username, {"ip": ip}, actor=username)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="strict",
                        secure=False, max_age=int(settings.get("security.session_hours", 12)) * 3600)
    return response


_HASH_CACHE: dict[str, str] = {}


def _cached_hash() -> str:
    from ..security import hash_password
    password = settings.dashboard_password
    if password not in _HASH_CACHE:
        _HASH_CACHE.clear()
        _HASH_CACHE[password] = hash_password(password)
    return _HASH_CACHE[password]


@app.post("/logout")
def logout(request: Request, csrf: str = Form(default="")):
    session = _session(request)
    if session:
        _check_csrf(session, csrf)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME)
    return response


# --------------------------------------------------------------- overview
@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    session = _require(request)
    db = _db()
    evidence, profile_status = load_evidence(db, settings)
    matches = best_matches(db, limit=6)
    recent = search_jobs(db, limit=8, order="newest")
    ctx = _ctx(db)
    return _render(request, "overview.html", session,
                   profile=evidence, profile_status=profile_status, matches=matches,
                   recent=recent, tracker=tracker_stats(db), **ctx)


# --------------------------------------------------------------- preferences
def _settings_payload(form: Any) -> dict[str, Any]:
    experience = {
        "primary_labels": str(form.get("primary_labels") or ""),
        "primary_max_years": str(form.get("primary_max_years") or "1"),
        "secondary_min_years": str(form.get("secondary_min_years") or "1"),
        "secondary_max_years": str(form.get("secondary_max_years") or "3"),
        "include_secondary": form.get("include_secondary") is not None,
    }
    return {
        "locations": str(form.get("locations") or ""),
        "roles": str(form.get("roles") or ""),
        "work_modes": list(form.getlist("work_modes")),
        "experience": experience,
        "freshness_days": str(form.get("freshness_days") or "60"),
    }


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, saved: str = ""):
    session = _require(request)
    db = _db()
    return _render(request, "settings.html", session, prefs=candidate_preferences(db),
                   saved=bool(saved), error=None, **_ctx(db))


@app.post("/settings")
async def settings_save(request: Request):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    payload = _settings_payload(form)
    try:
        prefs = save_search_preferences(db, payload, actor=session.user)
    except ValueError as exc:
        preview = {
            "locations": [{"label": line.strip()} for line in str(payload["locations"]).splitlines()
                          if line.strip()],
            "roles": [line.strip() for line in str(payload["roles"]).splitlines() if line.strip()],
            "work_modes": payload["work_modes"],
            "experience": payload["experience"],
            "freshness_days": payload["freshness_days"],
        }
        return _render(request, "settings.html", session, prefs=preview, saved=False,
                       error=str(exc), **_ctx(db))
    return RedirectResponse(f"/settings?saved=1&n={len(prefs['roles'])}", status_code=303)


# -------------------------------------------------------------- alert feeds
@app.get("/feeds", response_class=HTMLResponse)
def feeds_page(request: Request, message: str = ""):
    session = _require(request)
    db = _db()
    feeds = list_feeds(db)
    return _render(request, "feeds.html", session, feeds=feeds, message=message or None,
                   restricted=settings.sources.get("restricted_platforms", []), **_ctx(db))


@app.post("/feeds/add")
async def feeds_add(request: Request):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    name = str(form.get("name") or "").strip()
    url = str(form.get("url") or "").strip()
    try:
        validate_public_url(url)
        feed = add_feed(db, name, url)
        add_note = f"Feed registered: {feed['name']} ({feed['id']})"
    except (UnsafeURLError, ValueError) as exc:
        return RedirectResponse(f"/feeds?message={_quote(f'Feed rejected: {exc}')}", status_code=303)
    return RedirectResponse(f"/feeds?message={_quote(add_note)}", status_code=303)


@app.post("/feeds/{feed_id}/{action}")
async def feeds_action(request: Request, feed_id: str, action: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    try:
        if action in ("enable", "disable"):
            result = set_feed_enabled(db, feed_id, action == "enable")
            message = f"Feed {feed_id} enabled={result['enabled']}"
        elif action == "remove":
            remove_feed(db, feed_id)
            message = f"Removed feed {feed_id}"
        elif action == "test":
            result = test_feed(db, settings, feed_id, limit=3)
            message = (f"Feed {feed_id}: {result['entries']} sample entries" if result["ok"]
                       else f"Feed {feed_id} failed: {result.get('error')}")
        elif action == "scan":
            result = scan_feed(db, settings, feed_id, limit=150)
            message = (f"Feed {feed_id}: {result['seen']} seen, {result['new']} new, "
                       f"{result['duplicates']} duplicate(s), {result['filtered']} filtered")
        else:
            raise ValueError(f"unknown feed action: {action}")
    except ValueError as exc:
        message = f"Feed action failed: {exc}"
    return RedirectResponse(f"/feeds?message={_quote(message)}", status_code=303)


def _quote(text: str) -> str:
    from urllib.parse import quote_plus
    return quote_plus(text)


# ------------------------------------------------------------------- jobs
@app.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request, q: str = "", location: str = "", source: str = "",
              status: str = "", mode: str = "", saved: str = "", order: str = "match",
              employment_type: str = "", posted_within: str = "", skill: str = "",
              skill_mode: str = "any"):
    session = _require(request)
    db = _db()
    saved_flag = {"1": True, "0": False}.get(saved)
    skills = [part.strip() for part in skill.split(",") if part.strip()]
    posted_since = None
    if posted_within.isdigit() and int(posted_within) > 0:
        posted_since = (date.today() - timedelta(days=int(posted_within))).isoformat()
    rows = search_jobs(db, text=q or None, location=location or None, source=source or None,
                       status=status or None, work_mode=mode or None,
                       employment_type=employment_type or None, posted_since=posted_since,
                       skills=skills or None, skill_mode=skill_mode if skill_mode in ("any", "all") else "any",
                       saved=saved_flag, limit=200, order=order)
    sources = [r["source_platform"] for r in db.query("SELECT DISTINCT source_platform FROM job")]
    employment_types = [r["employment_type"] for r in db.query(
        "SELECT DISTINCT employment_type FROM job WHERE employment_type IS NOT NULL "
        "AND employment_type != '' ORDER BY employment_type")]
    return _render(request, "jobs.html", session, jobs=rows, filters={
        "q": q, "location": location, "source": source, "status": status, "mode": mode,
        "saved": saved, "order": order, "employment_type": employment_type,
        "posted_within": posted_within, "skill": skill, "skill_mode": skill_mode,
    }, sources=sources, employment_types=employment_types, heading="Discover jobs", **{})


@app.get("/matches", response_class=HTMLResponse)
def matches_page(request: Request):
    session = _require(request)
    db = _db()
    matches = best_matches(db, limit=50,
                           min_score=float(settings.get("matching.recommendation_thresholds.consider", 55)))
    return _render(request, "matches.html", session, matches=matches,
                   disclaimer="CareerPilot relevance score. Not an official ATS score.")


@app.get("/saved", response_class=HTMLResponse)
def saved_page(request: Request):
    session = _require(request)
    db = _db()
    rows = search_jobs(db, saved=True, limit=200)
    return _render(request, "jobs.html", session, jobs=rows, heading="Saved jobs", filters={},
                   sources=[], **{})


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: str):
    session = _require(request)
    db = _db()
    job = get_job(db, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    req = load_requirements(db, job_id)
    match = stored_match(db, job_id)
    contacts = list_contacts(db, job_id=job_id, include_unavailable=True)
    app_row = db.one("SELECT * FROM application WHERE job_id = ?", (job_id,))
    handoff = None
    drafts: list[dict[str, Any]] = []
    facts: list[dict[str, Any]] = []
    if app_row:
        handoff = db.one("SELECT * FROM resume_handoff WHERE application_id = ?", (app_row["id"],))
        drafts = list_drafts(db, application_id=app_row["id"])
    if job.get("company_id"):
        facts = company_facts(db, job["company_id"])[:12]
    return _render(request, "job_detail.html", session, job=job, req=req, match=match,
                   contacts=contacts, application=dict(app_row) if app_row else None,
                   handoff=dict(handoff) if handoff else None, drafts=drafts, facts=facts)


async def _form(request: Request, session: SessionData) -> Any:
    form = await request.form()
    _check_csrf(session, str(form.get("_csrf", "")))
    return form


@app.post("/jobs/scan")
async def jobs_scan(request: Request):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    result = scan_jobs(db, settings, limit_per_source=int(form.get("limit") or 150))
    analyze_jobs(db, settings, limit=300)
    db.audit("web.scan", "job", None, {"new": result["new"]}, actor=session.user)
    return RedirectResponse(f"/jobs?q=&order=newest", status_code=303)


@app.post("/jobs/{job_id}/analyze")
async def job_analyze(request: Request, job_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    evidence, status = load_evidence(db, settings)
    if evidence is None:
        raise HTTPException(409, f"No candidate projection: {status.get('error')}")
    analyze_job(db, job_id, evidence, weights=settings.get("matching.weights", {}),
                preferences=candidate_preferences(db),
                thresholds=settings.get("matching.recommendation_thresholds", {}),
                settings=settings)
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/save")
async def job_save(request: Request, job_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    set_job_flags(db, job_id, saved=True)
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/ignore")
async def job_ignore(request: Request, job_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    set_job_flags(db, job_id, ignored=True)
    return RedirectResponse("/jobs", status_code=303)


@app.post("/jobs/{job_id}/shortlist")
async def job_shortlist(request: Request, job_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    evidence, status = load_evidence(db, settings)
    if evidence:
        analyze_job(db, job_id, evidence, weights=settings.get("matching.weights", {}),
                    preferences=candidate_preferences(db),
                    thresholds=settings.get("matching.recommendation_thresholds", {}),
                    settings=settings)
    result = create_application(db, job_id)
    app_id = result["application"]["id"]
    return RedirectResponse(f"/applications/{app_id}", status_code=303)


@app.post("/jobs/{job_id}/research-company")
async def job_research_company(request: Request, job_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    job = get_job(db, job_id)
    if not job or not job.get("company_id"):
        raise HTTPException(409, "No company linked to this job")
    research_company(db, settings, job["company_id"])
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/research-recruiter")
async def job_research_recruiter(request: Request, job_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    discover_for_job(db, settings, job_id)
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


# -------------------------------------------------------------- companies
@app.get("/companies", response_class=HTMLResponse)
def companies_page(request: Request):
    session = _require(request)
    db = _db()
    companies = []
    for c in list_companies(db):
        c = dict(c)
        c["job_count"] = int(db.scalar("SELECT COUNT(*) FROM job WHERE company_id = ?", (c["id"],), 0))
        c["fact_count"] = int(db.scalar("SELECT COUNT(*) FROM company_research WHERE company_id = ?", (c["id"],), 0))
        companies.append(c)
    return _render(request, "companies.html", session, companies=companies, **_ctx(db))


@app.get("/companies/{company_id}", response_class=HTMLResponse)
def company_detail(request: Request, company_id: str):
    session = _require(request)
    db = _db()
    profile = company_profile(db, company_id)
    if not profile:
        raise HTTPException(404, "Company not found")
    jobs = [dict(r) for r in db.query(
        "SELECT id, title, location, status FROM job WHERE company_id = ? ORDER BY title", (company_id,)
    )]
    return _render(request, "company_detail.html", session, profile=profile, jobs=jobs)


@app.post("/companies/{company_id}/research")
async def company_research(request: Request, company_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    research_company(db, settings, company_id)
    return RedirectResponse(f"/companies/{company_id}", status_code=303)


# -------------------------------------------------------------- recruiters
@app.get("/recruiters", response_class=HTMLResponse)
def recruiters_page(request: Request):
    session = _require(request)
    db = _db()
    contacts = list_contacts(db, include_unavailable=False)
    unavailable = list_contacts(db, include_unavailable=True)[:50]
    jobs = [dict(r) for r in db.query(
        "SELECT j.id, j.title, j.company_name FROM job j WHERE j.status IN ('new','active','unverified') "
        "ORDER BY j.discovered_at DESC LIMIT 100"
    )]
    return _render(request, "recruiters.html", session, contacts=contacts, jobs=jobs,
                   unavailable=[c for c in unavailable if c["verification"] == "not publicly available"][:10])


@app.post("/recruiters/research")
async def recruiter_research(request: Request, job_id: str = Form(...)):
    session = _require(request)
    db = _db()
    form = await request.form()
    _check_csrf(session, str(form.get("_csrf", "")))
    discover_for_job(db, settings, job_id)
    return RedirectResponse("/recruiters", status_code=303)


# ------------------------------------------------------------ applications
@app.get("/applications", response_class=HTMLResponse)
def applications_page(request: Request, status: str = "", q: str = ""):
    session = _require(request)
    db = _db()
    board = kanban(db)
    rows = list_applications(db, status=status or None, text=q or None)
    return _render(request, "applications.html", session, board=board, columns=KANBAN_COLUMNS,
                   applications=rows, statuses=STATUSES, filters={"status": status, "q": q},
                   stats=tracker_stats(db), followups=due_follow_ups(db, within_days=7),
                   plan=None)


@app.get("/applications/{application_id}", response_class=HTMLResponse)
def application_detail(request: Request, application_id: str):
    session = _require(request)
    db = _db()
    application = get_application(db, application_id)
    if not application:
        raise HTTPException(404, "Application not found")
    from ..tracker import TRANSITIONS
    allowed = sorted(TRANSITIONS.get(application["status"], set()))
    handoff = db.one("SELECT * FROM resume_handoff WHERE application_id = ?", (application_id,))
    plans = [dict(r) for r in db.query(
        "SELECT id, round, status, created_at, scheduled_at FROM interview WHERE application_id = ? "
        "ORDER BY created_at DESC", (application_id,)
    )]
    return _render(request, "application_detail.html", session, application=application,
                   events=events(db, application_id), allowed=allowed, statuses=STATUSES,
                   handoff=dict(handoff) if handoff else None,
                   drafts=list_drafts(db, application_id=application_id), interviews=plans,
                   prep=get_prep(db, application_id),
                   today=date.today().isoformat())


@app.post("/applications/{application_id}/prepare")
async def application_prepare(request: Request, application_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    try:
        prepare_application(db, settings, application_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/applications/{application_id}#prep", status_code=303)


@app.post("/applications/{application_id}/reviewed")
async def application_reviewed(request: Request, application_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        mark_reviewed(db, application_id, confirm=str(form.get("confirm") or ""))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/applications/{application_id}#prep", status_code=303)


@app.post("/applications/{application_id}/status")
async def application_status(request: Request, application_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        transition(db, application_id, str(form.get("status", "")),
                   note=str(form.get("note") or "") or None,
                   confirmation=str(form.get("confirmation") or "") or None,
                   actor=session.user)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


@app.post("/applications/{application_id}/note")
async def application_note(request: Request, application_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    note = str(form.get("note") or "").strip()
    if note:
        add_note(db, application_id, note)
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


@app.post("/applications/{application_id}/followup")
async def application_followup(request: Request, application_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        schedule_follow_up(db, application_id, str(form.get("date") or ""),
                           note=str(form.get("note") or "") or None)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


# ----------------------------------------------------------------- handoff
@app.get("/handoffs", response_class=HTMLResponse)
def handoffs_page(request: Request):
    session = _require(request)
    db = _db()
    rows = [dict(r) for r in db.query(
        "SELECT h.*, a.company, a.title FROM resume_handoff h JOIN application a ON a.id = h.application_id "
        "ORDER BY h.updated_at DESC"
    )]
    candidates = [dict(r) for r in db.query(
        "SELECT a.id, a.company, a.title, a.status FROM application a LEFT JOIN resume_handoff h "
        "ON h.application_id = a.id WHERE h.id IS NULL AND a.status IN "
        "('SHORTLISTED','RESUME_REQUESTED','ANALYZED') ORDER BY a.updated_at DESC LIMIT 50"
    )]
    return _render(request, "handoffs.html", session, handoffs=rows, candidates=candidates)


@app.post("/handoffs/{application_id}/create")
async def handoff_create(request: Request, application_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    from integrations.resume_harness import create_handoff
    create_handoff(db, application_id, settings.data_dir / "handoffs")
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


@app.post("/handoffs/{handoff_id}/attach")
async def handoff_attach(request: Request, handoff_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    from integrations.resume_harness import attach_reference
    try:
        attach_reference(db, handoff_id, str(form.get("ref") or ""))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/handoffs", status_code=303)


# ----------------------------------------------------------------- outreach
@app.get("/outreach", response_class=HTMLResponse)
def outreach_page(request: Request):
    session = _require(request)
    db = _db()
    drafts = list_drafts(db)
    apps = [dict(r) for r in db.query(
        "SELECT id, company, title FROM application WHERE status NOT IN ('REJECTED','WITHDRAWN','CLOSED') "
        "ORDER BY updated_at DESC LIMIT 100"
    )]
    return _render(request, "outreach.html", session, drafts=drafts, applications=apps,
                   labels={"application_email": "Application", "hr_intro": "Intro", "referral_request": "Referral",
                           "follow_up": "Follow-up", "interview_confirmation": "Interview confirmation",
                           "availability": "Availability", "thank_you": "Thank-you", "linkedin_note": "LinkedIn note"})


@app.get("/outreach/{draft_id}", response_class=HTMLResponse)
def outreach_detail(request: Request, draft_id: str):
    session = _require(request)
    db = _db()
    try:
        draft = get_draft(db, draft_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _render(request, "outreach_detail.html", session, draft=draft)


@app.post("/outreach/draft")
async def outreach_create(request: Request):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        draft = draft_outreach(db, settings, str(form.get("application_id")), str(form.get("kind")),
                               recipient_email=str(form.get("email") or "") or None,
                               channel="linkedin" if form.get("kind") == "linkedin_note" else "email")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/outreach/{draft['id']}", status_code=303)


@app.post("/outreach/{draft_id}/edit")
async def outreach_edit(request: Request, draft_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        update_draft(db, draft_id, subject=str(form.get("subject") or ""),
                     body=str(form.get("body") or ""),
                     recipient_email=str(form.get("email") or "") or None,
                     recipient_name=str(form.get("name") or "") or None)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/outreach/{draft_id}", status_code=303)


@app.post("/outreach/{draft_id}/approve")
async def outreach_approve(request: Request, draft_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        approve_draft(db, draft_id, approver=session.user, confirm=str(form.get("confirm") or ""))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/outreach/{draft_id}", status_code=303)


@app.post("/outreach/{draft_id}/export")
async def outreach_export(request: Request, draft_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    try:
        export_eml(db, draft_id, settings.data_dir / "outreach")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/outreach/{draft_id}", status_code=303)


@app.post("/outreach/{draft_id}/sent")
async def outreach_sent(request: Request, draft_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        mark_sent_manually(db, draft_id, confirm=str(form.get("confirm") or ""),
                           note=str(form.get("note") or "") or None)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/outreach/{draft_id}", status_code=303)


@app.post("/outreach/{draft_id}/reply")
async def outreach_reply(request: Request, draft_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        record_reply(db, draft_id, str(form.get("summary") or ""))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(f"/outreach/{draft_id}", status_code=303)


# --------------------------------------------------------------- interviews
@app.get("/interviews", response_class=HTMLResponse)
def interviews_page(request: Request):
    session = _require(request)
    db = _db()
    rows = [dict(r) for r in db.query(
        "SELECT i.*, a.company, a.title FROM interview i JOIN application a ON a.id = i.application_id "
        "ORDER BY i.created_at DESC LIMIT 50"
    )]
    apps = [dict(r) for r in db.query(
        "SELECT id, company, title FROM application WHERE status NOT IN ('REJECTED','WITHDRAWN','CLOSED') "
        "ORDER BY updated_at DESC LIMIT 100"
    )]
    return _render(request, "interviews.html", session, interviews=rows, applications=apps)


@app.post("/interviews/{application_id}/prep")
async def interview_prep(request: Request, application_id: str):
    session = _require(request)
    await _form(request, session)
    db = _db()
    try:
        generate_preparation(db, settings, application_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/interviews", status_code=303)


@app.post("/interviews/{interview_id}/evaluate")
async def interview_evaluate(request: Request, interview_id: str):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    question = str(form.get("question") or "")
    answer = str(form.get("answer") or "")
    if question and answer:
        save_answer(db, interview_id, question, answer)
    return RedirectResponse("/interviews", status_code=303)


# ------------------------------------------------------------------- skills
@app.get("/skills", response_class=HTMLResponse)
def skills_page(request: Request):
    session = _require(request)
    db = _db()
    data = gap_analysis(db, settings, days=60)
    return _render(request, "skills.html", session, data=data)


@app.post("/skills/snapshot")
async def skills_snapshot(request: Request):
    session = _require(request)
    await _form(request, session)
    db = _db()
    save_gap_snapshot(db, settings, days=30)
    return RedirectResponse("/skills", status_code=303)


# ------------------------------------------------------------------ reports
@app.get("/reports", response_class=HTMLResponse)
def reports_page(request: Request):
    session = _require(request)
    db = _db()
    reports = [dict(r) for r in db.query(
        "SELECT * FROM daily_report ORDER BY report_date DESC LIMIT 60"
    )]
    calendar = calendar_items(db, date.today().isoformat(),
                              (date.today() + timedelta(days=30)).isoformat())
    return _render(request, "reports.html", session, reports=reports, calendar=calendar)


@app.get("/reports/{report_date}", response_class=HTMLResponse)
def report_detail(request: Request, report_date: str):
    session = _require(request)
    db = _db()
    row = db.one("SELECT * FROM daily_report WHERE report_date = ?", (report_date,))
    if not row:
        raise HTTPException(404, "Report not found")
    path = Path(row["path"])
    markdown = path.read_text(encoding="utf-8") if path.exists() else "Report file missing."
    return _render(request, "report_detail.html", session, report=dict(row), markdown=markdown)


@app.post("/reports/generate")
async def report_generate(request: Request):
    session = _require(request)
    await _form(request, session)
    db = _db()
    daily_digest(db, settings)
    return RedirectResponse("/reports", status_code=303)


@app.post("/reports/monthly")
async def report_monthly(request: Request):
    session = _require(request)
    await _form(request, session)
    db = _db()
    monthly_skill_report(db, settings)
    return RedirectResponse("/reports", status_code=303)


# --------------------------------------------------------------- connections
@app.get("/connections", response_class=HTMLResponse)
def connections_page(request: Request):
    session = _require(request)
    db = _db()
    from ..connections import build as build_connections

    data = build_connections(settings, db, probe_harness=True)
    return _render(request, "connections.html", session, data=data,
                   gmail=gmail_auth.status(settings, db))


@app.get("/api/connections")
def api_connections(request: Request):
    _require(request)
    db = _db()
    from ..connections import build as build_connections

    return JSONResponse(build_connections(settings, db, probe_harness=True))


# --------------------------------------------------------------- automation
@app.get("/automation", response_class=HTMLResponse)
def automation_page(request: Request):
    session = _require(request)
    db = _db()
    status = scheduler_status(db, settings)
    scans = [dict(r) for r in db.query("SELECT * FROM scan_history ORDER BY started_at DESC LIMIT 25")]
    return _render(request, "automation.html", session, status=status, scans=scans,
                   gmail=gmail_auth.status(settings, db),
                   whatsapp=whatsapp_status(),
                   scheduler_pref=get_preference(db, "scheduler"))


@app.post("/gmail/sync")
async def gmail_sync(request: Request):
    session = _require(request)
    await _form(request, session)
    db = _db()
    try:
        sync_gmail_replies(db, settings, max_threads=25)
    except gmail_auth.GmailError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/automation", status_code=303)


@app.post("/automation/run")
async def automation_run(request: Request):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    run_daily(db, settings, dry_run=str(form.get("mode") or "") == "dry_run",
              scan_limit=int(form.get("limit") or 100))
    return RedirectResponse("/automation", status_code=303)


@app.post("/automation/install")
async def automation_install(request: Request):
    session = _require(request)
    await _form(request, session)
    install_units(PROJECT_ROOT, settings)
    return RedirectResponse("/automation", status_code=303)


@app.post("/automation/enable")
async def automation_enable(request: Request):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        scheduler_enable(PROJECT_ROOT, settings, db, confirm=str(form.get("confirm") or ""))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/automation", status_code=303)


@app.post("/automation/disable")
async def automation_disable(request: Request):
    session = _require(request)
    form = await _form(request, session)
    db = _db()
    try:
        scheduler_disable(db, settings, confirm=str(form.get("confirm") or ""))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/automation", status_code=303)


# -------------------------------------------------------------------- data
@app.get("/data", response_class=HTMLResponse)
def data_page(request: Request):
    session = _require(request)
    db = _db()
    backups = sorted((settings.data_dir / "backups").glob("*.zip"), reverse=True)[:20]
    counts = {t: int(db.scalar(f"SELECT COUNT(*) FROM {t}", default=0)) for t in
              ("job", "company", "application", "recruiter_contact", "outreach_draft", "interview")}
    return _render(request, "data.html", session, backups=[{"name": b.name, "size": b.stat().st_size,
                                                            "mtime": b.stat().st_mtime} for b in backups],
                   counts=counts, data_dir=str(settings.data_dir), schema=db.schema_version())


@app.post("/data/backup")
async def data_backup(request: Request):
    session = _require(request)
    await _form(request, session)
    db = _db()
    create_backup(db, settings, label="web")
    return RedirectResponse("/data", status_code=303)


@app.post("/data/export")
async def data_export(request: Request):
    session = _require(request)
    await _form(request, session)
    db = _db()
    export_data(db, settings)
    return RedirectResponse("/data", status_code=303)


# --------------------------------------------------------------- JSON API
@app.get("/api/overview")
def api_overview(request: Request):
    _require(request)
    return JSONResponse(overview(_db()))


@app.get("/api/jobs")
def api_jobs(request: Request, q: str = "", status: str = "", limit: int = 50):
    _require(request)
    rows = search_jobs(_db(), text=q or None, status=status or None, limit=min(limit, 200))
    return JSONResponse({"jobs": rows})


@app.get("/api/applications")
def api_applications(request: Request, status: str = ""):
    _require(request)
    rows = list_applications(_db(), status=status or None)
    return JSONResponse({"applications": rows})


@app.get("/api/matches")
def api_matches(request: Request):
    _require(request)
    return JSONResponse({"matches": best_matches(_db(), limit=50)})


@app.get("/health")
def health():
    return {"ok": True, "app": "careerpilot", "time": now_iso()}
