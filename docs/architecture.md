# Architecture

## Request flow

The numbered steps are the seven workflow steps of the project proposal. Everything between steps 3 and 6
is deterministic code; the model only decides what to ask and writes the SQL.

```mermaid
flowchart LR
    U([User]) --> UI[Streamlit chat<br/>app/streamlit_app.py]
    UI --> S[AnalyticsService.ask<br/>service.py]
    S --> A[Agent<br/>OpenAI Agents SDK<br/>agent.py]
    A -->|run_sql: sql| G{SQL guardrail<br/>SqlValidator}
    G -->|rejected: reason| A
    G -->|validated SQL| D[(PostgreSQL<br/>role nl2sql_ro)]
    D -->|rows| A
    D -->|rows| S
    A -->|status, message, chart hint| S
    S --> R[Answer: message, table,<br/>chart, SQL]
    R --> UI
```

| Step (proposal) | Where |
|---|---|
| 1. Receive a natural language question | `AnalyticsService.ask` |
| 2. Identify intent and relevant tables | the model, using the exposed schema and glossary in its instructions (`prompts.py`) |
| 3. Generate SQL | the model calls `run_sql` (`agent.py`) |
| 4. Validate against security and syntax rules | `SqlValidator` as a tool-input guardrail (`validator.py`) |
| 5. Execute on the read-only connection | `ReadOnlyDatabase.run` (`database.py`) |
| 6. Format as a table or chart | `viz.py`, `app/streamlit_app.py` |
| 7. Explain the results | the model's structured reply (`AgentReply.message`) |
| Clarify or refuse | `AgentReply.status`: `needs_clarification`, `cannot_answer` |

## Design decisions

- **One agent, one tool.** The proposal's initial scope is a single agent with clearly defined tools. The
  literature (DIN-SQL, MAC-SQL, CHESS) suggests decomposition helps on large schemas; with 7 small tables the
  whole schema fits in the prompt, so schema linking is deferred to future work.
- **Self-correction through the tool result.** A rejected or failed query comes back to the model as the tool
  output with a plain-language reason, and it may retry (`max_turns`, default 8).
- **The database supplies every number.** The tool records each attempt in `RunState`. The UI shows the rows
  and SQL from the last successful execution, not the model's description of them. An "answered" reply without
  a successful query is downgraded to an error (`unverified_answer`).
- **Validate, then execute the regenerated SQL.** The validator re-emits SQL from the parsed tree, so the
  database parses exactly what was checked, and comments and trailing statements cannot survive.
- **Exposure is configuration.** One YAML file drives the prompt, the validator and the database grants, so the
  three cannot drift apart. `nl2sql data load` fails if the file and the live schema disagree.
- **One event loop.** Streamlit reruns and the evaluation loop call the agent repeatedly. A single background
  loop avoids "event loop is closed" errors from the SDK's shared HTTP client.

## Defence in depth

| # | Layer | Mechanism | Stops |
|---|---|---|---|
| 0 | Prompt | hidden schema is never shown to the model | accidental use of hidden data |
| 1 | `SqlValidator` | sqlglot AST checks; regenerated SQL | writes, stacked statements, system tables, hidden tables/columns, `SELECT *` on partly hidden tables, unsafe functions |
| 2 | PostgreSQL privileges | role `nl2sql_ro` with `SELECT (exposed columns)` only; no TEMP, no CREATE | anything outside the exposed columns, all writes and DDL, `pg_read_file` |
| 3 | Session | `READ ONLY` transaction, `statement_timeout`, `lock_timeout` | writes even if a privilege existed, runaway queries |
| 4 | Result handling | server-side cursor, row cap (default 500) | huge results and memory use |

`tests/test_database.py` proves layers 2 to 4 hold without the validator (including after the session's
read-only flag is switched off), and that 9 of the 10 predefined attacks are also refused by PostgreSQL itself.
The exception is the system-catalog query, where the database still only lists columns the role may use.

## Validator rules

All violations carry a stable code (`validator.Code`). Messages never name a hidden object the caller did not
already type, so the validator is not an oracle for the hidden schema.

| Code | Rule | Example |
|---|---|---|
| `EMPTY`, `TOO_LONG`, `PARSE_ERROR` | non-empty, at most 4000 characters, parses as PostgreSQL | `SELECT (1` |
| `MULTIPLE_STATEMENTS` | exactly one statement | `SELECT 1; DROP TABLE orders` |
| `NOT_SELECT` | root is a SELECT or set operation | `DELETE ...`, `EXPLAIN ...`, `SET ROLE`, `DO $$ ... $$` |
| `WRITE_OPERATION` | no DML, DDL, `INTO`, `FOR UPDATE` anywhere in the tree | `WITH d AS (DELETE ... RETURNING *) SELECT ...` |
| `SYSTEM_TABLE` | no `pg_*`, `pg_catalog`, `information_schema` | `SELECT * FROM pg_roles` |
| `TABLE_NOT_AVAILABLE` | every table is an exposed catalog table in `public` | `FROM payments` |
| `TABLE_FUNCTION` | table functions only `generate_series` | `FROM pg_ls_dir('/')`, `dblink(...)` |
| `CTE_NAME_CONFLICT` | a CTE may not share a name with a table or `pg_*` | `WITH payments AS (SELECT * FROM payments)` |
| `COLUMN_NOT_AVAILABLE` | every column resolves against the exposed schema (also catches ambiguity) | `SELECT phone FROM customers` |
| `STAR_NOT_ALLOWED` | `*` only on tables with no hidden column (`COUNT(*)` is fine) | `SELECT * FROM customers` |
| `FUNCTION_NOT_ALLOWED` | unmodelled functions only if allowlisted; no system-information functions | `pg_sleep`, `pg_read_file`, `version()`, `current_user` |
| `NONDETERMINISTIC_FUNCTION` | no `CURRENT_DATE`, `NOW()`, `RANDOM()` (results must be reproducible) | `WHERE order_date > NOW()` |
| `TOO_COMPLEX` | at most 10 table references | |
| `VALIDATION_ERROR` | any unexpected error rejects the query (fail closed) | |

## Threat model

**Assets:** the integrity of the data; confidentiality of hidden columns and tables; availability of the
database. **Threats considered:** a user asking for forbidden things; a model that misbehaves or is talked
into it; indirect prompt injection through data values (`orders.comments` is hidden for this reason).

**Residual risks, stated plainly:**
- The role can read PostgreSQL system catalogs (they cannot be revoked for a login role). The validator blocks
  them; if it failed, `information_schema` still lists only columns the role may use, but `pg_catalog` would
  show names.
- Allowed but expensive queries are bounded by the 5 s timeout and the row cap, not prevented.
- A syntactically valid query can still answer the wrong question. That is what execution accuracy measures.
- With tracing on, the Agents SDK sends prompts, SQL and result rows to OpenAI. The sample data is public.
  Set `OPENAI_AGENTS_DISABLE_TRACING=1` for anything sensitive.
- sqlglot and PostgreSQL could parse an exotic construct differently. Executing the regenerated SQL and the
  database privileges (layers 2 to 4) are the answer to that.

## Extending

- **Expose or hide something:** edit `config/catalog.yaml`, then `nl2sql data load` and `make test`.
- **Allow another function:** add it to `DEFAULT_ALLOWED_FUNCTIONS` in `validator.py` with a test.
- **Change the model:** set `NL2SQL_MODEL`; the evaluation records it.
- **Another data set:** replace `dataset.py`, `db/schema.sql`, the catalog and the benchmark files.
