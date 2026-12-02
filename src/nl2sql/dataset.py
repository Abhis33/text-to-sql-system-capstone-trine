"""ClassicModels sample database: download, transform, load into PostgreSQL, lock down.

Source: the public "MySQL Sample Database" (classicmodels) from mysqltutorial.org. The raw
file is downloaded on demand and is not stored in this repository (see docs/dataset.md).
"""

from __future__ import annotations

import hashlib
import re
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import sqlglot
from psycopg import sql
from sqlglot import exp

from nl2sql.catalog import Catalog
from nl2sql.config import PROJECT_ROOT, Settings

SOURCE_URL = "https://www.mysqltutorial.org/wp-content/uploads/2023/10/mysqlsampledatabase.zip"
SOURCE_SHA256 = "bfc5e2ef11d7d51b1b78211cd85df842bffd29f032f2484319b88188b3fcaff6"
ZIP_NAME = "mysqlsampledatabase.zip"
SQL_NAME = "mysqlsampledatabase.sql"
RAW_DIR = PROJECT_ROOT / "data" / "raw"
SCHEMA_SQL = PROJECT_ROOT / "db" / "schema.sql"

TABLE_RENAMES = {"productlines": "product_lines", "orderdetails": "order_details"}
DROPPED_COLUMNS = {"product_lines": {"html_description", "image"}}  # always NULL in the source
LOAD_ORDER = [
    "product_lines", "products", "offices", "employees",
    "customers", "orders", "payments", "order_details",
]  # fmt: skip
EXPECTED_ROWS = {
    "product_lines": 7, "products": 110, "offices": 7, "employees": 23,
    "customers": 122, "orders": 326, "payments": 273, "order_details": 2996,
}  # fmt: skip


class DatasetError(RuntimeError):
    pass


@dataclass(frozen=True)
class TableData:
    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]]


# ---- download ---------------------------------------------------------------------------
def ensure_source(raw_dir: Path = RAW_DIR, *, force: bool = False) -> Path:
    """Download the zip if needed, verify its SHA-256, and extract the SQL script."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    zip_path, sql_path = raw_dir / ZIP_NAME, raw_dir / SQL_NAME
    if force or not zip_path.exists():
        request = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "nl2sql-capstone"})
        with urllib.request.urlopen(
            request, timeout=60
        ) as response:  # SOURCE_URL is a fixed https URL
            zip_path.write_bytes(response.read())
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    if digest != SOURCE_SHA256:
        raise DatasetError(
            f"{zip_path.name} has SHA-256 {digest}, expected {SOURCE_SHA256}. The upstream file "
            "changed or the download is corrupt. Inspect it, then update SOURCE_SHA256 if intended."
        )
    if force or not sql_path.exists():
        with zipfile.ZipFile(zip_path) as archive:  # read one fixed member; never extractall()
            sql_path.write_bytes(archive.read(SQL_NAME))
    return sql_path


# ---- parse ------------------------------------------------------------------------------
def snake(name: str) -> str:
    """customerNumber -> customer_number, MSRP -> msrp."""
    return name.lower() if name.isupper() else re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def parse_dump(text: str) -> dict[str, TableData]:
    """Parse the INSERT statements of the MySQL dump into {target table: TableData}.

    sqlglot's MySQL dialect handles the backslash escapes (\\' and \\r\\n) in the data, which a
    naive split on commas would not.
    """
    data: dict[str, TableData] = {}
    for statement in re.split(r"(?im)^(?=insert\s+into\b)", text)[1:]:
        insert = sqlglot.parse_one(statement, read="mysql")
        if not isinstance(insert, exp.Insert) or not isinstance(insert.this, exp.Schema):
            raise DatasetError(f"unexpected statement: {statement[:80]!r}")
        source_table = insert.this.this.name
        table = TABLE_RENAMES.get(source_table, source_table)
        columns = [snake(c.name) for c in insert.this.expressions]
        keep = [i for i, c in enumerate(columns) if c not in DROPPED_COLUMNS.get(table, set())]
        rows = [
            tuple(_value(item) for i, item in enumerate(row.expressions) if i in keep)
            for row in insert.expression.expressions
        ]
        data[table] = TableData(tuple(columns[i] for i in keep), rows)
    return data


def _value(node: exp.Expression) -> Any:
    if isinstance(node, exp.Null):
        return None
    if isinstance(node, exp.Neg):
        return -_value(node.this)
    if isinstance(node, exp.Literal):
        if node.is_string:
            return node.name
        return int(node.name) if node.name.lstrip("-").isdigit() else Decimal(node.name)
    raise DatasetError(f"unexpected value in dump: {node.sql(dialect='mysql')[:60]}")


# ---- load -------------------------------------------------------------------------------
def wait_for_database(dsn: str, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            psycopg.connect(dsn, connect_timeout=3).close()
            return
        except psycopg.OperationalError as exc:
            if time.monotonic() > deadline:
                raise DatasetError(
                    f"Cannot reach PostgreSQL ({exc}). Is the container up? Run: docker compose up -d"
                ) from exc
            time.sleep(1)


def load(settings: Settings, catalog: Catalog, data: dict[str, TableData]) -> dict[str, int]:
    """(Re)create the schema, insert the data, lock down the read-only role. Returns row counts."""
    missing = set(LOAD_ORDER) - set(data)
    if missing:
        raise DatasetError(f"dump is missing tables: {sorted(missing)}")
    wait_for_database(settings.dsn("admin"))
    with psycopg.connect(settings.dsn("admin")) as conn:
        conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))  # type: ignore[arg-type]
        for table in LOAD_ORDER:
            columns, rows = data[table].columns, data[table].rows
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() * len(columns)),
            )
            with conn.cursor() as cur:
                cur.executemany(query, rows)
        counts = table_counts(conn)
        wrong = {t: (n, EXPECTED_ROWS[t]) for t, n in counts.items() if n != EXPECTED_ROWS[t]}
        if wrong:
            raise DatasetError(f"row counts differ from the source (got, expected): {wrong}")
        problems = catalog_drift(conn, catalog)
        if problems:
            raise DatasetError(
                "config/catalog.yaml does not match the database:\n  " + "\n  ".join(problems)
            )
        apply_access_policy(conn, settings, catalog)
        conn.commit()
        conn.autocommit = True
        conn.execute("ANALYZE")
    return counts


def apply_access_policy(conn: psycopg.Connection, settings: Settings, catalog: Catalog) -> None:
    """Create the read-only role and grant SELECT on exactly the catalog's exposed columns."""
    role, database = sql.Identifier(settings.ro_user), sql.Identifier(settings.db_name)
    exists = conn.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s", (settings.ro_user,)
    ).fetchone()
    if not exists:
        conn.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION"
            ).format(role)
        )
    conn.execute(
        sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(role, sql.Literal(settings.ro_password))
    )
    conn.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(role))
    conn.execute(
        sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(
            role, sql.Literal(f"{settings.statement_timeout_ms}ms")
        )
    )
    conn.execute(
        sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database)
    )  # no TEMP either
    conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role))
    conn.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC"))
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role))
    # Column-level grants: exactly the catalog's exposed columns, nothing else.
    for table, columns in catalog.exposed_schema().items():
        conn.execute(
            sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
                sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(table), role
            )
        )


