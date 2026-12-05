# Tech stack
- Python >=3.12 (`.python-version`; mypy/ruff target py312). uv for env + lockfile (`uv.lock`).
- Runtime deps: fastapi, uvicorn[standard], pydantic-settings, sqlglot (30.x), structlog, numpy, faker, google-genai (3.x; pulls in httpx2).
- Dev group: pytest, mypy (pydantic plugin), ruff, httpx (now unused: Starlette TestClient picks httpx2, installed by google-genai; drop in Phase 4).
- DB: SQLite via stdlib `sqlite3`. Dates stored as ISO TEXT, money REAL in TRY.
- LLM providers: Gemini implemented (google-genai 3.x, `models.generate_content`; Interactions API avoided because its errors are private/untyped). Next: Anthropic, OpenAI, ... one `SQLGenerator` each, registered in `app/llm/factory.py`; each SDK is a new dependency and needs user approval. Tests stub the SDK call; no network.
