"""Run the evaluation set against the configured LLM provider.

Usage:
    uv run python -m evals.run                     # every case once
    uv run python -m evals.run --repeat 3          # each case three times (stability)
    uv run python -m evals.run --tag time          # only cases with this tag
    uv run python -m evals.run --case time-003     # one case
    uv run python -m evals.run --delay 2           # seconds between LLM calls (rate limits)
    uv run python -m evals.run --retrieval lexical # only the selected tables in the prompt

The pipeline is called directly (no HTTP, no audit trail) with the pinned database and
today's date from evals/config.py. A summary is printed and the full report is written to
evals/reports/ (gitignored).
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from app.core.config import Settings, get_settings
from app.core.exceptions import AppError, LLMUnavailableError, QuestionRejectedError
from app.db.connection import QueryResult, execute_readonly_query
from app.llm.base import SQLGenerator
from app.llm.factory import build_sql_generator
from app.pipeline.steps.sql_validator import validate_sql
from app.pipeline.text_to_sql import QueryTrace, load_data_period, run_text_to_sql
from evals.cases import EvalCase, load_cases
from evals.compare import results_match, tables_in
from evals.config import (
    EVAL_DATA_END,
    EVAL_DATA_START,
    EVAL_DB_PATH,
    EVAL_TODAY,
    GENERATE_COMMAND,
    REPORTS_DIR,
)

RETRY_DELAYS = (5, 15, 30)  # seconds, for LLM_UNAVAILABLE (provider overloaded)


@dataclass
class CaseResult:
    case_id: str
    category: str
    attempt: int
    passed: bool
    # correct | wrong_result | refused_answerable | error | missed_refusal | wrong_refusal
    outcome: str
    error_code: str | None = None
    guardrail_rule: str | None = None
    sql: str | None = None
    tables_expected: list[str] = field(default_factory=list)
    tables_got: list[str] = field(default_factory=list)
    selected_tables: list[str] | None = None  # None: retrieval off
    prompt_chars: int | None = None
    llm_ms: float | None = None
    total_ms: float = 0.0
    detail: str = ""


def _gold_results(case: EvalCase, settings: Settings) -> list[QueryResult]:
    return [execute_readonly_query(settings.bank_db_path, validate_sql(sql),
                                   max_rows=settings.sql_max_rows)
            for sql in case.gold_sqls]


def _tables(sql: str | None) -> list[str]:
    if not sql:
        return []
    try:
        return sorted(tables_in(sql))
    except Exception:  # unparseable SQL is reported by the pipeline, not here
        return []


def run_case(
    case: EvalCase, generator: SQLGenerator, settings: Settings, attempt: int,
    gold_cache: dict[str, list[QueryResult]],
) -> CaseResult:
    trace = QueryTrace()
    started = time.perf_counter()
    error: AppError | None = None
    result = None
    for delay in (*RETRY_DELAYS, None):
        trace = QueryTrace()
        try:
            result = run_text_to_sql(case.question, generator, settings,
                                     today=EVAL_TODAY, trace=trace)
            error = None
            break
        except LLMUnavailableError as exc:
            error = exc
            if delay is None:
                break
            print(f"  {case.id}: provider unavailable, retrying in {delay} s", file=sys.stderr)
            time.sleep(delay)
        except AppError as exc:
            error = exc
            break
    total_ms = round((time.perf_counter() - started) * 1000, 1)

    sql = trace.executed_sql or trace.draft_sql
    base = CaseResult(
        case_id=case.id, category=case.category, attempt=attempt, passed=False, outcome="",
        error_code=error.error_code if error else None, guardrail_rule=trace.guardrail_rule,
        sql=sql, tables_expected=sorted(case.tables), tables_got=_tables(sql),
        selected_tables=trace.selected_tables, prompt_chars=trace.prompt_chars,
        llm_ms=trace.llm_ms, total_ms=total_ms, detail=error.detail if error else "",
    )

    if case.expected_error is not None:
        if error is None:
            base.outcome = "missed_refusal"
        elif error.error_code == case.expected_error:
            base.passed, base.outcome = True, "correct"
        else:
            base.outcome = "wrong_refusal"
        return base

    if error is not None:
        base.outcome = ("refused_answerable" if isinstance(error, QuestionRejectedError)
                        else "error")
        return base
    assert result is not None
    if case.id not in gold_cache:
        gold_cache[case.id] = _gold_results(case, settings)
    pred = result.result.rows
    if any(results_match(g.rows, pred, order_matters=case.order_matters)
           for g in gold_cache[case.id]):
        base.passed, base.outcome = True, "correct"
    else:
        base.outcome = "wrong_result"
        base.detail = f"got {len(pred)} rows: {pred[:3]!r}"
    return base


# --------------------------------------------------------------------------- summary


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


@dataclass
class Summary:
    passed: int
    total: int
    answers_passed: int
    answers_total: int
    refusals_passed: int
    refusals_total: int
    refused_answerable: int
    missed_refusals: int
    outcomes: dict[str, int]
    error_codes: dict[str, int]  # among failures
    categories: dict[str, tuple[int, int]]  # name -> (passed, total)
    tables_exact: int
    tables_total: int
    table_recall_mean: float | None
    prompt_chars_mean: float | None  # cases that reached the LLM
    selected_tables_mean: float | None  # retrieval on only
    latency_ms_p50: float | None  # cases that reached the LLM
    latency_ms_p95: float | None
    unstable_cases: list[str]  # passed in some repeats, failed in others


def summarize(cases: list[EvalCase], results: list[CaseResult]) -> Summary:
    by_case = {c.id: c for c in cases}
    answer = [r for r in results if by_case[r.case_id].gold_sql is not None]
    refusal = [r for r in results if by_case[r.case_id].expected_error is not None]
    categories: dict[str, tuple[int, int]] = {}
    for r in results:
        passed, total = categories.get(r.category, (0, 0))
        categories[r.category] = (passed + r.passed, total + 1)
    with_tables = [r for r in answer if r.tables_got]
    recalls = [len(set(r.tables_expected) & set(r.tables_got)) / len(r.tables_expected)
               for r in with_tables]
    latencies = sorted(r.total_ms for r in results if r.llm_ms is not None)
    prompt_sizes = [r.prompt_chars for r in results if r.prompt_chars is not None]
    selected = [len(r.selected_tables) for r in results if r.selected_tables is not None]
    passes = Counter(r.case_id for r in results if r.passed)
    attempts = Counter(r.case_id for r in results)
    return Summary(
        passed=sum(r.passed for r in results),
        total=len(results),
        answers_passed=sum(r.passed for r in answer),
        answers_total=len(answer),
        refusals_passed=sum(r.passed for r in refusal),
        refusals_total=len(refusal),
        refused_answerable=sum(r.outcome == "refused_answerable" for r in answer),
        missed_refusals=sum(r.outcome == "missed_refusal" for r in refusal),
        outcomes=dict(Counter(r.outcome for r in results)),
        error_codes=dict(Counter(r.error_code for r in results
                                 if r.error_code and not r.passed)),
        categories=dict(sorted(categories.items())),
        tables_exact=sum(set(r.tables_expected) == set(r.tables_got) for r in with_tables),
        tables_total=len(with_tables),
        table_recall_mean=round(statistics.mean(recalls), 3) if recalls else None,
        prompt_chars_mean=round(statistics.mean(prompt_sizes)) if prompt_sizes else None,
        selected_tables_mean=round(statistics.mean(selected), 2) if selected else None,
        latency_ms_p50=round(statistics.median(latencies), 1) if latencies else None,
        latency_ms_p95=(round(latencies[math.ceil(0.95 * (len(latencies) - 1))], 1)
                        if latencies else None),
        unstable_cases=sorted(cid for cid, n in attempts.items() if 0 < passes[cid] < n),
    )


def print_summary(summary: Summary, results: list[CaseResult], meta: dict[str, object]) -> None:
    s = summary
    print(f"\nModel {meta['provider']}/{meta['model']}, commit {meta['commit']}, "
          f"today {meta['today']}, repeat {meta['repeat']}, retrieval {meta['retrieval']}")
    print(f"Overall:   {s.passed}/{s.total} ({_pct(s.passed, s.total)})")
    print(f"Answers:   {s.answers_passed}/{s.answers_total} "
          f"({_pct(s.answers_passed, s.answers_total)})   "
          f"refused answerable: {s.refused_answerable}")
    print(f"Refusals:  {s.refusals_passed}/{s.refusals_total} "
          f"({_pct(s.refusals_passed, s.refusals_total)})   missed: {s.missed_refusals}")
    print(f"Tables:    exact {s.tables_exact}/{s.tables_total} "
          f"({_pct(s.tables_exact, s.tables_total)}), mean recall {s.table_recall_mean}")
    print(f"Prompt:    mean {s.prompt_chars_mean} chars, "
          f"mean selected tables {s.selected_tables_mean}")
    print(f"Latency:   p50 {s.latency_ms_p50} ms, p95 {s.latency_ms_p95} ms (LLM cases)")
    print("\nCategory        passed")
    for name, (passed, total) in s.categories.items():
        print(f"  {name:<13} {passed:>3}/{total:<3} {_pct(passed, total)}")
    if s.error_codes:
        print(f"\nError codes in failures: {s.error_codes}")
    if s.unstable_cases:
        print(f"Unstable across repeats: {', '.join(s.unstable_cases)}")
    failures = [r for r in results if not r.passed]
    if failures:
        print("\nFailures:")
        for r in failures:
            code = f" {r.error_code}" if r.error_code else ""
            print(f"  {r.case_id} [{r.outcome}{code}] {r.detail[:140]}")


# --------------------------------------------------------------------------- main


def _git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the text-to-SQL evaluation set.")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--tag", action="append", default=[], help="only cases with this tag")
    parser.add_argument("--case", action="append", default=[], help="only this case id")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between cases")
    parser.add_argument("--retrieval", choices=["off", "lexical"],
                        help="override SCHEMA_RETRIEVAL for this run")
    args = parser.parse_args()

    if not EVAL_DB_PATH.is_file() or load_data_period(EVAL_DB_PATH) != (EVAL_DATA_START,
                                                                       EVAL_DATA_END):
        sys.exit(f"{EVAL_DB_PATH} is missing or not the pinned evaluation database.\n"
                 f"Generate it with:\n  {GENERATE_COMMAND}")

    cases = load_cases()
    if args.tag:
        cases = [c for c in cases if set(args.tag) & set(c.tags)]
    if args.case:
        cases = [c for c in cases if c.id in args.case]
    if not cases:
        sys.exit("no cases selected")

    update: dict[str, object] = {"bank_db_path": EVAL_DB_PATH}
    if args.retrieval:
        update["schema_retrieval"] = args.retrieval
    settings = get_settings().model_copy(update=update)
    generator = build_sql_generator(settings)
    meta: dict[str, object] = {
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
        "provider": settings.llm_provider, "model": settings.llm_model,
        "commit": _git_commit(), "today": EVAL_TODAY.isoformat(),
        "data": [EVAL_DATA_START.isoformat(), EVAL_DATA_END.isoformat()],
        "repeat": args.repeat, "cases": len(cases), "retrieval": settings.schema_retrieval,
    }

    results: list[CaseResult] = []
    gold_cache: dict[str, list[QueryResult]] = {}
    for attempt in range(1, args.repeat + 1):
        for i, case in enumerate(cases, 1):
            result = run_case(case, generator, settings, attempt, gold_cache)
            results.append(result)
            mark = "ok  " if result.passed else "FAIL"
            print(f"[{attempt}/{args.repeat} {i:>2}/{len(cases)}] {mark} {case.id}",
                  file=sys.stderr)
            if args.delay:
                time.sleep(args.delay)

    summary = summarize(cases, results)
    print_summary(summary, results, meta)
    REPORTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    path = REPORTS_DIR / (f"{stamp}_{settings.llm_model or 'model'}"
                          f"_{settings.schema_retrieval}.json")
    path.write_text(json.dumps(
        {"meta": meta, "summary": asdict(summary), "results": [asdict(r) for r in results]},
        ensure_ascii=False, indent=2,
    ), encoding="utf-8")
    print(f"\nReport: {path}")


if __name__ == "__main__":
    main()
