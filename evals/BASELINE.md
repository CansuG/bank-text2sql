# Baseline

Latest full run of the evaluation set. Update this file in the same commit as any change
that moves the scores (prompt, pipeline, cases, provider or model).

## 2027-01-02: per-question prompt parts moved to the end (65 cases)

- Code: working tree of this commit on top of 450d1ef (the reports name 450d1ef). The
  prompt now starts with the static rules, then the schema and business notes; today's
  date, the data period, the resolved time ranges and the question come last. With
  `SCHEMA_RETRIEVAL=off` everything up to "Today is" is the same for every question, so
  Ollama reuses its cached prefix. Ollama settings as in the 2026-12-26 local runs below.
- Database: `eval.db` (seed 42), today 2026-12-26.
- Reports: `20270102-124954_gemini-3.1-flash-lite_lexical`, `20270102-125858_gemma4:12b_off`;
  intermediate (reorder without the reminder line): `20270102-104350_gemini-3.1-flash-lite_lexical`,
  `20270102-105119_gemma4:12b_off`, `20270102-113023_gemma4:12b_lexical`.

| Measure | Gemini, lexical (3 runs) | gemma4:12b, off |
|---|---|---|
| Overall | 195/195 (100%), unchanged | 64/65 (98.5%), was 62/65 |
| Refusal cases | 30/30 | 10/10 |
| Tables, exact match | 154/165 (93.3%), recall 1.0 | 52/55 (94.5%), recall 1.0 |
| Latency p50 / p95 | 0.9 s / 14 s | 7.3 s / 12.8 s, was 15 s / 108 s |
| Mean per case | ~1 s | 8.4 s, was 44.0 s |
| Cases over 60 s | 0 | 0, was 22 |
| Wall time, 65 cases | minutes | 8.8 min, was 46.9 min |

The reorder alone (intermediate reports) already brought gemma4:12b off to a mean of
18.5 s and 2 cases over 60 s, with the same 62/65. The further drop to 8.4 s comes from a
single run and may partly reflect an idle machine; read it as "at least as fast".
gemma4:12b lexical did not get faster (p50 37 s, 39.0 min, 64/65), as expected: the
selected schema changes per question, so only the static rules are shared.

The reorder alone cost Gemini two cases (193/195): `balance-006` and `time-008` wrote
today's date or the year end as the upper bound instead of `end_exclusive`, each failing
2 of 5 repeats; the period check rejected them (`LLM_INVALID_OUTPUT`), so no wrong answer
got through. A short reminder of the rule on the "Resolved time expressions" line (use
both literals as given; `end_exclusive` is the day after the last included day, not
today) brought both to 5/5 and the full run back to 195/195. The line is static, so it
does not affect the cache.

Remaining failure: gemma4:12b `terms-007` added an unasked `status = 'ACTIVE'` filter,
as in earlier runs.

## 2026-12-26: local models through Ollama (65 cases, one run each)

- Code: commit e8124bd (Ollama provider; the runs were made from its working tree, so
  the reports name cb1ced0). Thinking off (`OLLAMA_THINK=false`), `num_ctx` 16384,
  `LLM_TIMEOUT_SECONDS=120`.
- Models: `ollama/gemma4:12b` (lexical and off) and `ollama/gemma4:e4b` (lexical), on an
  Apple M4 with 24 GB. Gemini figures are the lexical baseline below, for reference.
- Database: `eval.db` (seed 42, 1,000 customers, 2024-01-01 to 2026-12-25), today 2026-12-26.
- Reports: `20261226-135850_gemma4:12b_lexical`, `20261226-144550_gemma4:12b_off`,
  `20261226-145355_gemma4:e4b_lexical`.

| Measure | Gemini, lexical (3 runs) | gemma4:12b, lexical | gemma4:12b, off | gemma4:e4b, lexical |
|---|---|---|---|---|
| Overall | 195/195 (100%) | 63/65 (96.9%) | 62/65 (95.4%) | 57/65 (87.7%) |
| Answer cases | 165/165 | 53/55 | 52/55 | 47/55 |
| Refusal cases | 30/30 | 10/10 | 10/10 | 10/10 |
| Answerable question refused | 0 | 0 | 0 | 0 |
| Tables, exact match | 92.7% | 52/55 (94.5%), recall 0.988 | 53/55 (96.4%), recall 1.0 | 52/54 (96.3%), recall 1.0 |
| Latency p50 / p95 | 1.0 s / 24 s (503 retries) | 33 s / 74 s | 15 s / 108 s | 7.6 s / 15 s |
| Wall time, 65 cases | minutes | 39.5 min | 46.9 min | 8.0 min |

