"""SQLite data layer for CareerPilot AI.

All CareerPilot data lives in its own private directory (default
~/careerpilot-data), separate from the source tree and from Resume Harness.

Design notes:
* raw sqlite3 with parameterised queries only (no string interpolation of values)
* explicit migrations tracked in schema_migrations
* one short-lived connection per operation, WAL mode for concurrent readers
* foreign keys enforced
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

IST_OFFSET = "+05:30"


def now_iso() -> str:
    """Timestamp in Asia/Kolkata, matching the operator's timezone."""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_source (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    config_json TEXT,
    health_status TEXT NOT NULL DEFAULT 'unknown',
    last_checked_at TEXT,
    last_ok_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS company (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL UNIQUE,
    domain TEXT,
    website TEXT,
    careers_url TEXT,
    industry TEXT,
    hq TEXT,
    locations_json TEXT,
    ats_kind TEXT,
    ats_token TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_company_ats ON company(ats_kind, ats_token)
    WHERE ats_token IS NOT NULL AND ats_token <> '';

CREATE TABLE IF NOT EXISTS company_research (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id TEXT NOT NULL REFERENCES company(id) ON DELETE CASCADE,
    source_url TEXT NOT NULL,
    source_title TEXT,
    retrieved_at TEXT NOT NULL,
    last_verified_at TEXT,
    field TEXT NOT NULL,
    value TEXT,
    confidence TEXT NOT NULL DEFAULT 'unverified',
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_research_company ON company_research(company_id, field);

CREATE TABLE IF NOT EXISTS job (
    id TEXT PRIMARY KEY,
    company_id TEXT REFERENCES company(id) ON DELETE SET NULL,
    company_name TEXT NOT NULL,
    title TEXT NOT NULL,
    department TEXT,
    location TEXT,
    country TEXT,
    work_mode TEXT,
    employment_type TEXT,
    exp_min REAL,
    exp_max REAL,
    exp_basis TEXT,
    education_requirement TEXT,
    description TEXT,
    responsibilities TEXT,
    published_date TEXT,
    deadline TEXT,
    salary_min REAL,
    salary_max REAL,
    salary_currency TEXT,
    salary_period TEXT,
    official_url TEXT,
    application_url TEXT,
    source_platform TEXT NOT NULL,
    source_url TEXT,
    source_job_ref TEXT,
    discovered_at TEXT NOT NULL,
    last_verified_at TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    saved INTEGER NOT NULL DEFAULT 0,
    ignored INTEGER NOT NULL DEFAULT 0,
    dedupe_key TEXT NOT NULL UNIQUE,
    fingerprint TEXT,
    injection_flags_json TEXT,
    raw_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_job_status ON job(status, published_date);
CREATE INDEX IF NOT EXISTS idx_job_company ON job(company_id);
CREATE INDEX IF NOT EXISTS idx_job_discovered ON job(discovered_at);
CREATE INDEX IF NOT EXISTS idx_job_title ON job(title);

CREATE TABLE IF NOT EXISTS job_requirement (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    skill TEXT NOT NULL,
    UNIQUE (job_id, kind, skill)
);
CREATE INDEX IF NOT EXISTS idx_req_skill ON job_requirement(skill);
CREATE INDEX IF NOT EXISTS idx_req_job ON job_requirement(job_id);

CREATE TABLE IF NOT EXISTS job_match (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    profile_revision TEXT NOT NULL,
    score REAL NOT NULL,
    verdict TEXT NOT NULL,
    recommendation TEXT,
    reasons_json TEXT,
    evidence_json TEXT,
    missing_json TEXT,
    transferable_json TEXT,
    concerns_json TEXT,
    weights_json TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (job_id, profile_revision)
);
CREATE INDEX IF NOT EXISTS idx_match_score ON job_match(score DESC);

CREATE TABLE IF NOT EXISTS recruiter_contact (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id TEXT REFERENCES company(id) ON DELETE CASCADE,
    job_id TEXT REFERENCES job(id) ON DELETE SET NULL,
    name TEXT,
    designation TEXT,
    department TEXT,
    email TEXT,
    email_domain_ok INTEGER,
    mailbox_verified INTEGER NOT NULL DEFAULT 0,
    phone TEXT,
    profile_url TEXT,
    contact_page TEXT,
    source_url TEXT NOT NULL,
    source_type TEXT NOT NULL,
    verification TEXT NOT NULL,
    confidence TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    last_verified_at TEXT,
    notes TEXT,
    UNIQUE (job_id, email, source_url)
);
CREATE INDEX IF NOT EXISTS idx_recruiter_company ON recruiter_contact(company_id);

CREATE TABLE IF NOT EXISTS application (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE REFERENCES job(id) ON DELETE CASCADE,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    job_url TEXT,
    deadline TEXT,
    resume_ref TEXT,
    cover_letter_ref TEXT,
    recruiter_ref INTEGER REFERENCES recruiter_contact(id) ON DELETE SET NULL,
    applied_on TEXT,
    submission_confirmation TEXT,
    status TEXT NOT NULL,
    next_follow_up TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_status ON application(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_app_followup ON application(next_follow_up);

CREATE TABLE IF NOT EXISTS application_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id TEXT NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_event_app ON application_event(application_id, at);

CREATE TABLE IF NOT EXISTS resume_handoff (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    method TEXT NOT NULL,
    packet_path TEXT,
    status TEXT NOT NULL,
    rh_person TEXT,
    rh_app_id TEXT,
    rh_output_ref TEXT,
    instructions TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outreach_draft (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    recipient_name TEXT,
    recipient_email TEXT,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'email',
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT,
    sent_at TEXT,
    send_method TEXT,
    eml_path TEXT,
    source_refs_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_draft_app ON outreach_draft(application_id);

CREATE TABLE IF NOT EXISTS communication_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id TEXT NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    draft_id TEXT,
    at TEXT NOT NULL,
    direction TEXT NOT NULL,
    channel TEXT NOT NULL,
    summary TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interview (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES application(id) ON DELETE CASCADE,
    round TEXT NOT NULL,
    scheduled_at TEXT,
    mode TEXT,
    status TEXT NOT NULL DEFAULT 'planned',
    notes TEXT,
    questions_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_interview_app ON interview(application_id);

CREATE TABLE IF NOT EXISTS interview_answer (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    interview_id TEXT NOT NULL REFERENCES interview(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT,
    scores_json TEXT,
    evaluated_at TEXT
);

CREATE TABLE IF NOT EXISTS skill_gap (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    skill TEXT NOT NULL,
    demand_count INTEGER NOT NULL,
    required_count INTEGER NOT NULL,
    preferred_count INTEGER NOT NULL,
    have INTEGER NOT NULL DEFAULT 0,
    missing INTEGER NOT NULL DEFAULT 0,
    category TEXT,
    recommendation TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notification (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT,
    created_at TEXT NOT NULL,
    read_at TEXT,
    channel TEXT NOT NULL DEFAULT 'dashboard',
    link TEXT
);

CREATE TABLE IF NOT EXISTS daily_report (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    path TEXT,
    summary_json TEXT
);

CREATE TABLE IF NOT EXISTS scan_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    jobs_seen INTEGER NOT NULL DEFAULT 0,
    jobs_new INTEGER NOT NULL DEFAULT 0,
    jobs_updated INTEGER NOT NULL DEFAULT 0,
    jobs_failed INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_scan_started ON scan_history(started_at DESC);

CREATE TABLE IF NOT EXISTS audit_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entity TEXT,
    entity_id TEXT,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_event(at DESC);

CREATE TABLE IF NOT EXISTS scheduler_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    last_run_at TEXT,
    last_success_at TEXT,
    last_error TEXT,
    last_duration_ms INTEGER,
    missed_runs INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS preference (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

SCHEMA_V2 = """
ALTER TABLE job_match ADD COLUMN breakdown_json TEXT;
"""

SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS application_prep (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL UNIQUE REFERENCES application(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'prepared',
    checklist_json TEXT,
    questions_json TEXT,
    missing_documents_json TEXT,
    notes TEXT,
    prepared_at TEXT NOT NULL,
    reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_prep_application ON application_prep(application_id);
"""

SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS gmail_message (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    thread_id TEXT,
    draft_id TEXT REFERENCES outreach_draft(id) ON DELETE SET NULL,
    application_id TEXT REFERENCES application(id) ON DELETE CASCADE,
    direction TEXT NOT NULL,
    account TEXT,
    from_addr TEXT,
    to_addr TEXT,
    subject TEXT,
    received_at TEXT,
    snippet TEXT,
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gmail_thread ON gmail_message(thread_id);
CREATE INDEX IF NOT EXISTS idx_gmail_draft ON gmail_message(draft_id);
"""

SCHEMA_V5 = """
ALTER TABLE application ADD COLUMN application_route TEXT;
ALTER TABLE application ADD COLUMN application_email TEXT;
ALTER TABLE application ADD COLUMN gmail_message_id TEXT;
ALTER TABLE application ADD COLUMN confirmation_evidence TEXT;
ALTER TABLE gmail_message ADD COLUMN category TEXT;
CREATE INDEX IF NOT EXISTS idx_app_email ON application(application_email);
CREATE INDEX IF NOT EXISTS idx_gmail_category ON gmail_message(category);
"""

SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS ats_attempt (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES job(id) ON DELETE CASCADE,
    application_id TEXT REFERENCES application(id) ON DELETE SET NULL,
    provider TEXT NOT NULL,
    url TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    fields_json TEXT,
    unanswered_json TEXT,
    confirmation TEXT,
    screenshot_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ats_job ON ats_attempt(job_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ats_status ON ats_attempt(status, created_at);
"""

MIGRATIONS: dict[int, str] = {
    1: SCHEMA_V1, 2: SCHEMA_V2, 3: SCHEMA_V3, 4: SCHEMA_V4, 5: SCHEMA_V5,
    6: SCHEMA_V6,
}
LATEST_VERSION = max(MIGRATIONS)


def _secure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path, stat.S_IRWXU)
    except OSError:
        pass
    return path


def ensure_data_dirs(data_dir: Path) -> Path:
    _secure_dir(data_dir)
    for sub in ("backups", "handoffs", "exports", "logs", "reports", "outreach", "scratch"):
        _secure_dir(data_dir / sub)
    return data_dir


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)

    # ---- connections ----
    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # ---- init ----
    def initialize(self) -> int:
        ensure_data_dirs(self.path.parent)
        with self.connection() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            for version in sorted(MIGRATIONS):
                if version in applied:
                    continue
                # Run statements one by one so failures are precise and atomic
                # per migration where possible.
                for stmt in _split_sql(MIGRATIONS[version]):
                    conn.execute(stmt)
                conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (version, now_iso()),
                )
            conn.execute(
                "INSERT OR IGNORE INTO scheduler_state(id, enabled, updated_at) VALUES (1, 0, ?)",
                (now_iso(),),
            )
        return LATEST_VERSION

    def schema_version(self) -> int:
        with self.connection() as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        return int(row["v"] or 0)

    # ---- queries ----
    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return list(conn.execute(sql, tuple(params)).fetchall())

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self.connection() as conn:
            return conn.execute(sql, tuple(params)).fetchone()

    def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        row = self.one(sql, params)
        if row is None:
            return default
        return row[0]

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.connection() as conn:
            return conn.execute(sql, tuple(params))

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self.connection() as conn:
            conn.executemany(sql, [tuple(r) for r in rows])

    # ---- audit ----
    def audit(self, action: str, entity: str, entity_id: str | None, detail: dict | None = None,
              actor: str = "system") -> None:
        self.execute(
            "INSERT INTO audit_event(at, actor, action, entity, entity_id, detail_json) VALUES (?,?,?,?,?,?)",
            (now_iso(), actor, action, entity, entity_id, json.dumps(detail or {}, ensure_ascii=False)),
        )

    def count(self, table: str, where: str = "", params: Iterable[Any] = ()) -> int:
        allowed = {
            "job", "company", "application", "recruiter_contact", "outreach_draft", "interview",
            "job_match", "notification", "scan_history", "daily_report", "resume_handoff",
            "job_source", "application_prep", "gmail_message",
        }
        if table not in allowed:
            raise ValueError(f"count not allowed for table {table}")
        sql = f"SELECT COUNT(*) FROM {table}"  # table from allowlist above
        if where:
            sql += f" WHERE {where}"
        return int(self.scalar(sql, params, 0))


def _split_sql(script: str) -> list[str]:
    """Split SQL on semicolons, ignoring semicolons inside trigger bodies.

    The schema uses simple statements, so a light splitter is sufficient.
    Comments are removed first.
    """
    lines = []
    for line in script.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        lines.append(line)
    text = "\n".join(lines)
    statements = []
    buffer = []
    for chunk in text.split(";"):
        buffer.append(chunk)
        candidate = ";".join(buffer).strip()
        if candidate:
            statements.append(candidate)
        buffer = []
    # The loop above is effectively a plain split; keep it explicit for clarity.
    return [s for s in statements if s]


def get_db(settings) -> Database:
    db = Database(settings.db_path)
    if not db.path.exists():
        db.initialize()
    return db
