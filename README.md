# bank-text2sql

A natural-language-to-SQL assistant over a synthetic banking database, built with FastAPI and SQLite.

Users ask questions in Turkish (e.g. *"Tüzel müşterilerin Eylül ayı ortalama kredi kullanım miktarı nedir?"*).
An LLM drafts the SQL; deterministic code validates it and runs it on a read-only connection.
All data in this repository is synthetic.

How it works, the safety layers and the key design decisions: [docs/architecture.md](docs/architecture.md).

## Status

- [ ] Phase 1 – Foundation (partially done): data generator, read-only execution, SQL validator
      and `POST /api/v1/query` are done.
- [ ] Phase 2 – Smart pipeline: selectable LLM providers (Gemini and local Ollama done; Anthropic,
      OpenAI and others next), refusals and stated assumptions (done), semantic layer and schema docs
      (done), time parser (done), rule-based guardrail (done), audit logging (done)
- [ ] Phase 3 – Evaluation set (done, see [evals/](evals/README.md)), then schema RAG
      measured against it (lexical table selection done and on by default,
      `SCHEMA_RETRIEVAL=lexical`)
- [ ] Phase 4 – Productionization: Docker, CI, drop the unused `httpx` dev dependency.
      MCP server over stdio (done): `ask_bank_data(question)` runs the same audited
      pipeline as the REST endpoint; `list_tables` and `business_terms` describe what can
      be asked. HTTP transport for MCP comes with the rest of Phase 4.

