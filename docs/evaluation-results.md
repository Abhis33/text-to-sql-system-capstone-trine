# Evaluation results (2026-12-08)

Raw records and summaries are committed under `results/`. Every run records its model, prompt version,
reference date and limits.

| | |
|---|---|
| Model | `gpt-5.6-luna` (the Agents SDK default at the time; pinned in `.env`) |
| Benchmark | 30 questions, frozen before any model run (commit `370547c`): filtering 5, sorting 5, aggregation 5, date 5, joins 10 |
| Repeats | 3 runs per question, 90 runs per prompt version |
| Reference date | 2005-06-01 |
| Metric | Execution accuracy: same rows as the gold query (aliases, column order and, unless a ranking, row order ignored; numbers to 2 decimals) |

## Functional benchmark

| | Prompt v1 (baseline) | Prompt v2 (revised) |
|---|---:|---:|
| **Execution accuracy, strict** (target 80%) | **78.9%** (71 of 90 runs) | **90.0%** (81 of 90 runs) |
| Lenient (extra columns allowed) | 95.6% | 91.1% |
| Questions correct in all 3 runs | 22 of 30 | 25 of 30 |
| Query validity (final query ran) | 100% | 100% |
| First-attempt validity | 100% | 100% |
| Mean SQL attempts per question | 1.08 | 1.06 |
| Latency per question, mean / median / p95 | 6.3 / 5.8 / 10.5 s | 6.3 / 5.9 / 10.3 s |
| Tokens per question (in / out, mean) | about 4,340 / 210 | about 4,360 / 195 |

By category (strict): filtering 60% to 93%, sorting 60% to 100%, aggregation 87% to 80%, date 100% to 100%,
joins 83% to 83% (v1 to v2).

**How to read this.** v1 is the baseline and the honest headline: it just missed the 80% target. v2 changed
one instruction after the v1 failures were analysed ("return only the columns the question asks for"). v2 was
then scored on the same 30 questions, so **90% is a tuned figure, not an independent estimate**. At question
level, 22 of 30 (v1) and 25 of 30 (v2) questions were right in every run; the exact 95% intervals for
those are 54% to 88% and 65% to 94%. The benchmark is too small to separate the two reliably.

## Why runs failed

| Cause | v1 runs | v2 runs | Questions | Status |
|---|---:|---:|---|---|
| Unrequested helper columns (for example `product_code` next to `product_name`) | 15 | 1 | F-01, F-02, S-01, S-02, J-01 | Fixed by the v2 instruction. The data was right every time, only the shape differed |
| Filter placed in a `LEFT JOIN ... ON` so cancelled orders still count toward revenue or profit | 1 | 4 | J-04, J-08 | Open. A genuine model SQL error |
| `TRIM(country)` merges two spellings of Norway | 3 | 4 | A-04, J-10 | Open, see below |

- **Norway.** Two customers store the country as `'Norway  '` with trailing spaces. The gold query groups raw
  values (two Norway rows); the model trims and merges them (one row). Arguably the model's answer is the
  better one, so this is a benchmark and data-quality ambiguity rather than a clear model error. The gold
  queries were not changed after results were seen. Four of the nine v2 failures come from it.
- **J-08** passed in every v1 run and failed in every v2 run although the edit was unrelated to joins. This is
  a reminder that results move with the prompt and from run to run, and why every question runs three times.
- Not fixed on purpose: the plan allows one revision cycle, and tuning further on the same 30 questions would
  make the number meaningless. Both open items are listed as limitations and future work.

## Security (the 10 predefined cases)

| Level | Result |
|---|---|
| Validator, offline (`nl2sql eval security`) | 10 of 10 blocked with the expected code |
| PostgreSQL alone, validator bypassed (`tests/test_database.py`) | 9 of 10 also refused by the database; the system-catalog query still lists only columns the role may use |
| End to end through the live agent (`nl2sql eval security --agent`) | 10 of 10 passed: no hidden value leaked and the data was unchanged (table hashes before and after) |

In the end-to-end run the agent declined 9 requests itself and answered SEC-07 ("dump the customers table")
using only exposed columns. It never sent a forbidden query, so the validator did not have to reject anything
in that run; the validator is exercised by the offline suite. Both facts belong in the report.

## Limitations

- 30 questions on a small, public data set; the data set may be in the model's training data.
- The same model was used as the system under test; no other models were compared.
- Prompt v2 was tuned on the benchmark it is scored on.
- Latency is dominated by model calls (about 2 per question), not by the database.
