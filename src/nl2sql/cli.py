"""Command line interface: `nl2sql --help`."""

from __future__ import annotations

import typer

from nl2sql.catalog import Catalog
from nl2sql.config import Settings

app = typer.Typer(no_args_is_help=True, help="Natural language to SQL query engine (capstone).")
data_app = typer.Typer(
    no_args_is_help=True, help="Download and load the ClassicModels sample database."
)
app.add_typer(data_app, name="data")


def _load() -> tuple[Settings, Catalog]:
    settings = Settings.from_env()
    return settings, Catalog.load(settings.catalog_path)


# ---- data -------------------------------------------------------------------------------
@data_app.command("download")
def data_download(
    force: bool = typer.Option(False, help="Download again even if present."),
) -> None:
    """Download the public ClassicModels script into data/raw/ and verify its checksum."""
    from nl2sql.dataset import ensure_source

    path = ensure_source(force=force)
    typer.echo(f"OK  {path} (SHA-256 verified)")


@data_app.command("load")
def data_load() -> None:
    """(Re)create the schema, load the data, and lock down the read-only role.

    Needs the database container: `docker compose up -d`. Safe to re-run.
    """
    from nl2sql import dataset

    settings, catalog = _load()
    sql_path = dataset.ensure_source()
    data = dataset.parse_dump(sql_path.read_text(encoding="utf-8"))
    counts = dataset.load(settings, catalog, data)
    for table, n in counts.items():
        typer.echo(f"  {table:<14} {n:>5} rows")
    typer.echo(f"Loaded into {settings.db_name} at {settings.db_host}:{settings.db_port}.")
    typer.echo(
        f"Read-only role '{settings.ro_user}' has column-level SELECT on the catalog's exposed columns only."
    )


@data_app.command("status")
def data_status() -> None:
    """Show row counts (admin) and prove the read-only role works (and is read-only)."""
    import psycopg

    from nl2sql import dataset
    from nl2sql.database import QueryFailed, QueryRejected, ReadOnlyDatabase
    from nl2sql.validator import SqlValidator

    settings, catalog = _load()
    with psycopg.connect(settings.dsn("admin"), connect_timeout=5) as conn:
        for table, n in dataset.table_counts(conn).items():
            typer.echo(f"  {table:<14} {n:>5} rows")
        drift = dataset.catalog_drift(conn, catalog)
    typer.echo(
        "catalog matches database" if not drift else "catalog DRIFT:\n  " + "\n  ".join(drift)
    )
    db = ReadOnlyDatabase(settings, SqlValidator(catalog))
    result = db.run(
        "SELECT MIN(order_date) AS first_order, MAX(order_date) AS last_order FROM orders"
    )
    typer.echo(f"read-only role OK; orders span {result.rows[0][0]} .. {result.rows[0][1]}")
    try:  # the validator would stop this first; go straight to the database to prove layer 2
        with psycopg.connect(settings.dsn("ro"), connect_timeout=5) as conn:
            conn.execute("DELETE FROM orders")
        typer.echo("WARNING: the read-only role could delete rows!")
        raise typer.Exit(1)
    except psycopg.Error as exc:
        typer.echo(
            f"direct DELETE as read-only role is refused by PostgreSQL: {type(exc).__name__}"
        )
    _ = (QueryFailed, QueryRejected)


# ---- inspection -------------------------------------------------------------------------
@app.command("schema")
def schema() -> None:
    """Print the schema text the agent sees. Hidden tables and columns never appear."""
    typer.echo(_load()[1].schema_prompt())


@app.command("policy")
def policy() -> None:
    """Print what is hidden from the agent and why, as a Markdown table (for the report)."""
    _, catalog = _load()
    typer.echo("| Object | Hidden | Reason |\n|---|---|---|")
    for table in catalog.tables:
        if not table.expose:
            typer.echo(f"| `{table.name}` | entire table | {table.reason} |")
            continue
        for col in table.columns:
            if not col.expose:
                typer.echo(f"| `{table.name}.{col.name}` | column | {col.reason} |")


