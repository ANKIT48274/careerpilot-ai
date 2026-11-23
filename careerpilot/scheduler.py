"""Daily automation: locked run, retries, health, systemd user timer helpers."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .companies import research_for_jobs
from .db import Database, now_iso
from .notify import create_notification, desktop_notify
from .recruiters import discover_for_job
from .reports import daily_digest
from .scan import analyze_jobs, scan_jobs
from .store import get_preference, set_preference

TZ = ZoneInfo("Asia/Kolkata")


def _lock_path(settings) -> Path:
    return Path(settings.data_dir) / "scratch" / "daily.lock"


def _acquire_lock(settings, max_minutes: int) -> tuple[bool, str]:
    path = _lock_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            data = json.loads(path.read_text())
            started = datetime.fromisoformat(data.get("started"))
            age_min = (datetime.now(tz=started.tzinfo) - started).total_seconds() / 60
            if age_min < max_minutes:
                return False, f"another run started {age_min:.1f} minutes ago (pid {data.get('pid')})"
        except (ValueError, json.JSONDecodeError, TypeError):
            pass
        path.unlink(missing_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"pid": os.getpid(), "started": now_iso()}, fh)
        return True, "lock acquired"
    except FileExistsError:
        return False, "lock exists"


def _release_lock(settings) -> None:
    _lock_path(settings).unlink(missing_ok=True)


def _ingest_alerts(db: Database, settings) -> dict[str, Any]:
    """Read portal alert mail (Naukri, LinkedIn, Indeed...) when Gmail is connected."""
    from .gmail import auth as gmail_auth
    from .gmail.alerts import sync_alerts

    try:
        state = gmail_auth.status(settings, db)
    except Exception as exc:  # noqa: BLE001
        return {"status": "skipped", "reason": str(exc)[:200]}
    if not state.get("connected"):
        return {"status": "skipped", "reason": "Gmail is not connected"}
    try:
        result = sync_alerts(db, settings,
                             limit=int(settings.get("gmail.alert_limit", 20)))
    except Exception as exc:  # noqa: BLE001 - mail trouble must not kill the run
        return {"status": "error", "reason": str(exc)[:300]}
    return {
        "status": "ok",
        "messages": result.get("messages", 0),
        "new_messages": result.get("new_messages", 0),
        "imported": len(result.get("imported") or []),
        "parsed_jobs": len(result.get("parsed_jobs") or []),
    }


def _scan_email_routes(db: Database) -> dict[str, Any]:
    """Record published application addresses before the queue evaluates them."""
    from .email_routes import scan_job

    rows = db.query(
        "SELECT j.id FROM job j WHERE j.ignored = 0 "
        "AND j.description IS NOT NULL AND length(j.description) > 0 "
        "AND NOT EXISTS (SELECT 1 FROM recruiter_contact rc WHERE rc.job_id = j.id)"
    )
    scanned = 0
    routes = 0
    for row in rows:
        try:
            outcome = scan_job(db, row["id"])
        except Exception:  # noqa: BLE001 - one bad row must not stop the scan
            continue
        scanned += 1
        routes += sum(1 for r in (outcome.get("routes") or [])
                      if r.get("is_application_route"))
    return {"status": "ok", "scanned": scanned, "routes": routes}


def _run_auto_apply(db: Database, settings) -> dict[str, Any]:
    """Run the rule-based queue inside the daily job, never outside a policy.

    This is the only place that sends without a human typing ``SEND`` in that
    moment. It is therefore gated three times: the settings switch, an enabled
    ``rule_based`` policy, and every strict per-job gate inside ``queue``.
    """
    from .apply import get_policy, queue

    if not bool(settings.get("scheduler.auto_apply", False)):
        return {"status": "skipped", "reason": "scheduler.auto_apply is off"}
    policy = get_policy(db)
    if policy.get("mode") != "rule_based" or not policy.get("enabled"):
        return {"status": "skipped", "reason": "no enabled rule_based apply policy"}
    try:
        outcome = queue(db, settings, confirm="SEND")
    except Exception as exc:  # noqa: BLE001 - a send failure must not kill the run
        db.audit("scheduler.auto_apply", "scheduler", "daily", {"error": str(exc)[:300]})
        return {"status": "error", "reason": str(exc)[:300]}

    sent = outcome.get("sent", [])
    blocked = outcome.get("blocked", [])
    if sent:
        create_notification(
            db, "application",
            f"Auto-apply sent {len(sent)} application(s)",
            ", ".join(item["job_id"] for item in sent)[:300], link="/applications")
    db.audit("scheduler.auto_apply", "scheduler", "daily",
             {"sent": len(sent), "blocked": len(blocked)})
    return {"status": "ok", "sent": len(sent), "blocked": len(blocked),
            "applications": sent}


def _run_ats_apply(db: Database, settings) -> dict[str, Any]:
    """Submit public ATS forms during the daily job, under the same gates.

    Only Greenhouse/Lever/Ashby forms are handled; a captcha or an unknown
    question stops that job and it is reported back to the candidate instead.
    """
    from . import ats
    from .apply import get_policy

    config = ats.ats_config(settings)
    if not config["enabled"]:
        return {"status": "skipped", "reason": "apply.ats.enabled is off"}
    policy = get_policy(db)
    if policy.get("mode") != "rule_based" or not policy.get("enabled"):
        return {"status": "skipped", "reason": "no enabled rule_based apply policy"}
    if not config["submit"]:
        return {"status": "skipped", "reason": "apply.ats.submit is off (fill only)"}
    try:
        outcome = ats.run(db, settings, submit=True, confirm="SEND",
                          limit=config["daily_limit"])
    except Exception as exc:  # noqa: BLE001 - one bad form must not kill the run
        db.audit("scheduler.ats_apply", "scheduler", "daily", {"error": str(exc)[:300]})
        return {"status": "error", "reason": str(exc)[:300]}
    submitted = outcome.get("submitted", 0)
    if submitted:
        create_notification(db, "application",
                            f"ATS forms submitted: {submitted}",
                            f"{outcome.get('attempted', 0)} form(s) opened, "
                            f"{submitted} submitted", link="/applications")
    db.audit("scheduler.ats_apply", "scheduler", "daily",
             {"attempted": outcome.get("attempted", 0), "submitted": submitted,
              "blocked": outcome.get("blocked", 0)})
    return {"status": "ok", "attempted": outcome.get("attempted", 0),
            "submitted": submitted, "blocked": outcome.get("blocked", 0)}


def _notify_whatsapp_web(db: Database, settings) -> dict[str, Any]:
    """Send the daily summary to the candidate's own WhatsApp number."""
    from . import whatsapp_web

    if not bool(settings.get("notifications.whatsapp_web", False)):
        return {"status": "skipped", "reason": "notifications.whatsapp_web is off"}
    if not whatsapp_web.configured_number():
        return {"status": "skipped",
                "reason": f"{whatsapp_web.NUMBER_FLAG} is not set"}
    try:
        text = whatsapp_web.digest_text(db, settings)
        outcome = whatsapp_web.send_text(text)
    except Exception as exc:  # noqa: BLE001 - a notifier must not kill the run
        db.audit("scheduler.whatsapp_web", "scheduler", "daily",
                 {"error": str(exc)[:300]})
        return {"status": "error", "reason": str(exc)[:300]}
    db.audit("scheduler.whatsapp_web", "scheduler", "daily",
             {"chars": outcome.get("chars", 0), "parts": outcome.get("parts", 1)})
    return {"status": "ok", "chars": outcome.get("chars", 0),
            "parts": outcome.get("parts", 1)}


