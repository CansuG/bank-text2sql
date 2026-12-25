# Suggested commands
- `uv sync` — install locked env.
- `uv run python -m scripts.generate_data [--db-path P] [--seed N] [--start D] [--end D] [--individuals N] [--corporates N] [--force]` — build synthetic DB (default `data/generated/bank.db`, 5,000 customers, 2023-01-01..yesterday, ~7 min, ~1.2 GB; refuses to overwrite without `--force`). Test fixtures pass a small config with `start=2025-01-01` explicitly.
- `uv run uvicorn app.main:app --reload --reload-dir app` — dev server (`--reload-dir` keeps watcher off .venv).
- `uv run pytest` / `uv run ruff check .` / `uv run mypy app`.
- `uv run python -m evals.run [--repeat N] [--tag T] [--case ID] [--delay S]` — evaluation set against the provider in .env; needs `data/generated/eval.db` (command in `evals/README.md` / `evals/config.py`). Calls the real LLM: run only when asked or when measuring a change. `uv run mypy evals` is clean too.
- `uv run mypy tests` — not part of the standard check but currently clean; keep it so.
- Darwin: BSD `sed -i` needs `''`; no `timeout` command by default.
