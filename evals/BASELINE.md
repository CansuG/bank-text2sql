# Baseline

Latest full run of the evaluation set. Update this file in the same commit as any change
that moves the scores (prompt, pipeline, cases, provider or model).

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
