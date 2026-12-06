"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

from mcp_tool_server import __version__
from mcp_tool_server.config import ServerConfig
from mcp_tool_server.server import build_server

log = logging.getLogger("mcp_tool_server")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-tool-server",
        description=(
            "MCP server exposing sandboxed workspace, data, HTTP, SQLite and git tools. "
            "Every option can also be set with the MCP_TOOL_* environment variables."
        ),
    )
    parser.add_argument(
        "--root",
        type=Path,
        help="workspace directory the tools are confined to (env: MCP_TOOL_ROOT, default: cwd)",
    )
    parser.add_argument(
        "--allow-host",
        action="append",
        dest="allowed_hosts",
        metavar="HOST",
        help=(
            "host fetch_url may contact; repeatable, supports '*.example.com' "
            "(env: MCP_TOOL_ALLOWED_HOSTS, comma separated)"
        ),
    )
    parser.add_argument("--http-timeout", type=float, help="seconds per HTTP request")
    parser.add_argument("--max-fetch-bytes", type=int, help="cap on HTTP response bodies")
    parser.add_argument("--max-read-bytes", type=int, help="cap on files read by tools")
    parser.add_argument("--sql-timeout", type=float, help="seconds per SQLite query")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="stdio for local clients (default) or streamable-http to serve over HTTP",
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind address for streamable-http")
    parser.add_argument("--port", type=int, default=8000, help="port for streamable-http")
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="server log level (logs go to stderr)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def load_config(args: argparse.Namespace) -> ServerConfig:
    env_config = ServerConfig.from_env()
    return env_config.with_overrides(
        root=args.root,
        allowed_hosts=tuple(args.allowed_hosts) if args.allowed_hosts else None,
        http_timeout=args.http_timeout,
        max_fetch_bytes=args.max_fetch_bytes,
        max_read_bytes=args.max_read_bytes,
        sql_timeout=args.sql_timeout,
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args)
    except ValueError as exc:
        parser.error(str(exc))

    # The SDK installs a stderr log handler; stdout is reserved for the stdio transport.
    app = build_server(config, log_level=args.log_level)
    log.info("workspace root: %s", config.root)
    log.info("allowed hosts: %s", ", ".join(config.allowed_hosts) or "(none)")

    if args.transport == "stdio":
        app.run("stdio")
    else:
        app.run("streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