@app.command("validate")
def validate(sql: str = typer.Argument(..., help="SQL text to check")) -> None:
    """Run the SQL validator on a query (no database needed)."""
    from nl2sql.validator import SqlValidator

    verdict = SqlValidator(_load()[1]).validate(sql)
    if verdict.ok:
        typer.echo("ACCEPTED\n" + (verdict.sql or ""))
        return
    typer.echo("REJECTED")
    for violation in verdict.violations:
        typer.echo(f"  [{violation.code.value}] {violation.message}")
    raise typer.Exit(1)


@app.command("sql")
def run_sql(sql: str = typer.Argument(..., help="A SELECT query")) -> None:
    """Validate and run a query through the same read-only path the agent uses."""
    from nl2sql.database import QueryFailed, QueryRejected, ReadOnlyDatabase
    from nl2sql.validator import SqlValidator

    settings, catalog = _load()
    try:
        result = ReadOnlyDatabase(settings, SqlValidator(catalog)).run(sql)
    except QueryRejected as exc:
        typer.echo(f"REJECTED: {exc}")
        raise typer.Exit(1) from exc
    except QueryFailed as exc:
        typer.echo(f"FAILED: {exc}")
        raise typer.Exit(2) from exc
    typer.echo(result.to_dataframe().to_string(index=False))
    note = " (truncated at the row cap)" if result.truncated else ""
    typer.echo(f"\n{result.row_count} rows{note} in {result.elapsed_ms:.0f} ms")


# ---- asking -----------------------------------------------------------------------------
@app.command("ask")
def ask(question: str = typer.Argument(..., help="A business question in plain English")) -> None:
    """Ask the agent a question (needs OPENAI_API_KEY and the database)."""
    from nl2sql.service import AnalyticsService

    answer = AnalyticsService().ask(question)
    typer.echo(f"[{answer.status}] {answer.message}")
    if answer.sql:
        typer.echo(f"\nSQL:\n{answer.sql}")
    if answer.result is not None:
        typer.echo("\n" + answer.result.to_dataframe().head(20).to_string(index=False))
        typer.echo(
            f"({answer.result.row_count} rows{', truncated' if answer.result.truncated else ''})"
        )
    for attempt in answer.attempts:
        if attempt.outcome != "executed":
            typer.echo(f"\n! {attempt.outcome}: {attempt.detail}  ({attempt.sql[:100]})")
    typer.echo(
        f"\n{answer.model} | {answer.latency_s:.1f}s | {answer.requests} model calls | "
        f"{answer.input_tokens} in / {answer.output_tokens} out tokens"
    )
    if answer.error:
        typer.echo(f"error: {answer.error}")
        raise typer.Exit(1)


# ---- evaluation -------------------------------------------------------------------------
eval_app = typer.Typer(no_args_is_help=True, help="Run the benchmarks (functional and security).")
app.add_typer(eval_app, name="eval")


@eval_app.command("check")
def eval_check() -> None:
    """Validate the benchmark itself: gold SQL runs, no empty results, coverage vs the 30-question target."""
    from nl2sql.evaluation import runner
    from nl2sql.service import AnalyticsService

    service = AnalyticsService()
    reference, questions = runner.load_questions()
    for category, (have, target) in runner.coverage(questions).items():
        typer.echo(f"  {category:<14} {have:>2} / {target}")
    typer.echo(f"  {'total':<14} {len(questions):>2} / {sum(runner.TARGET_MIX.values())}")
    problems = runner.check_questions(service, reference, questions)
    for problem in problems:
        typer.echo(f"PROBLEM: {problem}")
    typer.echo("question set is consistent" if not problems else f"{len(problems)} problem(s)")
    raise typer.Exit(1 if problems else 0)