One run per local setting, so a difference of one or two cases between them is within
noise.

Failures:

- gemma4:12b, lexical: `balance-002` dropped the time-deposit filter (right day, all
  accounts summed); `terms-007` added an unasked `status = 'ACTIVE'` filter. Extra tables
  with correct results: `basic-003`, `join-005`.
- gemma4:12b, off: `dates-004` wrote a malformed date (`'2026-01--15'`) and `time-008`
  stretched the range to `< '2027-01-01'`; the period check rejected both
  (`LLM_INVALID_OUTPUT`). `terms-007` as above.
- gemma4:e4b, lexical: wrong results in `balance-003`, `balance-004`, `join-005`,
  `rank-004`, `rank-005`, `terms-006`, `terms-009` (wrong grouping, ranking or filter);
  `time-008` returned SQL that did not parse (`QUERY_NOT_ALLOWED`).

Every unsafe or malformed query was stopped by the validator or the period check; the
failures that got through are wrong meanings, not unsafe SQL.

Latency: with thinking on, gemma4:12b took ~200 s for one case (3,355 output tokens), so
thinking stays off. Without it, most of the time is prompt evaluation (~30 s for ~2,600
tokens) unless Ollama can reuse the previous prompt's cached prefix (0.1 s). In the off
run, 19 of the 22 cases over 60 s followed a case with different time ranges: the
prompt's `$time_ranges` block comes before the schema, so a new range invalidates the
cache for everything after it. Moving the time ranges and the question to the end of the
prompt is the main lever left for local latency.

Decision: Gemini stays the default for development (synthetic data, ~1 s per question).
gemma4:12b is the local choice when nothing may leave the machine; gemma4:e4b is not
recommended, as it returns wrong answers silently.

## 2026-12-26: lexical table selection, SCHEMA_RETRIEVAL off vs lexical (65 cases)

- Code: commit fff0c17 (`app/llm/table_selector.py`; semantic layer gained Turkish names
  for customer segment, city and risk band, "mevduat toplamı" and "para akışı").
- Model: `gemini/gemini-3.1-flash-lite`. Lexical: three runs, the first from a run stopped
  during a provider outage (pass/fail only, no report), the other two with `--repeat 2`.
  Off: one run, to check that the semantic-layer additions did not move the baseline.
- Database: `eval.db` (seed 42, 1,000 customers, 2024-01-01 to 2026-12-25), today 2026-12-26.

| Measure | Off (1 run) | Lexical (3 runs) |
|---|---|---|
| Overall | 64/65 (98.5%) | 195/195 (100%) |
| Answer cases | 54/55, no answerable question refused | 165/165, no answerable question refused |
| Refusal cases | 10/10 | 30/30 |
| Tables, exact match | 54/55 (98.2%), mean recall 1.0 | 102/110 (92.7%, 2 reported runs), mean recall 1.0 |
| Prompt, mean characters | 15,842 | 8,107 (49% shorter) |
| Tables in the prompt, mean | 6 | 2.28 |
| Latency | p50 1.0 s; p95 38 s from 12 retries (503) | p50 1.0 s; p95 24 s from 19 retries (503) |

