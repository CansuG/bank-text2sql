# bank-text2sql

A natural-language-to-SQL assistant over a synthetic banking database, built with FastAPI and SQLite.

Users ask questions in Turkish (e.g. *"Tüzel müşterilerin Eylül ayı ortalama kredi kullanım miktarı nedir?"*).
The system classifies intent, asks a clarifying question when the request is ambiguous, extracts the time range,
retrieves the relevant schema documentation, generates SQL with an LLM, validates it, and runs it on a read-only connection.

## Design principles

- The LLM understands language and drafts SQL; safety checks, date handling, validation and execution are deterministic code.
- Every LLM output is validated (Pydantic models, SQL AST checks).
- Defense in depth: rule-based guardrail, intent check, AST validation, read-only connection, SQLite authorizer.
- All data in this repository is synthetic.

## Status

- [ ] Phase 1 – Foundation (partially done)
  - [x] Synthetic data generator with validation
  - [x] Read-only execution (read-only URI, `query_only`, SQLite authorizer, timeout, row cap)
  - [x] Basic text-to-SQL path: `POST /api/v1/query` with SQL AST validation; the LLM sits
        behind an interface and no provider client is wired in yet, so the endpoint returns
        `503 LLM_NOT_CONFIGURED`
  - [ ] Schema docs (moved to Phase 2, with the semantic layer)
- [ ] Phase 2 – Smart pipeline: LLM provider client, understanding step, clarification,
      time parser, semantic layer and schema docs
- [ ] Phase 3 – Schema RAG and evaluation
- [ ] Phase 4 – Productionization: Docker, tests, CI
  - Starlette warns that `httpx` is deprecated for its test client in favor of `httpx2`;
    migrate the test dependency.

## Known limitations

- Recursive CTEs (`WITH RECURSIVE`) are rejected. The SQLite authorizer allows only
  SELECT, column reads and function calls, and a recursive CTE needs the `SQLITE_RECURSIVE`
  action. This is deliberate: unbounded recursion is a cheap way to burn CPU. Plain
  (non-recursive) CTEs work.

## Getting started

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync                        # install the exact locked environment
cp .env.example .env           # then fill in your API key

# synthetic database (~1 min, written to data/generated/bank.db)
uv run python -m scripts.generate_data

uv run pytest                  # tests
uv run ruff check .            # lint
uv run mypy app                # type check

# dev server; --reload-dir keeps the watcher off .venv and caches
uv run uvicorn app.main:app --reload --reload-dir app
```

API docs: http://127.0.0.1:8000/docs
