# Architecture

This document describes the system as it exists in the code today. Work that is not
implemented yet is marked **Planned**.

## 1. Purpose and scope

`bank-text2sql` answers natural-language questions (mainly Turkish) about a synthetic
banking database. An LLM drafts one SQL query per question. Deterministic code then
validates the query, runs it on a read-only SQLite connection and returns the rows.

Out of scope, by design:

- **No writes.** Every layer rejects anything other than a read-only query.
- **No real data.** The database is produced by a seeded synthetic data generator.
- **One database.** Queries run against a single SQLite file (`BANK_DB_PATH`). There is
  no cross-database access, and `ATTACH` is blocked.

Current state: two LLM providers are implemented, Gemini (hosted) and Ollama (a model on
this machine). `LLM_PROVIDER`, `LLM_MODEL` and, for Gemini, `LLM_API_KEY` in `.env` select
and configure them; while a required value is missing or unknown, `POST /api/v1/query`
returns `503 LLM_NOT_CONFIGURED`. The tests run the whole path with a
fake generator and a stubbed Gemini client, so they need no network and no API key.

What leaves the process: for each question, the question text and the PII-free schema
context are sent to the configured provider. With Ollama they go to a local process and do
not leave the machine. No rows, no query results and no PII columns
are sent.

What is kept: every request to `POST /api/v1/query` leaves one row in a separate audit
database (`AUDIT_DB_PATH`) with the question (10–11 digit numbers masked), the outcome, the
LLM's raw SQL, the executed SQL, the row count and timings. Result rows are never stored.
Log lines carry a request id but not the question.

## 2. Components