# ---- inspection -------------------------------------------------------------------------
def table_counts(conn: psycopg.Connection) -> dict[str, int]:
    return {
        t: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))).fetchone()[0]
        for t in LOAD_ORDER
    }


def fingerprint(conn: psycopg.Connection) -> dict[str, str]:
    """An md5 over every row of every table. Equal before and after means nothing was changed."""
    query = "SELECT md5(COALESCE(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {} x"
    return {
        t: conn.execute(sql.SQL(query).format(sql.Identifier(t))).fetchone()[0] for t in LOAD_ORDER
    }


def catalog_drift(conn: psycopg.Connection, catalog: Catalog) -> list[str]:
    """Differences between config/catalog.yaml and the live schema (names and low-cardinality values)."""
    live: dict[str, set[str]] = {}
    for table, column in conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'"
    ):
        live.setdefault(table, set()).add(column)
    problems = []
    declared = {t.name: {c.name for c in t.columns} for t in catalog.tables}
    for table in sorted(set(live) | set(declared)):
        if table not in declared:
            problems.append(f"table {table} exists in the database but not in the catalog")
        elif table not in live:
            problems.append(f"table {table} is in the catalog but not in the database")
        elif declared[table] != live[table]:
            problems.append(
                f"{table}: catalog-only {sorted(declared[table] - live[table])}, "
                f"database-only {sorted(live[table] - declared[table])}"
            )
    # Value lists in the catalog are prompt hints; they must be exactly what the data contains.
    distinct = sql.SQL("SELECT DISTINCT {} FROM {}")
    for table in catalog.tables:
        for column in table.columns:
            if not column.values or table.name not in live:
                continue
            query = distinct.format(sql.Identifier(column.name), sql.Identifier(table.name))
            actual = {row[0] for row in conn.execute(query)}
            listed = set(column.values)
            if actual != listed:
                problems.append(
                    f"{table.name}.{column.name} values differ: catalog-only "
                    f"{sorted(listed - actual)}, database-only {sorted(actual - listed)}"
                )
    return problems
