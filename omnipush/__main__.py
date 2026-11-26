from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Optional


def main(argv: Optional[list[str]] = None) -> None:
    args_list = list(argv) if argv is not None else sys.argv[1:]

    # Fast-path for `python -m omnipush mcp` so stderr-only logging activates immediately
    if args_list and args_list[0] == "mcp":
        from omnipush.mcp.stdio_server import main as mcp_main

        mcp_main(args_list[1:])
        return

    parser = argparse.ArgumentParser(
        prog="omnipush",
        description="OmniPush Universal Notification, Remote Approval & Bidirectional MCP Hub",
    )
    subparsers = parser.add_subparsers(dest="command")

    # 1. `mcp` subcommand
    mcp_parser = subparsers.add_parser(
        "mcp",
        help="Run OmniPush Bidirectional MCP Server over stdio (JSON-RPC 2.0)",
    )
    mcp_parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite database path (default: data/omnipush.db)",
    )

    # 2. `serve` subcommand
    serve_parser = subparsers.add_parser(
        "serve",
        help="Run OmniPush FastAPI HTTP/SSE/MCP Gateway Server",
    )
    serve_parser.add_argument(
        "--host",
        default=os.environ.get("OMNIPUSH_HOST", "127.0.0.1"),
        help="Bind host (default: 127.0.0.1)",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("OMNIPUSH_PORT", "8765")),
        help="Bind port (default: 8765)",
    )
    serve_parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite database path (default: data/omnipush.db)",
    )
    serve_parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable Uvicorn auto-reload for development",
    )

    parsed = parser.parse_args(args_list)

    if parsed.command == "mcp":
        from omnipush.mcp.stdio_server import run_stdio_mcp_server

        asyncio.run(run_stdio_mcp_server(db_path=parsed.db_path))
        return

    if parsed.command == "serve":
        import uvicorn

        from omnipush.server.app import create_app

        if parsed.db_path:
            os.environ["OMNIPUSH_DB_PATH"] = str(parsed.db_path)

        app = create_app(db_path=parsed.db_path)
        uvicorn.run(
            app,
            host=parsed.host,
            port=parsed.port,
            reload=parsed.reload,
        )
        return

    parser.print_help()


if __name__ == "__main__":
    main()