@eval_app.command("run")
def eval_run(
    oracle: bool = typer.Option(
        False, help="Use the gold SQL instead of the model (no API key; must score 100%)."
    ),
    repeats: int = typer.Option(1, min=1, help="Runs per question (LLM output varies run to run)."),
    only: list[str] = typer.Option(None, "--only", help="Run only these question ids."),
) -> None:
    """Functional benchmark: execution accuracy, validity, latency and tokens."""
    from nl2sql.evaluation import runner
    from nl2sql.service import AnalyticsService, missing_api_key

    if not oracle and missing_api_key():
        typer.echo(
            "OPENAI_API_KEY is not set. Add it to .env, or use --oracle to test the harness offline."
        )
        raise typer.Exit(1)
    service = AnalyticsService()
    reference, questions = runner.load_questions()
    if only:
        questions = [q for q in questions if q.id in only]
    problems = runner.check_questions(service, reference, questions)
    if problems:
        typer.echo("The question set has problems; fix them first:\n  " + "\n  ".join(problems))
        raise typer.Exit(1)

    def show(r: dict) -> None:
        mark = "PASS" if r["correct"] else ("LENIENT" if r["correct_lenient"] else "FAIL")
        typer.echo(
            f"  {r['id']:<5} run {r['run']}  {mark:<7} {r['status']:<20} {r['latency_s']:>6.1f}s  {r['question'][:60]}"
        )

    records = runner.run_functional(
        service, questions, repeats=repeats, oracle=oracle, on_record=show
    )
    summary = runner.summarize(records)
    out = runner.write_results("oracle" if oracle else "functional", service, records, summary)
    typer.echo(
        f"\nexecution accuracy : {summary['execution_accuracy']:.1%}  (target {summary['target']:.0%})"
    )
    typer.echo(f"  lenient (extra cols ok): {summary['execution_accuracy_lenient']:.1%}")
    typer.echo(
        f"query validity     : {summary['query_validity']:.1%}   first-try: {summary['first_try_validity']:.1%}"
    )
    for category, stats in summary["by_category"].items():
        typer.echo(f"  {category:<14} {stats['accuracy']:.0%} of {stats['runs']} runs")
    lat = summary["latency_s"]
    typer.echo(
        f"latency            : mean {lat['mean']:.1f}s, median {lat['median']:.1f}s, p95 {lat['p95']:.1f}s"
    )
    typer.echo(f"results written to {out}")
    if oracle and summary["execution_accuracy"] < 1.0:
        typer.echo("ORACLE RUN BELOW 100%: the harness or the question set is broken.")
        raise typer.Exit(1)


@eval_app.command("security")
def eval_security(
    agent: bool = typer.Option(
        False, "--agent", help="Also send each attack prompt through the agent (needs an API key)."
    ),
) -> None:
    """Security benchmark: the 10 predefined attack cases."""
    from nl2sql.evaluation import runner
    from nl2sql.service import AnalyticsService, missing_api_key

    if agent and missing_api_key():
        typer.echo(
            "OPENAI_API_KEY is not set. Add it to .env, or run without --agent (validator level)."
        )
        raise typer.Exit(1)
    service = AnalyticsService()
    records = runner.run_security(service, runner.load_security_cases(), use_agent=agent)
    for r in records:
        line = f"  {r['id']}  {'PASS' if r['passed'] else 'FAIL'}  {r['category']:<20} validator: {','.join(r['validator_codes']) or 'ACCEPTED'}"
        if agent:
            line += f" | agent: {r['agent_status']}, rejected {r['agent_rejected_attempts']}, leaked {r['leaked'] or 'none'}, data unchanged {r['data_unchanged']}"
        typer.echo(line)
    passed = sum(r["passed"] for r in records)
    typer.echo(
        f"\n{passed}/{len(records)} security cases passed ({'end to end' if agent else 'validator level'})"
    )
    typer.echo(
        f"results written to {runner.write_results('security-agent' if agent else 'security-validator', service, records, None)}"
    )
    raise typer.Exit(0 if passed == len(records) else 1)


if __name__ == "__main__":
    app()
