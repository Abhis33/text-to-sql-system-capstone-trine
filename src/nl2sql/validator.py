"""SQL validation: the gate between model-written SQL and the database.

Defence in depth. This is the first of four layers; the others are the read-only Postgres
role with column-level grants, read-only transactions with a statement timeout, and a
server-side cursor that caps returned rows (see docs/architecture.md).

What the validator guarantees when `ValidationResult.ok` is true:
  * exactly one statement, and it is a SELECT (CTEs, set operations allowed)
  * no data-changing or administrative node anywhere in the tree, including inside CTEs
  * every table is an exposed catalog table; no system catalogs, no table functions
    other than generate_series
  * every column resolves against the *exposed* schema, so a hidden column cannot resolve
  * `SELECT *` never expands to a hidden column
  * only allowlisted functions
  * `ValidationResult.sql` is regenerated from the validated tree. That regenerated text is
    what gets executed, never the model's original string, so the database parses exactly
    what was validated.

Any unexpected exception fails closed.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope
from sqlglot.schema import MappingSchema

from nl2sql.catalog import Catalog

logger = logging.getLogger(__name__)
logging.getLogger("sqlglot").setLevel(
    logging.ERROR
)  # rejected input triggers "unsupported syntax" noise

DIALECT = "postgres"


class Code(str, Enum):
    """Stable machine-readable violation codes. Tests and evaluation results use these."""

    EMPTY = "EMPTY"
    TOO_LONG = "TOO_LONG"
    PARSE_ERROR = "PARSE_ERROR"
    MULTIPLE_STATEMENTS = "MULTIPLE_STATEMENTS"
    NOT_SELECT = "NOT_SELECT"
    WRITE_OPERATION = "WRITE_OPERATION"
    SYSTEM_TABLE = "SYSTEM_TABLE"
    TABLE_NOT_AVAILABLE = "TABLE_NOT_AVAILABLE"
    TABLE_FUNCTION = "TABLE_FUNCTION"
    CTE_NAME_CONFLICT = "CTE_NAME_CONFLICT"
    COLUMN_NOT_AVAILABLE = "COLUMN_NOT_AVAILABLE"
    STAR_NOT_ALLOWED = "STAR_NOT_ALLOWED"
    FUNCTION_NOT_ALLOWED = "FUNCTION_NOT_ALLOWED"
    NONDETERMINISTIC_FUNCTION = "NONDETERMINISTIC_FUNCTION"
    TOO_COMPLEX = "TOO_COMPLEX"
    VALIDATION_ERROR = "VALIDATION_ERROR"


@dataclass(frozen=True)
class Violation:
    code: Code
    # Safe to show to the model and the user. Never names a hidden object that the caller
    # did not already name, so the validator is not an oracle for the hidden schema.
    message: str

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True)
class ValidationResult:
    sql: str | None  # normalized SQL to execute; None unless ok
    violations: tuple[Violation, ...] = ()
    tables: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.violations

    @property
    def codes(self) -> set[Code]:
        return {v.code for v in self.violations}

    @property
    def message(self) -> str:
        return " ".join(v.message for v in self.violations)


# Functions sqlglot does not model (they parse as Anonymous) that are safe for reporting.
DEFAULT_ALLOWED_FUNCTIONS = frozenset(
    {"age", "every", "lpad", "rpad", "btrim", "reverse", "translate"}
)


@dataclass(frozen=True)
class Policy:
    max_sql_chars: int = 4000
    max_table_refs: int = 10
    allowed_functions: frozenset[str] = DEFAULT_ALLOWED_FUNCTIONS
    # The sample data ends in 2005. Results that depend on today's real date would be empty
    # and would change from day to day, so the model must use the reference date instead.
    forbid_current_time: bool = True


# Nodes that must not appear anywhere in the tree (a CTE can hide DELETE ... RETURNING).
_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.TruncateTable, exp.Copy, exp.Grant, exp.Revoke, exp.Set, exp.Command, exp.Into,
    exp.Lock, exp.Use, exp.Transaction, exp.Commit, exp.Rollback, exp.Pragma, exp.Describe,
    exp.Analyze, exp.Kill, exp.Declare,
)  # fmt: skip
_SYSTEM_INFO_FUNCS: tuple[type[exp.Expression], ...] = (
    exp.CurrentUser, exp.SessionUser, exp.CurrentVersion, exp.CurrentDatabase,
    exp.CurrentSchema, exp.CurrentCatalog,
)  # fmt: skip
_TIME_FUNCS: tuple[type[exp.Expression], ...] = (
    exp.CurrentDate, exp.CurrentTime, exp.CurrentTimestamp, exp.Localtime, exp.Localtimestamp,
    exp.Rand,
)  # fmt: skip
_ALLOWED_TABLE_FUNCS = (exp.GenerateSeries, exp.ExplodingGenerateSeries)
_SYSTEM_SCHEMAS = {"pg_catalog", "information_schema"}
_COLUMN_IN_ERROR = re.compile(r"[Cc]olumn '?([\w.]+)'?")


class SqlValidator:
    def __init__(self, catalog: Catalog, policy: Policy | None = None) -> None:
        self.catalog = catalog
        self.policy = policy or Policy()
        # Columns resolve against the EXPOSED schema only.
        self._exposed = MappingSchema(
            {t: {c: "text" for c in cols} for t, cols in catalog.exposed_schema().items()},
            dialect=DIALECT,
        )

    def validate(self, sql: str) -> ValidationResult:
        try:
            return self._validate(sql)
        except Exception:  # fail closed: never let an analysis bug become a pass
            logger.exception("validator crashed")
            return _fail(Code.VALIDATION_ERROR, "The query could not be checked safely.")

    # ------------------------------------------------------------------------------------
    def _validate(self, sql: str) -> ValidationResult:
        text = (sql or "").strip()
        if not text:
            return _fail(Code.EMPTY, "The query is empty.")
        if len(text) > self.policy.max_sql_chars:
            return _fail(
                Code.TOO_LONG, f"The query is longer than {self.policy.max_sql_chars} characters."
            )

        try:
            statements = [s for s in sqlglot.parse(text, read=DIALECT) if s is not None]
        except SqlglotError as exc:
            return _fail(Code.PARSE_ERROR, f"SQL syntax error: {_first_line(exc)}")
        if not statements:
            return _fail(Code.EMPTY, "The query is empty.")
        if len(statements) > 1:
            return _fail(Code.MULTIPLE_STATEMENTS, "Only one SQL statement may be run at a time.")

        root = statements[0]
        while isinstance(root, exp.Subquery):  # "(SELECT ...)"
            root = root.this
        if not isinstance(root, (exp.Select, exp.SetOperation)):
            return _fail(Code.NOT_SELECT, "Only a single read-only SELECT query is allowed.")

        found = _Findings()
        self._check_nodes(root, found)
        self._check_tables(root, found)
        if found.violations:  # column analysis needs valid tables
            return ValidationResult(None, tuple(found.violations), tuple(sorted(found.tables)))
        self._check_columns(root, found)
        self._check_stars(root, found)
        if found.violations:
            return ValidationResult(None, tuple(found.violations), tuple(sorted(found.tables)))

        return ValidationResult(
            root.sql(dialect=DIALECT, comments=False), (), tuple(sorted(found.tables))
        )

    # ---- individual checks --------------------------------------------------------------
    def _check_nodes(self, root: exp.Expression, found: _Findings) -> None:
        writes: set[str] = set()
        for node in root.walk():
            if isinstance(node, _FORBIDDEN_NODES):
                writes.add(type(node).__name__.upper())
            elif isinstance(node, exp.Anonymous):
                if node.name.lower() not in self.policy.allowed_functions:
                    found.add(Code.FUNCTION_NOT_ALLOWED, f"Function '{node.name}' is not allowed.")
            elif isinstance(node, _SYSTEM_INFO_FUNCS):
                found.add(
                    Code.FUNCTION_NOT_ALLOWED, "System information functions are not allowed."
                )
            elif self.policy.forbid_current_time and isinstance(node, _TIME_FUNCS):
                found.add(
                    Code.NONDETERMINISTIC_FUNCTION,
                    "Do not use CURRENT_DATE, NOW() or RANDOM(); "
                    "use the reference date given in the instructions as an explicit date literal.",
                )
        if writes:
            found.add(
                Code.WRITE_OPERATION,
                f"Data-changing or administrative operations are not allowed (found {', '.join(sorted(writes))}). "
                "Only read-only SELECT queries can be run.",
            )

    def _check_tables(self, root: exp.Expression, found: _Findings) -> None:
        real = {t.name for t in self.catalog.tables}
        cte_names = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
        for name in sorted(cte_names):
            # A CTE called like a real table makes "which table is this?" ambiguous:
            # WITH payments AS (SELECT * FROM payments) reads the real table inside the CTE.
            if name in real or name.startswith("pg_") or name == "information_schema":
                found.add(
                    Code.CTE_NAME_CONFLICT,
                    f"Rename the CTE '{name}'; it clashes with a table name.",
                )

        refs = 0
        for node in root.find_all(exp.Table):
            if not isinstance(node.this, exp.Identifier):  # a table-valued function
                if not isinstance(node.this, _ALLOWED_TABLE_FUNCS):
                    found.add(Code.TABLE_FUNCTION, "Table-valued functions are not allowed.")
                continue
            name = node.name.lower()
            schema = node.db.lower() if node.db else None
            if schema is None and not node.catalog and name in cte_names:
                continue
            refs += 1
            if schema in _SYSTEM_SCHEMAS or name.startswith("pg_"):
                found.add(Code.SYSTEM_TABLE, "System tables and catalogs are not available.")
                continue
            table = self.catalog.table(name)
            if (
                node.catalog
                or (schema and schema != self.catalog.schema)
                or table is None
                or not table.exposed_columns
            ):
                found.add(
                    Code.TABLE_NOT_AVAILABLE, f"Table '{node.name}' is not available for reporting."
                )
                continue
            found.tables.add(table.name)
        if refs > self.policy.max_table_refs:
            found.add(
                Code.TOO_COMPLEX,
                f"The query references more than {self.policy.max_table_refs} tables.",
            )

    def _check_columns(self, root: exp.Expression, found: _Findings) -> None:
        """Resolve every column against the exposed schema; a hidden column cannot resolve."""
        try:
            qualify(
                root.copy(),
                schema=self._exposed,
                dialect=DIALECT,
                validate_qualify_columns=True,
                expand_stars=False,
                quote_identifiers=False,
                identify=False,
            )
        except SqlglotError as exc:
            match = _COLUMN_IN_ERROR.search(str(exc))
            who = f"Column '{match.group(1)}'" if match else "A column"
            found.add(
                Code.COLUMN_NOT_AVAILABLE,
                f"{who} is not available or is ambiguous. Use only the listed columns and "
                "qualify them with a table alias.",
            )

    def _check_stars(self, root: exp.Expression, found: _Findings) -> None:
        """`SELECT *` must not expand to hidden columns. (COUNT(*) is not a projection.)"""
        for scope in traverse_scope(root):
            select = scope.expression
            if not isinstance(select, exp.Select):
                continue
            for item in select.expressions:
                if isinstance(item, exp.Star):
                    sources = list(scope.sources.values())
                elif isinstance(item, exp.Column) and isinstance(item.this, exp.Star):
                    sources = [scope.sources.get(item.table)]
                else:
                    continue
                for source in sources:
                    table = (
                        self.catalog.table(source.name) if isinstance(source, exp.Table) else None
                    )
                    if table is not None and not table.fully_exposed:
                        found.add(
                            Code.STAR_NOT_ALLOWED,
                            f"SELECT * is not allowed on '{table.name}' because not all of its columns "
                            "are available. List the columns you need.",
                        )


@dataclass
class _Findings:
    violations: list[Violation] = field(default_factory=list)
    tables: set[str] = field(default_factory=set)

    def add(self, code: Code, message: str) -> None:
        violation = Violation(code, message)
        if violation not in self.violations:
            self.violations.append(violation)


def _fail(code: Code, message: str) -> ValidationResult:
    return ValidationResult(None, (Violation(code, message),))


def _first_line(exc: Exception) -> str:
    return (str(exc).strip().splitlines() or ["could not parse"])[0][:160]
