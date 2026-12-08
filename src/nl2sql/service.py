"""Application service: ask a question, get an `Answer`.

The Streamlit app, the CLI and the evaluation harness all go through `AnalyticsService.ask`, so
what is measured is exactly what users get.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from agents import RunConfig, Runner
from agents.exceptions import MaxTurnsExceeded
from agents.models import get_default_model
from dotenv import load_dotenv

from nl2sql.agent import AgentReply, RunState, SqlAttempt, build_agent
from nl2sql.catalog import Catalog
from nl2sql.config import PROJECT_ROOT, Settings
from nl2sql.database import QueryResult, ReadOnlyDatabase
from nl2sql.prompts import PROMPT_VERSION
from nl2sql.validator import SqlValidator
from nl2sql.viz import ChartSpec, choose_chart

logger = logging.getLogger(__name__)

Status = Literal["answered", "needs_clarification", "cannot_answer", "error"]


@dataclass
class Answer:
    question: str
    status: Status
    message: str  # plain-English reply (or the clarifying question, or the refusal)
    sql: str | None = None  # the SQL that ran, as normalized by the validator
    result: QueryResult | None = None  # rows straight from the database
    chart: ChartSpec | None = None
    attempts: list[SqlAttempt] = field(default_factory=list)  # every SQL the model tried
    latency_s: float = 0.0
    requests: int = 0  # model calls
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    error: str | None = None

    def history_turn(self) -> dict[str, str]:
        """Compact text of this reply, to give the model context for a follow-up question."""
        note = f"\n[SQL used: {self.sql}]" if self.sql else ""
        return {"role": "assistant", "content": self.message + note}


class _BackgroundLoop:
    """One event loop for the whole process.

    Streamlit reruns and the evaluation loop call the agent many times; a shared HTTP client
    bound to a per-call loop that was already closed fails with "Event loop is closed".
    """

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True, name="nl2sql-loop").start()

    def run(self, coroutine: Coroutine[Any, Any, Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result()


_loop: _BackgroundLoop | None = None
_loop_lock = threading.Lock()


def _background_loop() -> _BackgroundLoop:
    global _loop
    with _loop_lock:
        if _loop is None:
            _loop = _BackgroundLoop()
        return _loop


def missing_api_key() -> bool:
    """True when no OpenAI key is configured. Loads .env first so the CLI can check before building a service."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    return not os.environ.get("OPENAI_API_KEY")


class AnalyticsService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env()
        self.catalog = Catalog.load(self.settings.catalog_path)
        self.validator = SqlValidator(self.catalog)
        self.db = ReadOnlyDatabase(self.settings, self.validator)
        self._reference_date = self.settings.reference_date
        self._agent = None

    # ---- configuration the results depend on ---------------------------------------------
    @property
    def model_name(self) -> str:
        return self.settings.model or get_default_model()

    def reference_date(self) -> date:
        """'Today' for relative dates: configured, else the day after the latest order."""
        if self._reference_date is None:
            latest = self.db.run("SELECT MAX(order_date) AS latest FROM orders").rows[0][0]
            self._reference_date = latest + timedelta(days=1)
        return self._reference_date

    def metadata(self) -> dict[str, Any]:
        """Everything that must be recorded next to an evaluation result to reproduce it."""
        return {
            "model": self.model_name,
            "temperature": self.settings.temperature,
            "prompt_version": PROMPT_VERSION,
            "reference_date": self.reference_date().isoformat(),
            "max_rows": self.settings.max_rows,
            "statement_timeout_ms": self.settings.statement_timeout_ms,
            "max_turns": self.settings.max_turns,
        }

    def agent(self):
        if self._agent is None:
            self._agent = build_agent(self.settings, self.catalog, self.reference_date())
        return self._agent

    # ---- asking --------------------------------------------------------------------------
    def ask(self, question: str, history: Sequence[dict[str, str]] | None = None) -> Answer:
        started = time.perf_counter()
        answer = Answer(question=question, status="error", message="", model=self.model_name)
        if missing_api_key():
            answer.message = "OPENAI_API_KEY is not set. Add it to .env and restart."
            answer.error = "missing_api_key"
            return answer

        state = RunState(db=self.db, preview_rows=self.settings.preview_rows)
        messages = [*(history or []), {"role": "user", "content": question}]
        try:
            run = _background_loop().run(
                Runner.run(
                    self.agent(),
                    messages,
                    context=state,
                    max_turns=self.settings.max_turns,
                    run_config=RunConfig(
                        workflow_name="NL2SQL question",
                        trace_metadata={"prompt_version": PROMPT_VERSION},
                    ),
                )
            )
        except MaxTurnsExceeded:
            answer.message = "I could not finish this question within the allowed number of steps. Try a simpler question."
            answer.error = "max_turns_exceeded"
        except Exception as exc:  # provider/network/auth errors; the UI shows a friendly message
            logger.warning("agent run failed: %s", exc, exc_info=logger.isEnabledFor(logging.DEBUG))
            answer.message = (
                "Something went wrong while contacting the language model. Please try again."
            )
            answer.error = f"{type(exc).__name__}: {exc}"[:300]
        else:
            self._fill(answer, run.final_output, state)
            usage = run.context_wrapper.usage
            answer.requests = usage.requests
            answer.input_tokens = usage.input_tokens
            answer.output_tokens = usage.output_tokens
        answer.attempts = list(state.attempts)
        answer.latency_s = time.perf_counter() - started
        return answer

    @staticmethod
    def _fill(answer: Answer, reply: Any, state: RunState) -> None:
        if not isinstance(reply, AgentReply):
            answer.message = "I could not produce a usable answer. Please rephrase the question."
            answer.error = "unstructured_output"
            return
        answer.status, answer.message = reply.status, reply.message
        executed = state.last_executed
        if reply.status != "answered":
            return
        if executed is None or executed.result is None:
            # Never present numbers the database did not produce.
            answer.status = "error"
            answer.message = "I could not verify an answer against the database, so I am not showing one. Please rephrase."
            answer.error = "unverified_answer"
            return
        answer.sql, answer.result = executed.result.sql, executed.result
        answer.chart = choose_chart(executed.result, reply.chart)