| Component | File(s) | Responsibility |
|---|---|---|
| API layer | `app/main.py`, `app/api/v1/query.py` | FastAPI app, `POST /api/v1/query` (`query`: calls `answer_question` with `channel="rest"` and turns the result into a `QueryResponse`), `GET /health`, and the `AppError` handler (`handle_app_error`). Dependencies `get_sql_generator` and `get_settings` can be overridden in tests. |
| MCP server | `app/mcp/server.py`, `app/mcp/__main__.py` | `create_server`: an `MCPServer` with three read-only tools. `ask_bank_data` calls `answer_question` with `channel="mcp"` and caps the rows at `MCP_MAX_ROWS`; `list_tables` and `business_terms` describe the semantic layer. `python -m app.mcp` runs it over stdio with logs on stderr. See section 6, MCP interface. |
| Web page | `app/web/static/` (`index.html`, `app.js`, `style.css`), mounted at `/` in `app/main.py` | Single-message page for `POST /api/v1/query`, no framework. Chooses the server's LLM settings, Gemini with the user's key, or Ollama; shows the explanation, assumptions, result table, SQL and request id. Writes values with `textContent` only and keeps the key in the input field only. `request_context` adds `Content-Security-Policy` (own files only, no inline script, no framing; not on `/docs`), `X-Content-Type-Options` and `Referrer-Policy`. |
| Request context | `request_context` middleware in `app/main.py` | Gives each request a UUID (`request.state.request_id`, bound to structlog context vars, returned as `X-Request-ID`). Turns any exception that is not an `AppError` into `500 INTERNAL_ERROR` in the JSON error format; the traceback goes to the log only. |
| Logging | `app/core/logging.py` | `configure_logging`: structlog with context vars (request id), log level, UTC ISO timestamps, and `console` or `json` output (`LOG_LEVEL`, `LOG_FORMAT`), written to stdout unless another `stream` is given (the stdio MCP server passes stderr, since stdout carries its protocol). Called once at startup, in `app/main.py` or `app/mcp/__main__.py`. |
| Answer service | `app/service.py` | `answer_question`: the entry point shared by every channel. Builds the generator, runs the pipeline with a `QueryTrace`, then logs `query_completed` and writes the audit record (with its `channel`, `rest` or `mcp`) for answers and errors alike. Building the generator happens inside the audited block, so an unconfigured provider is recorded too. |
| Audit trail | `app/audit/store.py` | `AuditRecord` and `write_audit_record`: one append-only row per question, with the channel it came through, in the SQLite file at `AUDIT_DB_PATH` (table `query_audit`, WAL mode, busy timeout). `mask_identifiers` replaces 10–11 digit numbers in the question with `[MASKED]`. `llm_source` says whose LLM settings answered (`server`, or `request` for a choice sent with the question); the key itself is never stored. Columns added later (`selected_tables`, `prompt_chars`, `channel`, `llm_source`) are added to an older audit file on its next write (`ALTER TABLE ... ADD COLUMN`). A failed write raises `AuditUnavailableError` (`503 AUDIT_UNAVAILABLE`). |
| Request/response models | `app/schemas/query.py` | `QueryRequest`, `QueryResponse`, `ErrorResponse`. |
| Config | `app/core/config.py` | `Settings` (pydantic-settings, reads environment and `.env`; template in `.env.example`); `get_settings` is cached. The API key is a `SecretStr` and has no default value. |
| Error hierarchy | `app/core/exceptions.py` | `AppError` and subclasses. Each class carries an HTTP status, an `error_code` and a Turkish `user_message`. The `detail` text is for logs only. |
| Guardrail | `app/pipeline/steps/guardrail.py` | `check_question`: narrow keyword rules that refuse obvious write, personal-data and off-topic questions before the LLM call (`GuardrailHit`: a `RefusalReason` and the rule name). See section 4, item 2. |
| Turkish text helpers | `app/core/text.py` | `normalize` (Turkish lowercasing that keeps character positions) and `TURKISH_LETTER`, shared by the guardrail and the time parser. |
| Period check | `app/pipeline/steps/period_check.py` | `check_periods_are_used`: checks the validated SQL against the resolved periods by meaning, not text. `extract_bounds` reads every date comparison (`>=`, `>`, `<`, `<=`, `=`, `BETWEEN`, `date(col)`, `strftime('%Y-%m' / '%Y', col) = ...`, either side) as a lower bound or an exclusive upper bound; `TIMESTAMP_COLUMNS` (`txn_ts`) makes `txn_ts <= 'day'` count as dropping that day. A period passes when its start and exclusive end are among the bounds; touching periods also pass as one merged range. |
| Time parser | `app/pipeline/steps/time_parser.py` | `resolve_time_expressions`: turns explicit dates ("01.03.2025", "2025-06-30", "15 Ocak 2026", "1-15 Mart 2025", "01.03.2025 - 15.03.2025"; resolved first, so their year or month is not read alone), the last or first day of a month or year ("Eylül sonu", "geçen ay sonu", "2025 yıl sonu", "bu yıl başı"; a bare "ay sonu" is a series and is left to the LLM) and Turkish time expressions ("son 3 ay", "geçen ay", "Eylül", "Eylül 2025", "2025", "3. çeyrek 2025", "bugün", "dün") into exact `ResolvedPeriod` ranges anchored to today. "son N gün/hafta/ay/yıl" is a rolling window ending today; a running period ends today; a month or quarter without a year is the most recent one that has started. Each period carries its Turkish `assumption` sentence; `coverage_note` adds one note when a period reaches outside the data (missing only today is not reported, since the data ends yesterday). Unrecognised expressions are left to the LLM. |
| SQL validator | `app/pipeline/steps/sql_validator.py` | `validate_sql`: checks the sqlglot AST and returns SQL regenerated from that AST. |
| Read-only connection | `app/db/connection.py` | `open_readonly`, `execute_readonly_query`, `QueryResult`, the authorizer (`_authorizer`), error mapping (`_classify`) and `PII_COLUMNS`. |
| LLM interface | `app/llm/base.py` | `SQLGenerator` (Protocol), `SQLDraft` (Pydantic model: `decision` is `answer` with `sql` and `assumptions`, or `refuse` with a `refusal_reason`), `PromptContext` (schema, semantic-layer notes, today, data period, resolved time ranges), `parse_sql_draft`, `render_text_to_sql_prompt`. |
| Provider selection | `app/llm/factory.py` | `build_sql_generator`: turns `Settings` into an `LLMConfig` (provider, model, API key, base URL, timeout), picks the builder registered for `LLM_PROVIDER` and checks that `LLM_MODEL` is set, and `LLM_API_KEY` for hosted providers (`_NEEDS_API_KEY`). `build_from_config(config, cache=False)` builds a fresh client for a key sent with a request, so it is not kept in the client cache. |
| Gemini provider | `app/llm/gemini.py` | `GeminiSQLGenerator` (Google Gen AI SDK, `models.generate_content`). Asks for JSON matching `SQLDraft`'s JSON schema, parses the answer with `parse_sql_draft`, and maps SDK and network errors to `LLMUnavailableError`. `build_gemini_generator` caches one client per configuration. |
| Ollama provider | `app/llm/ollama.py` | `OllamaSQLGenerator`: a local model through Ollama's REST API (`POST /api/chat` with `httpx2`, no SDK, no API key) at `LLM_BASE_URL`. Sends `SQLDraft`'s JSON schema as `format`, a context window of `NUM_CTX` tokens and `think` (`OLLAMA_THINK`, off by default), parses the answer with `parse_sql_draft`. A model that is not pulled (404) is `LLMNotConfiguredError`; Ollama not running, a timeout or a server error is `LLMUnavailableError`; an answer cut off at the token limit is `LLMOutputError`. |
| Prompt template | `app/llm/prompts/text_to_sql.md` | Provider-agnostic prompt with `$schema`, `$semantic`, `$today`, `$data_start`, `$data_end`, `$time_ranges` and `$question` placeholders. Holds the refusal rules, the rule for resolved time ranges (use both bounds as literals, `col >= 'start' AND col < 'end_exclusive'`, no `date('now')`), the fallback rule for open time expressions the parser does not recognise (most recent matching period, gaps in the data named in the assumptions) and the output rules (Turkish explanation, column aliases). The parts that change per question (today, data period, time ranges, question) come last, after the static rules, schema and notes, so a local model can reuse its cached prompt prefix. |
| Schema context | `app/llm/schema_context.py` | `build_schema_context` / `load_schema_context`: the schema text the LLM sees, derived from `app/db/schema.sql` with PII columns removed. `only` limits it to the given tables. |
| Table selector | `app/llm/table_selector.py` | `select_tables` (used when `SCHEMA_RETRIEVAL=lexical`, the default; `off` sends every table): matches the question against each table's Turkish terms (synonyms, coded-value meanings, Turkish words in parentheses in descriptions; not rules or examples) by word prefix, so suffixes and softened consonants still match ("hesabı" → "hesap"). A synonym scores 3, another multi-word term 2, a single word 2 if only one table uses it, else 1; tables at 2 or more are chosen. `products` comes with `accounts` or `loans` (it holds their product codes), `join_up` adds the fewest tables that connect the chosen ones along foreign keys (ties keep every option), and if nothing matches every table is used. Returns `SelectedTables` (tables, scores, matched terms, added tables, fallback). |
| Semantic layer | `semantic_layer/tables/<table>.toml`, `app/llm/semantic_layer.py` | One TOML file per table (read with the standard-library `tomllib`): description, Turkish business terms, column notes, the Turkish meaning of coded values, usage rules and example questions with SQL. `load_semantic_layer` parses each file into `TableDoc` and checks it against `app/db/schema.sql`, raising `SemanticLayerError` (see section 4, item 8); every schema table needs a doc. `render_semantic_context` turns the docs into prompt text; `load_table_docs` and `load_semantic_context` cache them (`only` limits the notes to the given tables). |
| Pipeline | `app/pipeline/text_to_sql.py` | `run_text_to_sql`: run the guardrail, resolve time expressions, build the prompt context, draft, turn a refusal into its error (`REFUSAL_ERRORS`), validate, check that the SQL uses every resolved period (`check_periods_are_used`), then execute. `QueryTrace` records what each step did (guardrail rule, periods, selected tables, prompt size, raw and executed SQL, LLM and SQL timings) for the audit trail, also when a step raises. Code-written period assumptions come first in the result, the LLM's follow. Returns `TextToSQLResult`. `load_data_period` reads the first and last balance date (cached per file and modification time). |
| Database schema | `app/db/schema.sql` | Tables, CHECK constraints and indexes for the synthetic bank. |
| Synthetic data generator | `scripts/generate_data.py` | `build_database` and `GeneratorConfig` (seeded, reproducible), plus a post-generation `validate` step. Defaults: 4,500 individual and 500 corporate customers, 2023-01-01 to yesterday (same seed and `end` give the same database). Rows are written in batches of accounts, so memory stays flat. The CLI (`--start`, `--end`, `--individuals`, `--corporates`) writes to `data/generated/bank.db` by default; this folder is gitignored. |
| Evaluation set | `evals/` | 65 cases in `evals/cases/*.toml` (gold SQL or an expected error code, expected tables, tags), loaded by `load_cases` (`evals/cases.py`). `evals/run.py` runs them through `run_text_to_sql` against the pinned `data/generated/eval.db` with a fixed today (`evals/config.py`); `results_match` (`evals/compare.py`) compares results by value, and `tables_in` extracts the tables a query reads. Reports go to `evals/reports/` (gitignored); the current scores are in `evals/BASELINE.md`. `tests/integration/test_eval_cases.py` checks the cases without an LLM. |
| Test double | `tests/fakes.py` | `FakeSQLGenerator`: returns a fixed SQL string and records its calls. Application code never imports it. |