def run_daily(db: Database, settings, *, dry_run: bool = False, scan_limit: int | None = None) -> dict[str, Any]:
    started = now_iso()
    tz_now = datetime.now(TZ)
    max_minutes = int(settings.get("scheduler.max_run_minutes", 30))
    if not dry_run:
        acquired, message = _acquire_lock(settings, max_minutes)
        if not acquired:
            return {"status": "skipped", "reason": message, "started_at": started}

    result: dict[str, Any] = {"status": "ok", "started_at": started, "dry_run": dry_run}
    try:
        scan = scan_jobs(db, settings, limit_per_source=scan_limit, dry_run=dry_run)
        result["scan"] = scan
        if dry_run:
            result["status"] = "dry_run"
            return result

        # Alert mail from the portals that have no candidate API.
        result["alerts"] = _ingest_alerts(db, settings)

        analysis = analyze_jobs(db, settings, limit=200)
        result["analysis"] = analysis

        # Published application addresses must be on record before the queue runs.
        result["email_routes"] = _scan_email_routes(db)

        # Applications with a published employer email, only when the policy is
        # an enabled rule_based policy and every strict gate passes.
        result["auto_apply"] = _run_auto_apply(db, settings)

        # Public ATS forms (Greenhouse/Lever/Ashby), same policy gates.
        result["ats_apply"] = _run_ats_apply(db, settings)

        # Research a bounded number of companies from the newest high-value jobs.
        recent = db.query(
            "SELECT id FROM job WHERE discovered_at >= ? ORDER BY discovered_at DESC LIMIT 10",
            (started,),
        )
        research = research_for_jobs(db, settings, job_ids=[r["id"] for r in recent], limit_companies=3)
        result["company_research"] = research

        # Public recruiter lookup for the top matches only (bounded, respectful).
        top = db.query(
            "SELECT job_id FROM job_match WHERE score >= ? ORDER BY score DESC LIMIT 5",
            (float(settings.get("matching.recommendation_thresholds.consider", 55)),),
        )
        recruiter_results = []
        for row in top:
            try:
                recruiter_results.append(discover_for_job(db, settings, row["job_id"]))
            except Exception as exc:  # noqa: BLE001
                recruiter_results.append({"job_id": row["job_id"], "status": "error", "error": str(exc)})
        result["recruiters"] = recruiter_results

        digest = daily_digest(db, settings, report_date=tz_now.date().isoformat())
        result["digest"] = {"path": digest["path"], "stats": digest["summary"]["stats"]}

        result["whatsapp_web"] = _notify_whatsapp_web(db, settings)

        duration_ms = int((datetime.now(TZ) - tz_now).total_seconds() * 1000)
        db.execute(
            "UPDATE scheduler_state SET last_run_at = ?, last_success_at = ?, last_error = NULL, "
            "last_duration_ms = ?, updated_at = ? WHERE id = 1",
            (started, now_iso(), duration_ms, now_iso()),
        )
        result["duration_ms"] = duration_ms
        create_notification(db, "scan", "Daily automation completed",
                            f"{scan['new']} new job(s), {analysis['analyzed']} analysed.", link="/reports")
        desktop_notify("CareerPilot daily run completed", f"{scan['new']} new jobs")
        db.audit("scheduler.run", "scheduler", "daily", {"new": scan["new"], "analyzed": analysis["analyzed"]})
        return result
    except Exception as exc:  # noqa: BLE001 - record failure so it is visible
        db.execute(
            "UPDATE scheduler_state SET last_run_at = ?, last_error = ?, updated_at = ? WHERE id = 1",
            (started, str(exc)[:500], now_iso()),
        )
        create_notification(db, "error", "Daily automation failed", str(exc)[:300], link="/automation")
        db.audit("scheduler.failed", "scheduler", "daily", {"error": str(exc)[:500]})
        result.update(status="error", error=str(exc)[:500])
        return result
    finally:
        if not dry_run:
            _release_lock(settings)


