# bank-text2sql — core

NL (Turkish) -> SQL over a synthetic SQLite banking DB, FastAPI. LLM only drafts SQL; safety, validation, execution are deterministic code.

## Source map
- `app/main.py` — FastAPI app, includes routers, `AppError` -> JSON handler (`ErrorResponse{error_code, message}`).
- `app/api/v1/query.py` — `POST /api/v1/query`; deps `get_sql_generator` (calls `build_sql_generator`) and `get_settings`.
- `app/pipeline/text_to_sql.py` — `run_text_to_sql`: `check_question` (guardrail; hit => same `REFUSAL_ERRORS`, no DB read, no LLM call) -> `resolve_time_expressions` -> `PromptContext` (with `load_data_period`, cached by path+mtime, and `time_ranges`) -> generate -> refusal => `REFUSAL_ERRORS` (400 `QuestionRejectedError` subclasses) -> `validate_sql` -> `check_periods_are_used` (`period_check.py`: SQL date comparisons parsed into bounds; every resolved period's start and exclusive end must be among them, touching periods may merge; else 502 `LLMOutputError`) -> `execute_readonly_query`. Assumptions: code-written period sentences first, then the LLM's. Single-message service: no clarifying questions; open time expressions the parser misses use the latest matching period, stated by the LLM.
- `app/audit/store.py` — `write_audit_record`: one `query_audit` row per /query request in `AUDIT_DB_PATH` (separate SQLite, WAL). Question masked (`mask_identifiers`, 10–11 digits); result rows never stored; raw `draft_sql` kept even when rejected. Write failure => 503 `AuditUnavailableError` (fail-closed, from `finally` in `app/api/v1/query.py`). Pipeline fills `QueryTrace`.
- `app/main.py` — `request_context` middleware: UUID request id (state, structlog contextvars, `X-Request-ID`), and non-`AppError` exceptions => JSON 500 `INTERNAL_ERROR`. `app/core/logging.py` `configure_logging(LOG_LEVEL, LOG_FORMAT console|json)`. Never log the question text.
- `evals/` — evaluation set: cases in `evals/cases/*.toml` (gold SQL vs expected_error, `tables`, `period_check`, `alt_gold_sql`), pinned eval.db + today 2026-12-26 in `evals/config.py`, comparison by value in `evals/compare.py`. Gold SQL must use parser bounds for today 2026-12-26; `tests/integration/test_eval_cases.py` enforces it. Any change that moves scores updates `evals/BASELINE.md` in the same commit.
- `tests/conftest.py` — autouse `audit_db` fixture points `AUDIT_DB_PATH` at a tmp file; tests must never write to `data/generated/`.
- `app/pipeline/steps/guardrail.py` — narrow keyword rules (write verbs in request forms, SQL write keywords, PII terms, instruction overrides, writing tasks, no letters). Precision over recall: every new rule needs must-pass cases in `tests/unit/test_guardrail.py`; all semantic-layer example questions must pass. Endpoint tests of deeper layers use neutral questions so the guardrail does not intercept them.
- `app/core/text.py` — `normalize` (Turkish lowercasing, keeps positions; never `str.lower`) and `TURKISH_LETTER`.
- `app/pipeline/steps/time_parser.py` — deterministic Turkish time parser. Anchor = today (not data end); "son N gün/hafta/ay/yıl" = rolling window ending today ("son 3 ay" on 2026-12-26 = 2026-09-27..2026-12-26); running periods end today; month/quarter without year = most recent started one. Explicit dates (numeric, ISO, 'D Ay [YYYY]', 'D-D Ay [YYYY]', numeric ranges) are resolved first so their year/month is not read alone; impossible dates mask without a period. '<ay> sonu/başı', 'geçen ay sonu', '2025 yıl sonu', 'bu yıl başı' = one day; bare 'ay sonu' is not resolved (a series); 'sonuç' is not 'sonu'. Prompt gets half-open bounds (`start`, `end_exclusive`). `coverage_note` skips the gap when only today is missing (data is T-1). Uses `normalize` from `app/core/text.py`.
- `app/pipeline/steps/sql_validator.py` — sqlglot AST checks; returns SQL regenerated from the AST (comments stripped). Execute that, never raw LLM text.
- `app/db/connection.py` — read-only execution layers + `PII_COLUMNS` (single source of truth for PII).
- `app/db/schema.sql` — schema (DDL + conventions comments); also the source for the LLM schema context.
- `app/llm/base.py` — `SQLGenerator` Protocol (`generate(question, PromptContext)`), `SQLDraft` (`decision` answer|refuse; answer: `sql`+`assumptions`; refuse: `refusal_reason` restricted_data|write_request|off_topic; consistency enforced by a model validator), `PromptContext` (schema, semantic, today, data_start, data_end), `parse_sql_draft`, `render_text_to_sql_prompt` (string.Template `$schema`/`$semantic`/`$today`/`$data_start`/`$data_end`/`$question`; no other `$` allowed in the template).
- `app/llm/factory.py` — `build_sql_generator(settings)`: `_BUILDERS` registry keyed by `LLM_PROVIDER`; empty key/model or unknown provider -> `LLMNotConfiguredError`. New provider = new module + one registry entry.
- `app/llm/gemini.py` — `GeminiSQLGenerator` (google-genai `models.generate_content`, JSON schema from `SQLDraft`); `errors.APIError`/`httpx2.HTTPError` -> `LLMUnavailableError`; empty text -> `LLMOutputError`. `build_gemini_generator` is `lru_cache`d.
- `app/llm/schema_context.py` — schema text for the LLM with PII columns and constraints mentioning them removed.
- `app/llm/prompts/text_to_sql.md` — prompt template.
- `app/core/config.py` — `Settings` (pydantic-settings, `.env`), cached `get_settings`.
- `app/core/exceptions.py` — `AppError` hierarchy.
- `app/schemas/query.py` — request/response models.
- `scripts/generate_data.py` — reproducible synthetic data generator + post-generation validation.
- `tests/fakes.py` — `FakeSQLGenerator`; test-only, never imported by app code.
- `semantic_layer/tables/<table>.toml` + `app/llm/semantic_layer.py` — per-table business docs (terms, value meanings, rules, example SQL) rendered into the prompt as `$semantic`. Loaded with stdlib `tomllib`, checked against `schema.sql` (unknown table/column, values outside CHECK lists, PII mentions, missing table doc -> `SemanticLayerError`); example SQL is run by an integration test. Filter by `product_code`; product codes must match `scripts/generate_data.PRODUCTS`.
- `app/retrieval/`, `evals/` — placeholders for later phases. Phase order and the RAG approach (semantic layer done in Phase 2; eval set, then hybrid retrieval in Phase 3): `docs/architecture.md` section 6.
- `app/llm/table_selector.py` — `select_tables(question) -> SelectedTables`, used when `SCHEMA_RETRIEVAL=lexical` (the default; `off` = full schema). Prefix match of question words against Turkish terms of each `TableDoc` (synonyms 3, other multi-word terms 2, single words 2 if unique to a table else 1; threshold 2), `products` companion for accounts/loans, `join_up` along FKs, fallback to all tables. `load_schema_context(only)` / `load_semantic_context(only)` filter. Recall test `tests/unit/test_table_selector_recall.py` covers eval cases, doc examples and `evals/retrieval_holdout.toml` (held out: never tune on it; add new questions instead). Audit columns `selected_tables`, `prompt_chars` (migrated with ALTER TABLE).
- `docs/architecture.md` — architecture doc; names files, functions, classes and test functions directly (no line numbers). Must match code: update it in the same commit when components, request flow, safety layers, error classes/codes or roadmap change. Planned work is marked "Planned (Phase N)". README stays short and links to it; README owns "Known limitations".

## Invariants
- Defense in depth; each layer must reject writes on its own: AST validator (pre-exec) and SQLite authorizer (exec time). Don't weaken one because the other exists.
- Read-only connection: `mode=ro` URI, `PRAGMA query_only` (set before authorizer, which bans PRAGMA), authorizer whitelist (SELECT/READ/FUNCTION only; PII column reads denied), progress-handler timeout, row cap.
- `WITH RECURSIVE` is deliberately rejected (authorizer lacks SQLITE_RECURSIVE); documented in README "Known limitations".
- PII (`customers.full_name`, `national_id`, `tax_no`) never reaches the LLM prompt nor responses; add new PII only to `PII_COLUMNS`.
- All data is synthetic; never add real customer data.
- Every LLM output is validated (Pydantic, then SQL AST) before use. LLM refusals are UX only, never a safety control.
- No hardcoded secrets; config via `.env` (template `.env.example`).
- No new project dependencies without asking the user. Serena stays out of pyproject.

## Further memories
- Stack and versions: `mem:tech_stack`
- Run/dev/data-generation commands and Darwin specifics: `mem:suggested_commands`
- Code style, error-handling and testing patterns: `mem:conventions`
- Checks required before reporting a task done, and the user's approval workflow: `mem:task_completion`
