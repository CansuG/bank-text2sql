import json
from collections.abc import Iterator

import pytest
import structlog

from app.core.logging import configure_logging


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    yield
    structlog.contextvars.clear_contextvars()
    configure_logging()


def test_json_lines_carry_level_timestamp_and_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", "json")
    structlog.contextvars.bind_contextvars(request_id="r-1")

    structlog.get_logger().info("query_completed", outcome="answered")

    line = json.loads(capsys.readouterr().out.strip())
    assert line["event"] == "query_completed"
    assert line["level"] == "info"
    assert line["request_id"] == "r-1"
    assert line["timestamp"].endswith("Z")


def test_level_filters_lower_levels(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING", "json")
    structlog.get_logger().info("hidden")
    structlog.get_logger().warning("shown")
    out = capsys.readouterr().out
    assert "hidden" not in out
    assert "shown" in out
