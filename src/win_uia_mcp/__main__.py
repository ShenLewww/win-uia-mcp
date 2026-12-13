"""CLI entrypoint for win-uia-mcp supporting stdio, streamable-http, and sse."""

from __future__ import annotations

import argparse
import logging
import sys

from win_uia_mcp.config import ConfigManager
from win_uia_mcp.server import create_server


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    # CRITICAL for stdio MCP transport: log strictly to stderr, never stdout
    logging.basicConfig(
        level=level,
        stream=sys.stderr,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="win-uia-mcp",
        description="Lightweight Windows UI Automation MCP Server",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default=None,
        help="MCP transport protocol (default: config.yaml server.default_transport or stdio)",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Bind host for streamable-http / sse (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Bind port for streamable-http / sse (default: 8765)",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path to config.yaml (overrides WIN_UIA_MCP_CONFIG)",
    )
    args = parser.parse_args(argv)

    cfg = ConfigManager(args.config).get()
    _configure_logging(cfg.server.log_level)

    transport = args.transport or cfg.server.default_transport or "stdio"
    host = args.host or cfg.server.host
    port = args.port or cfg.server.port

    mcp, _runtime = create_server(config_path=args.config)

    if transport == "stdio":
        mcp.run(transport="stdio")
    elif transport == "streamable-http":
        mcp.run(
            transport="streamable-http",
            host=host,
            port=port,
            streamable_http_path="/mcp",
        )
    elif transport == "sse":
        mcp.run(
            transport="sse",
            host=host,
            port=port,
            sse_path="/sse",
        )


if __name__ == "__main__":
    main()
