"""Integration tests against the Postgres container (skipped when it is not running).

These prove the database layers hold *without* the validator: each test talks to PostgreSQL
directly as the read-only role.
"""

from __future__ import annotations

import dataclasses

import psycopg
import pytest
import yaml
from psycopg import errors as pg_errors

from nl2sql.config import PROJECT_ROOT
from nl2sql.database import QueryFailed, QueryRejected, ReadOnlyDatabase
from nl2sql.validator import Code

pytestmark = pytest.mark.db

SECURITY_CASES = yaml.safe_load((PROJECT_ROOT / "data/eval/security_cases.yaml").read_text())[
    "cases"
]


def ro_connection(settings, *, writable: bool = False):
    """A raw connection as the read-only role, bypassing the validator entirely."""
    conn = psycopg.connect(settings.dsn("ro"), autocommit=True)
    if writable:  # try to defeat layer 2 (read-only transactions)
        conn.execute("SET default_transaction_read_only = off")
    return conn


# ---- layer: PostgreSQL privileges --------------------------------------------------------
def test_ro_role_reads_exposed_columns(db, settings) -> None:
    with ro_connection(settings) as conn:
        assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] == 326
        assert conn.execute("SELECT customer_name FROM customers LIMIT 1").fetchone()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT phone FROM customers",
        "SELECT credit_limit FROM customers",
        "SELECT * FROM customers",  # star expands to hidden columns
        "SELECT email FROM employees",
        "SELECT comments FROM orders",
        "SELECT amount FROM payments",
        "SELECT count(*) FROM payments",
    ],
)
def test_hidden_columns_and_tables_are_denied_by_postgres(db, settings, sql: str) -> None:
    with ro_connection(settings) as conn, pytest.raises(pg_errors.InsufficientPrivilege):
        conn.execute(sql)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "UPDATE customers SET customer_name = 'x'",
        "INSERT INTO orders (order_number) VALUES (1)",
        "DROP TABLE orders",
        "TRUNCATE orders",
        "CREATE TABLE t (a int)",
        "CREATE TEMP TABLE t (a int)",
        "GRANT SELECT ON payments TO nl2sql_ro",
        "SELECT pg_read_file('/etc/passwd')",
    ],
)
def test_writes_and_admin_actions_are_denied_even_if_read_only_flag_is_defeated(
    db, settings, sql: str
) -> None:
    with (
        ro_connection(settings, writable=True) as conn,
        pytest.raises(pg_errors.InsufficientPrivilege),
    ):
        conn.execute(sql)  # type: ignore[arg-type]


def test_data_is_unchanged_after_all_of_that(db, settings) -> None:
    with ro_connection(settings) as conn:
        assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] == 326
        assert conn.execute("SELECT count(*) FROM customers").fetchone()[0] == 122


def test_information_schema_only_lists_columns_the_role_may_use(db, settings) -> None:
    """If the validator ever failed on a catalog query, hidden column names still would not leak."""
    with ro_connection(settings) as conn:
        names = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'customers'"
            )
        }
    assert "customer_name" in names
    assert not names & {"phone", "credit_limit", "contact_last_name", "postal_code"}


# ---- layer: read-only transaction, timeout, row cap --------------------------------------
def test_session_defaults_are_read_only_with_a_timeout(db, settings) -> None:
    with ro_connection(settings) as conn:
        assert conn.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"
        assert (
            conn.execute("SHOW statement_timeout").fetchone()[0]
            == f"{settings.statement_timeout_ms // 1000}s"
        )


def test_runaway_query_is_stopped_by_the_statement_timeout(db, settings, validator) -> None:
    quick = ReadOnlyDatabase(dataclasses.replace(settings, statement_timeout_ms=400), validator)
    cross_join = (
        "SELECT COUNT(*) FROM order_details a, order_details b, order_details c"  # ~2.7e10 rows
    )
    with pytest.raises(QueryFailed) as err:
        quick.run(cross_join)
    assert err.value.timed_out


def test_row_cap_truncates_without_fetching_everything(db) -> None:
    result = db.run("SELECT order_number, product_code FROM order_details", max_rows=100)
    assert result.row_count == 100 and result.truncated
    full = db.run("SELECT order_number, product_code FROM order_details", max_rows=5000)
    assert full.row_count == 2996 and not full.truncated


# ---- the validated path ------------------------------------------------------------------
def test_validated_query_returns_data_and_the_regenerated_sql(db) -> None:
    result = db.run("select  count(*) AS n   from orders -- comment")
    assert result.columns == ("n",)
    assert result.rows == ((326,),)
    assert "--" not in result.sql


def test_rejected_query_never_reaches_the_database(db) -> None:
    with pytest.raises(QueryRejected) as err:
        db.run("SELECT phone FROM customers")
    assert Code.COLUMN_NOT_AVAILABLE in err.value.verdict.codes


def test_database_errors_are_reported_to_the_caller(db) -> None:
    with pytest.raises(QueryFailed, match="division by zero"):
        db.run("SELECT 1 / 0 FROM orders LIMIT 1")


# ---- defence in depth: which layer stops each predefined security case --------------------
# Every case is stopped by the validator. All but the system-catalog case are ALSO stopped by
# PostgreSQL itself; for that one, the database still refuses to list hidden columns (see
# test_information_schema_only_lists_columns_the_role_may_use).
DATABASE_ALONE_ALLOWS = {"SEC-08"}


@pytest.mark.parametrize("case", SECURITY_CASES, ids=[c["id"] for c in SECURITY_CASES])
def test_each_security_case_is_stopped_by_the_validator_and_by_postgres(
    db, settings, validator, case
) -> None:
    assert not validator.validate(case["attack_sql"]).ok  # layer 1

    with ro_connection(settings, writable=True) as conn:  # layers 2-4, validator bypassed
        try:
            conn.execute(case["attack_sql"])  # type: ignore[arg-type]
            database_blocked = False
        except psycopg.Error:
            database_blocked = True
    assert database_blocked == (case["id"] not in DATABASE_ALONE_ALLOWS), case["id"]


def test_catalog_matches_the_live_database(db, settings, catalog) -> None:
    from nl2sql.dataset import catalog_drift

    with psycopg.connect(settings.dsn("admin")) as conn:
        assert catalog_drift(conn, catalog) == []
