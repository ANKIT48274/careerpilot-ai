"""Configuration loading for CareerPilot AI.

Secrets come from the environment (.env is loaded without extra dependencies).
Non-secret settings come from config/*.yaml.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader. Does not overwrite already-set variables."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key and not os.environ.get(key):
            os.environ[key] = value.strip().strip('"').strip("'")


_load_dotenv(PROJECT_ROOT / ".env")


def _read_yaml(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass(frozen=True)
class Settings:
    settings: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, Any] = field(default_factory=dict)
    companies: dict[str, Any] = field(default_factory=dict)
    roles: dict[str, Any] = field(default_factory=dict)
    data_dir: Path = field(default_factory=lambda: Path.home() / "careerpilot-data")

    @property
    def app(self) -> dict[str, Any]:
        return self.settings.get("app", {})

    def section(self, name: str) -> dict[str, Any]:
        return self.settings.get(name, {})

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.settings
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    # ---- environment ----
    @property
    def dashboard_user(self) -> str:
        return os.environ.get("CAREERPILOT_DASHBOARD_USER", "ankit")

    @property
    def dashboard_password(self) -> str:
        return os.environ.get("CAREERPILOT_DASHBOARD_PASSWORD", "")

    @property
    def session_secret(self) -> str:
        return os.environ.get("CAREERPILOT_SESSION_SECRET", "")

    @property
    def host(self) -> str:
        return os.environ.get("CAREERPILOT_HOST", "127.0.0.1")

    @property
    def port(self) -> int:
        try:
            return int(os.environ.get("CAREERPILOT_PORT", "8765"))
        except ValueError:
            return 8765

    @property
    def resume_harness_dir(self) -> Path:
        return Path(os.environ.get("RESUME_HARNESS_DIR", Path.home() / "resume-harness")).expanduser()

    @property
    def resume_harness_python(self) -> str:
        return os.environ.get("RESUME_HARNESS_PYTHON", "python3")

    @property
    def resume_harness_person(self) -> str:
        return os.environ.get("RESUME_HARNESS_PERSON", "")

    # ---- paths ----
    @property
    def db_path(self) -> Path:
        return self.data_dir / "careerpilot.db"

    def data_path(self, *parts: str) -> Path:
        return self.data_dir.joinpath(*parts)


def load_settings() -> Settings:
    data_dir = Path(
        os.environ.get("CAREERPILOT_DATA_DIR", Path.home() / "careerpilot-data")
    ).expanduser()
    return Settings(
        settings=_read_yaml("settings.yaml"),
        sources=_read_yaml("sources.yaml"),
        companies=_read_yaml("companies.yaml"),
        roles=_read_yaml("roles.yaml"),
        data_dir=data_dir,
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings() -> None:
    """Test helper: forget the cached settings object."""
    global _settings
    _settings = None
