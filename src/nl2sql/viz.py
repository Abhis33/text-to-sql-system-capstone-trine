"""Chart selection and rendering. No Streamlit here, so it is unit-testable."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import pandas as pd
from pydantic import BaseModel

from nl2sql.database import QueryResult

if TYPE_CHECKING:
    from plotly.graph_objects import Figure

MAX_CHART_ROWS = 60  # beyond this a chart stops being readable


class ChartHint(BaseModel):
    """The model's chart suggestion. Part of the agent's structured output."""

    kind: Literal["bar", "line", "pie", "none"]
    x: str | None
    y: str | None
    title: str | None


@dataclass(frozen=True)
class ChartSpec:
    kind: Literal["bar", "line", "pie"]
    x: str
    y: str
    title: str | None = None


def choose_chart(result: QueryResult, hint: ChartHint | None) -> ChartSpec | None:
    """Turn the model's suggestion into a spec the data can support.

    "none" is honoured. An unusable suggestion (unknown columns, non-numeric y) falls back to a
    simple heuristic: first non-numeric column against first numeric column.
    """
    if result.row_count < 2 or result.row_count > MAX_CHART_ROWS or len(result.columns) < 2:
        return None
    frame = result.to_dataframe()
    numeric = [c for c in frame.columns if pd.api.types.is_numeric_dtype(frame[c])]
    if hint is not None:
        if hint.kind == "none":
            return None
        if hint.x in frame.columns and hint.y in numeric and hint.kind in ("bar", "line", "pie"):
            return ChartSpec(hint.kind, hint.x, hint.y, hint.title)  # type: ignore[arg-type]
    categories = [c for c in frame.columns if c not in numeric]
    if not categories or not numeric:
        return None
    x, y = categories[0], numeric[0]
    is_time = (
        pd.api.types.is_datetime64_any_dtype(frame[x])
        or "date" in x.lower()
        or "month" in x.lower()
    )
    return ChartSpec("line" if is_time else "bar", x, y, None)


def build_figure(spec: ChartSpec, result: QueryResult) -> Figure:
    import plotly.express as px

    frame = result.to_dataframe()
    # A year such as 2004 is a label, not a quantity: keep it from being drawn on a numeric axis (2,003.5).
    x = frame[spec.x]
    is_year = (
        pd.api.types.is_numeric_dtype(x)
        and x.notna().all()
        and x.between(1900, 2100).all()
        and (x % 1 == 0).all()
    )
    if is_year:
        frame[spec.x] = x.astype(int).astype(str)
    title = spec.title or f"{spec.y} by {spec.x}"
    if spec.kind == "pie":
        return px.pie(frame, names=spec.x, values=spec.y, title=title)
    if spec.kind == "line":
        figure = px.line(frame.sort_values(spec.x), x=spec.x, y=spec.y, markers=True, title=title)
    else:
        figure = px.bar(frame, x=spec.x, y=spec.y, title=title)
    if is_year:
        # Plotly auto-detects numeric-looking strings as numbers; force one tick per year.
        figure.update_xaxes(type="category")
    return figure
