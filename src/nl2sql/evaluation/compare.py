"""Execution-accuracy comparison of two query results (Spider / BIRD style).

Two results match when they contain the same rows, ignoring column names (aliases are free),
column order, and row order unless the question is a ranking. Numbers are compared to two decimals.

* strict:  same number of columns. This is the headline metric.
* lenient: the predicted result may contain extra columns (for example a helpful product_code
  next to product_name). Reported alongside, never instead of, the strict figure.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from nl2sql.database import QueryResult


def _norm(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 2) + 0.0  # + 0.0 turns -0.0 into 0.0
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value).strip()


def _sortable(value: Any) -> tuple[bool, str, str]:
    return (value is None, type(value).__name__, str(value))


def results_match(
    gold: QueryResult,
    predicted: QueryResult,
    *,
    order_matters: bool = False,
    allow_extra_columns: bool = False,
) -> bool:
    gold_rows = [tuple(_norm(v) for v in row) for row in gold.rows]
    pred_rows = [tuple(_norm(v) for v in row) for row in predicted.rows]
    g_cols, p_cols = len(gold.columns), len(predicted.columns)
    if (
        len(gold_rows) != len(pred_rows)
        or p_cols < g_cols
        or (p_cols > g_cols and not allow_extra_columns)
    ):
        return False
    if not gold_rows:
        return True  # both empty

    def signature(rows: list[tuple], j: int) -> list:
        return sorted(_sortable(r[j]) for r in rows)

    g_sig = [signature(gold_rows, j) for j in range(g_cols)]
    p_sig = [signature(pred_rows, j) for j in range(p_cols)]
    candidates = [[j for j in range(p_cols) if p_sig[j] == g_sig[i]] for i in range(g_cols)]
    if any(not options for options in candidates):
        return False

    def assignments(i: int, used: frozenset[int]) -> Iterator[list[int]]:
        if i == g_cols:
            yield []
            return
        for j in candidates[i]:
            if j not in used:
                for rest in assignments(i + 1, used | {j}):
                    yield [j, *rest]

    for mapping in assignments(0, frozenset()):
        projected = [tuple(row[j] for j in mapping) for row in pred_rows]
        if (
            (projected == gold_rows)
            if order_matters
            else (Counter(projected) == Counter(gold_rows))
        ):
            return True
    return False
