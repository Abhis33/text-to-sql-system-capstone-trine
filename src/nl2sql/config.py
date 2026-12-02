"""Runtime settings, read from environment variables and an optional local .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo

PROJECT_ROOT = Path(os.environ.get("NL2SQL_HOME") or Path(__file__).resolve().parents[2])


class ConfigError(RuntimeError):
    """A required setting is missing."""


def _get(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return default if value is None or not value.strip() else value.strip()


@dataclass(frozen=True)
class Settings:
    db_host: str
    db_port: int
    db_name: str
    admin_user: str
    admin_password: str
    ro_user: str
    ro_password: str
    model: str | None
    temperature: float | None
    max_rows: int
    statement_timeout_ms: int
    reference_date: date | None
    catalog_path: Path
    preview_rows: int = 30  # result rows shown to the model; the UI always gets all of them
    max_turns: int = 8  # model/tool round trips allowed per question

    @classmethod
    def from_env(cls) -> Settings:
        """Load `.env` (without overriding real environment variables) and build settings."""
        load_dotenv(PROJECT_ROOT / ".env", override=False)
        reference = _get("NL2SQL_REFERENCE_DATE")
        temperature = _get("NL2SQL_TEMPERATURE")
        return cls(
            db_host=_get("POSTGRES_HOST", "127.0.0.1"),
            db_port=int(_get("POSTGRES_PORT", "5433")),
            db_name=_get("POSTGRES_DB", "nl2sql"),
            admin_user=_get("POSTGRES_USER", "postgres"),
            admin_password=_get("POSTGRES_PASSWORD", ""),
            ro_user=_get("NL2SQL_RO_USER", "nl2sql_ro"),
            ro_password=_get("NL2SQL_RO_PASSWORD", ""),
            model=_get("NL2SQL_MODEL"),
            temperature=float(temperature) if temperature else None,
            max_rows=int(_get("NL2SQL_MAX_ROWS", "500")),
            statement_timeout_ms=int(_get("NL2SQL_STATEMENT_TIMEOUT_MS", "5000")),
            reference_date=date.fromisoformat(reference) if reference else None,
            catalog_path=PROJECT_ROOT / "config" / "catalog.yaml",
        )

    def dsn(self, role: Literal["ro", "admin"] = "ro") -> str:
        """libpq connection string for the read-only application role or the admin role."""
        user, password = (
            (self.ro_user, self.ro_password)
            if role == "ro"
            else (self.admin_user, self.admin_password)
        )
        if not password:
            name = "NL2SQL_RO_PASSWORD" if role == "ro" else "POSTGRES_PASSWORD"
            raise ConfigError(f"{name} is not set. Copy .env.example to .env and edit it.")
        return make_conninfo(
            host=self.db_host,
            port=self.db_port,
            dbname=self.db_name,
            user=user,
            password=password,
            connect_timeout=5,
        )
