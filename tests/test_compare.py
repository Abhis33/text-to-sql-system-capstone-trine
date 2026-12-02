from __future__ import annotations

from datetime import date
from decimal import Decimal

from nl2sql.database import QueryResult
from nl2sql.evaluation.compare import results_match


def result(columns: tuple[str, ...], *rows: tuple) -> QueryResult:
    return QueryResult("SELECT 1", columns, tuple(rows), truncated=False, elapsed_ms=0.0)


def test_aliases_and_row_order_do_not_matter() -> None:
    gold = result(("name", "n"), ("a", 1), ("b", 2))
    pred = result(("product", "total"), ("b", 2), ("a", 1))
    assert results_match(gold, pred)


def test_row_order_matters_for_rankings() -> None:
    gold = result(("name",), ("a",), ("b",))
    pred = result(("name",), ("b",), ("a",))
    assert not results_match(gold, pred, order_matters=True)
    assert results_match(gold, pred, order_matters=False)


def test_column_order_does_not_matter() -> None:
    gold = result(("name", "n"), ("a", 1), ("b", 2))
    pred = result(("n", "name"), (1, "a"), (2, "b"))
    assert results_match(gold, pred, order_matters=True)


def test_numbers_compare_to_two_decimals_across_types() -> None:
    gold = result(("x",), (Decimal("8124.98"),), (3,))
    pred = result(("x",), (8124.9833333,), (3.0,))
    assert results_match(gold, pred)


def test_dates_and_none_are_comparable() -> None:
    gold = result(("d", "s"), (date(2004, 1, 5), None))
    pred = result(("d", "s"), (date(2004, 1, 5), None))
    assert results_match(gold, pred)


def test_different_values_do_not_match() -> None:
    assert not results_match(result(("n",), (1,)), result(("n",), (2,)))
    assert not results_match(result(("n",), (1,), (2,)), result(("n",), (1,)))


def test_extra_columns_fail_strict_but_pass_lenient() -> None:
    gold = result(("name",), ("a",), ("b",))
    pred = result(("code", "name"), ("X1", "a"), ("X2", "b"))
    assert not results_match(gold, pred)
    assert results_match(gold, pred, allow_extra_columns=True)


def test_missing_columns_never_match() -> None:
    assert not results_match(
        result(("a", "b"), (1, 2)), result(("a",), (1,)), allow_extra_columns=True
    )


def test_duplicate_rows_are_counted() -> None:
    assert not results_match(result(("n",), (1,), (1,), (2,)), result(("n",), (1,), (2,), (2,)))


def test_two_empty_results_match() -> None:
    assert results_match(result(("n",)), result(("m",)))
