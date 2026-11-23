"""LinkedIn through the Composio MCP gateway, limited to verified capabilities.

Two links are reported separately because they are not the same thing:

``OpenCode <-> Composio``
    A remote MCP server named ``composio`` in the OpenCode configuration,
    authenticated by the operator in a browser. CareerPilot can read the
    configuration file to see whether the server is declared.

``Composio <-> LinkedIn``
    An OAuth grant held by Composio. CareerPilot cannot see or use that token.

CareerPilot's Python process cannot borrow OpenCode's MCP session, so every
read the agent performs is handed over with ``careerpilot linkedin record-*``.
A separate backend link exists for Python: it calls Composio with a project key
(``ak_``, REST) or a workspace consumer key (``ck_``, MCP endpoint), limited to
a read-only allow-list. Only observed facts are stored: no tokens, cookies,
headers or raw payloads.

A capability is never reported as working because a tool name sounds right.
It is reported as ``LIVE_TESTED`` only after a recorded call to a tool that is
present in the saved catalogue and classified ``read``.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .db import Database, now_iso
from .store import get_preference, set_preference
from . import linkedin_backend

PREFERENCE_KEY = "linkedin_mcp"
CONFIRM_RECORD = "RECORD"

TOOL_READ = "read"
TOOL_WRITE = "write"
TOOL_UNKNOWN = "unknown"
TOOL_KINDS = (TOOL_READ, TOOL_WRITE, TOOL_UNKNOWN)

AUTH_LINKEDIN = "linkedin_oauth"
AUTH_INSTANT = "composio_instant"
AUTH_NONE = "none"
AUTH_VALUES = (AUTH_LINKEDIN, AUTH_INSTANT, AUTH_NONE)

# Capability ids are the contract used by the dashboard and the tests.
CAPABILITIES: tuple[dict[str, str], ...] = (
    {"id": "composio_mcp", "label": "Composio MCP server", "kind": "gateway"},
    {"id": "linkedin_oauth", "label": "LinkedIn OAuth", "kind": "gateway"},
    {"id": "account_identity", "label": "LinkedIn account identity", "kind": "account"},
    {"id": "profile_retrieval", "label": "Profile retrieval", "kind": "read"},
    {"id": "post_retrieval", "label": "Post retrieval", "kind": "read"},
    {"id": "job_discovery", "label": "Job discovery", "kind": "jobs"},
    {"id": "job_details", "label": "Job details", "kind": "jobs"},
    {"id": "recruiter_messaging", "label": "Recruiter messaging", "kind": "write"},
    {"id": "application_submission", "label": "Application submission", "kind": "write"},
)
CAPABILITY_IDS = tuple(item["id"] for item in CAPABILITIES)
TOOL_CAPABILITIES = {
    "identity": "account_identity",
    "profile": "profile_retrieval",
    "posts": "post_retrieval",
    "job_search": "job_discovery",
    "job_details": "job_details",
    "messaging": "recruiter_messaging",
    "applications": "application_submission",
}
# Extra tags describe a group of tools without their own dashboard row.
TOOL_TAGS = tuple(TOOL_CAPABILITIES) + ("company", "media", "ads", "other")
CAPABILITY_LABELS = {item["id"]: item["label"] for item in CAPABILITIES}
CAPABILITY_TO_TOOL = {capability: tag for tag, capability in TOOL_CAPABILITIES.items()}

# A read classification may not survive a slug that clearly mutates. This is a
# guard against a mislabelled catalogue, not a way to guess what a tool does.
_WRITE_TOKENS = (
    "CREATE", "DELETE", "UPDATE", "UPLOAD", "SEND", "PUBLISH", "COMMENT",
    "INVITE", "CONNECT", "REACT", "FOLLOW", "REMOVE", "APPLY", "SUBMIT",
    "REGISTER", "INITIALIZE", "ADD", "EDIT",
)
_SECRET_KEY = re.compile(
    r"(token|secret|password|passwd|cookie|authorization|api[_-]?key|"
    r"refresh|client[_-]?secret|session[_-]?id|bearer)",
    re.I,
)
_SLUG_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,80}$")

ENV_CONFIG = "CAREERPILOT_OPENCODE_CONFIG"


class LinkedInError(Exception):
    """A LinkedIn handoff payload failed validation."""


# --------------------------------------------------------------------------
# OpenCode configuration (read-only)
# --------------------------------------------------------------------------


def opencode_config_path(explicit: str | Path | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get(ENV_CONFIG)
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "opencode" / "opencode.json"


def _load_json_config(path: Path) -> Any:
    raw = path.read_text(encoding="utf-8")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # JSONC is accepted by OpenCode; strip comments and trailing commas.
        stripped = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
        stripped = re.sub(r"(^|\s)//.*$", "", stripped, flags=re.M)
        stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
        return json.loads(stripped)


def _servers(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    mcp = data.get("mcp")
    if not isinstance(mcp, dict):
        return {}
    if isinstance(mcp.get("servers"), dict):  # OpenCode V2
        return {name: item for name, item in mcp["servers"].items()
                if isinstance(item, dict)}
    # OpenCode V1 placed server names directly under ``mcp``.
    return {name: item for name, item in mcp.items() if isinstance(item, dict)}


def opencode_mcp(config_path: str | Path | None = None) -> dict[str, Any]:
    """Report the Composio MCP declaration without exposing credentials."""
    path = opencode_config_path(config_path)
    result: dict[str, Any] = {
        "path": str(path),
        "exists": path.is_file(),
        "valid": False,
        "error": None,
        "servers": [],
        "composio": None,
        "duplicates": 0,
    }
    if not path.is_file():
        result["error"] = "OpenCode configuration not found"
        return result
    try:
        data = _load_json_config(path)
    except (OSError, json.JSONDecodeError) as exc:
        result["error"] = f"invalid OpenCode configuration: {exc}"
        return result
    servers = _servers(data)
    result["valid"] = True
    result["servers"] = sorted(servers)
    matches: list[dict[str, Any]] = []
    for name, item in servers.items():
        url = str(item.get("url") or "")
        if name == "composio" or "connect.composio.dev" in url:
            matches.append({
                "name": name,
                "type": item.get("type") or "remote",
                "url": url,
                "disabled": bool(item.get("disabled")),
            })
    result["duplicates"] = max(0, len(matches) - 1)
    result["composio"] = matches[0] if matches else None
    return result


# --------------------------------------------------------------------------
# Payload hygiene
# --------------------------------------------------------------------------


def _sanitize(value: Any, removed: list[str], path: str = "") -> Any:
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for key, item in value.items():
            where = f"{path}.{key}" if path else str(key)
            if _SECRET_KEY.search(str(key)):
                removed.append(where)
                continue
            clean[str(key)] = _sanitize(item, removed, where)
        return clean
    if isinstance(value, list):
        return [_sanitize(item, removed, f"{path}[{index}]")
                for index, item in enumerate(value)][:200]
    if isinstance(value, str):
        return value[:4000]
    return value


def _clean(payload: Any) -> tuple[dict[str, Any], list[str]]:
    removed: list[str] = []
    clean = _sanitize(payload, removed)
    if not isinstance(clean, dict):
        raise LinkedInError("the handoff payload must be a JSON object")
    return clean, removed


def _read_payload(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser()
    if not source.is_file():
        raise LinkedInError(f"payload file not found: {source}")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LinkedInError(f"payload is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LinkedInError("the handoff payload must be a JSON object")
    return data


def _record(db: Database) -> dict[str, Any]:
    return get_preference(db, PREFERENCE_KEY)


def _merge(db: Database, patch: dict[str, Any], actor: str) -> dict[str, Any]:
    record = _record(db)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(record.get(key), dict):
            record[key].update(value)
        else:
            record[key] = value
    record["updated_at"] = now_iso()
    set_preference(db, PREFERENCE_KEY, record, actor=actor)
    return record


# --------------------------------------------------------------------------
# Recording verified facts
# --------------------------------------------------------------------------


def record_connection(db: Database, payload: dict[str, Any], *, confirm: str,
                      actor: str = "opencode-agent") -> dict[str, Any]:
    if confirm != CONFIRM_RECORD:
        raise LinkedInError(f"type {CONFIRM_RECORD} to store the connection record")
    clean, removed = _clean(payload)
    composio = clean.get("composio") or {}
    linkedin = clean.get("linkedin") or {}
    identity = clean.get("identity") or {}

    if not any((composio.get("authenticated_at"), linkedin.get("authorized_at"))):
        raise LinkedInError("payload has neither a Composio authentication nor a "
                            "LinkedIn authorization")

    if linkedin.get("authorized_at"):
        scopes = linkedin.get("scopes")
        if scopes is not None and not isinstance(scopes, list):
            raise LinkedInError("linkedin.scopes must be a list of strings")
        linkedin["scopes"] = [str(s)[:200] for s in (scopes or [])][:50]
        linkedin.setdefault("toolkit", "linkedin")

    if identity and not linkedin.get("authorized_at"):
        raise LinkedInError("an identity cannot be recorded before LinkedIn is authorized")
    if identity:
        tool = str(identity.get("tool") or "").strip()
        if not tool:
            raise LinkedInError("identity.tool must name the tool that was actually called")
        identity["tool"] = tool

    patch: dict[str, Any] = {}
    if composio:
        patch["composio"] = composio
    if linkedin:
        patch["linkedin"] = linkedin
    if identity:
        patch["identity"] = identity
        if identity.get("verified"):
            live = {
                "ok": True,
                "tool": identity["tool"],
                "at": identity.get("verified_at") or now_iso(),
                "evidence": "identity returned by the tool that was called",
                "observed_fields": sorted(
                    key for key in ("name", "email", "headline", "profile_url")
                    if identity.get(key)),
                "recorded_at": now_iso(),
            }
            existing = (_record(db).get("live_tests") or {})
            existing["account_identity"] = live
            patch["live_tests"] = existing

    record = _merge(db, patch, actor)
    db.audit("linkedin.connection_recorded", "preference", PREFERENCE_KEY,
             {"composio": bool(composio), "linkedin": bool(linkedin),
              "identity": bool(identity), "redacted": removed}, actor=actor)
    return {
        "stored": True,
        "composio_authenticated": bool((record.get("composio") or {}).get("authenticated_at")),
        "linkedin_authorized": bool((record.get("linkedin") or {}).get("authorized_at")),
        "identity_verified": bool((record.get("identity") or {}).get("verified")),
        "redacted": removed,
    }


def _classify_check(tool: dict[str, Any]) -> None:
    slug = tool["slug"]
    if tool["kind"] != TOOL_READ:
        return
    tokens = slug.split("_")
    if any(token in _WRITE_TOKENS for token in tokens):
        raise LinkedInError(
            f"{slug} is labelled read but its slug names a write action; "
            "reclassify it before recording the catalogue")


def record_catalog(db: Database, payload: dict[str, Any], *, confirm: str,
                   actor: str = "opencode-agent") -> dict[str, Any]:
    if confirm != CONFIRM_RECORD:
        raise LinkedInError(f"type {CONFIRM_RECORD} to store the tool catalogue")
    clean, removed = _clean(payload)
    tools = clean.get("tools")
    if not isinstance(tools, list) or not tools:
        raise LinkedInError("catalogue needs a non-empty tools list")

    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(tools, start=1):
        if not isinstance(raw, dict):
            raise LinkedInError(f"tool {index} is not an object")
        slug = str(raw.get("slug") or "").strip().upper()
        if not _SLUG_RE.match(slug):
            raise LinkedInError(f"tool {index} has an invalid slug: {slug or '(empty)'}")
        if slug in seen:
            raise LinkedInError(f"duplicate tool slug: {slug}")
        seen.add(slug)
        kind = str(raw.get("kind") or TOOL_UNKNOWN).lower()
        if kind not in TOOL_KINDS:
            raise LinkedInError(f"{slug}: kind must be one of {', '.join(TOOL_KINDS)}")
        toolkit = str(raw.get("toolkit") or "").strip().lower()
        if not toolkit:
            raise LinkedInError(f"{slug}: toolkit is required")
        caps = raw.get("capabilities") or []
        if not isinstance(caps, list):
            raise LinkedInError(f"{slug}: capabilities must be a list")
        caps = [str(item).lower() for item in caps]
        unknown = [item for item in caps if item not in TOOL_TAGS]
        if unknown:
            raise LinkedInError(f"{slug}: unknown capabilities: {', '.join(unknown)}")
        auth = str(raw.get("auth") or (AUTH_LINKEDIN if toolkit == "linkedin"
                                       else AUTH_NONE)).lower()
        if auth not in AUTH_VALUES:
            raise LinkedInError(f"{slug}: auth must be one of {', '.join(AUTH_VALUES)}")
        tool = {
            "slug": slug,
            "toolkit": toolkit,
            "title": str(raw.get("title") or "")[:200],
            "description": str(raw.get("description") or "")[:1000],
            "kind": kind,
            "capabilities": sorted(set(caps)),
            "required": [str(item) for item in (raw.get("required") or [])][:50],
            "parameters": [str(item) for item in (raw.get("parameters") or [])][:100],
            "auth": auth,
            "paid": bool(raw.get("paid")),
        }
        _classify_check(tool)
        normalized.append(tool)

    counts = {kind: sum(1 for tool in normalized if tool["kind"] == kind)
              for kind in TOOL_KINDS}
    catalog = {
        "recorded_at": now_iso(),
        "source": str(clean.get("source") or "COMPOSIO_SEARCH_TOOLS")[:200],
        "toolkits": sorted({tool["toolkit"] for tool in normalized}),
        "tools": normalized,
        "counts": counts,
    }
    _merge(db, {"catalog": catalog}, actor)
    db.audit("linkedin.catalog_recorded", "preference", PREFERENCE_KEY,
             {"tools": len(normalized), "counts": counts, "redacted": removed},
             actor=actor)
    return {
        "stored": True,
        "tools": len(normalized),
        "counts": counts,
        "read_slugs": [tool["slug"] for tool in normalized if tool["kind"] == TOOL_READ],
        "write_slugs": [tool["slug"] for tool in normalized if tool["kind"] == TOOL_WRITE],
        "redacted": removed,
    }


def _catalog_index(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    tools = ((record.get("catalog") or {}).get("tools") or [])
    return {tool["slug"]: tool for tool in tools if isinstance(tool, dict)}


def record_live_test(db: Database, payload: dict[str, Any], *, confirm: str,
                     actor: str = "opencode-agent") -> dict[str, Any]:
    if confirm != CONFIRM_RECORD:
        raise LinkedInError(f"type {CONFIRM_RECORD} to store a live read result")
    clean, removed = _clean(payload)
    capability = str(clean.get("capability") or "").strip()
    if capability not in CAPABILITY_IDS:
        raise LinkedInError("capability must be one of: " + ", ".join(CAPABILITY_IDS))
    if CAPABILITY_LABELS[capability] in {"Composio MCP server", "LinkedIn OAuth"}:
        raise LinkedInError("only data capabilities can carry a live test")
    tool_slug = str(clean.get("tool") or "").strip().upper()
    if not tool_slug:
        raise LinkedInError("tool must name the tool that was actually called")
    record = _record(db)
    tool = _catalog_index(record).get(tool_slug)
    if not tool:
        raise LinkedInError(f"{tool_slug} is not in the recorded catalogue")
    if tool["kind"] != TOOL_READ:
        raise LinkedInError(f"{tool_slug} is classified {tool['kind']}, not read; "
                            "CareerPilot does not record write actions as tests")
    expected = CAPABILITY_TO_TOOL.get(capability)
    if expected and expected not in tool["capabilities"]:
        raise LinkedInError(f"{tool_slug} is not recorded as supporting {capability}")
    ok = bool(clean.get("ok"))
    evidence = str(clean.get("evidence") or "").strip()
    if ok and not evidence:
        raise LinkedInError("a successful test needs a short evidence string")

    observed = clean.get("observed_fields") or []
    if not isinstance(observed, list):
        raise LinkedInError("observed_fields must be a list of field names")
    result = {
        "ok": ok,
        "tool": tool_slug,
        "at": str(clean.get("at") or now_iso())[:40],
        "evidence": evidence[:1000],
        "observed_fields": sorted({str(item)[:80] for item in observed})[:50],
        "recorded_at": now_iso(),
    }
    tests = dict(record.get("live_tests") or {})
    tests[capability] = result
    _merge(db, {"live_tests": tests}, actor)
    db.audit("linkedin.live_test_recorded", "preference", PREFERENCE_KEY,
             {"capability": capability, "tool": tool_slug, "ok": ok,
              "redacted": removed}, actor=actor)
    return {"stored": True, "capability": capability, **result, "redacted": removed}


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


def _pick(tools: list[dict[str, Any]], capability: str) -> dict[str, Any] | None:
    tag = CAPABILITY_TO_TOOL.get(capability, capability)
    matches = [tool for tool in tools if tag in (tool.get("capabilities") or [])]
    for tool in matches:
        if tool["kind"] == TOOL_READ:
            return tool
    return matches[0] if matches else None


def _capability_state(tools: list[dict[str, Any]], capability: str,
                      oauth_ok: bool, live: dict[str, Any] | None) -> tuple[str, str, dict | None]:
    index = {tool["slug"]: tool for tool in tools}
    live_tool = None
    failed_tool = None
    if live:
        candidate = index.get(str(live.get("tool") or ""))
        if candidate and candidate["kind"] == TOOL_READ:
            if live.get("ok"):
                live_tool = candidate
            else:
                failed_tool = candidate

    # A recorded failure is evidence too: the latest call for this capability
    # did not work, so the row must say why instead of falling back to
    # "available but untested".
    if failed_tool is not None and (
            CAPABILITY_TO_TOOL.get(capability) in (failed_tool.get("capabilities") or [])):
        reason = str((live or {}).get("evidence") or "the last call failed")[:400]
        return "BLOCKED", f"last {failed_tool['slug']} call failed: {reason}", failed_tool

    if capability == "account_identity":
        tool = index.get("LINKEDIN_WHO_AM_I") or _pick(tools, capability)
        if live_tool and (live_tool["slug"] == "LINKEDIN_WHO_AM_I"
                          or "identity" in live_tool["capabilities"]):
            return "LIVE_TESTED", f"verified with {live_tool['slug']}", live_tool
        if tool and tool["kind"] == TOOL_READ and oauth_ok:
            return "AUTHORIZED", "identity tool available; not called yet", tool
        if tool:
            return "PARTIALLY_AVAILABLE", "identity tool exists but LinkedIn is not authorized", tool
        return "BLOCKED", "no identity tool in the recorded catalogue", None

    tool = _pick(tools, capability)
    if tool is None:
        if capability in {"job_discovery", "job_details"}:
            return ("NOT_AVAILABLE",
                    "no LinkedIn job tool is in the authorized toolkit", None)
        if capability in {"recruiter_messaging", "application_submission"}:
            return ("NOT_AVAILABLE",
                    "no tool for this action is in the authorized toolkit", None)
        return "NOT_AVAILABLE", "no tool in the recorded catalogue", None

    if live_tool and (live_tool["slug"] == tool["slug"]
                      or CAPABILITY_TO_TOOL.get(capability) in live_tool["capabilities"]):
        return "LIVE_TESTED", f"verified with {live_tool['slug']}", live_tool
    if tool["kind"] != TOOL_READ:
        return ("BLOCKED",
                f"{tool['slug']} is a {tool['kind']} action; CareerPilot does not use it",
                tool)
    if tool.get("auth") == AUTH_INSTANT:
        note = "third-party toolkit, not your LinkedIn authorization"
        if tool.get("paid"):
            note += "; paid per request"
        return "CONNECTED", note, tool
    if oauth_ok:
        return "AUTHORIZED", f"{tool['slug']} available; not called yet", tool
    return "PARTIALLY_AVAILABLE", "tool known but LinkedIn is not authorized", tool


def status(db: Database, *, config_path: str | Path | None = None) -> dict[str, Any]:
    cfg = opencode_mcp(config_path)
    record = _record(db)
    tools = [tool for tool in ((record.get("catalog") or {}).get("tools") or [])
             if isinstance(tool, dict)]
    live_tests = record.get("live_tests") or {}
    linkedin = record.get("linkedin") or {}
    composio = record.get("composio") or {}
    identity = record.get("identity") or {}
    oauth_ok = bool(linkedin.get("authorized_at"))
    mcp_ok = bool(cfg.get("composio")) and not cfg["composio"].get("disabled")

    states: list[dict[str, Any]] = []
    index = _catalog_index(record)
    composio_live = any(
        test.get("ok") and (tool := index.get(str(test.get("tool") or ""))) is not None
        and tool["kind"] == TOOL_READ
        for test in live_tests.values())
    if not cfg.get("exists"):
        composio_mcp = ("NOT_AVAILABLE", "OpenCode configuration not found")
    elif not mcp_ok:
        composio_mcp = ("BLOCKED", "no active composio server in the OpenCode configuration")
    elif composio_live:
        composio_mcp = ("LIVE_TESTED", "a real tool call succeeded through the gateway")
    elif composio.get("authenticated_at"):
        composio_mcp = ("CONNECTED", "Composio OAuth completed in OpenCode")
    else:
        composio_mcp = ("CONFIGURED", "server declared; authentication not recorded")
    states.append({"id": "composio_mcp", "label": CAPABILITY_LABELS["composio_mcp"],
                   "state": composio_mcp[0], "detail": composio_mcp[1],
                   "tool": None, "missing": [] if mcp_ok and composio.get("authenticated_at")
                   else ["OpenCode Composio MCP authentication"]})

    if oauth_ok:
        oauth_detail = "LinkedIn OAuth completed through Composio"
        if not linkedin.get("scopes"):
            oauth_detail += "; scopes were not reported by the gateway"
        states.append({"id": "linkedin_oauth", "label": CAPABILITY_LABELS["linkedin_oauth"],
                       "state": "AUTHORIZED", "detail": oauth_detail, "tool": None,
                       "missing": []})
    else:
        states.append({"id": "linkedin_oauth", "label": CAPABILITY_LABELS["linkedin_oauth"],
                       "state": "BLOCKED", "detail": "LinkedIn OAuth not completed",
                       "tool": None, "missing": ["LinkedIn authorization through Composio"]})

    for capability in ("account_identity", "profile_retrieval", "post_retrieval",
                       "job_discovery", "job_details", "recruiter_messaging",
                       "application_submission"):
        live = live_tests.get(capability)
        state, detail, tool = _capability_state(tools, capability, oauth_ok, live)
        missing: list[str] = []
        if state in {"BLOCKED", "NOT_AVAILABLE", "PARTIALLY_AVAILABLE"}:
            missing.append(detail)
        states.append({"id": capability, "label": CAPABILITY_LABELS[capability],
                       "state": state, "detail": detail,
                       "tool": tool["slug"] if tool else None, "missing": missing})

    counts: dict[str, int] = {}
    for item in states:
        counts[item["state"]] = counts.get(item["state"], 0) + 1

    read_tools = [tool for tool in tools if tool["kind"] == TOOL_READ]
    write_tools = [tool for tool in tools if tool["kind"] == TOOL_WRITE]
    missing = [reason for item in states for reason in item["missing"]]
    backend = linkedin_backend.status(db)
    return {
        "generated_at": now_iso(),
        "opencode": cfg,
        "account": {
            "verified": bool(identity.get("verified")),
            "name": identity.get("name"),
            "email": _mask_email(identity.get("email")),
            "headline": identity.get("headline"),
            "profile_url": identity.get("profile_url"),
            "tool": identity.get("tool"),
        },
        "oauth": {
            "authorized": oauth_ok,
            "authorized_at": linkedin.get("authorized_at"),
            "scopes": list(linkedin.get("scopes") or []),
            "account_id": linkedin.get("account_id"),
        },
        "catalog": {
            "recorded_at": (record.get("catalog") or {}).get("recorded_at"),
            "tools": len(tools),
            "read": len(read_tools),
            "write": len(write_tools),
            "unknown": sum(1 for tool in tools if tool["kind"] == TOOL_UNKNOWN),
            "toolkits": (record.get("catalog") or {}).get("toolkits") or [],
            "read_slugs": [tool["slug"] for tool in read_tools],
            "write_slugs": [tool["slug"] for tool in write_tools],
        },
        "live_tests": {key: {"ok": bool(value.get("ok")), "tool": value.get("tool"),
                             "at": value.get("at"), "evidence": value.get("evidence")}
                       for key, value in live_tests.items()},
        "states": states,
        "counts": counts,
        "missing": missing,
        "backend": linkedin_backend.human_line(backend),
        "backend_detail": backend,
        "agent_assisted": bool(cfg.get("composio")) and oauth_ok,
    }


def _mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return value
    local, domain = value.split("@", 1)
    if len(local) <= 2:
        return f"{local[:1]}***@{domain}"
    return f"{local[:2]}***@{domain}"


def connection_capabilities(data: dict[str, Any]) -> dict[str, Any]:
    """Shape used by the dashboard chips: state strings, not booleans."""
    return {
        item["label"]: {"state": item["state"], "detail": item["detail"]}
        for item in data["states"]
    }


def overall_state(data: dict[str, Any]) -> str:
    """One label for the platform row, never greener than its read rows.

    Write rows (messaging, application submission) are out of scope by policy
    and do not make the integration look worse; a blocked read does.
    """
    oauth = next(item for item in data["states"] if item["id"] == "linkedin_oauth")
    if oauth["state"] != "AUTHORIZED":
        return "PARTIALLY_AVAILABLE"
    read_rows = {"account_identity", "profile_retrieval", "post_retrieval",
                 "job_discovery", "job_details"}
    if any(item["id"] in read_rows and item["state"] in
           {"BLOCKED", "NOT_AVAILABLE", "PARTIALLY_AVAILABLE"}
           for item in data["states"]):
        return "PARTIALLY_AVAILABLE"
    if any(item["state"] == "LIVE_TESTED" for item in data["states"]):
        return "LIVE_TESTED"
    return "AUTHORIZED"



def human_report(data: dict[str, Any]) -> str:
    lines = ["LinkedIn via Composio (read-only; no write action is ever used)", ""]
    cfg = data["opencode"]
    lines.append(f"OpenCode config: {cfg['path']}")
    if cfg.get("error"):
        lines.append(f"  {cfg['error']}")
    else:
        server = cfg.get("composio") or {}
        lines.append(f"  composio server: {server.get('name', 'missing')} "
                     f"({server.get('url') or 'no URL'})")
        if cfg.get("duplicates"):
            lines.append(f"  duplicate Composio servers: {cfg['duplicates']}")
    lines.append("")
    for item in data["states"]:
        lines.append(f"  {item['label']:<28} {item['state']:<20} {item['detail']}")
    lines.append("")
    account = data["account"]
    lines.append("Account: " + (account.get("name") or "not verified")
                 + (f" <{account['email']}>" if account.get("email") else ""))
    catalog = data["catalog"]
    lines.append(f"Tool catalogue: {catalog['tools']} tools "
                 f"({catalog['read']} read, {catalog['write']} write, "
                 f"{catalog['unknown']} unknown)")
    lines.append("Backend: " + data["backend"])
    lines.append("Agent-assisted: " + ("yes" if data["agent_assisted"] else "no"))
    if data["missing"]:
        lines.append("")
        lines.append("Missing:")
        for item in dict.fromkeys(data["missing"]):
            lines.append(f"  - {item}")
    return "\n".join(lines)


def load_payload(path: str | Path) -> dict[str, Any]:
    """Public helper for the CLI (kept separate so tests can call it)."""
    return _read_payload(path)
