# bank-text2sql

A natural-language-to-SQL assistant over a synthetic banking database, built with FastAPI and SQLite.

Users ask questions in Turkish (e.g. *"Tüzel müşterilerin Eylül ayı ortalama kredi kullanım miktarı nedir?"*).
An LLM drafts the SQL; deterministic code validates it and runs it on a read-only connection.
All data in this repository is synthetic.

How it works, the safety layers and the key design decisions: [docs/architecture.md](docs/architecture.md).

## Status

- [ ] Phase 1 – Foundation (partially done): data generator, read-only execution, SQL validator
      and `POST /api/v1/query` are done. No LLM provider client is wired in yet, so the
      endpoint returns `503 LLM_NOT_CONFIGURED`. Schema docs moved to Phase 2.
- [ ] Phase 2 – Smart pipeline: selectable LLM providers (Gemini first, then Anthropic,
      OpenAI and others), semantic layer and schema docs, time parser, guardrail and
      intent check, clarification, audit logging
- [ ] Phase 3 – Evaluation set, then schema RAG measured against it
- [ ] Phase 4 – Productionization: Docker, CI, `httpx` → `httpx2` test client migration

Details: [Status and roadmap](docs/architecture.md#6-status-and-roadmap).

## Known limitations

- Recursive CTEs (`WITH RECURSIVE`) are rejected. The SQLite authorizer allows only
  SELECT, column reads and function calls, and a recursive CTE needs the `SQLITE_RECURSIVE`
  action. This is deliberate: unbounded recursion is a cheap way to burn CPU. Plain
  (non-recursive) CTEs work.
- Unhandled errors: only `AppError` subclasses are turned into the JSON error format.
  Any other exception returns a plain-text `500 Internal Server Error` (no internals leak).
  No test covers this path yet.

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
