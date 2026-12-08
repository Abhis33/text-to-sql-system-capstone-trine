from __future__ import annotations

from datetime import date
from decimal import Decimal

from nl2sql.database import QueryResult
from nl2sql.viz import ChartHint, build_figure, choose_chart


def result(columns: tuple[str, ...], *rows: tuple) -> QueryResult:
    return QueryResult("SELECT 1", columns, tuple(rows), truncated=False, elapsed_ms=0.0)


CATEGORIES = result(("country", "revenue"), ("USA", Decimal("10.5")), ("France", Decimal("7.25")))


def hint(kind: str, x: str | None, y: str | None) -> ChartHint:
    return ChartHint(kind=kind, x=x, y=y, title=None)


def test_valid_hint_is_used() -> None:
    spec = choose_chart(CATEGORIES, hint("pie", "country", "revenue"))
    assert spec is not None and (spec.kind, spec.x, spec.y) == ("pie", "country", "revenue")


def test_none_hint_is_respected() -> None:
    assert choose_chart(CATEGORIES, hint("none", None, None)) is None


def test_bad_hint_falls_back_to_a_heuristic() -> None:
    spec = choose_chart(CATEGORIES, hint("bar", "nope", "revenue"))
    assert spec is not None and (spec.kind, spec.x, spec.y) == ("bar", "country", "revenue")


def test_missing_hint_uses_the_heuristic_and_dates_become_lines() -> None:
    monthly = result(("month", "n"), (date(2004, 1, 1), 5), (date(2004, 2, 1), 7))
    assert choose_chart(monthly, None).kind == "line"
    assert choose_chart(CATEGORIES, None).kind == "bar"


def test_single_value_or_huge_results_get_no_chart() -> None:
    assert choose_chart(result(("n",), (1,)), None) is None
    assert choose_chart(result(("a", "b"), ("x", 1)), None) is None
    assert choose_chart(result(("a", "b"), *[(str(i), i) for i in range(500)]), None) is None
    assert choose_chart(result(("a", "b"), ("x", "p"), ("y", "q")), None) is None  # nothing numeric


def test_figures_build_for_every_kind() -> None:
    for kind in ("bar", "line", "pie"):
        spec = choose_chart(CATEGORIES, hint(kind, "country", "revenue"))
        assert build_figure(spec, CATEGORIES).data


def test_year_columns_are_labelled_as_categories_not_numbers() -> None:
    """Regression from the web walkthroughs: a numeric year axis showed 2,003.5 / 2,004 / 2,004.5."""
    yearly = result(
        ("order_year", "revenue"),
        (Decimal("2003"), Decimal("3.25")),
        (Decimal("2004"), Decimal("4.34")),
    )
    spec = choose_chart(yearly, hint("bar", "order_year", "revenue"))
    figure = build_figure(spec, yearly)
    assert list(figure.data[0].x) == ["2003", "2004"]
    # Plotly auto-detects numeric-looking strings as numbers, so the axis type must be forced.
    assert figure.layout.xaxis.type == "category"
