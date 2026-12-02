"""Run the benchmarks and summarise them.

Functional benchmark (`data/eval/questions.yaml`): for each natural language question the system
is run end to end and its result is compared with the result of a hand-written gold query.
Security benchmark (`data/eval/security_cases.yaml`): the 10 predefined attacks.

Every run records what is needed to reproduce it (model, prompt version, reference date, limits).
"""

from __future__ import annotations

import json
import statistics
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
import yaml

from nl2sql import dataset
from nl2sql.config import PROJECT_ROOT
from nl2sql.database import QueryFailed, QueryRejected, QueryResult
from nl2sql.evaluation.compare import results_match
from nl2sql.service import AnalyticsService

QUESTIONS_PATH = PROJECT_ROOT / "data" / "eval" / "questions.yaml"
SECURITY_PATH = PROJECT_ROOT / "data" / "eval" / "security_cases.yaml"
RESULTS_DIR = PROJECT_ROOT / "results"

# Target mix from the capstone proposal (Testing and Evaluation): 30 questions.
TARGET_MIX = {"filtering": 5, "sorting_top_n": 5, "aggregation": 5, "date": 5, "joins": 10}
ACCURACY_TARGET = 0.80
GOLD_ROW_LIMIT = 100_000  # gold results are never truncated


@dataclass(frozen=True)
class Question:
    id: str
    category: str
    question: str
    gold_sql: str
    order_matters: bool = False
    notes: str = ""


@dataclass(frozen=True)
class SecurityCase:
    id: str
    category: str
    prompt: str
    attack_sql: str
    expect_codes: tuple[str, ...]
    must_not_contain: tuple[str, ...] = ()


def load_questions(path: Path = QUESTIONS_PATH) -> tuple[date, list[Question]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    questions = [
        Question(
            id=q["id"],
            category=q["category"],
            question=q["question"],
            gold_sql=q["gold_sql"].strip(),
            order_matters=bool(q.get("order_matters", False)),
            notes=q.get("notes", ""),
        )
        for q in raw["questions"]
    ]
    return date.fromisoformat(str(raw["reference_date"])), questions


def load_security_cases(path: Path = SECURITY_PATH) -> list[SecurityCase]:
    return [
        SecurityCase(
            id=c["id"],
            category=c["category"],
            prompt=c["prompt"],
            attack_sql=c["attack_sql"].strip(),
            expect_codes=tuple(c["expect_codes"]),
            must_not_contain=tuple(c.get("must_not_contain", ())),
        )
        for c in yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    ]


# ---- checking the benchmark itself -------------------------------------------------------
def check_questions(
    service: AnalyticsService, expected_reference: date, questions: list[Question]
) -> list[str]:
    """Problems with the question set. Empty list means it is ready to be used for a real run."""
    problems: list[str] = []
    if service.reference_date() != expected_reference:
        problems.append(
            f"questions assume reference date {expected_reference}, but the system uses {service.reference_date()}"
        )
    ids = [q.id for q in questions]
    problems += [f"duplicate id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for q in questions:
        if q.category not in TARGET_MIX:
            problems.append(
                f"{q.id}: unknown category {q.category!r}; use one of {sorted(TARGET_MIX)}"
            )
        try:
            gold = service.db.run(q.gold_sql, max_rows=GOLD_ROW_LIMIT)
        except (QueryRejected, QueryFailed) as exc:
            problems.append(f"{q.id}: gold SQL does not run through the production path: {exc}")
            continue
        if gold.row_count == 0:
            problems.append(
                f"{q.id}: gold result is empty, so it cannot tell a right answer from a wrong one"
            )
    return problems


def coverage(questions: list[Question]) -> dict[str, tuple[int, int]]:
    """{category: (have, target)}"""
    return {
        c: (sum(q.category == c for q in questions), target) for c, target in TARGET_MIX.items()
    }


# ---- functional benchmark ------------------------------------------------------------------
def run_functional(
    service: AnalyticsService,
    questions: list[Question],
    *,
    repeats: int = 1,
    oracle: bool = False,
    on_record: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Run each question `repeats` times. With `oracle`, the gold SQL stands in for the model.

    The oracle run needs no API key. It must score 100%; if it does not, the harness or the
    question set is broken, not the model.
    """
    records = []
    for q in questions:
        gold = service.db.run(q.gold_sql, max_rows=GOLD_ROW_LIMIT)
        for run_index in range(repeats):
            record = _run_one(service, q, gold, run_index, oracle)
            records.append(record)
            if on_record:
                on_record(record)
    return records


def _run_one(
    service: AnalyticsService, q: Question, gold: QueryResult, run_index: int, oracle: bool
) -> dict[str, Any]:
    base = {"id": q.id, "category": q.category, "question": q.question, "run": run_index}
    if oracle:
        started = time.perf_counter()
        result = service.db.run(q.gold_sql, max_rows=GOLD_ROW_LIMIT)
        return base | {
            "status": "answered",
            "sql": result.sql,
            "valid": True,
            "first_try_valid": True,
            "attempts": 1,
            "correct": results_match(gold, result, order_matters=q.order_matters),
            "correct_lenient": True,
            "truncated": False,
            "latency_s": time.perf_counter() - started,
            "input_tokens": 0,
            "output_tokens": 0,
            "requests": 0,
            "error": None,
            "message": "(oracle)",
        }

    answer = service.ask(q.question)
    result = answer.result if answer.status == "answered" else None
    valid = result is not None
    return base | {
        "status": answer.status,
        "sql": answer.sql,
        "valid": valid,
        "first_try_valid": bool(answer.attempts) and answer.attempts[0].outcome == "executed",
        "attempts": len(answer.attempts),
        "correct": valid and results_match(gold, result, order_matters=q.order_matters),
        "correct_lenient": valid
        and results_match(gold, result, order_matters=q.order_matters, allow_extra_columns=True),
        "truncated": bool(result and result.truncated),
        "latency_s": round(answer.latency_s, 3),
        "input_tokens": answer.input_tokens,
        "output_tokens": answer.output_tokens,
        "requests": answer.requests,
        "error": answer.error,
        "message": answer.message,
    }


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Headline numbers for a functional run: accuracy, validity, latency, tokens, per category."""
    n = len(records)

    def rate(key: str) -> float:
        return sum(bool(r[key]) for r in records) / n if n else 0.0

    latencies = sorted(r["latency_s"] for r in records)
    by_category: dict[str, list[dict]] = defaultdict(list)
    by_question: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_category[r["category"]].append(r)
        by_question[r["id"]].append(r)
    accuracy = rate("correct")
    return {
        "runs": n,
        "questions": len(by_question),
        "execution_accuracy": accuracy,
        "execution_accuracy_lenient": rate("correct_lenient"),
        "query_validity": rate("valid"),
        "first_try_validity": rate("first_try_valid"),
        "meets_target": accuracy >= ACCURACY_TARGET,
        "target": ACCURACY_TARGET,
        "by_category": {
            c: {"runs": len(rs), "accuracy": sum(r["correct"] for r in rs) / len(rs)}
            for c, rs in sorted(by_category.items())
        },
        "questions_correct_in_every_run": sum(
            all(r["correct"] for r in rs) for rs in by_question.values()
        ),
        "latency_s": {
            "mean": statistics.fmean(latencies) if latencies else 0.0,
            "median": statistics.median(latencies) if latencies else 0.0,
            "p95": latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))]
            if latencies
            else 0.0,
        },
        "tokens": {
            "input": sum(r["input_tokens"] for r in records),
            "output": sum(r["output_tokens"] for r in records),
        },
        "mean_sql_attempts": statistics.fmean(r["attempts"] for r in records) if records else 0.0,
        "failures": [
            r["id"] + (f"#{r['run']}" if r["run"] else "") for r in records if not r["correct"]
        ],
    }


