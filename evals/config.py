"""The pinned evaluation setup. Change it only together with the gold SQL and BASELINE.md."""

from datetime import date
from pathlib import Path

EVAL_DB_PATH = Path("data/generated/eval.db")
EVAL_TODAY = date(2026, 12, 26)  # time expressions in the cases resolve against this day
EVAL_DATA_START = date(2024, 1, 1)
EVAL_DATA_END = date(2026, 12, 25)
GENERATE_COMMAND = (
    "uv run python -m scripts.generate_data --db-path data/generated/eval.db --seed 42 "
    "--individuals 900 --corporates 100 --start 2024-01-01 --end 2026-12-25 --force"
)
CASES_DIR = Path(__file__).resolve().parent / "cases"
RETRIEVAL_HOLDOUT_PATH = Path(__file__).resolve().parent / "retrieval_holdout.toml"
REPORTS_DIR = Path(__file__).resolve().parent / "reports"
