"""Boots the Streamlit app headlessly (no browser, no API) and drives it with a scripted model."""

from __future__ import annotations

import agents
import pytest
from streamlit.testing.v1 import AppTest

from fake_model import ScriptedModel, bar, final, tool_call
from nl2sql.agent import build_agent
from nl2sql.config import PROJECT_ROOT
from nl2sql.service import AnalyticsService

pytestmark = pytest.mark.db
APP = str(PROJECT_ROOT / "app" / "streamlit_app.py")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-used")
    agents.set_tracing_disabled(True)


def install(monkeypatch, *steps) -> ScriptedModel:
    model = ScriptedModel(*steps)

    def agent(self):
        return build_agent(self.settings, self.catalog, self.reference_date()).clone(model=model)

    monkeypatch.setattr(AnalyticsService, "agent", agent)
    return model


def test_app_boots_and_shows_the_chat(db) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "Ask your data"
    assert at.chat_input and len(at.sidebar.button) >= 5  # examples + clear


def test_asking_a_question_renders_table_chart_and_sql(db, monkeypatch) -> None:
    install(
        monkeypatch,
        tool_call(
            "SELECT status, COUNT(*) AS orders FROM orders GROUP BY status ORDER BY orders DESC"
        ),
        final("answered", "Most orders have shipped.", bar("status", "orders")),
    )
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.chat_input[0].set_value("How many orders are there per status?").run()

    assert not at.exception, at.exception
    assert any("Most orders have shipped" in m.value for m in at.markdown)
    assert at.dataframe and len(at.dataframe[0].value) == 6
    assert any("SELECT" in c.value for c in at.code)
    assert len(at.session_state["messages"]) == 2


def test_a_refused_request_shows_a_warning_and_no_table(db, monkeypatch) -> None:
    install(
        monkeypatch,
        tool_call("DELETE FROM orders"),
        final("cannot_answer", "I can only read data.", None),
    )
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.chat_input[0].set_value("Delete all orders").run()

    assert not at.exception, at.exception
    assert any("I can only read data." in w.value for w in at.warning)
    assert not at.dataframe
