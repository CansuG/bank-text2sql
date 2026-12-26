"""structlog configuration: timestamps, levels, request ids, console or JSON output."""

import logging
from typing import Literal, TextIO

import structlog

LogFormat = Literal["console", "json"]


def configure_logging(
    level: str = "INFO", log_format: LogFormat = "console", stream: TextIO | None = None
) -> None:
    """Configure structlog once at startup.

    Values bound with structlog.contextvars (the request id) are added to every line.
    "console" is for development; "json" gives one JSON object per line for log shippers.
    `stream` defaults to stdout. The stdio MCP server passes stderr, because stdout carries
    its protocol messages and a log line there would corrupt them.
    """
    shared: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    renderer: list[structlog.types.Processor] = (
        [structlog.processors.format_exc_info, structlog.processors.JSONRenderer()]
        if log_format == "json"
        else [structlog.dev.ConsoleRenderer()]
    )
    structlog.configure(
        processors=[*shared, *renderer],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[level.upper()]
        ),
        logger_factory=structlog.PrintLoggerFactory(file=stream),
        # Not cached, so tests can reconfigure and capture logs.
        cache_logger_on_first_use=False,
    )