def next_run(settings) -> str:
    time_text = str(settings.get("scheduler.time", "08:30"))
    try:
        hour, minute = (int(x) for x in time_text.split(":", 1))
    except ValueError:
        hour, minute = 8, 30
    now = datetime.now(TZ)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target.isoformat(timespec="minutes")


def status(db: Database, settings) -> dict[str, Any]:
    row = db.one("SELECT * FROM scheduler_state WHERE id = 1")
    state = dict(row) if row else {}
    units = _unit_paths()
    last_success = state.get("last_success_at")
    missed = 0
    if last_success:
        try:
            last_day = datetime.fromisoformat(last_success).date()
            missed = max(0, (datetime.now(TZ).date() - last_day).days - 1)
        except ValueError:
            missed = 0
    timer_active = False
    if units["timer"].exists():
        try:
            proc = subprocess.run(["systemctl", "--user", "is-active", "careerpilot-daily.timer"],
                                  capture_output=True, text=True, timeout=5, check=False)
            timer_active = proc.stdout.strip() == "active"
        except (OSError, subprocess.TimeoutExpired):
            timer_active = False
    return {
        "enabled": bool(state.get("enabled")),
        "configured_time": settings.get("scheduler.time", "08:30"),
        "timezone": settings.get("scheduler.timezone", "Asia/Kolkata"),
        "next_run": next_run(settings),
        "last_run_at": state.get("last_run_at"),
        "last_success_at": last_success,
        "last_error": state.get("last_error"),
        "missed_runs": missed,
        "systemd_unit_installed": units["service"].exists() and units["timer"].exists(),
        "systemd_timer_active": timer_active,
        "lock_present": _lock_path(settings).exists(),
    }