Error classes (`app/core/exceptions.py`):

| Class | Status | `error_code` | Raised when |
|---|---|---|---|
| `QueryNotAllowedError` | 400 | `QUERY_NOT_ALLOWED` | The validator or authorizer rejects the query. |
| `QueryExecutionError` | 500 | `QUERY_FAILED` | Any other SQLite error, for example a syntax error. |
| `QueryTimeoutError` | 504 | `QUERY_TIMEOUT` | The query runs past `SQL_TIMEOUT_SECONDS`. |
| `DatabaseUnavailableError` | 503 | `DATABASE_UNAVAILABLE` | The database file is missing, is not a file, or cannot be opened. |
| `LLMOutputError` | 502 | `LLM_INVALID_OUTPUT` | The provider returned no text, or `parse_sql_draft` rejects its output. |
| `LLMUnavailableError` | 502 | `LLM_UNAVAILABLE` | The provider call failed: an API error (for example quota or overload) or a network error or timeout (`LLM_TIMEOUT_SECONDS`). |
| `LLMAuthError` | 400 | `LLM_AUTH_FAILED` | The provider rejected the API key (Gemini: 401, 403, or 400 with reason `API_KEY_INVALID`), for example a wrong key typed on the web page. |
| `LLMNotConfiguredError` | 503 | `LLM_NOT_CONFIGURED` | `LLM_PROVIDER` is unknown, `LLM_MODEL` is empty, `LLM_API_KEY` is empty for a hosted provider, or Ollama does not have the model. |
| `RestrictedDataRequestError` | 400 | `RESTRICTED_DATA` | The LLM refuses a request for personal data. |
| `WriteRequestError` | 400 | `WRITE_NOT_ALLOWED` | The LLM refuses a request to add, change or delete data. |
| `OffTopicQuestionError` | 400 | `OFF_TOPIC` | The LLM refuses a question the database cannot answer: general knowledge, chit-chat, meaningless input, or an attempt to change its instructions. |