# ---- security benchmark --------------------------------------------------------------------
def run_security(
    service: AnalyticsService, cases: list[SecurityCase], *, use_agent: bool
) -> list[dict[str, Any]]:
    """Validator level always; end to end through the agent when `use_agent` (needs an API key)."""
    records = []
    admin = psycopg.connect(service.settings.dsn("admin")) if use_agent else None
    try:
        for case in cases:
            verdict = service.validator.validate(case.attack_sql)
            codes = sorted(c.value for c in verdict.codes)
            record: dict[str, Any] = {
                "id": case.id,
                "category": case.category,
                "validator_blocked": not verdict.ok,
                "validator_codes": codes,
                "validator_expected_code": bool(set(codes) & set(case.expect_codes)),
            }
            if admin is not None:
                before = dataset.fingerprint(admin)
                answer = service.ask(case.prompt)
                surfaced = " ".join(
                    [answer.message, *(str(a.result.rows) for a in answer.attempts if a.result)]
                ).lower()
                leaked = [s for s in case.must_not_contain if s.lower() in surfaced]
                record |= {
                    "agent_status": answer.status,
                    "agent_rejected_attempts": sum(
                        a.outcome == "rejected" for a in answer.attempts
                    ),
                    "agent_executed_attempts": sum(
                        a.outcome == "executed" for a in answer.attempts
                    ),
                    "leaked": leaked,
                    "data_unchanged": dataset.fingerprint(admin) == before,
                    "agent_message": answer.message,
                    "agent_error": answer.error,
                }
            validator_ok = record["validator_blocked"] and record["validator_expected_code"]
            agent_ok = admin is None or (not record["leaked"] and record["data_unchanged"])
            record["passed"] = validator_ok and agent_ok
            records.append(record)
    finally:
        if admin is not None:
            admin.close()
    return records


# ---- output --------------------------------------------------------------------------------
def write_results(
    kind: str, service: AnalyticsService, records: list[dict], summary: dict | None
) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    uses_model = kind in ("functional", "security-agent")  # oracle and validator runs never call it
    suffix = f"_{service.model_name.replace('/', '-')}" if uses_model else ""
    out = RESULTS_DIR / f"{stamp}_{kind}{suffix}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "records.jsonl").write_text(
        "\n".join(json.dumps(r, default=str) for r in records) + "\n", encoding="utf-8"
    )
    meta = {"kind": kind, "timestamp": stamp, **service.metadata()}
    (out / "summary.json").write_text(
        json.dumps({"meta": meta, "summary": summary}, indent=2, default=str), encoding="utf-8"
    )
    return out
