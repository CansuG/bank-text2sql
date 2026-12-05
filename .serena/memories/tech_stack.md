# Tech stack
- Python >=3.12 (`.python-version`; mypy/ruff target py312). uv for env + lockfile (`uv.lock`).
- Runtime deps: fastapi, uvicorn[standard], pydantic-settings, sqlglot (30.x), structlog, numpy, faker.
- Dev group: pytest, mypy (pydantic plugin), ruff, httpx (Starlette TestClient; deprecation warning -> migrate to httpx2 in Phase 4).
- DB: SQLite via stdlib `sqlite3`. Dates stored as ISO TEXT, money REAL in TRY.
- No LLM provider SDK installed yet. Phase 2 plan: selectable providers (Gemini first, then Anthropic, OpenAI, ...), one `SQLGenerator` implementation each, chosen by `LLM_PROVIDER`; each SDK is a new dependency and needs user approval.
