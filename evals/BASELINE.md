# Baseline

Latest full run of the evaluation set. Update this file in the same commit as any change
that moves the scores (prompt, pipeline, cases, provider or model).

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
