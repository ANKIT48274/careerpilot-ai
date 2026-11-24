"""CareerPilot command-line interface."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import __version__
from .application_assistant import (
    get_prep,
    mark_reviewed,
    prepare_application,
    prep_markdown,
)
from .backup import create_backup, delete_all_data, export_data, restore_backup
from .companies import company_facts, company_profile, research_company
from .config import PROJECT_ROOT, get_settings, load_settings
from .connectors import ManualImportConnector, PublicHTTPClient, detect_restricted_platform
from .connectors.base import FetchError
from .db import Database, ensure_data_dirs, now_iso
from .matching import analyze_job, best_matches, stored_match
from .normalize import normalize_job
from .profile import load_evidence
from .recruiters import discover_for_job, list_contacts
from .reports import daily_digest, monthly_skill_report, overview
from .requirements import extract_requirements, load_requirements, save_requirements
from . import roles as role_taxonomy
from . import source_matrix
from . import whatsapp
from .scan import analyze_jobs, scan_feed, scan_jobs, test_feed, test_sources
from .scheduler import disable as scheduler_disable
from .scheduler import enable as scheduler_enable
from .scheduler import run_daily, status as scheduler_status
from .security import check_password_strength
from .skills import gap_analysis
from .store import (
    add_feed,
    candidate_preferences,
    ensure_company,
    feed_registry_summary,
    get_job,
    get_preference,
    job_by_url,
    list_companies,
    list_feeds,
    remove_feed,
    save_search_preferences,
    search_jobs,
    seed_companies,
    seed_preferences,
    seed_sources,
    set_feed_enabled,
    set_preference,
    store_job,
)
from .urls import UnsafeURLError, validate_public_url
from .tracker import (
    STATUSES,
    add_note,
    create_application,
    due_follow_ups,
    events,
    get_application,
    kanban,
    list_applications,
    rejection_analysis,
    schedule_follow_up,
    tracker_stats,
    transition,
)
from .outreach import (
    approve_draft,
    draft_outreach,
    export_eml,
    get_draft,
    list_drafts,
    mark_sent_manually,
    record_reply,
    smtp_configured,
    update_draft,
)
from .delivery import PROVIDERS as EMAIL_PROVIDERS
from .delivery import resolve_provider as resolve_email_provider
from .delivery import send_approved as send_approved_email
from . import apply as apply_workflow
from . import email_routes
from . import hiring_posts
from . import linkedin as linkedin_mcp
from . import linkedin_backend
from .apply import approve as apply_approve
from .apply import evaluate as apply_evaluate
from .apply import get_policy as apply_policy
from .apply import prepare as apply_prepare
from .apply import queue as apply_queue
from .apply import send as apply_send
from .apply import set_policy as apply_set_policy
from .gmail import SEND_FLAG as GMAIL_SEND_FLAG
from .gmail import auth as gmail_auth
from .gmail.auth import GmailError
from .gmail.replies import sync_replies as sync_gmail_replies
from .interviews import generate_preparation, save_answer
from . import naukri as naukri_workflow


EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 3


class CLIError(RuntimeError):
    def __init__(self, message: str, code: int = EXIT_ERROR):
        super().__init__(message)
        self.code = code


def _json_default(value: Any) -> Any:
    if isinstance(value, (Path,)):
        return str(value)
    return str(value)


def emit(data: Any, as_json: bool, *, human: str | None = None) -> None:
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False, default=_json_default))
    elif human is not None:
        print(human)
    elif isinstance(data, str):
        print(data)
    else:
        print(json.dumps(data, indent=2, ensure_ascii=False, default=_json_default))


def _db() -> tuple[Any, Database]:
    settings = get_settings()
    ensure_data_dirs(settings.data_dir)
    db = Database(settings.db_path)
    db.initialize()
    seed_sources(db, settings)
    seed_companies(db, settings)
    seed_preferences(db, settings)
    return settings, db


# ---------------------------------------------------------------- commands
def cmd_init(args) -> int:
    settings, db = _db()
    print(f"CareerPilot data: {settings.data_dir}")
    print(f"Database: {db.path} (schema v{db.schema_version()})")
    print(f"Sources seeded: {len(db.query('SELECT id FROM job_source'))}")
    print(f"Companies seeded: {db.count('company')}")
    return EXIT_OK


def cmd_doctor(args) -> int:
    settings = get_settings()
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, level: str = "error") -> None:
        checks.append({"check": name, "ok": ok, "detail": detail, "level": level})

    add("python", sys.version_info >= (3, 10), sys.version.split()[0])
    try:
        ensure_data_dirs(settings.data_dir)
        probe = settings.data_dir / ".write-test"
        probe.write_text("ok")
        probe.unlink()
        add("data_dir", True, str(settings.data_dir))
    except OSError as exc:
        add("data_dir", False, f"{settings.data_dir}: {exc}")
    add("data_separate", not str(settings.data_dir).startswith(str(PROJECT_ROOT)),
        "data directory is outside the source tree" if not str(settings.data_dir).startswith(str(PROJECT_ROOT))
        else "data directory is inside the source tree; move it")
    db = Database(settings.db_path)
    try:
        db.initialize()
        add("database", True, f"schema v{db.schema_version()}, {settings.db_path}")
    except Exception as exc:  # noqa: BLE001
        add("database", False, str(exc))
    pwd_ok, pwd_msg = check_password_strength(settings.dashboard_password)
    add("dashboard_password", pwd_ok, pwd_msg)
    add("session_secret", len(settings.session_secret) >= 16,
        "set" if len(settings.session_secret) >= 16 else "CAREERPILOT_SESSION_SECRET is missing or too short")
    add("config_settings", bool(settings.settings), str(PROJECT_ROOT / "config" / "settings.yaml"))
    add("config_sources", bool(settings.sources.get("sources")), f"{len(settings.sources.get('sources', []))} source(s)")
    add("config_companies", bool(settings.companies.get("companies")), f"{len(settings.companies.get('companies', []))} company seed(s)")

    try:
        from integrations.resume_harness import ResumeHarnessConnector
        report = ResumeHarnessConnector().discover()
        add("resume_harness", report.available,
            (f"v{report.version}, person={report.person_slug}" if report.available else (report.error or "unavailable")),
            level="warning")
        add("rh_readonly_projection", bool(report.capabilities.get("profile_readonly_json")),
            "profile show --json available" if report.capabilities.get("profile_readonly_json") else "not available; manual projection needed",
            level="warning")
    except Exception as exc:  # noqa: BLE001
        add("resume_harness", False, str(exc), level="warning")

    evidence, status = load_evidence(db, settings)
    add("candidate_projection", evidence is not None,
        f"{status.get('source')} ({evidence.revision})" if evidence else (status.get("error") or "no projection"),
        level="warning")
    policy = apply_workflow.get_policy(db)
    add("apply_policy", policy["mode"] != "draft_only",
        f"mode={policy['mode']} enabled={policy['enabled']} "
        f"min_score={policy['min_match_score']} daily_limit={policy['daily_limit']} "
        f"published_email_only={policy['require_published_email']}",
        level="info")
    gmail_state = gmail_auth.status(settings, db)
    gmail_send_ready = bool(
        gmail_state.get("connected")
        and gmail_state.get("send_enabled")
        and any("gmail.send" in scope for scope in gmail_state.get("granted_scopes") or [])
    )
    if gmail_send_ready:
        if policy["mode"] == "rule_based" and policy["enabled"]:
            send_detail = ("Gmail API ready; rule_based sends use strict gates, a resume "
                           "attachment and careerpilot apply run --confirm SEND")
        else:
            send_detail = ("Gmail API ready; every send still needs an approved draft, "
                           "an eligible application and --provider gmail_api")
    elif smtp_configured():
        send_detail = "SMTP configured; sending needs an approved draft"
    else:
        send_detail = "draft-only (no send provider configured)"
    add("email_sending", True, send_detail, level="info")
    if gmail_state["connected"]:
        detail = f"connected as {gmail_state['account'] or 'unknown'}"
    elif gmail_state["configured"]:
        detail = "client file set, not connected (run: careerpilot gmail connect)"
    else:
        detail = "not configured (optional)"
    add("gmail", gmail_state["connected"], detail, level="info")
    provider = resolve_email_provider()
    if gmail_send_ready and provider == "none":
        provider_detail = ("none selected by default; Gmail API is ready when explicitly "
                           "selected with --provider gmail_api")
    elif provider == "none":
        provider_detail = "none (drafts export as .eml only)"
    else:
        provider_detail = f"{provider} selected; sending needs approval"
    add("email_provider", True, provider_detail, level="info")

    for item in checks:
        marker = "OK  " if item["ok"] else ("WARN" if item["level"] == "warning"
                                           else ("INFO" if item["level"] == "info" else "FAIL"))
        print(f"[{marker}] {item['check']}: {item['detail']}")
    failures = [c for c in checks if not c["ok"] and c["level"] == "error"]
    if args.json:
        emit({"checks": checks, "failures": len(failures)}, True)
    return EXIT_ERROR if failures else EXIT_OK


def cmd_config_check(args) -> int:
    settings = get_settings()
    problems: list[str] = []
    warnings: list[str] = []
    if not settings.get("search.roles"):
        problems.append("search.roles is empty")
    if not settings.get("search.locations"):
        problems.append("search.locations is empty")
    weights = settings.get("matching.weights", {})
    if not weights:
        problems.append("matching.weights is empty")
    elif not all(isinstance(v, (int, float)) and v >= 0 for v in weights.values()):
        problems.append("matching.weights must be non-negative numbers")
    if str(settings.data_dir).startswith(str(PROJECT_ROOT)):
        problems.append("data directory must be outside the project source tree")
    pwd_ok, pwd_msg = check_password_strength(settings.dashboard_password)
    if not pwd_ok:
        warnings.append(pwd_msg)
    if len(settings.session_secret) < 16:
        warnings.append("CAREERPILOT_SESSION_SECRET is missing or short")
    for name in ("settings.yaml", "sources.yaml", "companies.yaml"):
        if not (PROJECT_ROOT / "config" / name).exists():
            problems.append(f"missing config/{name}")
    print("Configuration valid." if not problems else "Configuration problems:")
    for p in problems:
        print(f"- ERROR: {p}")
    for w in warnings:
        print(f"- WARN: {w}")
    return EXIT_ERROR if problems else EXIT_OK


def cmd_sources(args) -> int:
    settings, db = _db()
    if args.action == "list":
        rows = [dict(r) for r in db.query("SELECT * FROM job_source ORDER BY id")]
        feed_state = feed_registry_summary(db)
        for row in rows:
            if row["kind"] == "feed" and not feed_state["configured"]:
                # Empty registry: not configured, not a failed fetch. This is a
                # display projection only; scan history and feed rows are kept.
                row["health_status"] = "not_configured"
                row["last_error"] = None
        all_companies = list_companies(db)
        counts: dict[str, int] = {}
        for company in all_companies:
            if company.get("ats_kind"):
                counts[company["ats_kind"]] = counts.get(company["ats_kind"], 0) + 1
        if args.json:
            emit({"sources": rows, "feeds": feed_state, "companies_by_kind": counts,
                  "restricted": settings.sources.get("restricted_platforms", [])}, True)
        else:
            print("Configured sources:")
            for row in rows:
                health = row["health_status"]
                error = row["last_error"]
                if row["kind"] == "feed" and not feed_state["configured"]:
                    # Empty registry: not configured, not a failed fetch.
                    health = "not_configured"
                    error = None
                print(f"- {row['id']} ({row['kind']}) enabled={bool(row['enabled'])} health={health}"
                      + (f" error={error}" if error else ""))
            if not feed_state["configured"]:
                print(f"Alert feeds: 0 registered (feed source is {feed_state['state']}; "
                      "add one with: careerpilot sources feed add --name \"<name>\" --url <https feed URL>)")
            else:
                print(f"Alert feeds: {feed_state['registered']} registered "
                      f"({feed_state['enabled']} enabled)")
            print("Company boards:")
            for kind, count in sorted(counts.items()):
                print(f"- {kind}: {count}")
            print("Restricted platforms (manual/alert ingestion only):")
            for item in settings.sources.get("restricted_platforms", []):
                print(f"- {item['name']}: {item['reason']}")
        return EXIT_OK
    if args.action == "feed":
        if args.feed_action == "list":
            feeds = list_feeds(db)
            if args.json:
                emit({"feeds": feeds}, True)
            else:
                for feed in feeds:
                    print(f"{feed['id']}  [{'on' if feed['enabled'] else 'off'}]  {feed['name']}  {feed['url']}"
                          f"  health={feed['health_status']}")
                if not feeds:
                    print("No alert feeds registered. Add one with: "
                          "careerpilot sources feed add --name \"Naukri alert\" --url <private feed URL>")
            return EXIT_OK
        if args.feed_action == "add":
            if not (args.url or "").strip():
                raise CLIError("A feed URL is required and must start with http:// or https://.")
            try:
                validate_public_url(args.url)
            except UnsafeURLError as exc:
                raise CLIError(f"Refusing feed URL: {exc}") from exc
            feed = add_feed(db, args.name, args.url)
            emit(feed, args.json, human=f"Feed registered: {feed['id']} ({feed['name']})")
            return EXIT_OK
        if args.feed_action in {"enable", "disable"}:
            feed = set_feed_enabled(db, args.feed_id, args.feed_action == "enable")
            emit(feed, args.json, human=f"Feed {feed['id']} enabled={feed['enabled']}")
            return EXIT_OK
        if args.feed_action == "remove":
            feed = remove_feed(db, args.feed_id)
            emit(feed, args.json, human=f"Removed feed {feed['id']}")
            return EXIT_OK
        if args.feed_action == "test":
            try:
                result = test_feed(db, settings, args.feed_id, limit=args.limit)
            except ValueError as exc:
                raise CLIError(str(exc)) from exc
            emit(result, args.json,
                 human=(f"Feed {args.feed_id}: reachable, {result['entries']} sample entries"
                        if result["ok"] else f"Feed {args.feed_id} failed: {result.get('error')}"))
            return EXIT_OK if result["ok"] else EXIT_ERROR
        if args.feed_action == "scan":
            try:
                result = scan_feed(db, settings, args.feed_id, limit=args.limit, dry_run=args.dry_run)
            except ValueError as exc:
                raise CLIError(str(exc)) from exc
            emit(result, args.json,
                 human=(f"Feed scan {result['source']}: {result['seen']} seen, {result['new']} new, "
                        f"{result['duplicates']} duplicate(s), {result['filtered']} filtered "
                        f"({result['status']})"))
            return EXIT_OK if result["status"] == "ok" else EXIT_ERROR
        raise CLIError(f"unknown feed action: {args.feed_action}")
    if args.action == "matrix":
        rows = source_matrix.matrix(settings)
        if args.json:
            emit({"sources": rows, "summary": source_matrix.summary(settings)}, True)
        else:
            for row in rows:
                print(f"- {row['name']} [{row['integration']}] discovery={row['discovery']}; "
                      f"apply={row['apply']}; terms={row['terms']}")
            summary = source_matrix.summary(settings)
            print("")
            print(f"{summary['sources']} sources: {summary['by_integration']}")
        return EXIT_OK
    results = test_sources(db, settings, kind=args.kind)
    if args.json:
        emit({"results": results}, True)
    else:
        for r in results:
            print(f"[{'OK  ' if r['ok'] else 'FAIL'}] {r['kind']} {r['company']}: {r['message']}")
    return EXIT_OK if all(r["ok"] for r in results) else EXIT_BLOCKED


def cmd_contact(args) -> int:
    from .contact import contact_status, load_contact, save_contact

    settings, db = _db()
    if args.action == "init":
        payload = load_contact(settings, db)
        if getattr(args, "file", None):
            try:
                override = json.loads(Path(args.file).expanduser().read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CLIError(f"contact file not readable: {exc}") from exc
            if not isinstance(override, dict):
                raise CLIError("contact file must be a JSON object")
            payload.update({k: v for k, v in override.items() if str(v or "").strip()})
        path = save_contact(settings, payload)
        status = contact_status(settings, db)
        emit(status, args.json,
             human=f"Contact file written privately ({path}).\n"
                   f"Known fields: {', '.join(k for k, v in status['fields'].items() if v) or 'none'}")
        return EXIT_OK
    status = contact_status(settings, db)
    if args.json:
        emit(status, True)
    else:
        print("Application contact details (values are never printed)")
        print(f"File: {status['path']} ({'present' if status['exists'] else 'missing'})")
        for field, known in status["fields"].items():
            print(f"  [{'set' if known else '   '}] {field}")
        if status["missing_required"]:
            print("Missing required: " + ", ".join(status["missing_required"]))
            print("Run: careerpilot contact init")
    return EXIT_OK


def cmd_preferences(args) -> int:
    settings, db = _db()
    if args.action == "show":
        prefs = candidate_preferences(db)
        if args.json:
            emit(prefs, True)
        else:
            print("Search preferences (settings, not candidate qualifications)")
            print("Locations: " + ", ".join(str(item.get("label", "?")) for item in prefs.get("locations", [])))
            print("Roles: " + ", ".join(prefs.get("roles", [])))
            print("Work modes: " + ", ".join(prefs.get("work_modes", [])))
            exp = prefs.get("experience", {}) or {}
            print(f"Experience: primary <= {exp.get('primary_max_years')}y; secondary "
                  f"{exp.get('secondary_min_years')}-{exp.get('secondary_max_years')}y "
                  f"(included={exp.get('include_secondary')})")
            focus = prefs.get("focus") or {}
            if focus:
                print(f"Focus (always listed first): {focus.get('label')} — "
                      f"{', '.join(focus.get('keywords') or [])}")
            print(f"Posted within: {prefs.get('freshness_days')} days")
        return EXIT_OK
    if args.action == "edit":
        path = Path(args.file).expanduser()
        if not path.is_file():
            raise CLIError(f"preferences file not found: {path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CLIError(f"preferences file is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise CLIError("preferences file must contain a JSON object")
        try:
            prefs = save_search_preferences(db, payload, actor="cli")
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        emit(prefs, args.json,
             human=(f"Preferences saved: {len(prefs['roles'])} roles, {len(prefs['locations'])} locations, "
                    f"modes={','.join(prefs['work_modes'])}, posted within {prefs['freshness_days']} days"))
        return EXIT_OK
    if args.action == "coverage":
        summary = role_taxonomy.coverage(settings)
        if args.apply:
            prefs = candidate_preferences(db)
            configured = settings.get("search.locations", [])
            existing = list(prefs.get("locations") or [])
            known = {str(item.get("label")) for item in existing if isinstance(item, dict)}
            merged_locations = existing + [dict(item) for item in configured
                                           if str(item.get("label")) not in known]
            merged_roles = role_taxonomy.merge_into(prefs.get("roles") or [], settings)
            try:
                prefs = save_search_preferences(
                    db, {"locations": merged_locations, "roles": merged_roles}, actor="cli")
            except ValueError as exc:
                raise CLIError(str(exc)) from exc
            summary = dict(summary, applied=True,
                           locations=len(prefs["locations"]), roles=len(prefs["roles"]))
            emit(summary, args.json,
                 human=f"Coverage applied: {len(prefs['locations'])} locations, "
                       f"{len(prefs['roles'])} role titles across {summary['families']} families.")
            return EXIT_OK
        emit(summary, args.json,
             human="\n".join(
                 [f"Role families: {summary['families']} ({summary['titles']} titles)"]
                 + [f"- {fid}: {count}" for fid, count in summary["by_family"].items()]
                 + [f"Evidence gates: {', '.join(summary['evidence_gates'])}"]
                 + ["", "Apply the configured India-wide coverage with: "
                       "careerpilot preferences coverage --apply"]))
        return EXIT_OK
    raise CLIError(f"unknown preferences action: {args.action}")


def cmd_jobs(args) -> int:
    settings, db = _db()
    if args.action == "scan":
        result = scan_jobs(db, settings, limit_per_source=args.limit, dry_run=args.dry_run)
        if args.json:
            emit(result, True)
        else:
            print(f"Scan {'(dry run) ' if args.dry_run else ''}complete: {result['new']} new, "
                  f"{result['duplicates']} duplicate(s), {result['failed']} failed.")
            for src in result["sources"]:
                status = src.get("status", "ok")
                print(f"- {src['source']}: {src.get('seen', 0)} seen, {src.get('new', 0)} new, "
                      f"{src.get('duplicates', 0)} dup ({status})")
            for err in result["errors"]:
                print(f"  ERROR: {err}")
        return EXIT_OK if not result.get("errors") else EXIT_OK
    if args.action == "analyze":
        evidence, status = load_evidence(db, settings, force=args.refresh_profile)
        if evidence is None:
            print(f"Cannot analyse: {status.get('error') or 'no candidate projection'}", file=sys.stderr)
            return EXIT_BLOCKED
        result = analyze_jobs(db, settings, limit=args.limit, force=args.force,
                              job_ids=args.job_id)
        if args.json:
            emit(result, True)
        else:
            print(f"Analysed {result['analyzed']} job(s) with profile {result.get('revision')}.")
            for err in result.get("errors", []):
                print(f"  ERROR: {err}")
        return EXIT_OK
    if args.action == "list":
        posted_since = args.posted_since
        if not posted_since and getattr(args, "posted_within_days", None):
            posted_since = (date.today() - timedelta(days=int(args.posted_within_days))).isoformat()
        rows = search_jobs(db, status=args.status, company=args.company, location=args.location,
                           source=args.source, text=args.text, limit=args.limit, order=args.order,
                           min_score=args.min_score, work_mode=args.mode,
                           employment_type=args.employment_type, posted_since=posted_since,
                           skills=args.skill, skill_mode=args.skill_mode, role=args.role)
        if args.json:
            emit({"jobs": rows}, True)
        else:
            for job in rows:
                score = f"{job['match_score']:.0f}" if job.get("match_score") is not None else "--"
                print(f"{job['id']}  [{job['status']:<10}]  match {score:>3}  {job['company_name']} — {job['title']}"
                      f"  ({job.get('location') or 'location unknown'}, {job.get('source_platform')})")
        return EXIT_OK
    if args.action == "search":
        rows = search_jobs(db, text=args.query, limit=args.limit)
        if args.json:
            emit({"jobs": rows}, True)
        else:
            for job in rows:
                print(f"{job['id']}  {job['company_name']} — {job['title']}")
        return EXIT_OK
    if args.action == "show":
        job = get_job(db, args.job_id)
        if not job:
            raise CLIError(f"job not found: {args.job_id}")
        req = load_requirements(db, job["id"])
        match = stored_match(db, job["id"])
        contacts = list_contacts(db, job_id=job["id"], include_unavailable=True)
        payload = {"job": job, "requirements": req.to_dict(), "match": match, "contacts": contacts}
        if args.json:
            emit(payload, True)
        else:
            print(f"{job['title']} — {job['company_name']}")
            print(f"Location: {job.get('location') or 'not published'} | Mode: {job.get('work_mode') or 'unknown'}")
            print(f"Experience: {job.get('exp_min')}–{job.get('exp_max')} ({job.get('exp_basis')})")
            print(f"Status: {job['status']} | Source: {job['source_platform']}")
            print(f"Official URL: {job.get('official_url') or 'none'}")
            print(f"Apply URL: {job.get('application_url') or 'none'}")
            print(f"Mandatory: {', '.join(req.mandatory) or 'none extracted'}")
            print(f"Preferred: {', '.join(req.preferred) or 'none extracted'}")
            print(f"Certifications: {', '.join(req.certifications) or 'none'}")
            if match:
                print(f"\nMatch {match['score']:.1f} ({match['verdict']}): {match['recommendation']}")
                for line in match["missing"][:6]:
                    print(f"  GAP: {line}")
            else:
                print("\nMatch: not analysed yet (careerpilot jobs analyze).")
            print("\nDescription:")
            print((job.get("description") or "")[:2000])
        return EXIT_OK
    if args.action == "shortlist":
        job = get_job(db, args.job_id)
        if not job:
            raise CLIError(f"job not found: {args.job_id}")
        evidence, status = load_evidence(db, settings)
        if evidence:
            analyze_job(db, job["id"], evidence,
                        weights=settings.get("matching.weights", {}),
                        preferences=candidate_preferences(db),
                        thresholds=settings.get("matching.recommendation_thresholds", {}),
                        settings=settings)
        result = create_application(db, job["id"], notes=args.notes)
        if args.json:
            emit(result, True)
        else:
            if result["existing"]:
                print(f"Duplicate prevented: application {result['application']['id']} already exists.")
            else:
                print(f"Shortlisted: application {result['application']['id']} for {job['title']} at {job['company_name']}")
        return EXIT_OK
    if args.action == "update":
        from .store import update_job_details

        try:
            payload = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except OSError as exc:
            raise CLIError(f"cannot read {args.file}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise CLIError(f"{args.file} is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise CLIError("patch file must contain one JSON object")
        try:
            result = update_job_details(db, args.job_id, payload)
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        if "description" in result["updated_fields"]:
            job = get_job(db, args.job_id)
            save_requirements(
                db, args.job_id,
                extract_requirements(job["description"] or "", job["title"] or ""),
            )
        if args.json:
            emit(result, True)
        else:
            print(f"Updated {result['job_id']}: {', '.join(result['updated_fields'])} "
                  f"({result['description_chars']} chars)")
            print("Re-run the match: careerpilot jobs analyze --limit 1")
        return EXIT_OK
    if args.action == "import":
        connector = ManualImportConnector()
        try:
            if args.url:
                restricted = detect_restricted_platform(args.url)
                if restricted:
                    name, guidance = restricted
                    raise CLIError(f"{name} cannot be automated. {guidance}", EXIT_BLOCKED)
                raw_jobs = connector.import_url(args.url)
            elif args.file:
                raw_jobs = connector.import_file(args.file)
            else:
                raise CLIError("Provide --url or --file")
        except FetchError as exc:
            raise CLIError(f"import failed: {exc}") from exc
        finally:
            connector.close()
        stored = []
        for raw in raw_jobs:
            normalized = normalize_job(raw, preferences=candidate_preferences(db))
            normalized.company_id = ensure_company(db, normalized.company_name)
            outcome = store_job(db, normalized)
            save_requirements(db, outcome["job_id"], extract_requirements(normalized.description, normalized.title))
            if "@" in (normalized.description or ""):
                # Record published application addresses at import time.
                try:
                    email_routes.scan_job(db, outcome["job_id"])
                except ValueError:
                    pass
            stored.append(outcome)
        if args.json:
            emit({"imported": stored}, True)
        else:
            for item in stored:
                print(f"{item['action']}: {item['job_id']}")
        return EXIT_OK
    raise CLIError(f"unknown jobs action: {args.action}")


def cmd_companies(args) -> int:
    settings, db = _db()
    if args.action == "list":
        rows = list_companies(db)
        if args.json:
            emit({"companies": rows}, True)
        else:
            for c in rows:
                jobs = int(db.scalar("SELECT COUNT(*) FROM job WHERE company_id = ?", (c["id"],), 0))
                print(f"{c['id']}  {c['name']}  [{c.get('ats_kind') or 'none'}]  jobs={jobs}  {c.get('careers_url') or ''}")
        return EXIT_OK
    if args.action == "research":
        if args.all:
            targets = [c["id"] for c in list_companies(db)]
        else:
            if not args.company:
                raise CLIError("Provide a company id/name or --all")
            match = db.one("SELECT id FROM company WHERE id = ? OR normalized_name = ? OR name LIKE ?",
                           (args.company, args.company, f"%{args.company}%"))
            if not match:
                raise CLIError(f"company not found: {args.company}")
            targets = [match["id"]]
        results = [research_company(db, settings, cid) for cid in targets[: args.limit]]
        if args.json:
            emit({"results": results}, True)
        else:
            for r in results:
                print(f"{r['company_id']}: {r['status']}, {r.get('facts_added', 0)} new fact(s), "
                      f"{r.get('pages_checked', 0)} page(s)")
                for e in r.get("errors", []):
                    print(f"  WARN: {e}")
        return EXIT_OK
    if args.action == "show":
        row = db.one("SELECT id FROM company WHERE id = ? OR normalized_name = ? OR name LIKE ?",
                     (args.company, args.company, f"%{args.company}%"))
        if not row:
            raise CLIError(f"company not found: {args.company}")
        profile = company_profile(db, row["id"])
        if args.json:
            emit(profile, True)
        else:
            company = profile["company"]
            print(f"{company['name']} ({company.get('domain') or 'domain unknown'})")
            print(f"Website: {company.get('website') or 'unknown'}")
            print(f"Careers: {company.get('careers_url') or 'unknown'}")
            print(f"Industry: {company.get('industry') or 'unknown'}")
            for field, facts in profile["facts"].items():
                print(f"- {field}: {facts[0]['value']} [{facts[0]['confidence']}] ({facts[0]['source_url']})")
        return EXIT_OK
    raise CLIError(f"unknown companies action: {args.action}")


def cmd_recruiters(args) -> int:
    settings, db = _db()
    if args.action == "list":
        rows = list_contacts(db, job_id=args.job, company_id=args.company, include_unavailable=args.all)
        if args.json:
            emit({"contacts": rows}, True)
        else:
            for c in rows:
                print(f"{c['id']}  {c.get('email') or c.get('phone') or 'NOT PUBLICLY AVAILABLE'}  "
                      f"[{c['verification']}]  {c['source_url']}")
        return EXIT_OK
    if args.action == "research":
        if not args.job:
            raise CLIError("Provide --job")
        result = discover_for_job(db, settings, args.job)
        emit(result, args.json, human=json.dumps(result, indent=2, ensure_ascii=False))
        return EXIT_OK
    raise CLIError(f"unknown recruiters action: {args.action}")


def cmd_applications(args) -> int:
    settings, db = _db()
    if args.action == "list":
        rows = list_applications(db, status=args.status, text=args.text, limit=args.limit)
        if args.json:
            emit({"applications": rows}, True)
        else:
            for a in rows:
                print(f"{a['id']}  [{a['status']:<18}]  {a['company']} — {a['title']}  (match {a.get('match_score') or '--'})")
        return EXIT_OK
    if args.action == "show":
        app = get_application(db, args.application_id)
        if not app:
            raise CLIError(f"application not found: {args.application_id}")
        payload = {"application": app, "events": events(db, args.application_id),
                   "drafts": list_drafts(db, application_id=args.application_id)}
        if args.json:
            emit(payload, True)
        else:
            print(f"{app['company']} — {app['title']} [{app['status']}]")
            print(f"Job URL: {app.get('job_url')}")
            print(f"Applied: {app.get('applied_on') or 'not applied'} | Follow-up: {app.get('next_follow_up') or 'none'}")
            print(f"Resume ref: {app.get('resume_ref') or 'none'}")
            for e in payload["events"]:
                print(f"  {e['at']}  {e['kind']}: {e.get('note') or ''}")
        return EXIT_OK
    if args.action == "create":
        result = create_application(db, args.job_id, notes=args.notes)
        emit(result, args.json,
             human=(f"Duplicate prevented: {result['application']['id']}" if result["existing"]
                    else f"Created application {result['application']['id']}"))
        return EXIT_OK
    if args.action in {"prepare", "prep"}:
        application = get_application(db, args.application_id)
        if not application:
            raise CLIError(f"application not found: {args.application_id}")
        if args.action == "prepare":
            prep = prepare_application(db, settings, args.application_id)
        else:
            prep = get_prep(db, args.application_id)
            if not prep:
                raise CLIError("No preparation exists. Run: careerpilot applications prepare <id>")
        if args.json:
            emit({"preparation": prep, "application": application}, True)
        else:
            print(prep_markdown(prep, application))
        return EXIT_OK
    if args.action == "reviewed":
        prep = mark_reviewed(db, args.application_id, confirm=args.confirm)
        emit(prep, args.json, human=f"Application package reviewed for {args.application_id}.")
        return EXIT_OK
    if args.action == "status":
        result = transition(db, args.application_id, args.new_status, note=args.note,
                            confirmation=args.confirmation)
        emit(result, args.json, human=f"Status: {result.get('status')}")
        return EXIT_OK
    if args.action == "note":
        add_note(db, args.application_id, args.note)
        print("Note added.")
        return EXIT_OK
    if args.action == "followup":
        result = schedule_follow_up(db, args.application_id, args.date, note=args.note)
        emit(result, args.json, human=f"Follow-up scheduled for {result['next_follow_up']}")
        return EXIT_OK
    if args.action == "kanban":
        board = kanban(db)
        emit({k: [{"id": a["id"], "company": a["company"], "title": a["title"]} for a in v] for k, v in board.items()},
             args.json, human="\n".join(f"{k}: {len(v)}" for k, v in board.items()))
        return EXIT_OK
    if args.action == "stats":
        data = {"tracker": tracker_stats(db), "rejection": rejection_analysis(db),
                "follow_ups": due_follow_ups(db, within_days=args.days)}
        emit(data, args.json, human=json.dumps(data, indent=2, ensure_ascii=False, default=str))
        return EXIT_OK
    raise CLIError(f"unknown applications action: {args.action}")


def cmd_naukri(args) -> int:
    settings, db = _db()
    if args.action == "status":
        data = naukri_workflow.account_status(db)
        human = "\n".join([
            "Naukri integration (no candidate API, no login automation)",
            f"Naukri jobs stored: {data['jobs']['naukri_stored']} "
            f"({data['jobs']['with_full_description']} with a full description, "
            f"{data['jobs']['alert_excerpt_only']} alert excerpt only)",
            f"Applications tracked: {data['applications']}",
            "Profile export imported: "
            + (f"yes ({data['profile_import']['field_count']} fields, "
               f"{data['profile_import']['imported_at']})"
               if data["profile_import"]["imported"] else "no"),
            "Signals: " + (", ".join(f"{k}={v}" for k, v in data["signals"].items()) or "none"),
            "",
            "Supported: alert emails, candidate exports, manual full JD, status emails, "
            "Apply/Easy Apply preparation.",
            "Not supported: login automation, CAPTCHA, session cookies or protected-page scraping.",
        ])
        emit(data, args.json, human=human)
        return EXIT_OK
    if args.action == "open":
        result = naukri_workflow.open_page(args.target, url=args.url)
        emit(result, args.json,
             human=f"{result['url']}\n{'Opened in your browser.' if result['opened'] else 'Open this URL in your browser.'}\n{result['note']}")
        return EXIT_OK
    if args.action == "import-profile":
        result = naukri_workflow.import_profile_export(
            db, args.file, confirm=args.confirm)
        emit(result, args.json, human="\n".join([
            f"Imported profile fields ({result['field_count']}): {', '.join(result['fields'])}",
            "Redacted credentials: " + (", ".join(result["redacted"]) or "none"),
            "Stored privately; values are not printed.",
        ]))
        return EXIT_OK
    if args.action == "import-applications":
        result = naukri_workflow.import_applications_export(
            db, args.file, confirm=args.confirm, dry_run=args.dry_run,
            assume_applied=args.assume_applied)
        if args.json:
            emit(result, True)
        else:
            print(f"{'Dry run: ' if result['dry_run'] else ''}{result['rows']} row(s) read.")
            print(f"Created: {len(result['created'])}, updated: {len(result['updated'])}, "
                  f"skipped: {len(result['skipped'])}")
            for item in result["skipped"][:10]:
                print(f"  skipped row {item['row']}: {item['reason']}")
        return EXIT_OK
    if args.action == "jd":
        result = naukri_workflow.import_full_jd(
            db, job_id=args.job_id, job_ref=args.job_ref, path=args.file,
            text=args.text, official_url=args.url, confirm=args.confirm)
        human = [f"Updated {result['job_id']}: {', '.join(result['updated_fields'])} "
                 f"({result['description_chars']} chars)."]
        if result.get("match"):
            human.append(f"Match re-scored: {result['match']['score']} "
                         f"({result['match']['verdict']}).")
        else:
            human.append("Match not re-scored (no candidate profile projection).")
        human.append(f"Requirements: {result['requirements']['mandatory']} mandatory, "
                     f"{result['requirements']['preferred']} preferred.")
        emit(result, args.json, human="\n".join(human))
        return EXIT_OK
    if args.action == "prepare":
        result = naukri_workflow.prepare_easy_apply(
            db, settings, args.job_id, with_resume=args.resume)
        if args.json:
            emit(result, True)
        else:
            print(f"Prepared {result['title']} at {result['company']} "
                  f"(application {result['application_id']}).")
            print(f"Official URL: {result['official_url'] or 'not stored — open Naukri yourself'}")
            print(f"Prep status: {result['prep_status']}")
            print(f"Resume: {result['resume'].get('status')}"
                  + (f" ({result['resume'].get('error')})" if result["resume"].get("error") else ""))
            print("Answers and checklist are stored. Submit the form yourself; nothing was sent.")
        return EXIT_OK
    if args.action == "record":
        result = naukri_workflow.record_outcome(
            db, args.application_id, status=args.status, evidence=args.evidence,
            note=args.note)
        emit(result, args.json, human=f"Status: {result.get('status')} "
                                      f"(changed={result.get('changed')})")
        return EXIT_OK
    raise CLIError(f"unknown naukri action: {args.action}")


def cmd_resume(args) -> int:
    settings, db = _db()
    from integrations.resume_harness import attach_reference, create_handoff
    if args.action == "handoff":
        result = create_handoff(db, args.application_id, settings.data_dir / "handoffs")
        emit(result.__dict__, args.json,
             human=f"Job packet: {result.packet_path}\n\n{result.instructions}")
        return EXIT_OK
    if args.action == "attach":
        result = attach_reference(db, args.handoff_id, args.ref)
        emit(result, args.json, human=f"{result['status']}: {result['reference']} (verified={result['verified']})")
        return EXIT_OK if result["verified"] else EXIT_BLOCKED
    if args.action == "status":
        from integrations.resume_harness import ResumeHarnessConnector
        report = ResumeHarnessConnector().discover()
        emit(report.to_dict(), args.json,
             human=(f"Resume Harness v{report.version} available at {report.harness_dir}\n"
                    f"Read-only projection: {report.capabilities.get('profile_readonly_json')}\n"
                    f"Person: {report.person_slug or 'not set'}\n"
                    + "\n".join(f"- {n}" for n in report.notes)))
        return EXIT_OK if report.available else EXIT_BLOCKED
    if args.action == "packet":
        from integrations.resume_harness import build_packet, packet_markdown
        packet = build_packet(db, args.application_id)
        emit(packet.to_dict(), args.json, human=packet_markdown(packet))
        return EXIT_OK
    if args.action == "prepare":
        from integrations.resume_harness import ResumeHarnessConnector
        from integrations.resume_harness.generate import (
            HarnessError, HarnessRunner, prepare,
        )

        connector = ResumeHarnessConnector(
            harness_dir=settings.resume_harness_dir,
            python=settings.resume_harness_python,
            person=settings.resume_harness_person or None,
        )
        try:
            person = args.person or connector.resolve_person()
            runner = HarnessRunner(harness_dir=settings.resume_harness_dir,
                                   python=settings.resume_harness_python)
            result = prepare(db, args.application_id, person=person, runner=runner,
                             settings=settings, company_slug=args.company_slug)
        except HarnessError as exc:
            emit({"error": str(exc)}, args.json, human=f"BLOCKED: {exc}")
            return EXIT_BLOCKED
        packet = result.pop("packet", "")
        emit(result, args.json, human="\n".join([
            f"Resume Harness prepared for application {result['application_id']}",
            f"Person: {result['person']}",
            f"Company: {result['company_slug']}",
            f"Job: {result['job_slug']}",
            f"Harness application: {result['rh_app_id']}",
            f"Start menu saved: {result['settings']}",
            f"Files: {len(result['files'])} listed",
            "",
            "Next: author the resume text inside Resume Harness (app save resume-md),",
            f"then run: careerpilot resume generate {result['application_id']}",
        ]))
        return EXIT_OK
    if args.action == "generate":
        from integrations.resume_harness.generate import HarnessError, HarnessRunner, generate

        runner = HarnessRunner(harness_dir=settings.resume_harness_dir,
                               python=settings.resume_harness_python)
        try:
            result = generate(db, args.application_id, runner=runner, paper=args.paper,
                              pages=args.pages,
                              include_cover_letter=(args.cover_letter == "on"))
        except HarnessError as exc:
            emit({"error": str(exc)}, args.json, human=f"BLOCKED: {exc}")
            return EXIT_BLOCKED
        status = result.get("status")
        human = [f"Status: {status}"]
        if result.get("verified"):
            human.append("Verified files:")
            human.extend(f"  {kind}: {path}" for kind, path in result["verified"].items())
        if result.get("missing_files"):
            human.append("Missing after generation: " + ", ".join(result["missing_files"]))
        if result.get("error"):
            human.append(f"Reason: {result['error']}")
        human.append("")
        human.append("A resume is only marked RESUME_READY after truth, lint and ATS checks "
                     "pass and the exported file exists on disk.")
        emit(result, args.json, human="\n".join(human))
        return EXIT_OK if status == "resume_ready" else EXIT_BLOCKED
    raise CLIError(f"unknown resume action: {args.action}")


def cmd_outreach(args) -> int:
    settings, db = _db()
    if args.action == "draft":
        draft = draft_outreach(db, settings, args.application_id, args.kind,
                               recipient_email=args.email, recipient_name=args.name,
                               channel="linkedin" if args.kind == "linkedin_note" else "email")
        emit(draft, args.json,
             human=f"Draft {draft['id']} ({draft['status']})\nTo: {draft.get('recipient_email') or 'no public recipient'}\n"
                   f"Subject: {draft['subject']}\n\n{draft['body']}")
        return EXIT_OK
    if args.action == "list":
        rows = list_drafts(db, application_id=args.application_id, status=args.status)
        emit({"drafts": rows}, args.json, human="\n".join(f"{d['id']} [{d['status']}] {d['subject']}" for d in rows))
        return EXIT_OK
    if args.action == "show":
        draft = get_draft(db, args.draft_id)
        emit(draft, args.json, human=f"{draft['subject']}\n\n{draft['body']}")
        return EXIT_OK
    if args.action == "edit":
        draft = update_draft(db, args.draft_id, subject=args.subject, body=args.body,
                             recipient_email=args.email, recipient_name=args.name)
        emit(draft, args.json, human="Draft updated.")
        return EXIT_OK
    if args.action == "approve":
        draft = approve_draft(db, args.draft_id, approver=args.approver or settings.dashboard_user,
                              confirm=args.confirm)
        emit(draft, args.json, human=f"Draft {draft['id']} approved by {draft['approved_by']}.")
        return EXIT_OK
    if args.action == "export":
        path = export_eml(db, args.draft_id, settings.data_dir / "outreach")
        emit({"path": path}, args.json, human=f"Exported {path}")
        return EXIT_OK
    if args.action == "sent":
        draft = mark_sent_manually(db, args.draft_id, confirm=args.confirm, note=args.note)
        emit(draft, args.json, human=f"Marked sent manually: {draft['id']}")
        return EXIT_OK
    if args.action == "reply":
        draft = record_reply(db, args.draft_id, args.summary)
        emit(draft, args.json, human="Reply recorded.")
        return EXIT_OK
    if args.action == "providers":
        provider = resolve_email_provider()
        emit({"selected": provider, "providers": list(EMAIL_PROVIDERS), "smtp_configured": smtp_configured()},
             args.json,
             human=f"Selected provider: {provider}\nAvailable: {', '.join(EMAIL_PROVIDERS)}"
                   f"\nSMTP configured: {'yes' if smtp_configured() else 'no'}")
        return EXIT_OK
    if args.action == "send":
        result = send_approved_email(db, settings, args.draft_id, confirm=args.confirm,
                                     provider=args.provider)
        provider = result["provider"]
        payload = result["result"]
        emit({"provider": provider, "result": payload}, args.json,
             human=f"Sent through {provider}.")
        return EXIT_OK
    raise CLIError(f"unknown outreach action: {args.action}")


def cmd_apply(args) -> int:
    settings, db = _db()
    if args.action == "policy":
        if args.policy_action == "show":
            policy = apply_policy(db)
            emit(policy, args.json, human="\n".join([
                f"Mode: {policy['mode']} (enabled={policy['enabled']})",
                f"Allowed families: {', '.join(policy['allowed_families']) or 'all (mode 1/2 only)'}",
                f"Minimum match score: {policy['min_match_score']}",
                (f"Daily limit: {policy['daily_limit']}" if int(policy['daily_limit']) > 0
                 else "Daily limit: none (0)"),
                f"Require published email: {policy['require_published_email']}",
                f"Signature name: {policy['signature_name'] or '— (drafts keep placeholders)'}",
            ]))
            return EXIT_OK
        patch = {
            "mode": args.mode,
            "allowed_families": args.family,
            "min_match_score": args.min_score,
            "daily_limit": args.daily_limit,
            "signature_name": args.signature_name,
            "require_published_email": None if args.allow_unpublished is None
            else not args.allow_unpublished,
            "enabled": True if args.enable else None,
        }
        if args.disable:
            patch = {"mode": args.mode or "approval_required", "enabled": False}
        try:
            policy = apply_set_policy(db, {k: v for k, v in patch.items() if v is not None},
                                      confirm=args.confirm)
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        emit(policy, args.json,
             human=f"Apply policy: mode={policy['mode']} enabled={policy['enabled']}")
        return EXIT_OK
    if args.action == "check":
        decision = apply_evaluate(db, settings, args.job_id, strict=args.strict)
        human = "\n".join(
            [f"{'ELIGIBLE' if decision['eligible'] else 'BLOCKED'} — family={decision['family']} "
             f"score={decision['score']}"]
            + [f"[{'ok' if c['ok'] else 'x '}] {c['check']}: {c['detail']}"
               for c in decision["checks"]])
        emit(decision, args.json, human=human)
        return EXIT_OK if decision["eligible"] else EXIT_BLOCKED
    if args.action == "prepare":
        result = apply_prepare(db, settings, args.job_id)
        if not result.get("prepared"):
            emit(result, args.json,
                 human=f"Not prepared: {result.get('reason')} "
                       f"(blocking: {', '.join(result.get('blocking') or []) or 'n/a'})")
            return EXIT_BLOCKED
        draft = result["draft"]
        emit(result, args.json, human="\n".join([
            f"Application {result['application']['id']} ready ({result['application']['status']}).",
            f"To: {draft.get('recipient_email')}",
            f"Draft {draft['id']} ({draft['status']}), signature "
            f"{'filled' if result['signed'] else 'still placeholders'}.",
            "",
            "Next: review the draft, then",
            f"  careerpilot outreach approve {draft['id']} --confirm APPROVE",
            f"  careerpilot apply approve {result['application']['id']} --confirm APPROVE",
            f"  careerpilot apply send {result['application']['id']} --confirm SEND",
        ]))
        return EXIT_OK
    if args.action == "approve":
        try:
            result = apply_approve(db, args.application_id, confirm=args.confirm)
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        emit(result, args.json,
             human=f"Application {args.application_id} approved ({result['status']}).")
        return EXIT_OK
    if args.action == "send":
        try:
            result = apply_send(db, settings, args.application_id, confirm=args.confirm,
                                provider=args.provider)
        except (ValueError, GmailError) as exc:
            raise CLIError(str(exc)) from exc
        emit(result, args.json,
             human=f"Sent via {result['provider']}; confirmation {result['confirmation']}.")
        return EXIT_OK
    if args.action == "ats-record":
        from . import ats as ats_workflow

        try:
            result = ats_workflow.record_submitted(
                db, settings, args.job_id, provider=args.provider,
                confirmation=args.confirmation, evidence=args.evidence,
                screenshot=args.screenshot)
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        emit(result, args.json,
             human=f"Recorded {result['provider']} submission for {result['job_id']} "
                   f"(application {result['application_id']}).")
        return EXIT_OK
    if args.action == "ats":
        from . import ats as ats_workflow

        try:
            result = ats_workflow.run(
                db, settings,
                submit=False if args.no_submit else args.submit,
                job_ids=args.job, limit=args.limit, confirm=args.confirm,
                force=args.force, dry_run=args.dry_run,
                headless=None if not args.headed else False,
                handoff_seconds=args.handoff)
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        if args.json:
            emit(result, True)
        elif result.get("dry_run"):
            print(f"ATS dry run: {result['candidates']} candidate(s), "
                  f"{result['eligible']} eligible, submit={result['submit']} — no browser opened.")
            for item in result["jobs"]:
                score = "n/a" if item["score"] is None else f"{item['score']:.0f}"
                status = "ELIGIBLE" if item["eligible"] else "BLOCKED"
                print(f"[{status}] {score:>4} {item['company']} — {item['title']} "
                      f"({item['provider']})" + ("" if item["eligible"] else
                                                 f"  ({', '.join(item['blocking'])})"))
        elif result.get("status") == "skipped":
            print(f"ATS skipped: {result.get('reason')}")
        else:
            print(f"ATS run: {result['attempted']} form(s) opened, "
                  f"{result['submitted']} submitted, {result['blocked']} need you.")
            for item in result["outcomes"]:
                line = f"  [{item['status']}] {item.get('company') or item['job_id']} — " \
                       f"{item.get('title') or ''}".rstrip()
                if item.get("reason"):
                    line += f": {item['reason'][:160]}"
                print(line)
        return EXIT_OK
    if args.action == "run":
        try:
            result = apply_queue(db, settings, confirm=args.confirm,
                                 dry_run=args.dry_run)
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        if result.get("dry_run"):
            lines = [f"Dry run: {result['candidates']} candidate(s), "
                     f"{result['eligible']} eligible — nothing prepared or sent."]
            for item in result["jobs"]:
                score = "n/a" if item["score"] is None else f"{item['score']:.1f}"
                status = "ELIGIBLE" if item["eligible"] else "BLOCKED"
                lines.append(f"[{status}] {score:>5} {item['company']} — {item['title']}"
                             + ("" if item["eligible"] else
                                f"  ({', '.join(item['blocking'])})"))
            emit(result, args.json, human="\n".join(lines))
            return EXIT_OK
        emit(result, args.json, human=f"Rule-based run: {len(result['sent'])} sent, "
                                      f"{len(result['blocked'])} blocked "
                                      f"(of {result['candidates']} candidates).")
        return EXIT_OK
    raise CLIError(f"unknown apply action: {args.action}")


def cmd_email_routes(args) -> int:
    settings, db = _db()
    if args.action == "scan":
        if args.all:
            job_ids = [row["id"] for row in db.query(
                "SELECT id FROM job WHERE ignored = 0 ORDER BY discovered_at DESC LIMIT 500")]
        elif args.job_id:
            job_ids = [args.job_id]
        else:
            raise CLIError("Provide a job id or --all")
        results = []
        for job_id in job_ids:
            try:
                results.append(email_routes.scan_job(db, job_id))
            except ValueError as exc:
                results.append({"job_id": job_id, "error": str(exc)})
        found = [r for r in results if r.get("application_route")]
        emit({"scanned": len(results), "with_route": len(found), "results": results}, args.json,
             human="\n".join(
                 [f"Scanned {len(results)} posting(s); {len(found)} have a published "
                  f"application email."]
                 + [f"- {r['job_id']}: {r['application_route']['email']} "
                    f"({r['application_route']['confidence']})" for r in found]))
        return EXIT_OK
    if args.action == "show":
        job = db.one("SELECT id, company_name, title FROM job WHERE id = ?", (args.job_id,))
        if not job:
            raise CLIError(f"job not found: {args.job_id}")
        rows = [dict(r) for r in db.query(
            "SELECT email, confidence, verification, email_domain_ok, source_url "
            "FROM recruiter_contact WHERE job_id = ? AND source_type = 'job posting' "
            "ORDER BY id", (args.job_id,))]
        if args.json:
            emit({"job": dict(job), "routes": rows}, True)
        elif not rows:
            print("No published addresses recorded. Run: careerpilot email-routes scan "
                  f"{args.job_id}")
        else:
            print(f"{job['title']} at {job['company_name']}")
            for row in rows:
                print(f"- {row['email']} [{row['confidence']}] {row['verification']} "
                      f"domain_ok={bool(row['email_domain_ok'])}")
        return EXIT_OK
    raise CLIError(f"unknown email-routes action: {args.action}")


def cmd_notify(args) -> int:
    settings, db = _db()
    if args.channel == "whatsapp-web":
        from . import whatsapp_web

        if args.action == "status":
            state = whatsapp_web.status()
            human = "\n".join([
                f"WhatsApp Web: {'logged in' if state['logged_in'] else 'not logged in'}"
                f" (profile {'present' if state['profile_exists'] else 'missing'})",
                f"Number: {state['number'] or 'not set'}"
                f" ({whatsapp_web.NUMBER_FLAG})",
                f"Daily run: {'on' if settings.get('notifications.whatsapp_web', False) else 'off'}",
                f"Last sent: {state['last_sent_at'] or 'never'}",
                "Plain text to your own number only. Unofficial; Meta Cloud API stays the supported path.",
            ])
            emit(state, args.json, human=human)
            return EXIT_OK
        if args.action == "login":
            try:
                result = whatsapp_web.login(timeout_s=int(args.timeout),
                                            headless=args.headless)
            except Exception as exc:  # noqa: BLE001 - report the real reason
                raise CLIError(f"WhatsApp Web login failed: {exc}") from exc
            human = ("WhatsApp Web session saved."
                     if result["logged_in"] else
                     "No session was saved: the QR code was not scanned before the timeout.")
            emit(result, args.json, human=human)
            return EXIT_OK if result["logged_in"] else EXIT_BLOCKED
        if args.action == "send":
            if args.confirm != "SEND":
                raise CLIError("Sending requires --confirm SEND.")
            text = args.text or whatsapp_web.digest_text(db, settings)
            try:
                result = whatsapp_web.send_text(text)
            except whatsapp_web.WhatsAppWebError as exc:
                raise CLIError(str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                raise CLIError(f"WhatsApp Web send failed: {exc}") from exc
            emit(result, args.json,
                 human=f"WhatsApp message sent to {result['number']} "
                       f"({result['chars']} chars, {result.get('parts', 1)} part(s)).")
            return EXIT_OK
        raise CLIError(f"unknown whatsapp-web action: {args.action}")
    if args.channel != "whatsapp":
        raise CLIError(f"unknown notification channel: {args.channel}")
    if args.action == "status":
        state = whatsapp.status()
        lines = [
            f"WhatsApp: {'enabled' if state['enabled'] else 'disabled'} "
            f"({'configured' if state['configured'] else 'missing: ' + ', '.join(state['missing'])})",
            f"Templates: digest={state['templates']['digest'] or '—'} "
            f"alert={state['templates']['alert'] or '—'} ({state['language']})",
            f"Ready to send: {'yes' if state['ready_to_send'] else 'no'} "
            f"(live test: {state['live_test']})",
            "Transport: Meta Cloud API only; no WhatsApp Web automation.",
        ]
        if state["issues"]:
            lines.append("Local issues: " + "; ".join(state["issues"]))
        lines.append("Docs: " + state["docs"]["cloud_api"])
        emit(state, args.json, human="\n".join(lines))
        return EXIT_OK
    if args.action == "send":
        try:
            result = whatsapp.send_template(args.kind, args.param or [], confirm=args.confirm, db=db)
        except (ValueError, whatsapp.WhatsAppError) as exc:
            raise CLIError(str(exc)) from exc
        emit(result, args.json, human=f"WhatsApp {args.kind} template sent ({result['message_id']}).")
        return EXIT_OK
    raise CLIError(f"unknown notify action: {args.action}")


def cmd_posts(args) -> int:
    settings, db = _db()
    if args.file:
        path = Path(args.file).expanduser()
        if not path.is_file():
            raise CLIError(f"post file not found: {path}")
        text = path.read_text(encoding="utf-8")
    else:
        text = args.text or ""
    if not text.strip():
        raise CLIError("Provide the post text with --text or --file.")
    try:
        post = hiring_posts.parse_post(text, settings=settings, source_url=args.url)
    except ValueError as exc:
        raise CLIError(str(exc)) from exc
    if args.action == "parse":
        human = "\n".join([
            f"Title: {post.title or '— (not stated)'}",
            f"Company: {post.company or '— (not stated)'}",
            f"Location: {post.location or '—'} | Type: {post.employment_type or '—'} | "
            f"Experience: {post.experience or '—'}",
            f"Recruiter: {post.recruiter_name or '—'} | Posted: {post.posted_date or '—'}",
            f"Application email: {post.application_email or '— (none published)'} "
            f"[{post.confidence} confidence]",
            f"Family: {post.family or '—'}",
            "Notes: " + ("; ".join(post.notes) or "none"),
            hiring_posts.UNTRUSTED_NOTE,
        ])
        emit(post.to_dict(), args.json, human=human)
        return EXIT_OK
    try:
        result = hiring_posts.record_post(db, settings, post, actor="cli")
    except ValueError as exc:
        raise CLIError(str(exc)) from exc
    route = result.get("application_route")
    emit(result, args.json, human="\n".join([
        f"Recorded {result['job_id']} ({result['action']}).",
        f"Application email: {(route or {}).get('email', '— (none published)')}",
        "Next: careerpilot jobs analyze --limit 1",
    ]))
    return EXIT_OK


def _record_backend_live_test(db, payload: dict) -> str:
    """Store a backend success through the same live-test gate as the agent."""
    try:
        linkedin_mcp.record_live_test(db, payload, confirm=linkedin_mcp.CONFIRM_RECORD)
    except linkedin_mcp.LinkedInError as exc:
        return f"Live test not stored: {exc}"
    return (f"Live test stored for {payload['capability']} using {payload['tool']} "
            "(backend call).")


def cmd_linkedin(args) -> int:
    settings, db = _db()
    if args.action == "status":
        data = linkedin_mcp.status(db)
        emit(data, args.json, human=linkedin_mcp.human_report(data))
        return EXIT_OK
    if args.action == "backend-status":
        detail = linkedin_backend.status(db)
        lines = [
            "Backend: " + linkedin_backend.human_line(detail),
            "Key: " + (detail["key_source"] or "not set"),
            "Account: " + (detail["account_id"] or "—"),
            f"Read tools allowed: {detail['read_tools']}",
        ]
        if detail.get("last_error"):
            lines.append("Last error: " + detail["last_error"])
        emit(detail, args.json, human="\n".join(lines))
        return EXIT_OK
    if args.action == "backend-connect":
        try:
            result = linkedin_backend.connect(db, account_id=args.account_id)
        except linkedin_backend.BackendError as exc:
            linkedin_backend.record_error(db, str(exc))
            raise CLIError(str(exc)) from exc
        note = _record_backend_live_test(db, result["live_test"])
        emit(result, args.json, human="\n".join([
            f"Backend connected via {result['transport']} (read-only).",
            "Account: " + (result["account_id"] or "workspace (MCP consumer key)"),
            "Identity: " + str(result["identity"].get("name") or "verified"),
            note,
        ]))
        return EXIT_OK
    if args.action == "backend-test":
        try:
            result = linkedin_backend.probe(db)
        except linkedin_backend.BackendError as exc:
            linkedin_backend.record_error(db, str(exc))
            raise CLIError(str(exc)) from exc
        note = _record_backend_live_test(db, result["live_test"])
        emit(result, args.json, human="\n".join([
            "Backend profile read ok.",
            "Fields: " + (", ".join(result["fields"]) or "none"),
            note,
        ]))
        return EXIT_OK
    if args.action == "record-connection":
        try:
            payload = linkedin_mcp.load_payload(args.file)
            result = linkedin_mcp.record_connection(db, payload, confirm=args.confirm)
        except linkedin_mcp.LinkedInError as exc:
            raise CLIError(str(exc)) from exc
        emit(result, args.json, human="\n".join([
            "Connection record stored.",
            "Composio authenticated: " + ("yes" if result["composio_authenticated"] else "no"),
            "LinkedIn authorized: " + ("yes" if result["linkedin_authorized"] else "no"),
            "Identity verified: " + ("yes" if result["identity_verified"] else "no"),
            "Redacted secret fields: " + (", ".join(result["redacted"]) or "none"),
        ]))
        return EXIT_OK
    if args.action == "record-catalog":
        try:
            payload = linkedin_mcp.load_payload(args.file)
            result = linkedin_mcp.record_catalog(db, payload, confirm=args.confirm)
        except linkedin_mcp.LinkedInError as exc:
            raise CLIError(str(exc)) from exc
        counts = result["counts"]
        emit(result, args.json, human="\n".join([
            f"Tool catalogue stored: {result['tools']} tools "
            f"({counts['read']} read, {counts['write']} write, {counts['unknown']} unknown).",
            "Read: " + (", ".join(result["read_slugs"]) or "none"),
            "Write (never called by CareerPilot): " + (", ".join(result["write_slugs"]) or "none"),
            "Redacted secret fields: " + (", ".join(result["redacted"]) or "none"),
        ]))
        return EXIT_OK
    if args.action == "record-live-test":
        try:
            payload = linkedin_mcp.load_payload(args.file)
            result = linkedin_mcp.record_live_test(db, payload, confirm=args.confirm)
        except linkedin_mcp.LinkedInError as exc:
            raise CLIError(str(exc)) from exc
        emit(result, args.json, human="\n".join([
            f"Live test stored for {result['capability']} using {result['tool']}: "
            f"{'ok' if result['ok'] else 'failed'}.",
            "Evidence: " + result["evidence"],
        ]))
        return EXIT_OK
    if args.action == "import-post":
        if args.file:
            path = Path(args.file).expanduser()
            if not path.is_file():
                raise CLIError(f"post file not found: {path}")
            text = path.read_text(encoding="utf-8")
        else:
            text = args.text or ""
        if not text.strip():
            raise CLIError("Provide the post text with --text or --file.")
        if args.confirm != "IMPORT":
            raise CLIError("Type IMPORT after reviewing the post text.")
        try:
            post = hiring_posts.parse_post(text, settings=settings, source_url=args.url)
            result = hiring_posts.record_post(
                db, settings, post, actor="linkedin-agent", source_platform="linkedin")
        except ValueError as exc:
            raise CLIError(str(exc)) from exc
        route = result.get("application_route")
        lines = [
            f"Recorded {result['job_id']} ({result['action']}).",
            f"Title: {post.title or '— (not stated)'} | Company: {post.company or '— (not stated)'}",
            f"Application email: {(route or {}).get('email', '— (none published)')}",
        ]
        if getattr(args, "apply", False):
            from .matching import analyze_jobs

            analyze_jobs(db, settings, limit=1, force=True, job_ids=[result["job_id"]])
            outcome = apply_workflow.apply_one(db, settings, result["job_id"], confirm="SEND")
            result["apply"] = outcome
            if outcome.get("sent"):
                to = (outcome.get("application") or {}).get("application_email") or "the published address"
                lines.append(f"Application sent to {to} "
                             f"(message {outcome.get('message_id')}).")
            else:
                lines.append("Not sent — blocked: " + ", ".join(outcome.get("blocking") or []))
        else:
            lines.append("Next: careerpilot jobs analyze --job-id " + result["job_id"])
        emit(result, args.json, human="\n".join(lines))
        return EXIT_OK
    if args.action == "import-job":
        from .models import DiscoveredJob

        description = args.text or ""
        if args.description_file:
            path = Path(args.description_file).expanduser()
            if not path.is_file():
                raise CLIError(f"description file not found: {path}")
            description = path.read_text(encoding="utf-8")
        if not args.title or not args.company:
            raise CLIError("A LinkedIn job needs --title and --company; facts are never guessed.")
        digest = hashlib.sha256(
            f"{args.url or args.title}|{args.company}".encode("utf-8")).hexdigest()[:16]
        url = args.url or f"manual://linkedin/{digest}"
        raw = DiscoveredJob(
            source_platform="linkedin",
            source_url=url,
            official_url=args.url,
            application_url=args.url,
            title=args.title,
            company_name=args.company,
            location=args.location or "",
            description=description,
            employment_type=args.employment_type or "",
        )
        normalized = normalize_job(raw, preferences=candidate_preferences(db),
                                   source_platform="linkedin")
        normalized.company_id = ensure_company(db, normalized.company_name)
        outcome = store_job(db, normalized)
        save_requirements(db, outcome["job_id"],
                          extract_requirements(normalized.description, normalized.title))
        emit(outcome, args.json, human="\n".join([
            f"Stored {outcome['job_id']} ({outcome['action']}): "
            f"{args.title} at {args.company}.",
            f"Source URL: {url}",
            "CareerPilot did not fetch LinkedIn; this record comes from you or the agent.",
        ]))
        return EXIT_OK
    raise CLIError(f"unknown linkedin action: {args.action}")


def cmd_gmail(args) -> int:
    settings, db = _db()
    if args.action == "status":
        state = gmail_auth.status(settings, db)
        human = "\n".join([
            f"Configured: {'yes' if state['configured'] else 'no'}"
            + (f" ({state['client_file']})" if state["client_file"] else ""),
            f"Connected: {'yes' if state['connected'] else 'no'}",
            f"Account: {state['account'] or '—'}",
            f"Granted scopes: {len(state['granted_scopes'])}/{len(state['scopes'])}",
            f"Missing scopes: {', '.join(state['missing_scopes']) or 'none'}",
            f"Sending enabled: {'yes' if state['send_enabled'] else 'no'}",
            f"Last reply sync: {state['last_sync_at'] or 'never'}",
            "",
            "Read mail needs gmail.readonly; sending needs gmail.send plus "
            f"{GMAIL_SEND_FLAG}=true.",
        ])
        emit(state, args.json, human=human)
        return EXIT_OK
    if args.action == "connect":
        state = gmail_auth.connect(settings, db, open_browser=not args.no_browser,
                                   timeout=args.timeout)
        emit(state, args.json,
             human=f"Connected as {state['account'] or 'unknown'}.\nToken stored at {state['token_file']}")
        return EXIT_OK
    if args.action == "revoke":
        result = gmail_auth.revoke(settings, db)
        emit(result, args.json,
             human=f"Local token removed: {'yes' if result['token_removed'] else 'no'}. "
                   f"Revoked at Google: {'yes' if result['revoked'] else 'no'}.")
        return EXIT_OK
    if args.action == "sync":
        result = sync_gmail_replies(db, settings, max_threads=args.limit)
        emit(result, args.json,
             human=f"Checked {result['threads']} threads, {result['new_messages']} new messages.")
        return EXIT_OK
    if args.action == "alerts":
        from .gmail.alerts import sync_alerts

        result = sync_alerts(db, settings, query=args.query, limit=args.limit,
                             dry_run=args.dry_run, max_imports=args.max_imports)
        emit(result, args.json,
             human="\n".join([
                 f"Checked {result['messages']} alert message(s); {result['new_messages']} new.",
                 f"Imported {len(result['imported'])} ATS job(s).",
                 f"Parsed {len(result.get('parsed_jobs') or [])} portal alert job(s).",
                 f"Ready to import: {len(result.get('deferred_imports') or [])}"
                 + (" (not stored in a dry run)" if result["dry_run"] else ""),
                 f"Manual actions: {len(result['manual_actions'])}"
                 + (" (dry run)" if result["dry_run"] else ""),
             ]))
        return EXIT_OK
    if args.action == "naukri-status":
        from .gmail.naukri_status import sync_status

        result = sync_status(db, settings, query=args.query, limit=args.limit,
                             dry_run=args.dry_run)
        emit(result, args.json, human="\n".join([
            f"Checked {result['messages']} Naukri message(s); {result['new_messages']} new.",
            f"Application updates: {len(result['updated'])}"
            + (" (dry run)" if result["dry_run"] else ""),
            f"Already applied: {len(result['duplicates'])}",
            f"Not application evidence: {len(result['ignored'])}",
            f"Unmatched to a stored application: {len(result['unmatched'])}",
        ]))
        return EXIT_OK
    if args.action == "verify":
        from .gmail.verify import verify as verify_gmail

        result = verify_gmail(settings, db)
        human = [
            f"Client file: {'ok' if result['configured'] else 'missing'}",
            f"Account: {result['account'] or 'not connected'}",
            f"Read (job alerts, replies): {'yes' if result['read']['available'] else 'no'}",
            f"Send scope granted: {'yes' if result['send']['scope_granted'] else 'no'}",
            f"Send flag on: {'yes' if result['send']['flag_enabled'] else 'no'}",
            f"Send capability: {'yes' if result['send']['available'] else 'no'}",
            "",
            "No email was sent. A live send test needs a candidate-supplied test address "
            "and explicit confirmation.",
        ]
        for check in result["checks"]:
            if not check["ok"]:
                reason = check.get("reason") or "not available"
                human.append(f"MISSING: {check['check']} — {reason}")
        emit(result, args.json, human="\n".join(human))
        return EXIT_OK if result["ok"] else EXIT_BLOCKED
    raise CLIError(f"unknown gmail action: {args.action}")


def cmd_connections(args) -> int:
    settings, db = _db()
    from .connections import build as build_connections

    data = build_connections(settings, db, probe_harness=not args.no_probe)
    if args.json:
        emit(data, True)
        return EXIT_OK

    def yn(value: Any) -> str:
        return "n/a" if value is None else ("yes" if value else "no")

    header = (f"{'Platform':30} {'State':19} {'Impl':4} {'Conf':4} {'Conn':4} "
              f"{'Auth':4} {'Live':4}")
    lines = [header, "-" * 82]
    for row in data["rows"]:
        lines.append(
            f"{row['name'][:30]:30} {row['state']:19} {yn(row['implemented']):4} "
            f"{yn(row['configured']):4} {yn(row['connected']):4} {yn(row['authorized']):4} "
            f"{yn(row['live_tested']):4}"
        )
    summary = data["summary"]
    lines.append("")
    lines.append(f"{summary['platforms']} platforms registered; "
                 f"{summary['connected']} connected; {summary['live_tested']} live-tested; "
                 f"{summary['needs_action']} need your action.")
    pending = [row for row in data["rows"] if row.get("action") and row["state"] != "LIVE_TESTED"]
    if pending:
        lines.append("")
        lines.append("Next action per platform:")
        lines.extend(f"- {row['name']}: {row['action']}" for row in pending)
    emit(data, False, human="\n".join(lines))
    return EXIT_OK


def cmd_interviews(args) -> int:
    settings, db = _db()
    if args.action == "prep":
        result = generate_preparation(db, settings, args.application_id)
        emit(result, args.json,
             human="\n".join(f"[{q['category']}] {q['question']}\n   {q['suggested_evidence']}"
                             for q in result["questions"]))
        return EXIT_OK
    if args.action == "evaluate":
        result = save_answer(db, args.interview_id, args.question, args.answer)
        emit(result, args.json, human=json.dumps(result, indent=2, ensure_ascii=False))
        return EXIT_OK
    raise CLIError(f"unknown interviews action: {args.action}")


def cmd_skills(args) -> int:
    settings, db = _db()
    result = gap_analysis(db, settings, days=args.days)
    emit(result, args.json, human="\n".join(
        [f"Missing ({len(result['missing'])}):"] +
        [f"- {m['skill']}: {m['required']} required, {m['demand']} total" for m in result["missing"][:15]] +
        ["", "Recommendations:"] +
        [f"- {r['skill']} ({r['type']}): {r['action']}" for r in result["recommendations"]]
    ))
    return EXIT_OK


def cmd_reports(args) -> int:
    settings, db = _db()
    if args.action == "daily":
        result = daily_digest(db, settings, report_date=args.date, notify=not args.no_notify)
        emit({k: v for k, v in result.items() if k != "markdown"}, args.json,
             human=f"Digest: {result['path']}\n\n{result['markdown']}")
        return EXIT_OK
    if args.action == "monthly":
        result = monthly_skill_report(db, settings)
        emit({k: v for k, v in result.items() if k != "top_required"}, args.json,
             human=f"Monthly report: {result['path']}")
        return EXIT_OK
    if args.action == "overview":
        emit(overview(db), args.json, human=json.dumps(overview(db), indent=2))
        return EXIT_OK
    raise CLIError(f"unknown reports action: {args.action}")


def cmd_profile(args) -> int:
    settings, db = _db()
    if args.action == "status":
        evidence, status = load_evidence(db, settings, force=args.refresh)
        if evidence is None:
            emit({"evidence": None, "status": status}, args.json,
                 human=f"No candidate projection. {status.get('error') or ''}")
            return EXIT_BLOCKED
        payload = {
            "source": evidence.source, "revision": evidence.revision,
            "skills": len(evidence.skills), "certifications": evidence.certifications,
            "titles": evidence.titles, "experience_months": evidence.total_experience_months,
            "internship_months": evidence.internship_months,
            "projects": [p["title"] for p in evidence.projects],
            "education": evidence.education, "status": status,
        }
        emit(payload, args.json, human=(
            f"Projection: {evidence.source} ({evidence.revision})\n"
            f"Skills: {len(evidence.skills)} | Certifications: {', '.join(evidence.certifications) or 'none'}\n"
            f"Experience: {evidence.total_experience_months} months | Internships: {evidence.internship_months} months\n"
            f"Projects: {', '.join(p['title'] for p in evidence.projects) or 'none'}"
        ))
        return EXIT_OK
    if args.action == "init-manual":
        path = settings.data_dir / "profile_projection.json"
        if path.exists() and not args.force:
            raise CLIError(f"{path} already exists. Use --force to overwrite.")
        template = {
            "source": "manual",
            "skills": ["Penetration testing"],
            "skills_by_category": {},
            "titles": [],
            "certifications": [],
            "projects": [],
            "experience": [],
            "internships": [],
            "education": [],
            "total_experience_months": 0,
            "internship_months": 0,
            "has_degree_in_progress": False,
        }
        path.write_text(json.dumps(template, indent=2), encoding="utf-8")
        path.chmod(0o600)
        print(f"Manual projection template written to {path}. Fill it with verified facts only.")
        return EXIT_OK
    raise CLIError(f"unknown profile action: {args.action}")


def cmd_backup(args) -> int:
    settings, db = _db()
    if args.action == "create":
        result = create_backup(db, settings, label=args.label or "")
        emit(result, args.json, human=f"Backup: {result['path']} (verified={result['verified']})")
        return EXIT_OK
    if args.action == "restore":
        result = restore_backup(settings, Path(args.path), confirm=args.confirm)
        emit(result, args.json, human=f"Restored to {result['path']} (safety backup: {result['safety_backup']})")
        return EXIT_OK
    if args.action == "export":
        result = export_data(db, settings)
        emit(result, args.json, human=f"Exported {result['tables']} tables to {result['path']}")
        return EXIT_OK
    if args.action == "delete":
        result = delete_all_data(db, settings, confirm=args.confirm)
        emit(result, args.json, human=f"Deleted. Safety backup: {result['safety_backup']}")
        return EXIT_OK
    raise CLIError(f"unknown backup action: {args.action}")


def cmd_scheduler(args) -> int:
    settings, db = _db()
    if args.action == "status":
        data = scheduler_status(db, settings)
        emit(data, args.json, human="\n".join(f"{k}: {v}" for k, v in data.items()))
        return EXIT_OK
    if args.action == "run":
        result = run_daily(db, settings, dry_run=args.dry_run, scan_limit=args.limit,
                           respect_interval=getattr(args, "respect_interval", False))
        emit(result, args.json, human=json.dumps(result, indent=2, default=str)[:4000])
        return EXIT_OK if result.get("status") in {"ok", "dry_run", "skipped"} else EXIT_ERROR
    if args.action == "enable":
        result = scheduler_enable(PROJECT_ROOT, settings, db, confirm=args.confirm)
        emit(result, args.json, human=json.dumps(result, indent=2))
        return EXIT_OK if result.get("enabled") else EXIT_ERROR
    if args.action == "disable":
        result = scheduler_disable(db, settings, confirm=args.confirm)
        emit(result, args.json, human=json.dumps(result, indent=2))
        return EXIT_OK
    if args.action == "install":
        from .scheduler import install_units
        paths = install_units(PROJECT_ROOT, settings)
        emit(paths, args.json, human=f"Installed units:\n{paths['service']}\n{paths['timer']}\nNot enabled.")
        return EXIT_OK
    raise CLIError(f"unknown scheduler action: {args.action}")


def cmd_dashboard(args) -> int:
    settings = get_settings()
    pwd_ok, msg = check_password_strength(settings.dashboard_password)
    if not pwd_ok:
        raise CLIError(f"Dashboard cannot start: {msg}", EXIT_BLOCKED)
    if len(settings.session_secret) < 16:
        raise CLIError("Dashboard cannot start: CAREERPILOT_SESSION_SECRET is missing or too short.", EXIT_BLOCKED)
    import uvicorn
    print(f"CareerPilot dashboard: http://{settings.host}:{settings.port}")
    uvicorn.run("careerpilot.web.app:app", host=settings.host, port=settings.port,
                reload=args.reload, log_level="info")
    return EXIT_OK


def cmd_status(args) -> int:
    settings, db = _db()
    cache = get_preference(db, "profile_cache") or {}
    evidence = cache.get("evidence") or {}
    data = {
        "version": __version__,
        "mode": "local-only",
        "data_dir": str(settings.data_dir),
        "database": str(settings.db_path),
        "schema_version": db.schema_version(),
        "counts": {
            "sources": db.count("job_source"),
            "companies": db.count("company"),
            "jobs": db.count("job"),
            "matches": db.count("job_match"),
            "applications": db.count("application"),
            "outreach_drafts": db.count("outreach_draft"),
            "resume_handoffs": db.count("resume_handoff"),
            "interviews": db.count("interview"),
            "recruiter_contacts": db.count("recruiter_contact"),
            "reports": db.count("daily_report"),
            "backups": len(list((settings.data_dir / "backups").glob("careerpilot-backup-*.zip")))
            if (settings.data_dir / "backups").is_dir() else 0,
        },
        "profile": {
            "source": evidence.get("source") or "none",
            "revision": evidence.get("revision") or "none",
            "skills": len(evidence.get("skills") or []),
            "fetched_at": cache.get("fetched_at"),
        },
        "scheduler": scheduler_status(db, settings),
        "overview": overview(db),
    }
    human = (
        f"CareerPilot AI {data['version']} — schema v{data['schema_version']}\n"
        f"Data: {data['data_dir']}\n"
        + " | ".join(f"{k}: {v}" for k, v in data["counts"].items())
        + f"\nProfile: {data['profile']['source']} ({data['profile']['revision']}, {data['profile']['skills']} skills)\n"
        f"Scheduler: {'enabled' if data['scheduler']['enabled'] else 'disabled'} "
        f"({data['scheduler']['configured_time']} {data['scheduler']['timezone']}, next {data['scheduler']['next_run']})"
    )
    emit(data, args.json, human=human)
    return EXIT_OK


def _add_json_flag(parser: argparse.ArgumentParser) -> None:
    """Per-subcommand --json so it works after the subcommand name too."""
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="careerpilot", description=f"CareerPilot AI {__version__}")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="group", required=True)

    p = sub.add_parser("init", help="Initialise data directory and database")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("doctor", help="Check environment, config and integrations")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("config-check", help="Validate configuration")
    p.set_defaults(fn=cmd_config_check)

    p = sub.add_parser("status", help="Show platform status summary")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("sources", help="List or test job sources")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("list"); q.set_defaults(fn=cmd_sources)
    q = sp.add_parser("test"); q.add_argument("--kind"); q.set_defaults(fn=cmd_sources)
    q = sp.add_parser("matrix"); _add_json_flag(q); q.set_defaults(fn=cmd_sources)
    q = sp.add_parser("feed", help="Manage candidate-supplied alert feeds")
    fq = q.add_subparsers(dest="feed_action", required=True)
    q = fq.add_parser("list"); _add_json_flag(q); q.set_defaults(fn=cmd_sources)
    q = fq.add_parser("add"); q.add_argument("--name", required=True); q.add_argument("--url", required=True)
    _add_json_flag(q); q.set_defaults(fn=cmd_sources)
    for action, help_text in (("enable", "Enable a feed"), ("disable", "Disable a feed"),
                              ("remove", "Remove a feed"), ("test", "Fetch sample entries")):
        q = fq.add_parser(action, help=help_text)
        q.add_argument("feed_id")
        if action == "test":
            q.add_argument("--limit", type=int, default=3)
        _add_json_flag(q)
        q.set_defaults(fn=cmd_sources)
    q = fq.add_parser("scan", help="Scan one feed through normalise/dedupe/store")
    q.add_argument("feed_id"); q.add_argument("--limit", type=int, default=150)
    q.add_argument("--dry-run", action="store_true"); _add_json_flag(q); q.set_defaults(fn=cmd_sources)

    p = sub.add_parser("jobs", help="Job discovery and records")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("scan"); q.add_argument("--limit", type=int); q.add_argument("--dry-run", action="store_true")
    _add_json_flag(q); q.set_defaults(fn=cmd_jobs)
    q = sp.add_parser("analyze"); q.add_argument("--limit", type=int, default=100)
    q.add_argument("--job-id", action="append", help="Analyse only this job (repeatable)")
    q.add_argument("--force", action="store_true")
    q.add_argument("--refresh-profile", action="store_true")
    _add_json_flag(q); q.set_defaults(fn=cmd_jobs)
    q = sp.add_parser("list"); q.add_argument("--status"); q.add_argument("--company"); q.add_argument("--location")
    q.add_argument("--source"); q.add_argument("--text"); q.add_argument("--limit", type=int, default=50)
    q.add_argument("--order", default="match"); q.add_argument("--min-score", type=float)
    q.add_argument("--mode", choices=["onsite", "hybrid", "remote"], help="Work mode")
    q.add_argument("--employment-type", help="e.g. full-time, internship, contract")
    q.add_argument("--posted-since", help="Published on or after this ISO date (YYYY-MM-DD)")
    q.add_argument("--posted-within-days", type=int, help="Published in the last N days")
    q.add_argument("--skill", action="append", help="Required skill; repeat for several")
    q.add_argument("--skill-mode", choices=["any", "all"], default="any",
                   help="Match any or all of the --skill values")
    q.add_argument("--role", help="Role title fragment")
    _add_json_flag(q)
    q.set_defaults(fn=cmd_jobs)
    q = sp.add_parser("search"); q.add_argument("query"); q.add_argument("--limit", type=int, default=50)
    _add_json_flag(q); q.set_defaults(fn=cmd_jobs)
    q = sp.add_parser("show"); q.add_argument("job_id"); _add_json_flag(q); q.set_defaults(fn=cmd_jobs)
    q = sp.add_parser("shortlist"); q.add_argument("job_id"); q.add_argument("--notes"); q.set_defaults(fn=cmd_jobs)
    q = sp.add_parser("import"); q.add_argument("--url"); q.add_argument("--file"); q.set_defaults(fn=cmd_jobs)
    q = sp.add_parser("update"); q.add_argument("job_id"); q.add_argument("--file", required=True)
    _add_json_flag(q); q.set_defaults(fn=cmd_jobs)

    p = sub.add_parser("companies", help="Company registry and research")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("list"); q.set_defaults(fn=cmd_companies)
    q = sp.add_parser("research"); q.add_argument("company", nargs="?"); q.add_argument("--all", action="store_true"); q.add_argument("--limit", type=int, default=20); q.set_defaults(fn=cmd_companies)
    q = sp.add_parser("show"); q.add_argument("company"); q.set_defaults(fn=cmd_companies)

    p = sub.add_parser("recruiters", help="Public recruiter contacts")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("list"); q.add_argument("--job"); q.add_argument("--company"); q.add_argument("--all", action="store_true"); q.set_defaults(fn=cmd_recruiters)
    q = sp.add_parser("research"); q.add_argument("--job", required=True); q.set_defaults(fn=cmd_recruiters)

    p = sub.add_parser("applications", help="Application tracker")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("list"); q.add_argument("--status"); q.add_argument("--text"); q.add_argument("--limit", type=int, default=100); q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("show"); q.add_argument("application_id"); q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("create"); q.add_argument("job_id"); q.add_argument("--notes"); q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("prepare"); q.add_argument("application_id"); _add_json_flag(q)
    q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("prep"); q.add_argument("application_id"); _add_json_flag(q)
    q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("reviewed"); q.add_argument("application_id"); q.add_argument("--confirm", required=True)
    _add_json_flag(q)
    q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("status"); q.add_argument("application_id"); q.add_argument("new_status", choices=STATUSES)
    q.add_argument("--note"); q.add_argument("--confirmation"); q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("note"); q.add_argument("application_id"); q.add_argument("note"); q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("followup"); q.add_argument("application_id"); q.add_argument("date"); q.add_argument("--note"); q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("kanban"); q.set_defaults(fn=cmd_applications)
    q = sp.add_parser("stats"); q.add_argument("--days", type=int, default=7); q.set_defaults(fn=cmd_applications)

    p = sub.add_parser("naukri", help="Naukri account integration (official pages, imports, Easy Apply prep)")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("status"); _add_json_flag(q); q.set_defaults(fn=cmd_naukri)
    q = sp.add_parser("open", help="Open an official Naukri page in your browser")
    q.add_argument("target", nargs="?", default="account",
                   choices=sorted(naukri_workflow.OFFICIAL_PAGES))
    q.add_argument("--url", help="Open this exact official URL instead")
    _add_json_flag(q); q.set_defaults(fn=cmd_naukri)
    q = sp.add_parser("import-profile", help="Import a profile export you saved yourself")
    q.add_argument("--file", required=True)
    q.add_argument("--confirm", required=True, help="Type IMPORT after reviewing the file")
    _add_json_flag(q); q.set_defaults(fn=cmd_naukri)
    q = sp.add_parser("import-applications", help="Import your application history export")
    q.add_argument("--file", required=True)
    q.add_argument("--confirm", required=True, help="Type IMPORT after reviewing the file")
    q.add_argument("--dry-run", action="store_true")
    q.add_argument("--assume-applied", action="store_true",
                   help="Treat rows with no status or applied date as applied (applied-jobs export)")
    _add_json_flag(q); q.set_defaults(fn=cmd_naukri)
    q = sp.add_parser("jd", help="Import the full job description you saved")
    q.add_argument("--job-id", help="CareerPilot job id")
    q.add_argument("--job-ref", help="Naukri source job id")
    q.add_argument("--file", help="Text, HTML or PDF the candidate supplied")
    q.add_argument("--text", help="Or paste the description directly")
    q.add_argument("--url", help="Official posting URL, when the document names it")
    q.add_argument("--confirm", required=True, help="Type IMPORT after reviewing the text")
    _add_json_flag(q); q.set_defaults(fn=cmd_naukri)
    q = sp.add_parser("prepare", help="Prepare an Apply/Easy Apply package for manual submission")
    q.add_argument("job_id")
    q.add_argument("--resume", action="store_true", help="Also prepare the Resume Harness packet")
    _add_json_flag(q); q.set_defaults(fn=cmd_naukri)
    q = sp.add_parser("record", help="Record the outcome you completed on Naukri")
    q.add_argument("application_id")
    q.add_argument("--status", required=True, choices=STATUSES)
    q.add_argument("--evidence", help="Submission/confirmation evidence (required for APPLIED)")
    q.add_argument("--note")
    _add_json_flag(q); q.set_defaults(fn=cmd_naukri)

    p = sub.add_parser("linkedin", help="LinkedIn via Composio MCP (read-only, agent-assisted)")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("status", help="Composio MCP, OAuth, identity and capability states")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("backend-status",
                      help="Python backend link (Composio REST API, read-only)")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("backend-connect",
                      help="Verify the backend with the Composio API key")
    q.add_argument("--account-id", help="Connected account id; auto-detected when omitted")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("backend-test",
                      help="Read the profile through the backend (one real call)")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("record-connection",
                      help="Store the connection facts the agent verified")
    q.add_argument("--file", required=True)
    q.add_argument("--confirm", required=True, help="Type RECORD after reviewing the payload")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("record-catalog",
                      help="Store the real tool catalogue with read/write classifications")
    q.add_argument("--file", required=True)
    q.add_argument("--confirm", required=True, help="Type RECORD after reviewing the payload")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("record-live-test",
                      help="Store one successful, authorized read call")
    q.add_argument("--file", required=True)
    q.add_argument("--confirm", required=True, help="Type RECORD after reviewing the payload")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("import-post", help="Import a hiring post you supplied")
    q.add_argument("--file")
    q.add_argument("--text")
    q.add_argument("--url", help="Public post URL, when you have it")
    q.add_argument("--confirm", required=True, help="Type IMPORT after reviewing the post")
    q.add_argument("--apply", action="store_true",
                   help="Analyse and send the application now if every gate passes")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)
    q = sp.add_parser("import-job", help="Record a LinkedIn job you supplied")
    q.add_argument("--url")
    q.add_argument("--title", required=True)
    q.add_argument("--company", required=True)
    q.add_argument("--location")
    q.add_argument("--employment-type")
    q.add_argument("--description-file", help="Text/HTML you saved yourself")
    q.add_argument("--text", help="Or paste the description")
    _add_json_flag(q); q.set_defaults(fn=cmd_linkedin)

    p = sub.add_parser("resume", help="Resume Harness handoff")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("handoff"); q.add_argument("application_id"); q.set_defaults(fn=cmd_resume)
    q = sp.add_parser("attach"); q.add_argument("handoff_id"); q.add_argument("--ref", required=True); q.set_defaults(fn=cmd_resume)
    q = sp.add_parser("status"); q.set_defaults(fn=cmd_resume)
    q = sp.add_parser("packet"); q.add_argument("application_id"); q.set_defaults(fn=cmd_resume)
    q = sp.add_parser("prepare", help="Create company/job/application in Resume Harness")
    q.add_argument("application_id")
    q.add_argument("--person")
    q.add_argument("--company-slug")
    _add_json_flag(q); q.set_defaults(fn=cmd_resume)
    q = sp.add_parser("generate", help="Run truth, lint, build, ATS check and export")
    q.add_argument("application_id")
    q.add_argument("--paper", choices=["a4", "letter"], default="a4")
    q.add_argument("--pages", type=int, choices=[1, 2, 3], default=1)
    q.add_argument("--cover-letter", choices=["on", "off"], default="off")
    _add_json_flag(q); q.set_defaults(fn=cmd_resume)

    p = sub.add_parser("outreach", help="Recruiter outreach drafts")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("draft"); q.add_argument("application_id"); q.add_argument("kind")
    q.add_argument("--email"); q.add_argument("--name"); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("list"); q.add_argument("--application-id"); q.add_argument("--status"); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("show"); q.add_argument("draft_id"); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("edit"); q.add_argument("draft_id"); q.add_argument("--subject"); q.add_argument("--body")
    q.add_argument("--email"); q.add_argument("--name"); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("approve"); q.add_argument("draft_id"); q.add_argument("--approver"); q.add_argument("--confirm", required=True); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("export"); q.add_argument("draft_id"); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("sent"); q.add_argument("draft_id"); q.add_argument("--confirm", required=True); q.add_argument("--note"); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("reply"); q.add_argument("draft_id"); q.add_argument("summary"); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("providers"); _add_json_flag(q); q.set_defaults(fn=cmd_outreach)
    q = sp.add_parser("send", help="Send an approved draft through the selected provider")
    q.add_argument("draft_id")
    q.add_argument("--confirm", required=True)
    q.add_argument("--provider", choices=list(EMAIL_PROVIDERS), default=None)
    _add_json_flag(q)
    q.set_defaults(fn=cmd_outreach)

    p = sub.add_parser("apply", help="Email application workflow and automation policy")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("policy"); qs = q.add_subparsers(dest="policy_action", required=True)
    qq = qs.add_parser("show"); _add_json_flag(qq); qq.set_defaults(fn=cmd_apply)
    qq = qs.add_parser("set", help="Change the automation mode and its limits")
    qq.add_argument("--mode", choices=list(apply_workflow.MODES))
    qq.add_argument("--family", action="append", help="Allowed role family (repeatable)")
    qq.add_argument("--min-score", type=float)
    qq.add_argument("--daily-limit", type=int,
                    help="Applications per day; 0 removes the cap")
    qq.add_argument("--signature-name", help="Public name used to sign application emails")
    qq.add_argument("--allow-unpublished", action="store_true", default=None,
                    help="Allow routes without a published application email (not recommended)")
    qq.add_argument("--enable", action="store_true")
    qq.add_argument("--disable", action="store_true")
    qq.add_argument("--confirm", help="Required phrase for rule-based mode")
    _add_json_flag(qq)
    qq.set_defaults(fn=cmd_apply)
    q = sp.add_parser("check"); q.add_argument("job_id"); q.add_argument("--strict", action="store_true")
    _add_json_flag(q); q.set_defaults(fn=cmd_apply)
    q = sp.add_parser("prepare"); q.add_argument("job_id"); _add_json_flag(q); q.set_defaults(fn=cmd_apply)
    q = sp.add_parser("approve"); q.add_argument("application_id"); q.add_argument("--confirm", required=True)
    _add_json_flag(q); q.set_defaults(fn=cmd_apply)
    q = sp.add_parser("send"); q.add_argument("application_id"); q.add_argument("--confirm", required=True)
    q.add_argument("--provider", choices=list(EMAIL_PROVIDERS)); _add_json_flag(q)
    q.set_defaults(fn=cmd_apply)
    q = sp.add_parser("run", help="Rule-based queue run")
    q.add_argument("--confirm")
    q.add_argument("--dry-run", action="store_true",
                   help="Report what would be sent; never prepares or sends")
    _add_json_flag(q); q.set_defaults(fn=cmd_apply)
    q = sp.add_parser("ats", help="Fill and submit public ATS forms (Greenhouse/Lever/Ashby)")
    q.add_argument("--job", action="append", help="Job id (repeatable); default is the whole queue")
    q.add_argument("--limit", type=int, help="Attempt at most N forms")
    q.add_argument("--submit", action="store_true", default=None,
                   help="Click submit; without this the form is only filled")
    q.add_argument("--no-submit", action="store_true",
                   help="Fill only, even when apply.ats.submit is on")
    q.add_argument("--confirm", help="Required phrase SEND for a real submit")
    q.add_argument("--dry-run", action="store_true", help="Report candidates; open no browser")
    q.add_argument("--force", action="store_true", help="Ignore the 12h retry cooldown")
    q.add_argument("--headed", action="store_true",
                   help="Show the browser window instead of running hidden")
    q.add_argument("--handoff", type=int, default=None, metavar="SECONDS",
                   help="Leave the window open so you tick the human check; wait this long")
    _add_json_flag(q); q.set_defaults(fn=cmd_apply)
    q = sp.add_parser("ats-record", help="Record a confirmed ATS submission the bot did not recognise")
    q.add_argument("job_id")
    q.add_argument("--provider", default="greenhouse")
    q.add_argument("--confirmation", required=True)
    q.add_argument("--evidence", default="")
    q.add_argument("--screenshot")
    _add_json_flag(q); q.set_defaults(fn=cmd_apply)

    p = sub.add_parser("email-routes", help="Published application email extraction")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("scan"); q.add_argument("job_id", nargs="?"); q.add_argument("--all", action="store_true")
    _add_json_flag(q); q.set_defaults(fn=cmd_email_routes)
    q = sp.add_parser("show"); q.add_argument("job_id"); _add_json_flag(q); q.set_defaults(fn=cmd_email_routes)

    p = sub.add_parser("posts", help="Parse or record a candidate-supplied hiring post")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("parse", help="Read the facts a hiring post states")
    q.add_argument("--text"); q.add_argument("--file"); q.add_argument("--url")
    _add_json_flag(q); q.set_defaults(fn=cmd_posts)
    q = sp.add_parser("import", help="Store a hiring post as a job and record its apply route")
    q.add_argument("--text"); q.add_argument("--file"); q.add_argument("--url")
    _add_json_flag(q); q.set_defaults(fn=cmd_posts)

    p = sub.add_parser("notify", help="Optional notification channels")
    sp = p.add_subparsers(dest="channel", required=True)
    q = sp.add_parser("whatsapp"); ss = q.add_subparsers(dest="action", required=True)
    qq = ss.add_parser("status"); _add_json_flag(qq); qq.set_defaults(fn=cmd_notify)
    qq = ss.add_parser("send"); qq.add_argument("--kind", choices=["digest", "alert"], required=True)
    qq.add_argument("--param", action="append"); qq.add_argument("--confirm", required=True)
    _add_json_flag(qq); qq.set_defaults(fn=cmd_notify)

    q = sp.add_parser("whatsapp-web", help="Local WhatsApp Web session (your own number)")
    ss = q.add_subparsers(dest="action", required=True)
    qq = ss.add_parser("status"); _add_json_flag(qq); qq.set_defaults(fn=cmd_notify)
    qq = ss.add_parser("login", help="Open WhatsApp Web once so you can scan the QR")
    qq.add_argument("--timeout", type=float, default=240.0)
    qq.add_argument("--headless", action="store_true")
    _add_json_flag(qq); qq.set_defaults(fn=cmd_notify)
    qq = ss.add_parser("send", help="Send today's job summary as plain text")
    qq.add_argument("--text"); qq.add_argument("--confirm", required=True)
    _add_json_flag(qq); qq.set_defaults(fn=cmd_notify)

    p = sub.add_parser("gmail", help="Gmail OAuth connection, sending and reply sync")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("status"); _add_json_flag(q); q.set_defaults(fn=cmd_gmail)
    q = sp.add_parser("connect", help="Run the loopback OAuth consent flow")
    q.add_argument("--no-browser", action="store_true")
    q.add_argument("--timeout", type=float, default=180.0)
    _add_json_flag(q)
    q.set_defaults(fn=cmd_gmail)
    q = sp.add_parser("revoke"); _add_json_flag(q); q.set_defaults(fn=cmd_gmail)
    q = sp.add_parser("sync"); q.add_argument("--limit", type=int, default=25); _add_json_flag(q); q.set_defaults(fn=cmd_gmail)
    q = sp.add_parser("alerts", help="Ingest job-alert emails (read-only)"); q.add_argument("--limit", type=int, default=20)
    q.add_argument("--query"); q.add_argument("--dry-run", action="store_true")
    q.add_argument("--max-imports", type=int, default=25,
                   help="New jobs stored per message (default 25; duplicates never count)")
    _add_json_flag(q); q.set_defaults(fn=cmd_gmail)
    q = sp.add_parser("naukri-status", help="Apply Naukri application notifications (read-only)")
    q.add_argument("--limit", type=int, default=25)
    q.add_argument("--query")
    q.add_argument("--dry-run", action="store_true")
    _add_json_flag(q); q.set_defaults(fn=cmd_gmail)
    q = sp.add_parser("verify", help="Check read and send capability without sending")
    _add_json_flag(q); q.set_defaults(fn=cmd_gmail)

    p = sub.add_parser("connections", help="Per-platform connection status")
    p.add_argument("--no-probe", action="store_true", help="Skip the Resume Harness probe")
    _add_json_flag(p); p.set_defaults(fn=cmd_connections)

    p = sub.add_parser("interviews", help="Interview preparation")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("prep"); q.add_argument("application_id"); q.set_defaults(fn=cmd_interviews)
    q = sp.add_parser("evaluate"); q.add_argument("interview_id"); q.add_argument("--question", required=True); q.add_argument("--answer", required=True); q.set_defaults(fn=cmd_interviews)

    p = sub.add_parser("skills", help="Skill gap analysis")
    p.add_argument("--days", type=int, default=60)
    p.set_defaults(fn=cmd_skills)

    p = sub.add_parser("reports", help="Daily and monthly reports")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("daily"); q.add_argument("--date"); q.add_argument("--no-notify", action="store_true"); q.set_defaults(fn=cmd_reports)
    q = sp.add_parser("monthly"); q.set_defaults(fn=cmd_reports)
    q = sp.add_parser("overview"); q.set_defaults(fn=cmd_reports)

    p = sub.add_parser("preferences", help="Search preferences (locations, roles, modes, freshness)")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("show"); _add_json_flag(q); q.set_defaults(fn=cmd_preferences)
    q = sp.add_parser("edit"); q.add_argument("--file", required=True,
                                             help="JSON file with any of: locations, roles, work_modes, experience, freshness_days")
    _add_json_flag(q)
    q.set_defaults(fn=cmd_preferences)

    q = sp.add_parser("coverage", help="Role-family coverage; --apply merges the India-wide defaults")
    q.add_argument("--apply", action="store_true")
    _add_json_flag(q)
    q.set_defaults(fn=cmd_preferences)

    p = sub.add_parser("contact", help="Private application contact details (never printed)")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("show", help="Show which fields are known, never the values")
    _add_json_flag(q); q.set_defaults(fn=cmd_contact)
    q = sp.add_parser("init", help="Build the private contact file from records already held here")
    q.add_argument("--file", help="Optional JSON file with any contact fields to override")
    _add_json_flag(q); q.set_defaults(fn=cmd_contact)

    p = sub.add_parser("profile", help="Candidate projection status")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("status"); q.add_argument("--refresh", action="store_true"); q.set_defaults(fn=cmd_profile)
    q = sp.add_parser("init-manual"); q.add_argument("--force", action="store_true"); q.set_defaults(fn=cmd_profile)

    p = sub.add_parser("backup", help="Backup, restore, export, delete")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("create"); q.add_argument("--label"); q.set_defaults(fn=cmd_backup)
    q = sp.add_parser("restore"); q.add_argument("path"); q.add_argument("--confirm", required=True); q.set_defaults(fn=cmd_backup)
    q = sp.add_parser("export"); q.set_defaults(fn=cmd_backup)
    q = sp.add_parser("delete"); q.add_argument("--confirm", required=True); q.set_defaults(fn=cmd_backup)

    p = sub.add_parser("scheduler", help="Daily automation")
    sp = p.add_subparsers(dest="action", required=True)
    q = sp.add_parser("status"); q.set_defaults(fn=cmd_scheduler)
    q = sp.add_parser("run"); q.add_argument("--dry-run", action="store_true"); q.add_argument("--limit", type=int)
    q.add_argument("--respect-interval", action="store_true",
                   help="Skip when the last successful run is still within scheduler.min_interval_hours")
    q.set_defaults(fn=cmd_scheduler)
    q = sp.add_parser("install"); q.set_defaults(fn=cmd_scheduler)
    q = sp.add_parser("enable"); q.add_argument("--confirm", required=True); q.set_defaults(fn=cmd_scheduler)
    q = sp.add_parser("disable"); q.add_argument("--confirm", required=True); q.set_defaults(fn=cmd_scheduler)

    p = sub.add_parser("dashboard", help="Run the local dashboard")
    p.add_argument("--reload", action="store_true")
    p.set_defaults(fn=cmd_dashboard)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = getattr(args, "json", False)
    try:
        return args.fn(args)
    except CLIError as exc:
        if as_json:
            emit({"error": str(exc), "code": exc.code}, True)
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return exc.code
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except GmailError as exc:
        code = EXIT_BLOCKED if isinstance(exc, gmail_auth.GmailNotConfigured) else EXIT_ERROR
        if as_json:
            emit({"error": str(exc), "code": code}, True)
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return code
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