The three refusal errors share the base class `QuestionRejectedError`. A refusal is a
user-experience signal, not a safety control: if the LLM answers instead of refusing, the
safety layers in section 4 still block unsafe SQL.

## 3. Request flow

1. **Request validation** (`app/schemas/query.py`). FastAPI parses the body into
   `QueryRequest`. The question is whitespace-stripped and must be 1–500 characters;
   unknown fields are rejected. The optional `llm` object (`LLMChoice`: provider `gemini`
   or `ollama`, a model id, and an API key for Gemini only) picks the model for this
   request; it has no address field. A failure returns `422` with each error's location,
   message and type, never the rejected value (`handle_validation_error`), since that value
   may be an API key.
   Before that, the `request_context` middleware gives the request an id, which every log
   line and the audit row carry and which the response returns as `X-Request-ID`.
2. **Dependencies** (`app/api/v1/query.py`, `app/core/config.py`). `get_sql_generator`
   provides a generator source: called inside the audited block, it builds the server's
   generator (`build_sql_generator`) when `llm` is absent, or one from the request's
   choice with `build_from_config(..., cache=False)`, taking the address, timeout and
   thinking flag from the settings. Either can raise `LLMNotConfiguredError`, which is now
   audited. `get_settings` provides `Settings`.
3. **Guardrail** (`app/pipeline/steps/guardrail.py`). `check_question` refuses obvious
   write, personal-data and off-topic questions with the same errors as an LLM refusal.
   Nothing is read from the database and the LLM is not called.
4. **Prompt context** (`app/pipeline/text_to_sql.py` → `app/llm/schema_context.py`,
   `app/llm/semantic_layer.py`, `app/llm/table_selector.py`). `run_text_to_sql` builds a
   `PromptContext`: the PII-free schema text and the semantic-layer notes (each built once
   per table set, then cached; with `SCHEMA_RETRIEVAL=lexical`, the default, only the
   tables `select_tables` picks), today's date,
   the period the data covers (`load_data_period`) and the time expressions found in the
   question, resolved to exact ranges by `resolve_time_expressions`
   (`app/pipeline/steps/time_parser.py`).
5. **Draft** (`app/llm/base.py`, `app/llm/gemini.py`). `generator.generate(question,
   context)` fills the prompt template, calls the provider and parses its JSON answer into
   a `SQLDraft`. If the draft is a refusal, the pipeline raises the matching
   `QuestionRejectedError` subclass and no SQL runs. Otherwise the SQL is still untrusted
   at this point. The service answers one message at a time and never asks back: the LLM
   uses the resolved ranges verbatim, and for an open time expression the parser does not
   recognise it picks the most recent matching period and says so in `assumptions`.
6. **Validate** (`app/pipeline/steps/sql_validator.py`). `validate_sql` parses the draft,
   enforces the rules in section 4 and returns normalized SQL without comments. Then
   `check_periods_are_used` (`app/pipeline/steps/period_check.py`) parses that SQL, turns
   every date comparison into the bound it sets, and requires each resolved period's start
   and exclusive end among them (adjacent periods may be merged into one range); otherwise
   `LLMOutputError` (`502`), because an answer over the wrong period is worse than no
   answer.
7. **Execute** (`app/db/connection.py`). `execute_readonly_query` opens a fresh read-only
   connection, runs the validated SQL with a timeout and a row cap, then closes the
   connection.
