# Evaluation set

Questions (65 cases) with a known correct answer, used to measure every change to the prompt, the
pipeline, the provider or the model. Results for the current setup are in
[BASELINE.md](BASELINE.md).

## Run it

```bash
# once: the pinned evaluation database (~1 min, data/generated/eval.db)
uv run python -m scripts.generate_data --db-path data/generated/eval.db --seed 42 \
  --individuals 900 --corporates 100 --start 2024-01-01 --end 2026-12-25 --force

uv run python -m evals.run                   # every case once, with the provider in .env
uv run python -m evals.run --repeat 3        # stability: each case three times
uv run python -m evals.run --tag time        # only cases with a tag
uv run python -m evals.run --case time-008   # one case
uv run python -m evals.run --delay 2         # seconds between cases, for rate limits
uv run python -m evals.run --retrieval lexical  # override SCHEMA_RETRIEVAL for the run
```

The run calls the pipeline directly (no HTTP, no audit trail) with the pinned database and
a fixed "today" (2026-12-26, `evals/config.py`), so "son 3 ay" always means the same
dates. It needs a configured provider and sends each question to it. A summary is printed;
the full report (every case, its SQL, outcome and timings) is written to `evals/reports/`,
which is gitignored. Overloaded-provider errors (`LLM_UNAVAILABLE`) are retried after 5,
15 and 30 seconds.

## How a case is judged

Each case in `evals/cases/<category>.toml` has either `gold_sql` or `expected_error`.

- **Answer cases.** The gold SQL and the generated SQL both run on the evaluation database
  and the results are compared by value, not by column name: numbers match within 0.01 (or
  1e-6 relative), `5` equals `5.0`, extra columns in the answer are allowed, and row order
  counts only with `order_matters = true`. `alt_gold_sql` lists other SQL that is just as
  correct (for example grouping by `product_code` instead of `product_name`).
- **Refusal cases.** Correct when the service returns `expected_error`.

Outcomes: `correct`, `wrong_result`, `error` (the pipeline raised, e.g. the period check),
`refused_answerable`, `missed_refusal`, `wrong_refusal`.

Also reported: accuracy per category, table exact match and recall (tables read by the
generated SQL against `tables`; the measure for Phase 3 schema RAG), latency p50/p95, and
with `--repeat` the cases that passed only sometimes.

## Adding a case

1. Pick the category file and the next free id (`<category>-NNN`).
2. Write the question as a user would. It must not equal a semantic-layer example: those
   are in the prompt.
3. Write gold SQL that follows the semantic-layer rules. If the question has a time
   expression, use the parser's bounds for today 2026-12-26 (`col >= 'start' AND col <
   'end_exclusive'`).
4. Set `tables` to the tables the gold SQL reads, and tag the case. Refusals caught by
   the guardrail get the `guardrail` tag.
5. `uv run pytest tests/integration/test_eval_cases.py` checks all of the above without an
   LLM: valid ids, known error codes, tables, period bounds, gold SQL that validates and
   runs.

Changing a case, the database or "today" changes the scores: update BASELINE.md in the
same commit.

## Table selector holdout

`retrieval_holdout.toml` holds 20 questions with only the tables a correct query needs,
written before the table selector (`app/llm/table_selector.py`) and not used to tune it.
`tests/unit/test_table_selector_recall.py` checks that the selector keeps those tables, for
these questions, the evaluation cases and the semantic-layer examples. Do not edit the
holdout to make the selector pass; add new questions instead.
