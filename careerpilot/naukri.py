"""Naukri account integration that stays inside documented, authorised limits.

Naukri has no public candidate API, no candidate OAuth flow and no documented
self-service export endpoint (an employer-side, paid partner API exists and is
irrelevant to a job seeker). This module therefore never logs in, never stores a
password, OTP or session cookie, and never fetches a protected account page.

What it does support:

* opening the official account pages in the candidate's own browser,
* importing profile and application data the candidate exported themselves,
* replacing an alert excerpt with the full job description the candidate pasted
  or saved, after company/title/location verification,
* preparing a Naukri Apply / Easy Apply package for manual submission,
* recording the outcome only when the candidate or a notification evidences it.

Anything that would require Naukri's login, CAPTCHA or protected-page scraping is
deliberately out of scope and reported as unavailable.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import subprocess  # noqa: S404 - used only to read a local PDF the candidate supplied
import webbrowser
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from .db import Database, now_iso
from .models import DiscoveredJob
from .requirements import load_requirements
from .store import get_job, get_preference, set_preference, store_job, update_job_details
from .textutil import html_to_text, normalize_title, sanitize_text, token_set

IMPORT_PHRASE = "IMPORT"
MAX_IMPORT_BYTES = 4 * 1024 * 1024

# Official, documented entry points. These are opened in the candidate's browser;
# CareerPilot itself never requests them.
OFFICIAL_PAGES: dict[str, str] = {
    "home": "https://www.naukri.com/",
    "account": "https://www.naukri.com/mnjuser/profile",
    "profile": "https://www.naukri.com/mnjuser/profile",
    "applications": "https://www.naukri.com/mnjuser/appliedjobs",
    "alerts": "https://www.naukri.com/mnjuser/jobalerts",
    "help": "https://www.naukri.com/faq/job-seeker",
}

INTEGRATION_FACTS: dict[str, Any] = {
    "candidate_api": "none documented",
    "candidate_oauth": "none documented",
    "account_export_endpoint": "none documented",
    "employer_api": (
        "paid employer/partner API key issued by a Naukri account manager; "
        "job-board publishing only, not usable by a candidate"
    ),
    "documented_sources": [
        "https://help.workable.com/hc/en-us/articles/26298085189271-Integrating-with-Naukri "
        "(read: employer API key, paid, job publishing only)",
        "https://www.naukri.com/faq/job-seeker (official page; automated fetch returns 403)",
        "https://www.naukri.com/privacypolicy (official page; automated fetch returns 403)",
    ],
    "retrieved_on": "2026-11-18",
    "supported_here": [
        "read-only job-alert email ingestion through the connected Gmail account",
        "candidate-controlled saving and import of profile and application data",
        "manual full job-description import with identity verification",
        "application status tracking from Naukri notification emails",
        "Apply / Easy Apply preparation for manual submission",
    ],
    "not_supported": [
        "login automation, CAPTCHA solving or session-cookie reuse",
        "protected-page scraping or reverse-engineered clients",
        "automatic submission of a Naukri application",
    ],
}


class NaukriImportError(ValueError):
    """Raised when candidate-supplied data is missing or fails verification."""


# --------------------------------------------------------------- integration
def integration_report() -> dict[str, Any]:
    return {
        **INTEGRATION_FACTS,
        "official_pages": dict(OFFICIAL_PAGES),
        "credentials_stored": False,
    }


def account_status(db: Database) -> dict[str, Any]:
    profile = get_preference(db, "naukri_profile_import") or {}
    naukri_jobs = db.scalar(
        "SELECT COUNT(*) FROM job WHERE source_platform = 'naukri'", default=0) or 0
    full_jd = db.scalar(
        "SELECT COUNT(*) FROM job WHERE source_platform = 'naukri' "
        "AND description IS NOT NULL AND lower(description) NOT LIKE '%partial listing%'",
        default=0,
    ) or 0
    applications = db.scalar(
        "SELECT COUNT(*) FROM application a JOIN job j ON j.id = a.job_id "
        "WHERE j.source_platform = 'naukri'",
        default=0,
    ) or 0
    signals = db.query(
        "SELECT e.kind, COUNT(*) AS n FROM application_event e "
        "JOIN application a ON a.id = e.application_id "
        "JOIN job j ON j.id = a.job_id WHERE j.source_platform = 'naukri' "
        "GROUP BY e.kind ORDER BY n DESC",
    )
    return {
        "integration": integration_report(),
        "profile_import": {
            "imported": bool(profile),
            "imported_at": profile.get("imported_at"),
            "field_count": len(profile.get("fields") or {}),
            "source_file": profile.get("source_file"),
        },
        "jobs": {
            "naukri_stored": int(naukri_jobs),
            "with_full_description": int(full_jd),
            "alert_excerpt_only": int(naukri_jobs) - int(full_jd),
        },
        "applications": int(applications),
        "signals": {row["kind"]: row["n"] for row in signals},
    }


# ------------------------------------------------------------------ documents
def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def _pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - optional dependency
        reader = None
    else:
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(pages).strip()
        if text:
            return text

    binary = shutil.which("pdftotext")
    if binary:  # pragma: no cover - depends on the host
        result = subprocess.run(  # noqa: S603 - fixed binary, local file
            [binary, "-layout", str(path), "-"], capture_output=True, text=True,
            timeout=60, check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    raise NaukriImportError(
        "cannot read this PDF; paste the text or save the page as HTML/text instead"
    )


def read_document(path: str | Path) -> str:
    """Read a candidate-supplied text, HTML, JSON or PDF document."""
    source = Path(path).expanduser()
    if not source.exists():
        raise NaukriImportError(f"file not found: {source}")
    if not source.is_file():
        raise NaukriImportError(f"not a regular file: {source}")
    size = source.stat().st_size
    if size > MAX_IMPORT_BYTES:
        raise NaukriImportError(
            f"file is {size} bytes; the import limit is {MAX_IMPORT_BYTES} bytes"
        )
    suffix = source.suffix.lower()
    if suffix == ".pdf":
        return _pdf_text(source)
    raw = _read_text_file(source)
    if suffix in {".html", ".htm"} or "<html" in raw[:2000].lower():
        return html_to_text(raw, 40000)
    return raw


# -------------------------------------------------------------------- profile
PROFILE_FIELDS: dict[str, set[str]] = {
    "name": {"name", "full name", "candidate name"},
    "headline": {"headline", "profile headline", "resume headline", "designation",
                 "current designation", "current title"},
    "email": {"email", "email id", "e mail", "e mail id"},
    "phone": {"phone", "mobile", "phone number", "mobile number", "contact number"},
    "location": {"location", "current location", "current city", "preferred location"},
    "experience": {"experience", "total experience", "work experience", "years of experience"},
    "current_company": {"current company", "current employer", "company"},
    "skills": {"skills", "key skills", "skill set", "technical skills"},
    "education": {"education", "qualification", "educational qualification", "degree"},
    "summary": {"summary", "profile summary", "about", "career summary"},
    "salary": {"salary", "current salary", "annual salary", "ctc"},
    "notice_period": {"notice period", "availability", "joining time"},
    "resume_file": {"resume", "resume file", "attached resume", "cv"},
}

_SECRET_WORDS = ("password", "passcode", "otp", "one time password", "cookie",
                 "session", "token", "secret", "cvv", "security answer")


def _canon_profile_key(key: str) -> str | None:
    clean = re.sub(r"[^a-z0-9 ]+", " ", (key or "").lower())
    clean = " ".join(clean.split())
    if not clean:
        return None
    for canonical, aliases in PROFILE_FIELDS.items():
        if clean in aliases:
            return canonical
    return None


def _flatten_profile_json(data: Any) -> dict[str, Any]:
    flat: dict[str, Any] = {}

    def walk(value: Any, prefix: str = "") -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, (dict, list)):
                    walk(item, str(key))
                else:
                    flat[str(key)] = item
        elif isinstance(value, list):
            joined = ", ".join(
                str(item.get("name") if isinstance(item, dict) else item)
                for item in value if item
            )
            if prefix:
                flat[prefix] = joined

    walk(data)
    return flat


def parse_profile_document(text: str) -> dict[str, Any]:
    """Extract profile facts from a candidate-supplied export.

    Only literal, labelled values are kept. Nothing is inferred, and anything
    that looks like a credential is dropped before the record is written.
    """
    raw = sanitize_text(text, 40000)
    if not raw.strip():
        raise NaukriImportError("the profile export is empty")

    values: dict[str, Any] = {}
    stripped: list[str] = []
    payload: Any = None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, (dict, list)):
        candidates = _flatten_profile_json(payload)
        for key, value in candidates.items():
            low = key.lower()
            if any(word in low for word in _SECRET_WORDS):
                stripped.append(key)
                continue
            canonical = _canon_profile_key(key)
            if canonical and canonical not in values and str(value).strip():
                values[canonical] = sanitize_text(str(value), 1500)
    else:
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            low_key = key.lower()
            if any(word in low_key for word in _SECRET_WORDS):
                stripped.append(key.strip()[:40])
                continue
            canonical = _canon_profile_key(key)
            if not canonical or canonical in values:
                continue
            value = value.strip()
            if not value and index + 1 < len(lines):
                candidate = lines[index + 1]
                if not _canon_profile_key(candidate.partition(":")[0]) and len(candidate) < 300:
                    value = candidate
            if value:
                values[canonical] = sanitize_text(value, 1500)
        # Saved pages sometimes print a label on its own line.
        for index, line in enumerate(lines[:-1]):
            canonical = _canon_profile_key(line)
            if not canonical or canonical in values:
                continue
            nxt = lines[index + 1]
            if _canon_profile_key(nxt) or nxt.endswith(":") or len(nxt) > 300:
                continue
            values[canonical] = sanitize_text(nxt, 1500)

    if not values.get("name"):
        raise NaukriImportError(
            "profile export has no candidate name; save a labelled export (JSON, text or HTML)"
        )
    supporting = [field for field in
                  ("headline", "experience", "current_company", "skills", "education", "location")
                  if values.get(field)]
    if not supporting:
        raise NaukriImportError(
            "profile export does not contain enough verified fields; expected at least "
            "one of headline, experience, current company, skills, education or location"
        )
    return {"fields": values, "redacted": sorted(set(stripped))}


def import_profile_export(db: Database, path: str | Path, *, confirm: str,
                          actor: str = "user") -> dict[str, Any]:
    if confirm != IMPORT_PHRASE:
        raise NaukriImportError(
            f"profile import requires confirm='{IMPORT_PHRASE}' after reviewing the file"
        )
    source = Path(path).expanduser()
    document = read_document(source)
    parsed = parse_profile_document(document)
    digest = hashlib.sha256(document.encode("utf-8")).hexdigest()
    record = {
        "source": "candidate-provided Naukri profile export",
        "source_file": source.name,
        "imported_at": now_iso(),
        "sha256": digest,
        "fields": parsed["fields"],
        "redacted": parsed["redacted"],
        "verified": False,
    }
    set_preference(db, "naukri_profile_import", record, actor=actor)
    db.audit("naukri.profile_imported", "preference", "naukri_profile_import",
             {"fields": sorted(parsed["fields"]), "redacted": parsed["redacted"],
              "sha256": digest[:16]}, actor=actor)
    return {
        "imported": True,
        "source_file": source.name,
        "imported_at": record["imported_at"],
        "field_count": len(parsed["fields"]),
        "fields": sorted(parsed["fields"]),
        "redacted": parsed["redacted"],
        "note": "Stored privately in the CareerPilot data directory; values are not printed.",
    }


def imported_profile_fields(db: Database) -> dict[str, Any]:
    record = get_preference(db, "naukri_profile_import") or {}
    return record.get("fields") or {}


# ---------------------------------------------------------------- applications
ROW_ALIASES: dict[str, set[str]] = {
    "company": {"company", "company name", "organisation", "organization", "employer"},
    "title": {"title", "job title", "designation", "role", "position", "job role"},
    "url": {"url", "job url", "link", "job link", "apply url", "posting url"},
    "job_ref": {"job id", "jobid", "job ref", "job reference", "naukri job id",
                "source job id", "posting id"},
    "status": {"status", "application status", "stage", "current status"},
    "applied_on": {"applied on", "applied date", "date applied", "application date",
                   "date", "applied"},
    "location": {"location", "city", "job location"},
    "notes": {"notes", "note", "remarks", "comments"},
}

STATUS_ALIASES: dict[str, str] = {
    "applied": "submitted", "application submitted": "submitted", "submitted": "submitted",
    "successfully applied": "submitted", "application received": "submitted",
    "viewed": "viewed", "application viewed": "viewed", "recruiter viewed": "viewed",
    "shortlisted": "shortlisted", "shortlist": "shortlisted",
    "selected": "shortlisted", "selected for review": "shortlisted",
    "interview": "interview", "interview scheduled": "interview",
    "interview invitation": "interview", "shortlisted for interview": "interview",
    "assessment": "assessment", "test": "assessment", "online test": "assessment",
    "rejected": "rejected", "not selected": "rejected", "not shortlisted": "rejected",
    "unsuccessful": "rejected", "regret": "rejected",
    "offer": "offer", "offer letter": "offer", "selected for offer": "offer",
    "withdrawn": "withdrawn", "withdrew": "withdrawn",
    "in progress": "unknown", "under review": "unknown", "pending": "unknown",
}

# Status recorded when the application is first imported from an export.
CREATE_STATUS = {
    "submitted": "APPLIED",
    "viewed": "APPLIED",
    "assessment": "APPLIED",
    "shortlisted": "SHORTLISTED",
    "interview": "INTERVIEW",
    "rejected": "REJECTED",
    "offer": "OFFER",
    "withdrawn": "WITHDRAWN",
    "unknown": "APPLIED",
}


def _canon_row_key(key: str) -> str | None:
    clean = re.sub(r"[^a-z0-9 ]+", " ", (key or "").lower())
    clean = " ".join(clean.split())
    for canonical, aliases in ROW_ALIASES.items():
        if clean in aliases:
            return canonical
    return None


def _canonical_row(row: dict[str, Any]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for key, value in row.items():
        canonical = _canon_row_key(str(key))
        if canonical and canonical not in mapped and value not in (None, ""):
            mapped[canonical] = sanitize_text(str(value), 1000)
    return mapped


def _rows_from_html(text: str) -> list[dict[str, Any]]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(text, "html.parser")
    rows: list[dict[str, Any]] = []
    for table in soup.find_all("table"):
        header_cells = table.find("tr")
        if not header_cells:
            continue
        headers = [" ".join(cell.get_text(" ", strip=True).split())
                   for cell in header_cells.find_all(["th", "td"])]
        if not any(_canon_row_key(header) for header in headers):
            continue
        for tr in table.find_all("tr")[1:]:
            cells = [" ".join(cell.get_text(" ", strip=True).split())
                     for cell in tr.find_all(["td", "th"])]
            if len(cells) < 2:
                continue
            rows.append(dict(zip(headers, cells)))
    return rows


def read_application_rows(path: str | Path) -> list[dict[str, Any]]:
    """Read an application export (JSON, CSV/TSV or a saved HTML table)."""
    source = Path(path).expanduser()
    raw = read_document(source)
    suffix = source.suffix.lower()
    if suffix in {".html", ".htm"}:
        # read_document converts HTML to text; the table parser needs the markup.
        raw = _read_text_file(source)
    if suffix == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise NaukriImportError(f"{source.name} is not valid JSON: {exc}") from exc
        if isinstance(data, dict):
            for key in ("applications", "jobs", "data", "items"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
            else:
                data = [data]
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise NaukriImportError("JSON export must be a list of application objects")
        return data
    if suffix in {".csv", ".tsv"} or ("," in raw.splitlines()[0] if raw.splitlines() else False):
        delimiter = "\t" if suffix == ".tsv" else ","
        try:
            return list(csv.DictReader(io.StringIO(raw), delimiter=delimiter))
        except csv.Error as exc:
            raise NaukriImportError(f"cannot parse the CSV export: {exc}") from exc
    if suffix in {".html", ".htm"} or "<table" in raw.lower():
        rows = _rows_from_html(raw)
        if not rows:
            raise NaukriImportError(
                "no application table found in this HTML export; save the applied-jobs "
                "table as CSV or JSON instead"
            )
        return rows
    raise NaukriImportError(
        "unsupported export format; use CSV, TSV, JSON or a saved HTML table"
    )


def _parse_export_date(value: str | None) -> str | None:
    if not value:
        return None
    text = sanitize_text(value, 60).strip()
    match = re.search(r"\d{4}-\d{2}-\d{2}", text)
    if match:
        try:
            return date.fromisoformat(match.group(0)).isoformat()
        except ValueError:
            return None
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%b %d, %Y",
                "%d-%b-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _canonical_portal_url(url: str) -> str:
    from urllib.parse import urlsplit

    parts = urlsplit(url or "")
    path = (parts.path or "").lower().rstrip("/")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}"


def _find_job_for_row(db: Database, row: dict[str, str]) -> dict[str, Any] | None:
    ref = row.get("job_ref")
    if ref:
        found = db.one(
            "SELECT * FROM job WHERE source_job_ref = ? AND source_platform = 'naukri' "
            "ORDER BY discovered_at DESC LIMIT 1", (ref,))
        if found:
            return dict(found)
    url = row.get("url") or ""
    if url:
        canonical = _canonical_portal_url(url)
        for candidate in db.query(
            "SELECT * FROM job WHERE source_platform = 'naukri' AND source_url IS NOT NULL"
        ):
            if _canonical_portal_url(candidate["source_url"]) == canonical:
                return dict(candidate)
    title = row.get("title")
    company = row.get("company")
    if title and company:
        target_title = normalize_title(title)
        target_company = company.strip().casefold()
        for candidate in db.query(
            "SELECT * FROM job WHERE source_platform = 'naukri' AND lower(company_name) = ?",
            (target_company,),
        ):
            if normalize_title(candidate["title"]) == target_title:
                return dict(candidate)
    return None


def _job_from_application_row(db: Database, row: dict[str, str]) -> dict[str, Any] | None:
    company = row.get("company")
    title = row.get("title")
    if not company or not title:
        return None
    ref = row.get("job_ref")
    url = row.get("url") or ""
    if not url and not ref:
        return None
    description = (
        "Imported from a candidate-supplied Naukri application export. This is a "
        "partial listing; open the original posting to confirm the full description "
        "before applying."
    )
    discovered = DiscoveredJob(
        source_platform="naukri",
        source_url=url,
        official_url=None,
        application_url=url or None,
        company_name=company,
        title=title,
        location=row.get("location") or "",
        description=description,
        source_job_ref=ref,
        extra={"source": "candidate_application_export", "portal_requires_login": True},
    )
    from .normalize import normalize_job
    from .requirements import extract_requirements, save_requirements
    from .store import ensure_company

    normalized = normalize_job(discovered)
    normalized.company_id = ensure_company(db, normalized.company_name)
    outcome = store_job(db, normalized)
    save_requirements(db, outcome["job_id"],
                      extract_requirements(normalized.description, normalized.title))
    job = db.one("SELECT * FROM job WHERE id = ?", (outcome["job_id"],))
    return dict(job) if job else None


def import_applications_export(db: Database, path: str | Path, *, confirm: str,
                               dry_run: bool = False, assume_applied: bool = False,
                               actor: str = "user") -> dict[str, Any]:
    """Import a candidate-provided application history.

    Rows are matched to stored Naukri jobs by job id, URL, then company+title.
    A missing job is only created when the row carries a real Naukri link or job
    reference; nothing is guessed. Statuses are recorded exactly as reported.
    """
    if confirm != IMPORT_PHRASE:
        raise NaukriImportError(
            f"application import requires confirm='{IMPORT_PHRASE}' after reviewing the file"
        )
    from .tracker import import_application, record_signal, SIGNAL_STATUS, SIGNAL_EVENT_ONLY

    source = Path(path).expanduser()
    rows = read_application_rows(source)
    if not rows:
        raise NaukriImportError("the application export contains no rows")
    source_label = f"candidate-supplied Naukri application export ({source.name})"

    created: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for index, raw_row in enumerate(rows, start=1):
        row = _canonical_row(raw_row)
        title = row.get("title")
        company = row.get("company")
        if not (title and company) and not row.get("job_ref") and not row.get("url"):
            skipped.append({"row": index, "reason": "no company/title, job id or URL"})
            continue
        status_text = (row.get("status") or "").strip().lower()
        if not status_text and not row.get("applied_on") and not assume_applied:
            skipped.append({
                "row": index,
                "reason": "row states neither a status nor an applied date; pass "
                          "--assume-applied only if this is an applied-jobs export",
            })
            continue
        signal = STATUS_ALIASES.get(status_text)
        signal = signal if signal in SIGNAL_STATUS or signal in SIGNAL_EVENT_ONLY else None
        if not signal:
            signal = "submitted"
        job = _find_job_for_row(db, row)
        if job is None:
            if dry_run:
                skipped.append({"row": index, "reason": "job not stored; would create a stub"})
                continue
            job = _job_from_application_row(db, row)
        if job is None:
            skipped.append({"row": index, "reason": "job could not be matched or created"})
            continue
        existing = db.one("SELECT * FROM application WHERE job_id = ?", (job["id"],))
        if existing:
            if dry_run:
                updated.append({"row": index, "application_id": existing["id"],
                                "signal": signal, "job_id": job["id"]})
                continue
            result = record_signal(
                db, existing["id"], signal,
                evidence=f"naukri-export:{source.name}:{index}",
                note=f"{source_label} lists this application as {status_text or 'applied'}",
                actor=actor,
            )
            updated.append({"row": index, "application_id": existing["id"], **result})
            continue
        if dry_run:
            created.append({"row": index, "job_id": job["id"], "signal": signal})
            continue
        target = CREATE_STATUS.get(signal, "APPLIED")
        applied_on = _parse_export_date(row.get("applied_on"))
        confirmation = (
            f"{source_label} lists this application as {status_text or 'applied'}"
            + (f" on {applied_on}" if applied_on else "")
        )
        result = import_application(
            db, job["id"], status=target, source=source_label, applied_on=applied_on,
            confirmation=confirmation, notes=row.get("notes"), actor=actor,
        )
        created.append({"row": index, "job_id": job["id"], "status": target, **result})

    if not dry_run:
        db.audit("naukri.applications_imported", "preference", "naukri_application_import",
                 {"created": len(created), "updated": len(updated), "skipped": len(skipped),
                  "file": source.name}, actor=actor)
    return {
        "source_file": source.name,
        "rows": len(rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "dry_run": dry_run,
    }


# ------------------------------------------------------------------- full JD
_COMPANY_SUFFIXES = (
    "pvt", "pvt.", "ltd", "ltd.", "limited", "private", "inc", "inc.", "llc",
    "corp", "corp.", "corporation", "co", "co.", "company", "plc", "llp",
)
_STOP_TITLE_WORDS = {"and", "the", "for", "with", "of", "at", "in", "to"}


def _company_present(company: str, text: str) -> bool:
    tokens = [token for token in token_set(company)
              if token not in {suffix.strip(".") for suffix in _COMPANY_SUFFIXES}]
    if not tokens:
        tokens = list(token_set(company))
    if not tokens:
        return False
    lowered = text.casefold()
    return all(re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", lowered)
               for token in tokens)


def _title_present(title: str, text: str) -> bool:
    normalized = normalize_title(title)
    if not normalized:
        return False
    lowered = text.casefold()
    if re.search(rf"(?<![a-z0-9]){re.escape(normalized)}(?![a-z0-9])", lowered):
        return True
    tokens = [token for token in normalized.split() if token not in _STOP_TITLE_WORDS]
    if not tokens:
        return False
    hits = sum(
        1 for token in tokens
        if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", lowered)
    )
    return hits / len(tokens) >= 0.8


def _location_present(location: str, text: str) -> bool:
    lowered = text.casefold()
    parts = [part.strip() for part in location.split(",") if part.strip()]
    if not parts:
        return False
    city = parts[0].casefold()
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(city)}(?![a-z0-9])", lowered))


def _document_job_ref(text: str) -> str | None:
    match = re.search(
        r"(?:job\s*(?:id|ref(?:erence)?)|naukri\s*(?:job\s*)?id)\s*[:#\-]?\s*(\d{5,})",
        text, re.I,
    )
    return match.group(1) if match else None


def verify_full_jd(job: dict[str, Any], text: str) -> dict[str, Any]:
    """Check that a candidate-supplied document really belongs to this job."""
    problems: list[str] = []
    if len(text.strip()) < 200:
        problems.append("the document is too short to be a full job description")
    if not _company_present(job.get("company_name") or "", text):
        problems.append(f"company {job.get('company_name')!r} is not named in the document")
    if not _title_present(job.get("title") or "", text):
        problems.append(f"designation {job.get('title')!r} is not named in the document")
    location = job.get("location") or ""
    if location and not _location_present(location, text):
        problems.append(f"location {location!r} is not named in the document")

    stored_ref = job.get("source_job_ref")
    found_ref = _document_job_ref(text)
    if stored_ref:
        if found_ref and found_ref != stored_ref:
            problems.append(
                f"document job id {found_ref} does not match the stored id {stored_ref}"
            )
        elif not found_ref and stored_ref not in text:
            # The identity is still proven by company + title + location, but the
            # caller should know the id itself was not present.
            problems.append(f"job id {stored_ref} is not printed in the document")
    return {"ok": not problems, "problems": problems,
            "job_ref_in_document": found_ref}


def _naukri_url(url: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    return parts.scheme in {"http", "https"} and (
        host == "naukri.com" or host.endswith(".naukri.com")
    )


def import_full_jd(db: Database, *, job_id: str | None = None,
                   job_ref: str | None = None, path: str | Path | None = None,
                   text: str | None = None, official_url: str | None = None,
                   confirm: str, actor: str = "user") -> dict[str, Any]:
    """Replace an alert excerpt with the full posting the candidate supplied."""
    if confirm != IMPORT_PHRASE:
        raise NaukriImportError(f"full JD import requires confirm='{IMPORT_PHRASE}'")
    if bool(path) == bool(text):
        raise NaukriImportError("provide exactly one of --file or --text")
    if job_id:
        job = get_job(db, job_id)
    elif job_ref:
        row = db.one(
            "SELECT id FROM job WHERE source_job_ref = ? AND source_platform = 'naukri' "
            "ORDER BY discovered_at DESC LIMIT 1", (job_ref,))
        job = get_job(db, row["id"]) if row else None
    else:
        raise NaukriImportError("provide --job-id or --job-ref")
    if not job:
        raise NaukriImportError("Naukri job not found for the supplied identifier")
    if job.get("source_platform") != "naukri":
        raise NaukriImportError("this job is not a Naukri record")

    document = sanitize_text(text, 40000) if text else read_document(path)  # type: ignore[arg-type]
    verification = verify_full_jd(job, document)
    if not verification["ok"]:
        raise NaukriImportError(
            "full description rejected; it could not be verified for this job: "
            + "; ".join(verification["problems"])
        )
    patch: dict[str, Any] = {"description": document}
    if official_url:
        if not _naukri_url(official_url):
            raise NaukriImportError("--url must be a naukri.com posting URL")
        patch["official_url"] = official_url
        patch["application_url"] = official_url
    result = update_job_details(db, job["id"], patch)

    from .matching import analyze_job
    from .profile import load_evidence
    from .requirements import extract_requirements, save_requirements
    from .store import candidate_preferences

    save_requirements(db, job["id"],
                      extract_requirements(document, job.get("title") or ""))
    match_result = None
    evidence, profile_status = load_evidence(db, get_settings_safe())
    if evidence is not None:
        match_result = analyze_job(
            db, job["id"], evidence,
            preferences=candidate_preferences(db),
        )
    db.audit("naukri.full_jd_imported", "job", job["id"],
             {"chars": len(document), "job_ref_in_document":
              verification["job_ref_in_document"]}, actor=actor)
    return {
        **result,
        "verification": verification,
        "requirements": {
            "mandatory": len(load_requirements(db, job["id"]).mandatory),
            "preferred": len(load_requirements(db, job["id"]).preferred),
        },
        "match": {"score": match_result["score"], "verdict": match_result["verdict"]}
        if match_result else None,
        "profile_status": profile_status.get("source"),
    }


def get_settings_safe():
    from .config import get_settings

    return get_settings()


# ------------------------------------------------------------------ easy apply
def prepare_easy_apply(db: Database, settings, job_id: str, *,
                       with_resume: bool = False,
                       actor: str = "user") -> dict[str, Any]:
    """Build the Apply / Easy Apply package. Submission stays manual."""
    from .application_assistant import prepare_application
    from .tracker import create_application, transition

    job = get_job(db, job_id)
    if not job:
        raise ValueError(f"job not found: {job_id}")
    if job.get("source_platform") != "naukri":
        raise ValueError("this job is not a Naukri record")

    existing = db.one("SELECT * FROM application WHERE job_id = ?", (job_id,))
    if existing:
        application = dict(existing)
        created = False
    else:
        outcome = create_application(
            db, job_id,
            notes="Naukri Apply/Easy Apply preparation. Submission is completed by the candidate.",
        )
        application = outcome["application"]
        created = True
    db.execute(
        "UPDATE application SET application_route = ?, job_url = ?, updated_at = ? WHERE id = ?",
        ("naukri_easy_apply", job.get("application_url") or job.get("official_url"),
         now_iso(), application["id"]),
    )
    try:
        transition(db, application["id"], "APPLICATION_READY",
                   note="Naukri application package prepared for manual submission.",
                   actor=actor)
    except ValueError:
        pass
    prep = prepare_application(db, settings, application["id"])

    resume: dict[str, Any] = {"status": "not_requested"}
    if with_resume:
        resume = _prepare_resume(db, settings, application["id"], actor=actor)

    profile = imported_profile_fields(db)
    answer_helper = {
        key: profile[key]
        for key in ("name", "headline", "experience", "current_company", "location",
                    "notice_period")
        if profile.get(key)
    }
    official_url = job.get("application_url") or job.get("official_url")
    return {
        "application_id": application["id"],
        "job_id": job_id,
        "created": created,
        "company": job["company_name"],
        "title": job["title"],
        "official_url": official_url,
        "route": "naukri_easy_apply",
        "submission": "manual — open the official URL and submit yourself",
        "prep_status": prep["status"],
        "checklist": prep["checklist"],
        "questions": prep["questions"],
        "profile_fields_from_import": answer_helper,
        "resume": resume,
    }


def _prepare_resume(db: Database, settings, application_id: str, *,
                    actor: str = "user") -> dict[str, Any]:
    try:
        from integrations.resume_harness import ResumeHarnessConnector
        from integrations.resume_harness.generate import HarnessRunner, prepare
    except Exception as exc:  # noqa: BLE001 - optional integration
        return {"status": "blocked", "error": str(exc)[:300]}
    connector = ResumeHarnessConnector(
        harness_dir=settings.resume_harness_dir,
        python=settings.resume_harness_python,
        person=settings.resume_harness_person or None,
    )
    try:
        person = connector.resolve_person()
        runner = HarnessRunner(harness_dir=settings.resume_harness_dir,
                               python=settings.resume_harness_python)
        result = prepare(db, application_id, person=person, runner=runner,
                         settings=settings)
    except Exception as exc:  # noqa: BLE001 - optional integration; report, never crash
        db.audit("naukri.resume_prepare_failed", "application", application_id,
                 {"error": str(exc)[:300]}, actor=actor)
        return {"status": "blocked", "error": str(exc)[:300]}
    result.pop("packet", None)
    return {"status": "prepared", **result}


def record_outcome(db: Database, application_id: str, *, status: str,
                   evidence: str | None = None, note: str | None = None,
                   actor: str = "user") -> dict[str, Any]:
    """Record a Apply/Easy Apply outcome the candidate actually completed."""
    from .tracker import transition

    return transition(db, application_id, status, note=note,
                      confirmation=evidence, actor=actor)


# ------------------------------------------------------------------ browser
def open_page(target: str = "account", *, url: str | None = None,
              opener: Callable[[str], bool] | None = None) -> dict[str, Any]:
    """Open an official Naukri page in the candidate's own browser.

    No request is made by CareerPilot: the candidate logs in and interacts with
    the page themselves.
    """
    if url:
        link = url
    else:
        key = (target or "account").lower()
        if key not in OFFICIAL_PAGES:
            raise ValueError(
                f"unknown page {target!r}; choose one of: {', '.join(sorted(OFFICIAL_PAGES))}"
            )
        link = OFFICIAL_PAGES[key]
    open_it = opener or webbrowser.open
    opened = False
    try:
        opened = bool(open_it(link))
    except Exception:  # noqa: BLE001 - a headless host simply gets the URL
        opened = False
    return {
        "url": link,
        "opened": opened,
        "note": "Log in and act yourself; CareerPilot never requests this page.",
    }