Details: [Status and roadmap](docs/architecture.md#6-status-and-roadmap).

## Known limitations

- Recursive CTEs (`WITH RECURSIVE`) are rejected. The SQLite authorizer allows only
  SELECT, column reads and function calls, and a recursive CTE needs the `SQLITE_RECURSIVE`
  action. This is deliberate: unbounded recursion is a cheap way to burn CPU. Plain
  (non-recursive) CTEs work.
- Requests rejected by validation (`422`) leave no audit row. The audit database is never
  rotated or pruned.
- The web page and the API have no login or rate limit yet (Phase 4): run them on
  127.0.0.1 only. Anywhere else they need HTTPS, since the page sends API keys.

## Getting started

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync                        # install the exact locked environment
cp .env.example .env           # then set LLM_MODEL and LLM_API_KEY (see below)

# synthetic database: 5,000 customers, 2023-01-01 to yesterday
# (~7 min, ~1.2 GB, written to data/generated/bank.db; --force overwrites)
uv run python -m scripts.generate_data

uv run pytest                  # tests
uv run ruff check .            # lint
uv run mypy app                # type check
uv run python -m evals.run     # evaluation set (needs eval.db and an LLM; see evals/README.md)

# dev server; --reload-dir keeps the watcher off .venv and caches
uv run uvicorn app.main:app --reload --reload-dir app
```

API docs: http://127.0.0.1:8000/docs

### LLM provider

Supported today: Gemini (hosted) and Ollama (a model on your own machine). `.env` is
gitignored; never commit it. Without these values the endpoint answers
`503 LLM_NOT_CONFIGURED`.

- **Gemini:** set `LLM_PROVIDER=gemini`, a specific model id in `LLM_MODEL` (pick one in
  [Google AI Studio](https://aistudio.google.com/)) and the key from AI Studio in
  `LLM_API_KEY`. Each question, today's date, the data period and the schema (without PII
  columns) are sent to Google. Query results are not.
- **Ollama:** install it (`brew install ollama`), start it (`brew services start ollama`)
  and pull a model (`ollama pull gemma4:12b`). Then set `LLM_PROVIDER=ollama` and
  `LLM_MODEL=gemma4:12b`; no API key is needed, since the model runs on this machine and
  nothing leaves it. `LLM_BASE_URL` defaults to `http://localhost:11434`. Local models are
  slower, so raise `LLM_TIMEOUT_SECONDS` (for example to 120). `OLLAMA_THINK=false` (the
  default) stops a thinking model from reasoning at length before it answers; on an M4
  laptop that took `gemma4:12b` from about 200 s to 10-40 s per question. Ollama listens on 127.0.0.1
  only; do not set `OLLAMA_HOST=0.0.0.0`, which would open the model to the network
  without authentication.

The service answers one message at a time. Time expressions such as "son 3 ay", "geçen ay",
"Eylül" or "2025" are turned into exact date ranges in code, anchored to today ("son N ay"
is a rolling window ending today), and each chosen range is listed in `assumptions`. A
generated query that does not use those ranges is rejected with `502 LLM_INVALID_OUTPUT`.
Requests for personal data, requests to change data and off-topic questions are refused
with `400` and one of `RESTRICTED_DATA`, `WRITE_NOT_ALLOWED` or `OFF_TOPIC`. Obvious cases
are caught by keyword rules before the LLM is called; the rest by the LLM itself.

Every query request is recorded in the audit database (`AUDIT_DB_PATH`, default
`data/generated/audit.db`): the question with 10–11 digit numbers masked, the outcome, the
generated and executed SQL, the row count and timings, never the result rows. If the
record cannot be written, the answer is withheld with `503 AUDIT_UNAVAILABLE`. Each
response carries an `X-Request-ID` header that matches its audit row and log lines. Logs
never contain the question; `LOG_FORMAT=json` switches them to one JSON object per line.

```bash
curl -s http://127.0.0.1:8000/api/v1/query -H 'Content-Type: application/json' \
  -d '{"question": "Müşteri tipine göre kaç müşteri var?"}'
```

### Web page

`uv run uvicorn app.main:app` also serves a single-message page at
<http://127.0.0.1:8000/>: type a question, see the explanation, the assumptions, the result
table and the SQL. Each question stands alone; earlier ones are not remembered.

The page can use the server's LLM settings, or a provider and model chosen on the page:

- **Gemini with your own key.** The key goes with that one request
  (`"llm": {"provider": "gemini", "model": "...", "api_key": "..."}` in
  `POST /api/v1/query`). It is not stored in the browser, not cached in the server's client
  pool, not logged and not written to the audit database, which records only
  `llm_source = 'request'`. A `422` response never echoes a submitted value, and a key that
  Google rejects returns `400 LLM_AUTH_FAILED`.
- **Ollama.** A model on this server; no key. The address is always `LLM_BASE_URL`: a
  request cannot name one.

The page loads only its own files (`app/web/static/`), writes every value as text, and is
served with a strict Content-Security-Policy.

### MCP server

The same pipeline is available to MCP clients (Claude Desktop, Claude Code and others) as
a stdio server with three read-only tools:

- `ask_bank_data(question)`: one question in Turkish; returns the columns, at most
  `MCP_MAX_ROWS` rows (default 100, `truncated` says when rows were left out), the SQL,
  the explanation and the assumptions. It goes through the same guardrail, validator,
  period check and read-only execution as `POST /api/v1/query`, and each call is recorded
  in the audit database with `channel = 'mcp'`.
- `list_tables()` and `business_terms(table)`: what each table holds, its Turkish terms,
  the meaning of coded values, business rules and example questions, from the semantic
  layer. They help the agent phrase a question; no tool runs SQL written by the agent.

The server reads the same `.env` as the API, so set up the LLM provider first. To add it
to Claude Code:

```bash
claude mcp add bank-text2sql -- uv --directory /path/to/bank-text2sql run python -m app.mcp
```

For Claude Desktop, add the same command to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "bank-text2sql": {
      "command": "uv",
      "args": ["--directory", "/path/to/bank-text2sql", "run", "python", "-m", "app.mcp"]
    }
  }
}
```

Two models take part: the client's model decides when to call a tool, and the provider in
`LLM_PROVIDER` writes the SQL. Unlike the REST API, the tool result, rows included, goes to
the client's model and so to its provider. PII columns can never be part of it, and
`MCP_MAX_ROWS` limits how many rows go. For a setup where nothing leaves the machine, the
client's model must be local too. Logs go to stderr, since stdout carries the protocol.