def _unit_paths() -> dict[str, Path]:
    base = Path.home() / ".config" / "systemd" / "user"
    return {"service": base / "careerpilot-daily.service", "timer": base / "careerpilot-daily.timer"}


def render_units(project_root: Path, settings) -> dict[str, str]:
    python = shutil.which("python3") or "/usr/bin/python3"
    time_text = str(settings.get("scheduler.time", "08:30"))
    hour, minute = time_text.split(":") if ":" in time_text else ("8", "30")
    service = f"""[Unit]
Description=CareerPilot AI daily job discovery
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory={project_root}
ExecStart={python} {project_root / 'scripts' / 'careerpilot'} scheduler run
Environment=CAREERPILOT_DATA_DIR={settings.data_dir}
TimeoutStartSec={int(settings.get('scheduler.max_run_minutes', 30)) * 60}
"""
    timer = f"""[Unit]
Description=Run CareerPilot AI daily at {time_text} Asia/Kolkata

[Timer]
OnCalendar=*-*-* {int(hour):02d}:{int(minute):02d}:00
Persistent=true
Unit=careerpilot-daily.service

[Install]
WantedBy=timers.target
"""
    return {"service": service, "timer": timer}


def install_units(project_root: Path, settings) -> dict[str, str]:
    units = render_units(project_root, settings)
    paths = _unit_paths()
    paths["service"].parent.mkdir(parents=True, exist_ok=True)
    paths["service"].write_text(units["service"], encoding="utf-8")
    paths["timer"].write_text(units["timer"], encoding="utf-8")
    return {"service": str(paths["service"]), "timer": str(paths["timer"])}


def enable(project_root: Path, settings, db: Database, *, confirm: str) -> dict[str, Any]:
    if confirm != "ENABLE SCHEDULER":
        raise ValueError("Scheduler activation requires confirm='ENABLE SCHEDULER' after a successful dry run.")
    paths = install_units(project_root, settings)
    outputs = []
    for command in (["systemctl", "--user", "daemon-reload"],
                    ["systemctl", "--user", "enable", "--now", "careerpilot-daily.timer"]):
        proc = subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)
        outputs.append({"command": " ".join(command), "code": proc.returncode,
                        "out": (proc.stdout or proc.stderr).strip()[:300]})
        if proc.returncode != 0:
            return {"enabled": False, "units": paths, "outputs": outputs,
                    "error": "systemctl failed; the timer was not activated."}
    db.execute("UPDATE scheduler_state SET enabled = 1, updated_at = ? WHERE id = 1", (now_iso(),))
    set_preference(db, "scheduler", {**get_preference(db, "scheduler"), "enabled": True})
    db.audit("scheduler.enabled", "scheduler", "daily", {"units": paths})
    return {"enabled": True, "units": paths, "outputs": outputs}


def disable(db: Database, settings, *, confirm: str) -> dict[str, Any]:
    if confirm != "DISABLE SCHEDULER":
        raise ValueError("Scheduler deactivation requires confirm='DISABLE SCHEDULER'.")
    proc = subprocess.run(["systemctl", "--user", "disable", "--now", "careerpilot-daily.timer"],
                          capture_output=True, text=True, timeout=15, check=False)
    db.execute("UPDATE scheduler_state SET enabled = 0, updated_at = ? WHERE id = 1", (now_iso(),))
    set_preference(db, "scheduler", {**get_preference(db, "scheduler"), "enabled": False})
    db.audit("scheduler.disabled", "scheduler", "daily", {})
    return {"enabled": False, "code": proc.returncode, "output": (proc.stdout or proc.stderr).strip()[:300]}
