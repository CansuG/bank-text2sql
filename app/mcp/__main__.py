"""Run the MCP server over stdio: `uv run python -m app.mcp`.

The client (Claude Desktop, Claude Code) starts this process and talks to it through stdin and
stdout, so everything else, logs included, must go to stderr.
"""

import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.llm.factory import build_sql_generator
from app.mcp.server import create_server


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format, stream=sys.stderr)
    server = create_server(get_settings, lambda: build_sql_generator(get_settings()))
    server.run("stdio")


if __name__ == "__main__":
    main()
