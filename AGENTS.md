# AGENTS.md

Guidance for AI coding agents working in this repository. Humans: see [README.md](README.md).

## What this is

A natural-language-to-SQL chatbot for business reporting (MSIS capstone). A user asks a question in
English; an OpenAI Agents SDK agent writes a PostgreSQL query; deterministic code validates it and runs
it through a read-only database role; the app shows the answer, the result table, a chart and the SQL.
It is a prototype to be **evaluated** (execution accuracy, security, latency), not a production product.

Scope: this repository only. Instructions in parent-directory `AGENTS.md` files (for example about
Unity) do not apply here.

## Commands

The machine's default `python3` may be too old. Always use the project venv (`.venv/bin/...`).

```bash
make install PYTHON=python3.12   # venv + pinned deps (needs Python 3.10+); copies .env.example to .env
make db-up                       # PostgreSQL 16 in Docker on 127.0.0.1:5433, waits until healthy
make data                        # download ClassicModels, load it, create the read-only role
make test                        # pytest; database tests skip themselves if the container is down
make lint                        # ruff check + format --check   (make fmt fixes)
make app                         # Streamlit UI on http://localhost:8501
.venv/bin/nl2sql --help          # data / schema / policy / validate / sql / ask / eval
.venv/bin/nl2sql eval run --oracle   # harness self-test: gold SQL must score 100%, needs no API key
```

Run `make check` (lint + tests) before reporting work as done.

## Layout

```
config/catalog.yaml        single source of truth: tables, columns, what is exposed or hidden, glossary
db/schema.sql              PostgreSQL DDL for the sample data set
data/eval/                 questions.yaml (functional benchmark), security_cases.yaml (10 attacks)
data/raw/                  downloaded source data (git-ignored, never commit)
src/nl2sql/
  config.py                Settings from env / .env
  catalog.py               strict catalog parser; schema prompt text; column grants
  validator.py             SqlValidator: parse, check, regenerate SQL (security-critical)
  database.py              ReadOnlyDatabase: validate then execute (role, read-only txn, timeout, row cap)
  dataset.py               download, parse the MySQL dump, load, role and grants, drift check
  prompts.py               agent instructions; PROMPT_VERSION
  agent.py                 Agents SDK agent, run_sql tool, SQL guardrail, structured output
  service.py               AnalyticsService.ask(): used by UI, CLI and evaluation
  viz.py                   chart choice and Plotly figures
  evaluation/              compare.py (result matching), runner.py (benchmarks, summaries)
  cli.py                   Typer CLI
app/streamlit_app.py       chat UI
tests/                     pytest; fake_model.py scripts the LLM so the real SDK loop runs offline
docs/                      architecture.md, dataset.md
results/                   evaluation output (git-ignored)
```

## Invariants: do not break these

1. **Least privilege.** The app, UI, agent and evaluation of model output use only `settings.dsn("ro")`
   (role `nl2sql_ro`). The admin DSN is for `dataset.py`, the fingerprint check in
   `evaluation/runner.py`, and tests. Never hand the admin DSN to anything the model can influence.
2. **One gate.** All model-written SQL goes through `SqlValidator`, and the **regenerated**
   `ValidationResult.sql` is what runs, never the original string. Do not add a code path that passes
   model text straight to psycopg.
3. **The catalog is the policy.** `config/catalog.yaml` decides what the model sees (prompt), what the
   validator allows, and what the role is granted. Hidden items must never appear in prompts, validator
   messages or tool output. After editing the catalog run `nl2sql data load` (re-applies grants) and the tests.
4. **Fail closed.** Unexpected validator errors reject the query. Never loosen a check to make a test pass.
   Any change to `validator.py` needs a new test in `tests/test_validator.py`, and all 10 cases in
   `data/eval/security_cases.yaml` must stay blocked.
5. **Numbers come from the database.** The service shows rows from `RunState`, not model text, and
   downgrades an "answered" reply that has no successful query behind it.
6. **No secrets in git.** Never commit `.env`, API keys, or `data/raw/`. Never print environment values.

## Tests and cost

- `pytest` must pass offline. **No test may call OpenAI.** Script the model with `tests/fake_model.py`.
- Tests marked `db` need the container and skip themselves otherwise.
- `nl2sql ask`, `nl2sql eval run` (without `--oracle`) and `nl2sql eval security --agent` call the API and
  cost money. Do not run them unless the user asked.

## Evaluation integrity

The capstone's headline number is execution accuracy on 30 questions (target 80%). Keep it honest:
- Do not edit a gold query or a question after seeing model results without a `notes:` entry saying why.
- Bump `PROMPT_VERSION` in `prompts.py` whenever the instruction text changes; results record it.
- Pin a model with `NL2SQL_MODEL` for real runs and use `--repeats` (LLM output varies run to run).
- Business definitions (for example revenue excludes `Cancelled` orders) live in the catalog glossary.
  Gold SQL must follow them.

## Conventions

- Python 3.10+, `from __future__ import annotations`, type hints, `ruff` (line length 100).
- Short modules; comments explain why, not what. Keep error messages free of hidden schema names.
- Do not add dependencies without asking. `sqlglot` (30.x) and `openai-agents` (0.26.x) are pinned
  deliberately; their behavior changes between releases and the test suite is the safety net.

## Facts that are easy to get wrong

- The sample data ends 2005-05-31, so relative dates use a reference date (default: day after the last
  order). The agent is told to use explicit date literals; `CURRENT_DATE` and `NOW()` are rejected.
- The source data spells one job title `'Sale Manager (EMEA)'`. It is kept as stored; the catalog lists it.
- Docker project `nl2sql`, container `nl2sql-postgres`, host port 5433. Other containers on the machine
  belong to other projects: do not touch them.
- `data/raw/` is re-downloadable and checksum-verified (`nl2sql data download`).

## Ask the user first

Changing the exposure policy or database grants, adding dependencies, running paid evaluations,
changing the benchmark question set after a run, committing evaluation results, or `docker compose down -v`.
