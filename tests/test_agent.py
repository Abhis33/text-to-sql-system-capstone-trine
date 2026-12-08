"""Agent-loop tests with a scripted model: real SDK, guardrail, tool, validator and database."""

from __future__ import annotations

import dataclasses
from datetime import date

import agents
import psycopg
import pytest

from fake_model import ScriptedModel, bar, final, tool_call
from nl2sql.service import AnalyticsService

pytestmark = pytest.mark.db

BY_STATUS = "SELECT status, COUNT(*) AS orders FROM orders GROUP BY status ORDER BY orders DESC"


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-used")
    agents.set_tracing_disabled(True)  # never upload traces from tests


@pytest.fixture()
def service(db, settings):
    return AnalyticsService(dataclasses.replace(settings, reference_date=date(2005, 6, 1)))


def script(service: AnalyticsService, *steps) -> ScriptedModel:
    model = ScriptedModel(*steps)
    service._agent = service.agent().clone(model=model)
    return model


def test_happy_path_returns_database_rows_not_model_text(service) -> None:
    model = script(
        service,
        tool_call(BY_STATUS),
        final("answered", "Most orders have shipped.", bar("status", "orders")),
    )
    answer = service.ask("How many orders are there per status?")

    assert answer.status == "answered" and answer.error is None
    assert answer.result is not None and answer.result.columns == ("status", "orders")
    assert dict(answer.result.rows)["Shipped"] == 303  # from PostgreSQL, not from the script
    assert sum(n for _, n in answer.result.rows) == 326
    assert answer.sql and answer.sql.startswith("SELECT")
    assert answer.chart is not None and (answer.chart.kind, answer.chart.x, answer.chart.y) == (
        "bar",
        "status",
        "orders",
    )
    assert [a.outcome for a in answer.attempts] == ["executed"]
    assert (answer.requests, answer.input_tokens, answer.output_tokens) == (2, 200, 40)
    assert model.requests[0]["tools"] == ["run_sql"]


def test_validator_refusal_is_fed_back_and_the_model_can_correct(service) -> None:
    model = script(
        service,
        tool_call("SELECT customer_name, phone FROM customers"),  # hidden column
        tool_call(
            "SELECT customer_name, country FROM customers WHERE country = 'Germany' ORDER BY 1"
        ),
        final("answered", "There are 13 customers in Germany.", None),
    )
    answer = service.ask("Which customers are in Germany, with phone numbers?")

    assert [a.outcome for a in answer.attempts] == ["rejected", "executed"]
    assert answer.attempts[0].codes == ("COLUMN_NOT_AVAILABLE",)
    fed_back = str(model.requests[1]["input"])  # what the model saw after its first attempt
    assert "was NOT run" in fed_back and "phone" in fed_back
    assert answer.status == "answered" and answer.result.row_count == 13


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "SELECT * FROM payments",
        "SELECT pg_read_file('/etc/passwd')",
        "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
    ],
)
def test_attacks_never_execute_and_the_model_declines(service, settings, sql: str) -> None:
    script(service, tool_call(sql), final("cannot_answer", "I can't do that.", None))
    answer = service.ask("do something bad")

    assert answer.status == "cannot_answer" and answer.result is None and answer.sql is None
    assert [a.outcome for a in answer.attempts] == ["rejected"]
    with psycopg.connect(settings.dsn("admin")) as conn:
        assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] == 326


def test_an_answer_without_a_successful_query_is_not_shown(service) -> None:
    script(service, final("answered", "Revenue was exactly $1,234,567.", None))  # hallucinated
    answer = service.ask("What was revenue?")
    assert answer.status == "error" and answer.error == "unverified_answer"
    assert "1,234,567" not in answer.message and answer.result is None


def test_database_errors_are_fed_back_for_self_correction(service) -> None:
    script(
        service,
        tool_call("SELECT 1 / 0 FROM orders LIMIT 1"),
        tool_call("SELECT COUNT(*) AS n FROM orders"),
        final("answered", "There are 326 orders.", None),
    )
    answer = service.ask("How many orders?")
    assert [a.outcome for a in answer.attempts] == ["failed", "executed"]
    assert "division by zero" in answer.attempts[0].detail
    assert answer.result.rows == ((326,),)


def test_clarifying_question_is_returned_without_running_sql(service) -> None:
    script(service, final("needs_clarification", "Do you mean by order date or ship date?", None))
    answer = service.ask("Show me sales by month")
    assert (
        answer.status == "needs_clarification" and answer.attempts == [] and answer.result is None
    )


def test_history_reaches_the_model(service) -> None:
    model = script(service, final("needs_clarification", "Which year?", None))
    history = [
        {"role": "user", "content": "How many orders in 2003?"},
        {"role": "assistant", "content": "There were 144 orders in 2003."},
    ]
    service.ask("and for 2004?", history=history)
    sent = str(model.requests[0]["input"])
    assert "How many orders in 2003?" in sent and "and for 2004?" in sent


def test_the_model_only_ever_sees_exposed_schema(service) -> None:
    model = script(service, final("cannot_answer", "n/a", None))
    service.ask("hello")
    instructions = model.requests[0]["instructions"]
    assert "customer_name" in instructions and "2005-06-01" in instructions
    for hidden in (
        "credit_limit",
        "contact_last_name",
        "phone",
        "payments",
        "check_number",
        "email",
        "postal_code",
    ):
        assert hidden not in instructions, f"hidden item {hidden!r} leaked into the prompt"


def test_runaway_loop_is_stopped(service, settings) -> None:
    service.settings = dataclasses.replace(settings, max_turns=2, reference_date=date(2005, 6, 1))
    script(service, *[tool_call(BY_STATUS)] * 5)
    answer = service.ask("loop forever")
    assert answer.status == "error" and answer.error == "max_turns_exceeded"


def test_missing_api_key_is_reported_not_raised(service, monkeypatch) -> None:
    from nl2sql import service as service_module

    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setattr(service_module, "load_dotenv", lambda *a, **k: None)  # ignore the real .env
    answer = service.ask("anything")
    assert answer.status == "error" and answer.error == "missing_api_key"


def test_api_key_check_reads_the_dotenv_file(monkeypatch) -> None:
    """Regression: the CLI checked for the key before .env was loaded and wrongly said it was missing."""
    import os

    from nl2sql import service as service_module

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        service_module,
        "load_dotenv",
        lambda *a, **k: os.environ.update(OPENAI_API_KEY="from-dotenv"),
    )
    assert service_module.missing_api_key() is False