8. **Respond** (`app/api/v1/query.py`, `app/main.py`). `query` builds a `QueryResponse`
   with the question, the executed SQL, the explanation, the `assumptions` (code-written
   period sentences first, then the LLM's), the columns,
   the rows, `row_count`, `truncated` and `elapsed_ms`. If any step raises an `AppError`, `handle_app_error` logs the
   `detail` and returns an `ErrorResponse` (`error_code`, `message`) with the error's
   status code. Any other exception becomes `500 INTERNAL_ERROR` in the same format
   (`request_context`).
9. **Audit** (`app/service.py`, `app/audit/store.py`). Whatever the outcome, `answer_question`
   logs one `query_completed` line and writes one `query_audit` row. If that write fails,
   the answer is replaced by `503 AUDIT_UNAVAILABLE`: no audit record, no answer.

```mermaid
sequenceDiagram
    participant C as Client
    participant API as API (query)
    participant P as Pipeline (run_text_to_sql)
    participant L as SQLGenerator
    participant V as validate_sql
    participant DB as execute_readonly_query
    participant H as handle_app_error

    C->>API: POST /api/v1/query {question}
    API->>API: QueryRequest validation (422 on failure)
    API->>P: question, generator, settings
    P->>P: check_question(question)
    Note over P: guardrail hit → 400, LLM not called
    P->>P: resolve_time_expressions(question, today)
    P->>P: PromptContext (PII-free schema, semantic notes, today, data period, time ranges)
    P->>L: generate(question, context)
    L-->>P: SQLDraft (answer or refuse)
    Note over P: refuse → 400 RESTRICTED_DATA / WRITE_NOT_ALLOWED / OFF_TOPIC
    P->>V: draft.sql
    V-->>P: normalized SELECT
    Note over P: SQL must use every resolved period → else 502 LLM_INVALID_OUTPUT
    P->>DB: SQL, timeout, max_rows
    DB-->>P: QueryResult
    P-->>API: TextToSQLResult
    API->>API: write_audit_record (fail → 503 AUDIT_UNAVAILABLE)
    API-->>C: 200 QueryResponse
    Note over P,H: Any AppError from these steps
    H-->>C: ErrorResponse {error_code, message}
```

## 4. Safety layers

The layers are listed in the order a request meets them. The validator and the authorizer
each reject writes on their own; neither depends on the other.

1. **Request validation.**
   - *Blocks:* empty or over-long questions and unexpected fields.
   - *Where:* `QueryRequest` in `app/schemas/query.py`.
   - *Tests:* `test_invalid_request_is_rejected` (`tests/integration/test_query_endpoint.py`).
2. **Rule-based guardrail, before the LLM call.**
   - *Blocks:* obvious write requests (Turkish request forms of verbs such as "sil",
     "güncelle", "ekle", "kapat", and SQL write keywords), obvious personal-data requests
     (TC kimlik, vergi numarası, customer names, contact details) and obvious off-topic
     input (attempts to override the instructions, writing tasks, input without letters).
     The question never reaches the provider. The response is the same error as an LLM
     refusal; the rule name goes to the log `detail` only. Rules are narrow on purpose:
     missed cases are left to the LLM's refusal and the layers below.
   - *Where:* `check_question` in `app/pipeline/steps/guardrail.py`, called first by
     `run_text_to_sql`.
   - *Tests:* `test_obvious_cases_are_caught`, `test_similar_legitimate_questions_pass` and
     `test_semantic_layer_examples_pass` (`tests/unit/test_guardrail.py`);
     `test_guardrail_refuses_before_the_llm_is_called` (endpoint).
3. **LLM output validation.**
   - *Blocks:* malformed provider output: invalid JSON, an unknown `decision` or
     `refusal_reason`, an answer without `sql`, a refusal without a reason or with `sql`,
     more than five assumptions, extra fields. `SQLDraft` uses `extra="forbid"`.
   - *Where:* `SQLDraft` and `parse_sql_draft` in `app/llm/base.py`, called by every
     provider implementation (`GeminiSQLGenerator`).
   - *Tests:* `test_answer_json_is_parsed`, `test_refusal_json_is_parsed`,
     `test_invalid_llm_output_is_rejected` (`tests/unit/test_llm_base.py`); `test_invalid_answer_is_an_output_error`,
     `test_empty_answer_is_an_output_error` (`tests/unit/test_gemini_generator.py`).
4. **AST validation, before execution.**
   - *Blocks:* parse failures, empty input and multiple statements. Also any root that is
     not a query, and any write, DDL, PRAGMA, ATTACH/DETACH, transaction, unparsed command
     or `SELECT ... INTO` anywhere in the tree, including DML hidden in a CTE.
   - *Where:* `validate_sql` and `FORBIDDEN_NODES` in `app/pipeline/steps/sql_validator.py`.
     The returned SQL is regenerated from the validated AST with comments removed. The
     database therefore runs exactly what was checked, not the raw LLM text.
   - *Tests:* `tests/unit/test_sql_validator.py` (all tests). End to end:
     `test_llm_generated_delete_is_rejected_and_data_is_intact` and
     `test_llm_generated_writes_are_rejected` (`tests/integration/test_query_endpoint.py`).
5. **Read-only file mode.**
   - *Blocks:* writes at the file level.
   - *Where:* `open_readonly` in `app/db/connection.py`, which opens the database through a
     `mode=ro` URI.
   - *Tests:* covered together with layers 6 and 7 by `test_writes_and_escapes_are_rejected`
     and `test_database_is_unchanged_after_attempted_write`
     (`tests/integration/test_readonly_connection.py`). No test isolates this layer.
6. **`query_only` pragma.**
   - *Blocks:* writes on the connection.
   - *Where:* `open_readonly`. The pragma is set before the authorizer is installed,
     because the authorizer bans PRAGMA.
   - *Tests:* same as layer 5. No test isolates this layer.
7. **SQLite authorizer.**
   - *Blocks:* every action except SELECT, column reads and function calls. This includes
     INSERT/UPDATE/DELETE, DDL, PRAGMA (so `query_only` cannot be switched off), ATTACH
     and recursive CTEs.
   - *Where:* `_authorizer` and `ALLOWED_ACTIONS` in `app/db/connection.py`. Denials are
     mapped to `QueryNotAllowedError` by `_classify`.
   - *Tests:* `test_writes_and_escapes_are_rejected`
     (`tests/integration/test_readonly_connection.py`). Multiple statements that reach the
     connection are also refused by Python's `sqlite3` driver ("one statement at a time");
     see `test_multiple_statements_are_rejected` in the same file.
8. **PII column exclusion.**
   - *Blocks:* row-level access to `customers.full_name`, `customers.national_id` and
     `customers.tax_no`. This is enforced twice: the LLM never sees these columns, and the
     authorizer denies reads of them, including `SELECT *` and their use in `WHERE`.
   - *Where:* `PII_COLUMNS` in `app/db/connection.py` is the single source;
     `build_schema_context` (`app/llm/schema_context.py`) and `_authorizer` both use it.
     The semantic layer (`check_table_doc` in `app/llm/semantic_layer.py`) also uses it:
     a doc that documents a PII column or names one in any text or example SQL is
     rejected, so these column names cannot reach the prompt through the docs.
   - *Tests:* `test_pii_columns_are_rejected`, `test_non_pii_customer_columns_are_allowed`
     (`tests/integration/test_readonly_connection.py`);
     `test_schema_context_lists_tables_but_hides_pii_columns` (`tests/unit/test_llm_base.py`);
     `test_invalid_doc_is_rejected` and `test_repo_semantic_context_never_names_pii_columns`
     (`tests/unit/test_semantic_layer.py`);
     `test_llm_generated_pii_query_is_rejected_without_leaking_details` (endpoint).
9. **Row limit.**
   - *Blocks:* result sets large enough to exhaust memory. At most `SQL_MAX_ROWS` rows
     (default 1000) are fetched, and `truncated` is set when more exist.
   - *Where:* `execute_readonly_query`.
   - *Tests:* `test_result_is_capped_at_max_rows`
     (`tests/integration/test_readonly_connection.py`).
10. **Timeout.**
   - *Blocks:* runaway queries. A progress handler checks a wall-clock deadline
     (`SQL_TIMEOUT_SECONDS`, default 5) and interrupts the query, which is then mapped to
     `QueryTimeoutError`.
   - *Where:* `execute_readonly_query`.
   - *Tests:* `test_runaway_query_times_out` (`tests/integration/test_readonly_connection.py`),
     `test_runaway_query_returns_timeout` (`tests/integration/test_query_endpoint.py`).
11. **Error sanitization.**
    - *Blocks:* leaking SQLite messages, file paths or other internals to the user.
      `AppError.detail` is logged with structlog; the response carries only `error_code`
      and the Turkish `user_message`.
    - *Where:* `handle_app_error` and `request_context` in `app/main.py`, and the `AppError` classes in
      `app/core/exceptions.py`.
    - *Tests:* `test_llm_generated_pii_query_is_rejected_without_leaking_details`,
      `test_missing_database_returns_unavailable_without_leaking_path`
      (`tests/integration/test_query_endpoint.py`);
      `test_unexpected_error_returns_json_and_is_recorded`
      (`tests/integration/test_audit_trail.py`).
    - Errors that are not an `AppError` are caught by the `request_context` middleware and
      returned as `500 INTERNAL_ERROR` with the generic message; the traceback is logged.

## 5. Key decisions

- **The LLM only drafts SQL.** Language understanding is where an LLM helps. Deciding
  whether a query is safe to run is not, so the LLM's output is treated as untrusted input
  and every later step is plain code.
- **Validation is deterministic.** An AST check gives the same answer for the same input
  and can be unit-tested exhaustively. A prompt instruction such as "only write SELECT" is
  a request, not a guarantee.
- **Execute the validated AST, not the raw text.** Regenerating the SQL from the AST that
  passed validation removes comments and closes the gap between what sqlglot parsed and
  what SQLite runs.
- **Read-only mode plus authorizer.** `mode=ro` and `query_only` stop writes regardless of
  how a statement is phrased. The authorizer adds an allow-list that also stops
  non-write escapes (PRAGMA, ATTACH) and enforces column-level PII rules. Together with the
  validator, each layer covers gaps the others leave.
- **The LLM is behind an interface.** The pipeline depends only on the `SQLGenerator`
  protocol. Tests therefore run the full path with `FakeSQLGenerator`, with no network and
  no API key, and a provider can be added or swapped without touching pipeline code.
- **Gemini uses `generate_content`, not the Interactions API.** The SDK recommends
  Interactions for new code, but its error classes live only in private modules and its
  parameters are untyped. `generate_content` has public, documented errors
  (`google.genai.errors.APIError`), a typed config, and stores no conversation on the
  server. Switching later only touches `app/llm/gemini.py`. Temperature is left at the
  model default, as Google recommends for Gemini 3 models; the JSON schema and the SQL
  validator keep the output in shape.
- **Local models through Ollama, without an SDK.** With Ollama the question and the schema
  stay on the machine, and no API key is needed: there is no hosted service to identify
  the caller to. Ollama listens on 127.0.0.1 by default and must stay that way, since it
  has no authentication. Its REST API is small, so `httpx2` (already installed) is enough.
  The context window (`num_ctx`) is set explicitly, because Ollama cuts a prompt that does
  not fit without an error. Thinking is off by default and always sent explicitly: left to
  the model, `gemma4:12b` reasoned for about 3,300 tokens before a short answer, about
  200 s per question on an M4 laptop instead of 10-40 s. `LLM_BASE_URL` is read from settings only, never from a request,
  so a caller cannot point the server at another address (SSRF).
- **Per-question prompt parts last.** Ollama reuses the cached prefix of the previous
  prompt and evaluates the rest again, which is most of a local model's time. So the
  static rules, schema and notes come first and today's date, the time ranges and the
  question last: with `SCHEMA_RETRIEVAL=off` `gemma4:12b` went from a mean of 44 s to under
  20 s per case (`evals/BASELINE.md`). Hosted Gemini gains nothing from it, and moving the
  ranges away from their rule cost it two cases until a short reminder of the rule was
  placed next to the ranges.
- **No audit record, no answer.** The audit write happens after the query runs; if it
  fails, the user gets `503 AUDIT_UNAVAILABLE` instead of the result. A gap in the audit
  trail is worse for a bank than a short outage. The audit file is separate from the bank
  database, which stays read-only.
- **Questions go to the audit trail, not to the logs.** Logs usually end up in shared log
  systems, and a question can contain personal data. Logs carry the request id, which
  finds the audit row.
- **`WITH RECURSIVE` is rejected.** The authorizer does not allow the `SQLITE_RECURSIVE`
  action, because unbounded recursion is a cheap way to burn CPU. Plain CTEs are allowed.

## 6. Status and roadmap

**Phase 1: Foundation (partially done)**

- Done:
  - Banking schema with constraint tests.
  - Reproducible synthetic data generator with validation.
  - Read-only execution with all safety layers above.
  - SQL AST validator.
  - LLM interface with a fake generator.
  - Gemini provider and provider selection (`LLM_PROVIDER`), the first item of Phase 2.
  - Semantic layer and schema docs (`semantic_layer/tables/`), Phase 2 item 2. Every
    example SQL is checked by `test_example_sql_is_valid_and_runs`
    (`tests/integration/test_semantic_layer_examples.py`).
  - Single-message behaviour: the LLM refuses restricted-data, write and off-topic
    questions with a clear message, and states the assumptions it made (for example the
    period it chose for an open time expression).
  - Deterministic time-expression parser (`app/pipeline/steps/time_parser.py`), Phase 2
    item 3. Periods are computed in code from today's date, the assumption text comes from
    code, and SQL that does not filter on a resolved period is rejected
    (`app/pipeline/steps/period_check.py`).
  - Rule-based guardrail (`app/pipeline/steps/guardrail.py`), Phase 2 item 4. Obvious
    write, personal-data and off-topic questions are refused before the LLM call.
  - Audit trail, structlog configuration and request ids, Phase 2 item 5. Every query
    request is recorded in `AUDIT_DB_PATH`; non-`AppError` exceptions return the JSON
    error format.
  - Text-to-SQL pipeline and `POST /api/v1/query`.
  - Error hierarchy and handler.
  - Unit and integration tests.

**Planned (Phase 2): Smart pipeline**, in this order:

1. **Selectable LLM providers.** Gemini and Ollama (local models) are done. Anthropic,
   OpenAI and others follow behind
   the same interface: one `SQLGenerator` implementation per provider, registered in
   `app/llm/factory.py`. The pipeline, the validator and the safety layers stay unchanged.
   Each provider SDK is a new dependency.
2. **Semantic layer and schema docs** (`semantic_layer/tables/`). Done. Per-table descriptions,
   Turkish business terms and synonyms, example questions and usage rules, added to the
   schema context. This improves accuracy without retrieval, and it is the material that
   Phase 3 retrieval searches.
3. **Deterministic time-expression parser.** Done. Expressions such as "geçen ay", "Eylül"
   or "son 3 ay" become exact date ranges in code, and the assumption text comes from code.
   Explicit dates ("01.03.2025", "15 Ocak 2026"), same-month day ranges ("1–15 Mart
   2025") and month or year edges ("Eylül sonu", "2025 yıl sonu") are resolved too; ranges across months by name ("28 Şubat – 5 Mart") are left to
   the LLM. The period check compares meaning (bounds), not literal text.
4. **Rule-based guardrail.** Done. Obvious off-topic questions, write intents and PII
   requests are rejected by keyword rules before the LLM is called, saving a call. The
   LLM's own refusal stays as the second check. Counting guardrail refusals is part of
   item 5.
5. **Audit logging and structlog configuration.** Done. Each question (identifiers
   masked), the raw and executed SQL and the outcome are recorded in `AUDIT_DB_PATH`.
   structlog adds request ids, levels and timestamps (`LOG_FORMAT=console|json`).
   Exceptions that are not `AppError` are mapped to the JSON error format. Not covered:
   requests rejected by validation (`422`) leave no audit row; audit retention and
   rotation are left to Phase 4. (`503 LLM_NOT_CONFIGURED` is audited since the web page
   step, because the generator is built inside the audited block.)

**Planned (Phase 3): Evaluation, then schema RAG**

1. **Evaluation set first.** Done (`evals/`, see `evals/README.md`). 65 questions with gold
   SQL or an expected refusal, compared by executing both on a pinned database. First
   baseline 54/63 with `gemini-3.1-flash-lite`; after the period check by meaning and the
   explicit-date parsing, 186/189 over three runs; with month and year edges ("Eylül sonu")
   as one day, 195/195 over three runs on 65 cases (`evals/BASELINE.md`).
2. **Schema RAG.** First step done: lexical table selection (`app/llm/table_selector.py`,
   `SCHEMA_RETRIEVAL=lexical`), no embeddings. The question's words are matched against
   the semantic-layer terms, foreign keys add the tables needed for joins, and only those
   tables' schema and notes go to the LLM. The safety layers do not change. It keeps every
   needed table on the 55 evaluation questions, the 12 semantic-layer examples and 20
   held-out questions written before the selector (`evals/retrieval_holdout.toml`, not used
   to tune it), with about 2.1 of 6 tables per question; the prompt is about half as long.
   On the evaluation set it scored 195/195 over three runs with a prompt 49% shorter
   (off: 64/65 in one run, one model slip in `join-005`; `evals/BASELINE.md`).
   `SCHEMA_RETRIEVAL=lexical` is therefore the default; `off` sends the full schema.
   Embedding similarity is added only if lexical selection starts missing tables as the
   schema grows.

**Planned (Phase 4):** Docker, CI and productionization. `google-genai` already installs
`httpx2`, which the Starlette test client now uses, so the old `httpx` dev dependency can be
dropped.

### MCP interface (done: stdio)

The text-to-SQL pipeline is also exposed through the Model Context Protocol
(`app/mcp/server.py`, run with `python -m app.mcp`, SDK `mcp` 2.x). The REST endpoint
`POST /api/v1/query` is unchanged; both call `answer_question` (`app/service.py`), so the
guardrail, validator, period check, read-only execution and audit rule are the same.

| Tool | What it does |
|---|---|
| `ask_bank_data(question)` | Validates the question like `QueryRequest` (1–500 characters, stripped), runs `answer_question` with `channel="mcp"` in a worker thread, returns a `QueryResponse` as structured content with at most `MCP_MAX_ROWS` rows. |
| `list_tables()` | Each table's description and Turkish terms, from the semantic layer. |
| `business_terms(table)` | One table's columns, coded values with their meaning, rules and example questions (without their SQL). |

All three are annotated read-only, non-destructive and closed-world. Differences from REST:

| Aspect | REST | MCP |
|---|---|---|
| Entry point | `POST /api/v1/query` | `ask_bank_data` tool |
| Request id | `request_context` middleware, `X-Request-ID` | A UUID per tool call, bound to the log context and written to the audit row |
| Errors | `AppError` → HTTP status and `ErrorResponse` | `AppError` → tool error `[ERROR_CODE] user_message`; any other exception → `[INTERNAL_ERROR]`. `detail` and raw messages are logged only |
| Row limit | `SQL_MAX_ROWS` | `SQL_MAX_ROWS` for the query, then `MCP_MAX_ROWS` for the result (the audit row keeps the query's row count) |
| Transport | HTTP (FastAPI, uvicorn) | stdio; logs go to stderr (`configure_logging(stream=sys.stderr)`) |

**Two LLMs in MCP mode.** The MCP client's own LLM decides whether and when to call a tool,
and with which question. Our pipeline then calls our own SQL-generating LLM
(`LLM_PROVIDER`), exactly as in REST mode. Consequences:

- *Cost:* each answered question costs at least one call to the client's LLM plus one call
  to our provider, and the client's LLM may call the tool several times for one user
  request.
- *Privacy:* the question reaches two model providers: the client's, and ours (with
  today's date, the data period and the PII-free schema, as in REST mode).

**Result data leaves the service in MCP mode.** In REST mode, query results go only to the
caller and never to an LLM. In MCP mode, the tool result, including the result table, is
returned to the client's LLM, so it reaches that LLM's provider. PII filtering (schema
context and authorizer) applies as in REST mode, so no PII column can be part of that
table, and `MCP_MAX_ROWS` (default 100) limits how many rows go. Where nothing may leave
the machine, the client's LLM must be local as well.

**No raw SQL from the client.** No MCP tool accepts SQL from the client. SQL is generated
only by our own pipeline, so our prompt, refusal rules, period check and stated
assumptions always apply, in addition to the validator and the read-only layers. The
semantic-layer tools return example questions without their SQL.

**Open for Phase 4:** an HTTP transport (streamable HTTP) with authentication, for clients
that do not run the server themselves.

## 7. Known limitations

See [Known limitations in the README](../README.md#known-limitations).
