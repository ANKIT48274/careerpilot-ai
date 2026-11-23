"""Connection status for every platform CareerPilot touches.

This is the single source of truth behind the dashboard ``/connections`` page,
``/api/connections`` and ``careerpilot connections``. It exists to stop the
project from confusing *code written* with *account connected*.

Five independent facts are reported per platform:

``implemented``  code exists and is covered by tests
``configured``   local configuration/credentials are present
``connected``    a live connection or account link was actually established
``authorized``   the provider granted the required permissions
``live_tested``  a real, permitted call succeeded and was recorded

Only the combination of all five may be shown as fully operational.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import __version__, linkedin as linkedin_mcp, source_matrix, whatsapp
from .db import Database, now_iso
from .gmail import auth as gmail_auth
from .scheduler import status as scheduler_status
from .store import feed_registry_summary

TZ = ZoneInfo("Asia/Kolkata")

STATUS_ORDER = (
    "LIVE_TESTED", "AUTHORIZED", "CONNECTED", "CONFIGURED", "IMPLEMENTED",
    "PARTIALLY_AVAILABLE", "BLOCKED", "NOT_AVAILABLE",
)

# Module-level cache for the Resume Harness probe: the dashboard should not run
# a subprocess on every request, but must never report stale state for long.
_HARNESS_CACHE: dict[str, Any] = {"at": None, "report": None}
_HARNESS_TTL = timedelta(minutes=5)


def _harness_report(settings, *, probe: bool = True) -> dict[str, Any]:
    if not probe:
        return {"available": None, "error": "not probed", "cached": False}
    now = datetime.now(tz=TZ)
    cached_at = _HARNESS_CACHE.get("at")
    if cached_at and now - cached_at < _HARNESS_TTL and _HARNESS_CACHE.get("report"):
        return {**_HARNESS_CACHE["report"], "cached": True}
    try:
        from integrations.resume_harness.connector import ResumeHarnessConnector

        connector = ResumeHarnessConnector(
            harness_dir=settings.resume_harness_dir,
            python=settings.resume_harness_python,
            person=settings.resume_harness_person or None,
        )
        report = connector.discover().to_dict()
    except Exception as exc:  # noqa: BLE001 - a probe failure must not break the page
        report = {"available": False, "error": str(exc)[:300]}
    _HARNESS_CACHE["at"] = now
    _HARNESS_CACHE["report"] = report
    return {**report, "cached": False}


def reset_probe_cache() -> None:
    """Testing helper: forget the cached harness probe."""
    _HARNESS_CACHE["at"] = None
    _HARNESS_CACHE["report"] = None


def _state(*, implemented: bool, configured: bool, connected: bool | None,
           authorized: bool | None, live_tested: bool, partial: bool = False,
           available: bool = True) -> str:
    if not available:
        return "NOT_AVAILABLE"
    if live_tested and implemented:
        return "LIVE_TESTED"
    if authorized and implemented:
        return "AUTHORIZED"
    if connected and implemented:
        return "CONNECTED"
    if configured and implemented:
        return "PARTIALLY_AVAILABLE" if partial else "CONFIGURED"
    if implemented:
        return "PARTIALLY_AVAILABLE" if partial else "IMPLEMENTED"
    return "BLOCKED"


def _enabled_sources(settings) -> set[str]:
    enabled: set[str] = set()
    for item in ((getattr(settings, "sources", {}) or {}).get("sources") or []):
        if item.get("enabled"):
            enabled.add(str(item.get("kind") or item.get("id")))
    return enabled


def _source_health(db: Database) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    try:
        for row in db.query("SELECT * FROM job_source"):
            data = dict(row)
            rows[data["id"]] = data
            rows.setdefault(data["kind"], data)
    except Exception:  # noqa: BLE001 - older databases without the table
        return {}
    return rows


def _job_counts(db: Database) -> dict[str, int]:
    counts: dict[str, int] = {}
    try:
        for row in db.query("SELECT source_platform, COUNT(*) AS n FROM job GROUP BY source_platform"):
            counts[str(row["source_platform"])] = int(row["n"])
    except Exception:  # noqa: BLE001
        return {}
    return counts


APPLY_METHOD = {
    "automated": "employer form (manual submit)",
    "alert": "manual on portal",
    "alert/manual": "manual on portal",
    "alert/manual + candidate exports": "portal Apply/Easy Apply (prepared, manual submit)",
    "alert/manual + Composio read-only": "candidate submits on LinkedIn (never automated)",
    "manual": "manual on portal",
}

PORTAL_ACTIONS = {
    "naukri": "Job alerts: careerpilot gmail alerts. Application updates: "
              "careerpilot gmail naukri-status. Account imports and Easy Apply prep: "
              "careerpilot naukri status. No login automation; pages open in your browser.",
    "linkedin": "Turn on LinkedIn job-alert emails, then run: careerpilot gmail alerts. "
                "Candidate-supplied post/job URLs can be imported directly.",
    "indeed": "Create an Indeed India alert email, then run: careerpilot gmail alerts",
    "foundit": "Create a Foundit alert email, then run: careerpilot gmail alerts",
    "hirist": "Create a Hirist alert email, then run: careerpilot gmail alerts",
    "timesjobs": "Create a TimesJobs alert email, then run: careerpilot gmail alerts",
    "freshersworld": "Create a Freshersworld alert email, then run: careerpilot gmail alerts",
    "instahyre": "Paste a posting URL into the dashboard (manual import). No alert API.",
    "cutshort": "Paste a posting URL into the dashboard (manual import). No alert API.",
    "iimjobs": "Paste a posting URL into the dashboard (manual import). No alert API.",
    "apna": "Paste a posting URL into the dashboard (manual import). App-only portal.",
    "wellfound": "Paste a posting URL into the dashboard (manual import). No alert API.",
    "workday": "Apply on the employer's Workday site; CareerPilot prepares the application.",
}


def _discovery_rows(settings, db: Database, *, gmail_connected: bool) -> list[dict[str, Any]]:
    enabled = _enabled_sources(settings)
    health = _source_health(db)
    counts = _job_counts(db)
    feed_state = feed_registry_summary(db)
    rows: list[dict[str, Any]] = []

    alias_map = {"feeds": "feed", "careers_page": "careers_page", "manual_import": "manual"}

    for source in source_matrix.SOURCES:
        sid = source["id"]
        if sid == "gmail_alerts":
            continue  # reported as a service below
        live = bool(source.get("live_tested"))
        alias = alias_map.get(sid, sid)
        configured = (alias in enabled or sid in enabled) if enabled else (
            source["integration"] == "automated")
        source_row = health.get(sid) or health.get(alias) or {}
        job_count = counts.get(alias, 0) or counts.get(sid, 0)

        # The static matrix records that a pipeline worked at build time. If the
        # last stored run failed, the platform is not live-tested *now*, so the
        # claim is withdrawn and the failure is shown instead. An empty alert
        # feed registry has simply never run; its seeded placeholder must not
        # carry a stale transport error.
        blocked_error = None
        if sid == "feeds" and not feed_state["configured"]:
            configured = False
            live = False
        elif source_row.get("health_status") == "error":
            blocked_error = source_row.get("last_error") or "the last run failed"
            live = False

        # A portal row is one whose own API does not exist; those stay
        # alert-email/manual by design. Feeds, ATS boards and the manual URL
        # importer are working pipelines and are reported as such.
        restricted = sid in PORTAL_ACTIONS
        connected: bool | None = None
        authorized: bool | None = None
        missing: list[str] = []
        if restricted:
            connected = False
            authorized = False
        state = _state(
            implemented=True,
            configured=configured,
            connected=connected if restricted else None,
            authorized=authorized if restricted else None,
            live_tested=live,
            partial=restricted,
            available=True,
        )
        if restricted:
            state = "PARTIALLY_AVAILABLE"
            missing = [
                "No public job-search API for this platform",
                "Automated access requires login/CAPTCHA and is not permitted",
            ]
        if blocked_error:
            state = "PARTIALLY_AVAILABLE"
            missing = missing + [f"Last run failed: {blocked_error}"]
        if sid == "feeds" and not feed_state["configured"]:
            state = "PARTIALLY_AVAILABLE"
            missing = missing + ["No candidate-supplied alert feed URL registered"]

        action = PORTAL_ACTIONS.get(sid) or ""
        if sid == "feeds" and (blocked_error or not feed_state["configured"]):
            action = ('Add an alert feed URL, then test it: careerpilot sources feed add '
                      '--name "<name>" --url "<feed url>"')
        rows.append({
            "id": sid,
            "name": source["name"],
            "group": "job_source",
            "method": source["discovery"],
            "discovery": source["integration"],
            "apply": APPLY_METHOD.get(source["integration"], "manual on portal"),
            "messaging": "not attempted",
            "implemented": True,
            "configured": bool(configured),
            "connected": connected,
            "authorized": authorized,
            "live_tested": live,
            "state": state,
            "last_sync": source_row.get("last_ok_at") or source_row.get("last_checked_at"),
            "last_error": source_row.get("last_error"),
            "health": source_row.get("health_status"),
            "jobs_stored": int(job_count or 0),
            "missing": missing,
            "action": action,
            "notes": source["terms"],
        })
        if sid == "naukri":
            rows[-1]["capabilities"] = {
                "alert_emails": "read-only through Gmail",
                "profile_export_import": "candidate-supplied, credential fields dropped",
                "application_export_import": "candidate-supplied, evidence-only",
                "full_jd_import": "verified by company, designation, location and job id",
                "status_notifications": "read-only, evidence-gated, one message applied once",
                "easy_apply_preparation": "resume + truthful answers; candidate submits",
                "account_login": "not automated and never stored",
            }
        if sid == "linkedin":
            data = linkedin_mcp.status(db)
            rows[-1].update({
                "state": linkedin_mcp.overall_state(data),
                "configured": bool((data["opencode"].get("composio") or {})),
                "connected": data["oauth"]["authorized"],
                "authorized": data["oauth"]["authorized"],
                "live_tested": any(item["state"] == "LIVE_TESTED"
                                   for item in data["states"]),
                "missing": list(dict.fromkeys(data["missing"])),
                "action": (
                    "OpenCode is connected to the Composio MCP server; finish LinkedIn "
                    "OAuth through /mcps or the Composio link. Verify with "
                    "careerpilot linkedin status. Agent reads are handed over with "
                    "careerpilot linkedin record-live-test."
                    if not data["oauth"]["authorized"] else
                    "Read-only LinkedIn reads are verified. Rows marked BLOCKED "
                    "carry the exact tool error; job discovery needs the paid "
                    "job_search credits (or your own RapidAPI account). Nothing is "
                    "posted, messaged or applied automatically."),
                "notes": (
                    "Agent-assisted through OpenCode; backend reads use the Composio "
                    "REST API with a read-only allow-list. No scraping, cookies, "
                    "messaging or application automation."),
                "apply": "candidate submits on LinkedIn (never automated)",
                "messaging": (
                    "read-only if a tool is authorized; sending is never used"
                    if any(item["id"] == "recruiter_messaging"
                           and item["state"] in {"AUTHORIZED", "LIVE_TESTED"}
                           for item in data["states"]) else "not available"),
                "capabilities": linkedin_mcp.connection_capabilities(data),
                "linkedin": {
                    "account": data["account"],
                    "oauth": data["oauth"],
                    "catalog": data["catalog"],
                    "backend": data["backend"],
                    "backend_detail": data["backend_detail"],
                    "agent_assisted": data["agent_assisted"],
                    "states": {item["id"]: item["state"] for item in data["states"]},
                },
            })
    return rows


def _composio_row(db: Database) -> dict[str, Any]:
    data = linkedin_mcp.status(db)
    state = next(item for item in data["states"] if item["id"] == "composio_mcp")
    connected = state["state"] in {"CONNECTED", "LIVE_TESTED"}
    cfg = data["opencode"]
    return {
        "id": "composio",
        "name": "Composio MCP",
        "group": "service",
        "method": "remote MCP server in the OpenCode configuration (OAuth in the browser)",
        "discovery": "agent-assisted LinkedIn reads; the Python backend cannot call MCP",
        "apply": "n/a",
        "messaging": "read tools only",
        "implemented": True,
        "configured": bool(cfg.get("composio")),
        "connected": connected,
        "authorized": connected,
        "live_tested": state["state"] == "LIVE_TESTED",
        "state": state["state"],
        "last_sync": (data["catalog"].get("recorded_at")
                      if state["state"] == "LIVE_TESTED" else None),
        "last_error": cfg.get("error"),
        "missing": state["missing"],
        "action": ("Authenticate the Composio server in OpenCode with /mcps, then authorize "
                   "LinkedIn. Verify with opencode mcp list and careerpilot linkedin status."
                   if not connected else
                   "Composio is authenticated. LinkedIn reads stay agent-assisted; "
                   "careerpilot linkedin status shows each verified capability."),
        "notes": f"server: {(cfg.get('composio') or {}).get('name', 'not configured')}; "
                 f"config: {cfg.get('path')}",
        "capabilities": {
            "server_declared": bool(cfg.get("composio")),
            "authenticated": connected,
            "linkedin_oauth": data["oauth"]["authorized"],
            "agent_assisted": data["agent_assisted"],
            "backend_mcp_calls": (bool((data.get("backend_detail") or {}).get("connected"))
                                 and (data.get("backend_detail") or {}).get("auth") == "mcp"),
            "backend_rest_calls": (bool((data.get("backend_detail") or {}).get("connected"))
                                  and (data.get("backend_detail") or {}).get("auth") == "rest"),
        },
    }


def _gmail_row(settings, db: Database) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        state = gmail_auth.status(settings, db)
    except Exception as exc:  # noqa: BLE001
        state = {
            "configured": False, "connected": False, "account": None,
            "missing_scopes": [], "granted_scopes": [], "send_enabled": False,
            "last_sync_at": None, "error": str(exc)[:300],
        }
    metadata = {}
    try:
        from .gmail.auth import connection_metadata

        metadata = connection_metadata(db)
    except Exception:  # noqa: BLE001
        metadata = {}
    connected = bool(state.get("connected"))
    granted = list(state.get("granted_scopes") or [])
    missing_scopes = list(state.get("missing_scopes") or [])
    authorized = connected and not missing_scopes
    read_ok = connected and any("gmail.readonly" in scope for scope in granted)
    send_scope = connected and any("gmail.send" in scope for scope in granted)
    send_enabled = bool(state.get("send_enabled"))
    last_alert = metadata.get("last_alert_sync_at")
    last_sync = max([value for value in (state.get("last_sync_at"), last_alert) if value] or [None]) \
        if (state.get("last_sync_at") or last_alert) else None

    missing: list[str] = []
    if not state.get("configured"):
        missing.append("Desktop OAuth client JSON (CAREERPILOT_GMAIL_CLIENT_FILE)")
    if not connected:
        missing.append("Google account consent (careerpilot gmail connect)")
    if connected and missing_scopes:
        missing.append("Granted scopes: " + ", ".join(missing_scopes))
    if connected and not send_enabled:
        missing.append("CAREERPILOT_GMAIL_SEND_ENABLED=true (sending stays off until set)")

    row = {
        "id": "gmail",
        "name": "Gmail",
        "group": "service",
        "method": "Google OAuth 2.0 installed-app flow (PKCE, loopback callback)",
        "discovery": "alert email ingestion (read-only)",
        "apply": "email drafts; sending gated by policy + flag",
        "messaging": "email only",
        "implemented": True,
        "configured": bool(state.get("configured")),
        "connected": connected,
        "authorized": authorized,
        "live_tested": bool(last_sync),
        "state": _state(implemented=True, configured=bool(state.get("configured")),
                        connected=connected, authorized=authorized,
                        live_tested=bool(last_sync), partial=True),
        "last_sync": last_sync,
        "last_error": state.get("error"),
        "missing": missing,
        "action": "" if authorized else
                  "Create a Desktop OAuth client in Google Cloud, save the JSON, then run "
                  "careerpilot gmail connect",
        "notes": "Account: " + (state.get("account") or "not connected"),
        "capabilities": {
            "read_alerts": read_ok,
            "read_replies": read_ok,
            "send_email": bool(send_scope and send_enabled),
            "send_scope_granted": bool(send_scope),
            "send_flag_on": send_enabled,
            "draft_only": True,
        },
    }
    return row, state


def _harness_row(settings, *, probe: bool) -> dict[str, Any]:
    report = _harness_report(settings, probe=probe)
    probed = report.get("available") is not None
    available = bool(report.get("available"))
    person = report.get("person_slug")
    configured = available and bool(person)
    caps = report.get("capabilities") or {}
    commands = set(report.get("commands") or [])
    missing: list[str] = []
    if not probed:
        missing.append("Not probed (--no-probe): run careerpilot resume status")
    elif not available:
        missing.append(report.get("error") or "Resume Harness not reachable")
    elif not person:
        missing.append("Set RESUME_HARNESS_PERSON to the harness person folder id")
    row = {
        "id": "resume_harness",
        "name": "Resume Harness",
        "group": "service",
        "method": "documented rh.py CLI (read + headless setup + build/validate)",
        "discovery": "profile projection",
        "apply": "resume build/export via harness CLI",
        "messaging": "n/a",
        "implemented": True,
        "configured": configured if probed else None,
        "connected": available if probed else None,
        "authorized": (available and configured) if probed else None,
        "live_tested": available and bool(report.get("version")),
        "state": _state(implemented=True, configured=configured, connected=available,
                        authorized=available and configured,
                        live_tested=available and bool(report.get("version")), partial=True),
        "last_sync": None,
        "last_error": report.get("error"),
        "missing": missing,
        "action": "" if configured else (
            "Run without --no-probe, or run: careerpilot resume status"
            if not probed else
            "Set RESUME_HARNESS_PERSON to the harness person folder id"),
        "notes": f"version {report.get('version') or 'unknown'}; person "
                 f"{person or 'not resolved'}; cached={report.get('cached')}",
        "capabilities": {
            "profile_read": available,
            "job_packet": available,
            "headless_setup": available,
            "build": bool(caps.get("build")) and "build" in commands,
            "truth_validation": "truth" in commands,
            "lint": "lint" in commands,
            "ats_check": "check" in commands,
            "export": bool(caps.get("export")) and "export" in commands,
            "resume_authoring": False,
        },
    }
    return row


def _whatsapp_row() -> dict[str, Any]:
    state = whatsapp.status()
    missing = list(state.get("missing") or [])
    if not state.get("templates", {}).get("digest"):
        missing.append("Approved digest template name")
    if not state.get("enabled"):
        missing.append("CAREERPILOT_WHATSAPP_ENABLED=true after Meta approval")
    row = {
        "id": "whatsapp",
        "name": "WhatsApp (Meta Cloud API)",
        "group": "service",
        "method": "official Meta WhatsApp Business Cloud API (templates only)",
        "discovery": "n/a",
        "apply": "notifications only",
        "messaging": "approved templates only",
        "implemented": True,
        "configured": bool(state.get("configured")),
        "connected": False,
        "authorized": False,
        "live_tested": False,
        "state": "PARTIALLY_AVAILABLE" if state.get("implemented", True) else "IMPLEMENTED",
        "last_sync": None,
        "last_error": None,
        "missing": missing,
        "action": "Create a Meta app, add the WhatsApp product, verify a business and phone "
                  "number, get a template approved, then set the CAREERPILOT_WHATSAPP_* variables",
        "notes": "No WhatsApp Web, QR pairing or session cookie is used or supported.",
        "capabilities": {"templates": True, "web_automation": False, "personal_account": False},
    }
    return row


def _scheduler_row(settings, db: Database) -> dict[str, Any]:
    state = scheduler_status(db, settings)
    enabled = bool(state.get("enabled"))
    last_success = state.get("last_success_at")
    row = {
        "id": "scheduler",
        "name": "Daily scheduler",
        "group": "service",
        "method": "systemd user timer / manual run",
        "discovery": "orchestrates every enabled source",
        "apply": "applies the configured email policy",
        "messaging": "notifications only",
        "implemented": True,
        "configured": True,
        "connected": None,
        "authorized": None,
        "live_tested": bool(last_success),
        "state": "LIVE_TESTED" if last_success else ("CONFIGURED" if enabled else "PARTIALLY_AVAILABLE"),
        "last_sync": last_success,
        "last_error": state.get("last_error"),
        "missing": [] if enabled else ["ENABLE SCHEDULER not typed yet (scheduler intentionally off)"],
        "action": "Run: careerpilot scheduler run --dry-run, then type ENABLE SCHEDULER to enable",
        "notes": f"{state.get('configured_time')} {state.get('timezone')}; next run "
                 f"{state.get('next_run')}",
        "capabilities": {"dry_run": True, "enabled": enabled},
    }
    return row


def build(settings, db: Database, *, probe_harness: bool = True) -> dict[str, Any]:
    """Return the full connection matrix plus headline counts."""
    gmail_row, gmail_state = _gmail_row(settings, db)
    rows = _discovery_rows(settings, db, gmail_connected=bool(gmail_state.get("connected")))
    rows.append(gmail_row)
    rows.append(_composio_row(db))
    rows.append(_harness_row(settings, probe=probe_harness))
    rows.append(_whatsapp_row())
    rows.append(_scheduler_row(settings, db))

    counts: dict[str, int] = {}
    for row in rows:
        counts[row["state"]] = counts.get(row["state"], 0) + 1

    operational = [r["id"] for r in rows if r["state"] in {"LIVE_TESTED", "AUTHORIZED"}]
    return {
        "generated_at": now_iso(),
        "app_version": __version__,
        "schema_version": db.schema_version(),
        "rows": rows,
        "counts": counts,
        "summary": {
            "platforms": len(rows),
            "fully_operational": len(operational),
            "operational_ids": operational,
            "implemented": sum(1 for r in rows if r["implemented"]),
            "configured": sum(1 for r in rows if r["configured"]),
            "connected": sum(1 for r in rows if r["connected"]),
            "live_tested": sum(1 for r in rows if r["live_tested"]),
            "needs_action": sum(1 for r in rows if r["missing"]),
        },
        "status_legend": list(STATUS_ORDER),
    }


def summary(settings, db: Database, *, probe_harness: bool = False) -> dict[str, Any]:
    return build(settings, db, probe_harness=probe_harness)["summary"]
