# Suggested commands
- `uv sync` — install locked env.
- `uv run python -m scripts.generate_data [--db-path P] [--seed N] [--force]` — build synthetic DB (default `data/generated/bank.db`, ~1 min; refuses to overwrite without `--force`).
- `uv run uvicorn app.main:app --reload --reload-dir app` — dev server (`--reload-dir` keeps watcher off .venv).
- `uv run pytest` / `uv run ruff check .` / `uv run mypy app`.
- `uv run mypy tests` — not part of the standard check but currently clean; keep it so.
- Darwin: BSD `sed -i` needs `''`; no `timeout` command by default.
