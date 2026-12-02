"""The agent: one OpenAI Agents SDK agent with one tool, `run_sql`.

Division of labour (docs/architecture.md): the model decides what to ask and writes the SQL;
deterministic code validates and runs it; the *database* supplies every number. The tool records
each attempt in `RunState`, so the app shows the real executed SQL and the real result rows, not
the model's description of them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from agents import Agent, ModelSettings, RunContextWrapper, function_tool, tool_input_guardrail
from agents.tool_guardrails import ToolGuardrailFunctionOutput, ToolInputGuardrailData
from pydantic import BaseModel

from nl2sql.catalog import Catalog
from nl2sql.config import Settings
from nl2sql.database import QueryFailed, QueryRejected, QueryResult, ReadOnlyDatabase
from nl2sql.prompts import build_instructions
from nl2sql.validator import ValidationResult
from nl2sql.viz import ChartHint


# ---- structured output --------------------------------------------------------------------
class AgentReply(BaseModel):
    status: Literal["answered", "needs_clarification", "cannot_answer"]
    message: str
    chart: ChartHint | None


# ---- per-run state ------------------------------------------------------------------------
@dataclass(frozen=True)
class SqlAttempt:
    """One SQL string the model tried, and what happened to it."""

    sql: str
    outcome: Literal["executed", "rejected", "failed"]
    codes: tuple[str, ...] = ()  # validator violation codes, when rejected
    detail: str = ""
    result: QueryResult | None = None  # only when executed


@dataclass
class RunState:
    """Passed to the Agents SDK as the run context; tools and guardrails read and write it."""

    db: ReadOnlyDatabase
    preview_rows: int
    attempts: list[SqlAttempt] = field(default_factory=list)

    @property
    def last_executed(self) -> SqlAttempt | None:
        return next((a for a in reversed(self.attempts) if a.outcome == "executed"), None)


# ---- the tool and its guardrail ------------------------------------------------------------
def _refusal(verdict: ValidationResult) -> str:
    return (
        f"The query was NOT run: {verdict.message} "
        "Fix the query and try again, or tell the user the request cannot be answered."
    )


@tool_input_guardrail
def sql_validation_guardrail(data: ToolInputGuardrailData) -> ToolGuardrailFunctionOutput:
    """Validate the SQL before the tool runs. A refusal is returned to the model as the tool output."""
    state: RunState = data.context.context
    try:
        sql = str(json.loads(data.context.tool_arguments or "{}").get("sql", ""))
    except (ValueError, AttributeError):
        return ToolGuardrailFunctionOutput.allow()  # malformed arguments: the tool reports it
    verdict = state.db.validator.validate(sql)
    if verdict.ok:
        return ToolGuardrailFunctionOutput.allow()
    state.attempts.append(
        SqlAttempt(sql, "rejected", tuple(c.value for c in verdict.codes), verdict.message)
    )
    return ToolGuardrailFunctionOutput.reject_content(
        _refusal(verdict), output_info={"codes": sorted(c.value for c in verdict.codes)}
    )


@function_tool(tool_input_guardrails=[sql_validation_guardrail])
def run_sql(ctx: RunContextWrapper[RunState], sql: str) -> str:
    """Run one read-only PostgreSQL SELECT query and return the rows.

    Args:
        sql: A single SELECT statement (WITH ... CTEs allowed). Use only the tables and columns
            listed in the instructions. One statement only; no data changes.

    Returns JSON with `columns`, `rows` (the first rows only), `rows_returned` and
    `truncated_at_row_cap`, or a plain-text explanation of why the query was refused or failed.
    """
    state = ctx.context
    try:
        result = state.db.run(sql)  # validates again: the tool is safe even without the guardrail
    except QueryRejected as exc:
        state.attempts.append(
            SqlAttempt(
                sql, "rejected", tuple(c.value for c in exc.verdict.codes), exc.verdict.message
            )
        )
        return _refusal(exc.verdict)
    except QueryFailed as exc:
        state.attempts.append(SqlAttempt(sql, "failed", detail=str(exc)))
        return f"The query failed: {exc} Fix the query and try again."
    state.attempts.append(SqlAttempt(sql, "executed", result=result))
    return json.dumps(result.preview(state.preview_rows))


def build_agent(settings: Settings, catalog: Catalog, reference_date: date) -> Agent[RunState]:
    kwargs = {"temperature": settings.temperature} if settings.temperature is not None else {}
    return Agent[RunState](
        name="Retail data analyst",
        instructions=build_instructions(catalog, reference_date),
        tools=[run_sql],
        output_type=AgentReply,
        model=settings.model,  # None -> the SDK's default model
        model_settings=ModelSettings(**kwargs),
    )
