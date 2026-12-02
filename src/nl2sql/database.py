"""Read-only query execution against PostgreSQL.

Every query goes through `SqlValidator` first and the *regenerated* SQL is what runs. The
connection then adds three more layers: the `nl2sql_ro` role (column-level SELECT grants
only), a READ ONLY transaction with a statement timeout, and a server-side cursor so a huge
result is never pulled into memory.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import psycopg
from psycopg import errors as pg_errors

from nl2sql.config import Settings
from nl2sql.validator import SqlValidator, ValidationResult

if TYPE_CHECKING:
    import pandas as pd


class QueryRejected(Exception):
    """The validator refused the SQL. Nothing was sent to the database."""

    def __init__(self, verdict: ValidationResult) -> None:
        super().__init__(verdict.message)
        self.verdict = verdict


class QueryFailed(Exception):
    """The database could not run (or refused) SQL that passed validation."""

    def __init__(self, message: str, *, timed_out: bool = False) -> None:
        super().__init__(message)
        self.timed_out = timed_out


@dataclass(frozen=True)
class QueryResult:
    sql: str  # the SQL that actually ran (normalized by the validator)
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool  # more rows existed than the row cap
    elapsed_ms: float

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def to_dataframe(self) -> pd.DataFrame:
        import pandas as pd

        frame = pd.DataFrame(list(self.rows), columns=list(self.columns))
        for name in frame.columns:  # Decimal columns become floats so charts and sorting work
            if frame[name].map(lambda v: isinstance(v, Decimal)).any():
                frame[name] = frame[name].map(lambda v: None if v is None else float(v))
        return frame

    def preview(self, limit: int) -> dict[str, Any]:
        """JSON-safe summary handed to the model. The UI gets the full result instead."""
        return {
            "columns": list(self.columns),
            "rows": [[jsonable(v) for v in row] for row in self.rows[:limit]],
            "rows_returned": self.row_count,
            "rows_shown": min(limit, self.row_count),
            "truncated_at_row_cap": self.truncated,
        }


def jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "<binary>"
    return value


class ReadOnlyDatabase:
    def __init__(self, settings: Settings, validator: SqlValidator) -> None:
        self.settings = settings
        self.validator = validator

    def run(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
        """Validate, then execute. Raises QueryRejected or QueryFailed."""
        verdict = self.validator.validate(sql)
        if not verdict.ok or verdict.sql is None:
            raise QueryRejected(verdict)
        return self._execute(verdict.sql, max_rows or self.settings.max_rows)

    def _execute(self, sql: str, max_rows: int) -> QueryResult:
        timeout = self.settings.statement_timeout_ms
        options = (
            f"-c statement_timeout={timeout} -c lock_timeout=2000 "
            "-c idle_in_transaction_session_timeout=10000 -c default_transaction_read_only=on"
        )
        started = time.perf_counter()
        try:
            with psycopg.connect(
                self.settings.dsn("ro"), options=options, autocommit=False
            ) as conn:
                conn.read_only = True  # BEGIN READ ONLY
                with conn.cursor(name="nl2sql_query") as cur:  # server-side cursor
                    cur.execute(sql)  # type: ignore[arg-type]  # validated, regenerated text
                    fetched = cur.fetchmany(max_rows + 1)
                    columns = tuple(col.name for col in (cur.description or ()))
                conn.rollback()
        except pg_errors.QueryCanceled as exc:
            raise QueryFailed(
                f"The query was stopped after {timeout / 1000:g}s. Make it cheaper "
                "(filter earlier, aggregate, avoid cartesian joins).",
                timed_out=True,
            ) from exc
        except pg_errors.InsufficientPrivilege as exc:
            raise QueryFailed(
                "Permission denied: the query touches data that is not available."
            ) from exc
        except psycopg.Error as exc:
            detail = exc.diag.message_primary or str(exc).splitlines()[0]
            raise QueryFailed(f"Database error: {detail}") from exc

        truncated = len(fetched) > max_rows
        rows = tuple(tuple(r) for r in fetched[:max_rows])
        return QueryResult(sql, columns, rows, truncated, (time.perf_counter() - started) * 1000)
