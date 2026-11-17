"""Backup, restore, export and deletion controls for CareerPilot data."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .db import LATEST_VERSION, Database, now_iso

EXCLUDE_DIRS = {"backups", "scratch", "exports"}
EXCLUDE_FILES = {"careerpilot.db-wal", "careerpilot.db-shm", "daily.lock"}
TABLES = [
    "company", "company_research", "job", "job_requirement", "job_match", "recruiter_contact",
    "application", "application_event", "resume_handoff", "outreach_draft", "communication_log",
    "interview", "interview_answer", "skill_gap", "notification", "daily_report", "scan_history",
    "audit_event", "preference", "job_source", "application_prep", "gmail_message",
]


def create_backup(db: Database, settings, *, label: str = "") -> dict[str, Any]:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"careerpilot-backup-{stamp}{('-'+label) if label else ''}.zip"
    backup_dir = Path(settings.data_dir) / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = backup_dir / name
    data_dir = Path(settings.data_dir)

    with tempfile.TemporaryDirectory(prefix="cp-backup-") as tmp:
        tmp_path = Path(tmp)
        db_copy = tmp_path / "careerpilot.db"
        src = sqlite3.connect(db.path)
        dst = sqlite3.connect(db_copy)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        manifest = {
            "created_at": now_iso(),
            "schema_version": db.schema_version(),
            "latest_version": LATEST_VERSION,
            "counts": {t: int(db.scalar(f"SELECT COUNT(*) FROM {t}", default=0)) for t in TABLES},
            "source": "careerpilot-ai",
        }
        (tmp_path / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_copy, "careerpilot.db")
            zf.write(tmp_path / "manifest.json", "manifest.json")
            for folder in ("handoffs", "reports", "outreach", "logs"):
                base = data_dir / folder
                if not base.exists():
                    continue
                for path in base.rglob("*"):
                    if path.is_file():
                        zf.write(path, str(path.relative_to(data_dir)))
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    ok = verify_backup(target)
    db.audit("backup.created", "data", None, {"path": str(target), "verified": ok})
    return {"path": str(target), "verified": ok, "size_bytes": target.stat().st_size}


def verify_backup(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            names = set(zf.namelist())
            return bad is None and "careerpilot.db" in names and "manifest.json" in names
    except (zipfile.BadZipFile, OSError):
        return False


def restore_backup(settings, backup_path: Path, *, confirm: str) -> dict[str, Any]:
    if confirm != "RESTORE":
        raise ValueError("Restore requires confirm='RESTORE'.")
    backup_path = Path(backup_path).expanduser()
    if not backup_path.exists() or not verify_backup(backup_path):
        raise ValueError("Backup file is missing or invalid.")
    data_dir = Path(settings.data_dir)
    db = Database(data_dir / "careerpilot.db")
    safety = create_backup(db, settings, label="pre-restore") if db.path.exists() else None

    staging = Path(tempfile.mkdtemp(prefix="cp-restore-"))
    with zipfile.ZipFile(backup_path) as zf:
        for member in zf.namelist():
            if member.startswith("/") or ".." in Path(member).parts:
                raise ValueError("unsafe path in backup archive")
            zf.extract(member, staging)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    previous = data_dir.with_name(data_dir.name + f".pre-restore-{stamp}")
    if data_dir.exists():
        data_dir.rename(previous)
    restored = data_dir
    restored.mkdir(parents=True, exist_ok=True, mode=0o700)
    for item in staging.iterdir():
        if item.name == "manifest.json":
            continue
        if item.is_dir():
            shutil.copytree(item, restored / item.name)
        else:
            shutil.copy2(item, restored / item.name)
    for folder in ("backups", "handoffs", "exports", "logs", "reports", "outreach", "scratch"):
        (restored / folder).mkdir(parents=True, exist_ok=True)
    if previous.exists():
        # Preserve the previous backups inside the restored tree.
        old_backups = previous / "backups"
        if old_backups.exists():
            for path in old_backups.iterdir():
                shutil.copy2(path, restored / "backups" / path.name)
        shutil.rmtree(previous, ignore_errors=True)
    Database(restored / "careerpilot.db").initialize()
    return {"restored": True, "path": str(restored), "safety_backup": safety["path"] if safety else None}


def export_data(db: Database, settings) -> dict[str, Any]:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(settings.data_dir) / "exports"
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = out_dir / f"careerpilot-export-{stamp}.json"
    payload: dict[str, Any] = {"exported_at": now_iso(), "schema_version": db.schema_version(), "tables": {}}
    for table in TABLES:
        payload["tables"][table] = [dict(r) for r in db.query(f"SELECT * FROM {table}")]  # noqa: S608 - allowlist
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    db.audit("data.exported", "data", None, {"path": str(path)})
    return {"path": str(path), "tables": len(payload["tables"]), "size_bytes": path.stat().st_size}


def delete_all_data(db: Database, settings, *, confirm: str) -> dict[str, Any]:
    if confirm != "DELETE ALL CAREERPILOT DATA":
        raise ValueError("Deletion requires the exact phrase 'DELETE ALL CAREERPILOT DATA'.")
    safety = create_backup(db, settings, label="pre-delete")
    data_dir = Path(settings.data_dir)
    if not str(data_dir).startswith(str(Path.home())):
        raise ValueError("Refusing to delete a data directory outside the home directory.")
    shutil.rmtree(data_dir)
    return {"deleted": True, "safety_backup": safety["path"]}
