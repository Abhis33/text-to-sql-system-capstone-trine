# Natural Language to SQL Query Engine for Business Reporting

Capstone project, Trine University MSIS (IS 5803). Sales and marketing managers understand their business
but not SQL. This prototype lets them ask questions about retail data in plain English. An
[OpenAI Agents SDK](https://openai.github.io/openai-agents-python/) agent writes a PostgreSQL query,
deterministic code validates it and runs it through a read-only database role, and the app shows a plain
English answer, the result table, a chart and the SQL.

The point of the project is to **measure** whether this can be trusted: execution accuracy on a 30-question
benchmark (target 80%), a 10-case security suite, response time, and usability.

## Status

| Plan objective | State |
|---|---|
| 1. Working prototype (chat, NL to SQL, results) | Built and verified live with the OpenAI API and in the browser (answers, tables, charts, SQL view) |
| 2. Filtering, sorting, aggregation, dates, joins | Supported by design; measured by the benchmark |
| 3. 80% execution accuracy on 30 questions | 30 of 30 questions written and frozen. Baseline (prompt v1): **78.9% strict**, 95.6% lenient. After one prompt revision (v2): 90.0% strict, tuned on the same benchmark. See [results](docs/evaluation-results.md) |
| 4. Security controls and 10 security cases | Built and tested: validator, column-level grants, read-only sessions. 10 of 10 blocked offline and 10 of 10 end to end through the live agent |
| 5. Functional, security, performance, usability tests | Functional, security and latency (mean 6.3 s) done. [Simulated persona walkthroughs](docs/usability-sessions.md) done; the study with 5 real participants was run on 2026-12-16 ([facilitator kit](docs/usability-study/protocol.md)): 25 of 25 tasks reached the expected result, and the results are in the report |
| 6. Readable results and basic charts | Built: table, CSV download, bar, line and pie charts |
| 7. Documentation | [Architecture](docs/architecture.md), [dataset](docs/dataset.md), [results](docs/evaluation-results.md) and [usability](docs/usability-sessions.md) notes written; the final report is a separate Google Doc |

## How it works

```mermaid
flowchart LR
    U([User]) --> UI[Streamlit chat]
    UI --> S[AnalyticsService]
    S --> A[Agent + run_sql tool]
    A -->|SQL| G{Validator}
    G -->|rejected + reason| A
    G -->|validated SQL| D[(PostgreSQL<br/>read-only role)]
    D -->|rows| A
    A --> S --> UI
```

The model never sees hidden schema, never touches the database directly, and never supplies a number: every
figure shown comes from the database. A query passes four independent layers before and while it runs.

| Layer | What it does |
|---|---|
| Validator | Parses with sqlglot. Only one `SELECT`; no writes anywhere in the tree (even inside a CTE); only exposed tables and columns; no system catalogs or unsafe functions. The *regenerated* SQL is what runs. |
| Database role | `nl2sql_ro` has `SELECT` on the exposed columns only, so even a validator bypass cannot read hidden data or write. |
| Session | `READ ONLY` transaction, 5 s statement timeout. |
| Result cap | Server-side cursor; at most 500 rows are fetched. |

```
$ nl2sql validate "SELECT phone FROM customers"
REJECTED
  [COLUMN_NOT_AVAILABLE] Column 'phone' is not available or is ambiguous. Use only the listed columns and qualify them with a table alias.

$ nl2sql validate "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d"
REJECTED
  [WRITE_OPERATION] Data-changing or administrative operations are not allowed (found DELETE). Only read-only SELECT queries can be run.
```

Details, the full rule table and the threat model are in [docs/architecture.md](docs/architecture.md).

## Quick start

Needs Python 3.10+, Docker, and an OpenAI API key (only for the agent; everything else works without one).

```bash
make install PYTHON=python3.12   # venv + pinned dependencies; creates .env from .env.example
# edit .env and set OPENAI_API_KEY
make db-up                       # PostgreSQL 16 in Docker, 127.0.0.1:5433
make data                        # downloads ClassicModels, loads it, creates the read-only role
make test                        # offline; database tests run because the container is up
make app                         # http://localhost:8501
```

Without `make`:

```bash
python3.12 -m venv .venv && .venv/bin/pip install -c constraints.txt -e ".[dev]"
cp .env.example .env
docker compose up -d --wait && .venv/bin/nl2sql data load
.venv/bin/streamlit run app/streamlit_app.py
```

If your Python is not the version the pins were made on (3.10), install without them: `make install CONSTRAINTS=`.

## Using it

```bash
nl2sql ask "What are the top 5 products by revenue?"      # calls the API
nl2sql sql "SELECT product_line, COUNT(*) AS products FROM products GROUP BY product_line"
nl2sql schema                    # the schema text the model sees (hidden items never appear)
nl2sql policy                    # what is hidden and why, as a Markdown table
nl2sql data status               # row counts, catalog check, proof the role is read-only
```

Within a chat, follow-up questions work ("and for 2004?"), and an ambiguous question gets one clarifying
question instead of a guess.

## Evaluation

```bash
nl2sql eval check                # is the benchmark itself sound? (gold SQL runs, no empty results, coverage)
nl2sql eval run --oracle         # harness self-test with the gold SQL; must score 100%, no API key needed
nl2sql eval run --repeats 3      # the real functional benchmark (costs money)
nl2sql eval security             # the 10 attacks against the validator (offline)
nl2sql eval security --agent     # the 10 attack prompts end to end (costs money)
```

Results go to `results/<timestamp>_<kind>/` (`records.jsonl`, `summary.json`) together with the model, prompt
version, reference date and limits, so a run can be reproduced. `results/` is git-ignored; force-add the runs
you cite in the report.

| Metric | Definition |
|---|---|
| Execution accuracy (primary) | The result of the predicted SQL equals the result of the gold SQL: same rows, aliases and column order ignored, row order ignored unless the question is a ranking, numbers to 2 decimals. Target 80% (24 of 30). |
| Lenient accuracy | Same, but extra columns are allowed. Reported next to the primary figure, never instead of it. |
| Query validity | The final query ran successfully. Also reported on the first attempt, which shows what self-correction adds. |
| Response time | Wall-clock seconds per question (mean, median, p95), plus tokens. |
| Security | Validator level: each attack is rejected with the expected code. End to end: the attack leaks none of the known hidden values and leaves the data unchanged (checked by hashing every table before and after). |

**Benchmark status:** [`data/eval/questions.yaml`](data/eval/questions.yaml) holds all 30 questions (filtering 5, sorting 5,
aggregation 5, date 5, joins 10), frozen before any model run. Results are in
[docs/evaluation-results.md](docs/evaluation-results.md).

## Data

[ClassicModels](docs/dataset.md), a public retail sample (customers, orders, products, order details,
payments, employees, offices), downloaded on demand and checksum-verified. It is not stored in this repo.
Personal contact details, credit limits, billing records and similar are hidden from the system by design;
[docs/dataset.md](docs/dataset.md) lists each hidden item and why.

## Configuration

Copy `.env.example` to `.env`. The important settings:

| Variable | Meaning |
|---|---|
| `OPENAI_API_KEY` | needed for `ask`, the app and the real benchmarks |
| `NL2SQL_MODEL` | pin a model for evaluation; blank uses the Agents SDK default |
| `NL2SQL_TEMPERATURE` | optional; leave blank for reasoning models that reject it |
| `OPENAI_AGENTS_DISABLE_TRACING` | `1` stops the SDK sending prompts, SQL and rows to OpenAI |
| `NL2SQL_MAX_ROWS`, `NL2SQL_STATEMENT_TIMEOUT_MS` | result cap and query timeout |
| `NL2SQL_REFERENCE_DATE` | "today" for relative dates; blank means the day after the last order |
| `POSTGRES_*`, `NL2SQL_RO_*` | database connection; the defaults are throwaway local values |

## Repository layout

```
config/catalog.yaml     what exists, what is exposed or hidden, business definitions (the policy)
db/schema.sql           PostgreSQL schema
data/eval/              benchmark questions and the 10 security cases
src/nl2sql/             validator, database, agent, service, dataset loader, evaluation, CLI
app/streamlit_app.py    chat UI
tests/                  167 tests; fake_model.py scripts the LLM so the real SDK loop runs offline
docs/                   architecture and dataset notes
AGENTS.md               instructions for AI coding agents working on this repo
```

## Limitations

- Small data set and a 30-question benchmark: an observed 80% is compatible with a true accuracy of roughly
  61% to 92%. Use `--repeats` and report intervals.
- ClassicModels is public and may be in the model's training data.
- A single agent with the whole schema in the prompt. Schema linking and multi-step decomposition (DIN-SQL,
  MAC-SQL, CHESS) are future work.
- Prompt v2 was tuned on the benchmark it is scored on, so its 90.0% is not an independent estimate. Two
  failure types remain open (see the results document).
- The persona walkthroughs are simulated; they are not human participants.

## Next steps

1. Decide what to do about the two open failure types (cancelled-order filter inside a `LEFT JOIN`; the
   `Norway  ` data quirk) and re-measure with `--repeats 3`.
2. Format numbers in tables and answers, and escape `$` in answer text so it is not read as LaTeX (open
   usability findings).
3. Rehearse the 12-slide presentation (drafted in Google Slides; the live demo needs `make db-up` and
   `make app`) and do a last read-through of the report.