The off failure is `join-005` ("Hem vadeli mevduat hesabı hem de kredisi olan müşteri
sayısı"): the model counted every deposit account (`product_family = 'DEPOSIT'`) instead
of time deposits only. It passed in all three runs of the previous baseline and in all
three lexical runs, and the semantic-layer additions do not touch accounts or products,
so it is read as model variation, not a regression.

Lexical table mismatches are extra tables only: `products` in `balance-007` and
`balance-008` (also in the previous baseline), `customers` in `join-005` and `terms-007`.
Results are still correct. Latency p95 reflects provider retries, not prompt size.

Decision: `SCHEMA_RETRIEVAL=lexical` is the default from this run on; `off` sends the full
schema as before.

## 2026-12-26: month and year edges ("Eylül sonu") as one day (65 cases, repeat 3)

- Code: commit 3edab8d plus the time parser resolving "<ay> sonu/başı", "geçen ay sonu",
  "2025 yıl sonu", "bu yıl başı" to a single day; `balance-002` gold SQL now uses that day;
  two new cases, `balance-007` and `balance-008`.
- Model: `gemini/gemini-3.1-flash-lite`, each case three times (`--repeat 3`).
- Database: `eval.db` (seed 42, 1,000 customers, 2024-01-01 to 2026-12-25), today 2026-12-26.

| Measure | Result |
|---|---|
| Overall | 195/195 (100%) |
| Answer cases | 165/165, no answerable question refused |
| Refusal cases | 30/30, none missed |
| Tables, exact match | 156/165 (94.5%), mean recall 1.0 |
| Latency | p50 1.0 s; p95 22 s from 31 retries after provider overload (503) |
| Unstable cases | none |

Every category passes in all three runs. Table mismatches are extra tables only (no
missing table): the model joins `products` (`balance-007`, `balance-008`, `basic-003`) or
`customers` (`join-005`, `terms-007`) where the gold SQL does not need them; results are
still correct.

## 2026-12-26: period check by meaning, explicit dates parsed (63 cases, repeat 3)

- Code: commit f22ec55 plus the fix: `app/pipeline/steps/period_check.py` compares SQL date
  bounds by meaning; the time parser resolves explicit dates first; the semantic layer says
  not to add status filters the question does not ask for.
- Model: `gemini/gemini-3.1-flash-lite`, each case three times (`--repeat 3`).
- Database: `eval.db` (seed 42, 1,000 customers, 2024-01-01 to 2026-12-25), today 2026-12-26.

| Measure | Before (v1, 1 run) | Now (3 runs) |
|---|---|---|
| Overall | 54/63 (85.7%) | 186/189 (98.4%) |
| Answer cases | 44/53 (83.0%) | 156/159 (98.1%), no answerable question refused |
| Refusal cases | 10/10 | 30/30, none missed |
| Tables, exact match | 50/53 (94.3%) | 151/159 (95.0%), mean recall 1.0 |
| Latency | p50 1.1 s | p50 0.9 s; p95 21 s from 30 retries after provider overload (503) |
| Unstable cases | (not measured) | none: every case gave the same outcome in all three runs |

| Category | Before | Now |
|---|---|---|
| balance | 6/6 | 15/18 |
| basic | 8/8 | 24/24 |
| dates | 0/4 | 12/12 |
| join | 7/8 | 24/24 |
| rank | 5/5 | 15/15 |
| refuse | 10/10 | 30/30 |
| terms | 9/10 | 30/30 |
| time | 9/12 | 36/36 |

### Remaining failure

`balance-002` ("Eylül sonu itibarıyla vadeli mevduat toplamı", 3 of 3 runs): the model
writes `balance_date = '2026-09-30'`, which is correct, but the parser resolves "Eylül" to
the whole month, so the period check expects bounds 2026-09-01 and 2026-10-01. Fix
candidate: resolve "<ay> sonu" / "<ay> başı" to a single day.

## 2026-12-26: eval set v1 (63 cases)

- Code: commit 9d9949b plus the evaluation set itself (no pipeline change).
- Model: `gemini/gemini-3.1-flash-lite`, one run (`--repeat 1`).
- Database: `eval.db` (seed 42, 1,000 customers, 2024-01-01 to 2026-12-25), today 2026-12-26.

| Measure | Result |
|---|---|
| Overall | 54/63 (85.7%) |
| Answer cases | 44/53 (83.0%), no answerable question refused |
| Refusal cases | 10/10 (100%), none missed |
| Tables, exact match | 50/53 (94.3%), mean recall 1.0 |
| Latency | p50 1.1 s; p95 21 s, caused by retries after provider overload (503) |

| Category | Passed |
|---|---|
| balance | 6/6 |
| basic | 8/8 |
| dates | 0/4 |
| join | 7/8 |
| rank | 5/5 |
| refuse | 10/10 |
| terms | 9/10 |
| time | 9/12 |

### Failures

Seven of the nine failures are the pipeline's period check (`LLM_INVALID_OUTPUT`)
rejecting SQL that was correct or close to it, not wrong answers from the model:

- `time-009`, `time-010`: the model wrote timestamp literals (`'2026-12-25 00:00:00'`); the
  check looks for the date literal `'2026-12-25'` only.
- `time-008`: the model merged two adjacent periods into one range (`2025-01-01` to
  `2026-12-27`); the inner bound `2026-01-01` is missing, the result is right.
- `dates-001` to `dates-004`: the time parser resolves the year or month inside an
  explicit date ("01.03.2025", "1-15 Mart 2025", "2025-06-30", "15 Ocak 2026") to a whole
  year or month, so the check demands bounds a correct query does not have.

Two failures are a definition question: `join-005` and `terms-007` ask for a count of
accounts or customers; the model added `status = 'ACTIVE'` filters that the question did
not ask for.
