# Conventions
- Code, comments, commit messages, docs in English. User-facing API messages (`AppError.user_message`) in Turkish. Chat with the user in Turkish.
- ruff line length 100, rules E,F,I,B,UP,SIM. mypy `disallow_untyped_defs`; type everything, avoid `type: ignore` (warn_unused_ignores is on).
- Errors: raise `AppError` subclasses (class vars `status_code`, `error_code`, `user_message`); `detail` is for logs only, never returned. Map low-level errors (sqlite3, FileNotFoundError) to AppError at the layer that sees them (e.g. `_classify`, `open_readonly`).
- LLM boundary: pipeline depends only on `SQLGenerator` Protocol; provider output parsed into `SQLDraft` (`extra="forbid"`, answer|refuse). Tests build drafts via `FakeSQLGenerator(sql)` or `FakeSQLGenerator(draft=SQLDraft(...))`.
- API: sync `def` endpoints (blocking sqlite in threadpool); dependencies overridable via `app.dependency_overrides` in tests.
- Tests: `tests/unit` (pure) vs `tests/integration` (generated DB via `build_database` with small `GeneratorConfig`, module-scoped fixture). Use `Settings(_env_file=None, ...)` in tests. Timing tests must not depend on CPU speed (use queries that can't finish, e.g. 3-way cross join).
- Security tests are framed as attacks the layer must stop; add a test per new rejection rule.
- Commits: conventional style `type(scope): summary` with bullet body.
