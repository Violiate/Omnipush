from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Dict, List, Optional, Sequence

import httpx


def _safe_print(text: str, stream: Any = None) -> None:
    target = stream if stream is not None else sys.stdout
    try:
        print(text, file=target)
    except UnicodeEncodeError:
        enc = getattr(target, "encoding", None) or "utf-8"
        safe_str = text.encode(enc, errors="replace").decode(enc, errors="replace")
        print(safe_str, file=target)


def _normalize_channels_arg(raw_channels: Optional[Sequence[str]]) -> Optional[List[str]]:
    if not raw_channels:
        return None
    merged: List[str] = []
    for token in raw_channels:
        for part in str(token).split(","):
            cleaned = part.strip()
            if cleaned:
                merged.append(cleaned)
    return merged or None


def send_cli_push(
    title: str,
    content: str,
    level: str = "info",
    fmt: str = "markdown",
    channels: Optional[List[str]] = None,
    profile: Optional[str] = None,
    url: Optional[str] = None,
    analyze: bool = False,
    server: str = "http://127.0.0.1:8765",
    api_key: Optional[str] = None,
    timeout: float = 15.0,
    http_client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """Send a push notification via an OmniPush HTTP Gateway (`POST /api/v1/push`)."""
    base_url = str(server or "http://127.0.0.1:8765").strip().rstrip("/")
    endpoint = f"{base_url}/api/v1/push"

    payload: Dict[str, Any] = {
        "title": title,
        "content": content,
        "level": level,
        "format": fmt,
        "analyze": bool(analyze),
        "source": "cli",
    }
    if channels:
        payload["channels"] = channels
    if profile:
        payload["profile"] = profile
    if url:
        payload["url"] = url

    headers: Dict[str, str] = {"Content-Type": "application/json"}
    effective_key = (api_key or os.environ.get("OMNIPUSH_API_KEY") or "").strip()
    if effective_key:
        headers["Authorization"] = f"Bearer {effective_key}"
        headers["X-API-Key"] = effective_key

    if http_client is not None:
        resp = http_client.post(endpoint, json=payload, headers=headers)
        resp.raise_for_status()
        return dict(resp.json())

    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(endpoint, json=payload, headers=headers)
        resp.raise_for_status()
        return dict(resp.json())


def build_parser() -> argparse.ArgumentParser:
    from omnipush import __version__

    parser = argparse.ArgumentParser(
        prog="omnipush",
        description=(
            "OmniPush — Universal Notification Gateway, Desktop Console, "
            "Remote Human Approval & Dual-Engine AI Diagnostic Hub"
        ),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")

    # 1. `desktop` subcommand
    desktop_parser = subparsers.add_parser(
        "desktop",
        help="Launch local gateway + standalone Chrome/Edge --app window + system tray",
    )
    desktop_parser.add_argument(
        "--host",
        default=os.environ.get("OMNIPUSH_HOST", "127.0.0.1"),
        help="Bind host (default: 127.0.0.1)",
    )
    desktop_parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("OMNIPUSH_PORT", "8765")),
        help="Bind port (default: 8765)",
    )
    desktop_parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite database path (default: data/omnipush.db)",
    )
    desktop_parser.add_argument(
        "--no-tray",
        action="store_true",
        help="Disable Windows system tray icon and keep foreground daemon mode",
    )
    desktop_parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the Chrome/Edge --app console window",
    )
    desktop_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Assemble desktop launch plan without starting server or opening window",
    )

    # 2. `serve` subcommand
    serve_parser = subparsers.add_parser(
        "serve",
        help="Run pure OmniPush FastAPI HTTP/SSE/MCP Gateway Server (Docker/NAS/Server)",
    )
    serve_parser.add_argument(
        "--host",
        default=os.environ.get("OMNIPUSH_HOST", "0.0.0.0"),
        help="Bind host (default: 0.0.0.0)",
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

    # 3. `mcp` subcommand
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

    # 4. `send` subcommand
    send_parser = subparsers.add_parser(
        "send",
        help="Send a push notification from CLI via an OmniPush Gateway",
    )
    send_parser.add_argument(
        "--title",
        default="OmniPush CLI 通知",
        help="Notification title",
    )
    send_parser.add_argument(
        "--content",
        required=True,
        help="Notification body content (Markdown/Text/HTML)",
    )
    send_parser.add_argument(
        "--level",
        default="info",
        choices=["debug", "info", "success", "warning", "error", "critical"],
        help="Notification severity level (default: info)",
    )
    send_parser.add_argument(
        "--format",
        dest="fmt",
        default="markdown",
        choices=["text", "markdown", "html"],
        help="Body content format (default: markdown)",
    )
    send_parser.add_argument(
        "--channels",
        nargs="*",
        default=None,
        help="Target channel IDs/types (comma or space separated)",
    )
    send_parser.add_argument(
        "--profile",
        default=None,
        help="Target smart routing profile name",
    )
    send_parser.add_argument(
        "--url",
        default=None,
        help="Optional click-through jump URL",
    )
    send_parser.add_argument(
        "--analyze",
        action="store_true",
        help="Trigger AI Agent troubleshooting diagnosis for this notification",
    )
    send_parser.add_argument(
        "--server",
        default=os.environ.get("OMNIPUSH_SERVER_URL", "http://127.0.0.1:8765"),
        help="OmniPush gateway base URL (default: http://127.0.0.1:8765)",
    )
    send_parser.add_argument(
        "--api-key",
        dest="api_key",
        default=None,
        help="Gateway API key (defaults to OMNIPUSH_API_KEY env var)",
    )

    # 5. `run` subcommand (zero-intrusion command wrapper)
    run_parser = subparsers.add_parser(
        "run",
        help="Wrap any CLI command with live terminal streaming & automatic completion/error push",
    )
    run_parser.add_argument(
        "--title",
        default=None,
        help="Custom task name shown in notification title (default: concise command summary)",
    )
    run_parser.add_argument(
        "--channels",
        nargs="*",
        default=None,
        help="Target channel IDs/types (comma or space separated)",
    )
    run_parser.add_argument(
        "--profile",
        default=None,
        help="Target smart routing profile name",
    )
    run_parser.add_argument(
        "--only-on-failure",
        action="store_true",
        help="Only send push notification when wrapped command exits with non-zero code",
    )
    run_parser.add_argument(
        "--no-analyze",
        action="store_true",
        help="Disable automatic AI crash diagnosis when wrapped command fails",
    )
    run_parser.add_argument(
        "--server",
        default=os.environ.get("OMNIPUSH_SERVER_URL", "http://127.0.0.1:8765"),
        help="OmniPush gateway base URL (default: http://127.0.0.1:8765)",
    )
    run_parser.add_argument(
        "--api-key",
        dest="api_key",
        default=None,
        help="Gateway API key (defaults to OMNIPUSH_API_KEY env var)",
    )
    run_parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite database path for offline fallback (default: data/omnipush.db)",
    )
    run_parser.add_argument(
        "wrapped_command",
        nargs=argparse.REMAINDER,
        help="Command and arguments to execute (place after `--`, e.g. `-- python train.py`)",
    )

    # 6. `mcp-proxy` subcommand (zero-code MCP Security Guard Proxy over stdio)
    proxy_parser = subparsers.add_parser(
        "mcp-proxy",
        help="Run MCP Security Guard Proxy over stdio to intercept high-risk upstream MCP tools",
    )
    proxy_parser.add_argument(
        "--upstream",
        dest="upstream_id",
        default=None,
        help="Configured MCP guard upstream ID stored in SQLite (mcp_guard_upstreams)",
    )
    proxy_parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite database path (default: data/omnipush.db)",
    )
    proxy_parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Human approval timeout in seconds for zero-config stdio wrapping (default: 300)",
    )
    proxy_parser.add_argument(
        "--profile",
        default=None,
        help="Optional routing profile for approval notifications in zero-config stdio mode",
    )
    proxy_parser.add_argument(
        "upstream_command",
        nargs=argparse.REMAINDER,
        help="Zero-config upstream stdio MCP command after `--` (e.g. `-- npx -y @modelcontextprotocol/server-postgres`)",
    )

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args_list = list(argv) if argv is not None else sys.argv[1:]

    # Fast-path for `python -m omnipush mcp` (without --help) so stderr-only logging activates immediately
    if (
        args_list
        and args_list[0] == "mcp"
        and "-h" not in args_list
        and "--help" not in args_list
    ):
        from omnipush.mcp.stdio_server import main as mcp_main

        mcp_main(args_list[1:])
        return 0

    explicit_wrapped_cmd: Optional[List[str]] = None
    parse_args_input = args_list
    if args_list and args_list[0] in ("run", "mcp-proxy") and "--" in args_list:
        sep_idx = args_list.index("--")
        parse_args_input = args_list[:sep_idx]
        explicit_wrapped_cmd = args_list[sep_idx + 1 :]

    parser = build_parser()
    parsed = parser.parse_args(parse_args_input)

    if parsed.command == "desktop":
        from omnipush.desktop.launcher import run_desktop_client

        result = run_desktop_client(
            host=parsed.host,
            port=parsed.port,
            db_path=parsed.db_path,
            enable_tray=not parsed.no_tray,
            open_browser=not parsed.no_browser,
            dry_run=parsed.dry_run,
        )
        if parsed.dry_run:
            _safe_print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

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
        return 0

    if parsed.command == "mcp":
        from omnipush.mcp.stdio_server import run_stdio_mcp_server

        asyncio.run(run_stdio_mcp_server(db_path=parsed.db_path))
        return 0

    if parsed.command == "send":
        try:
            report = send_cli_push(
                title=parsed.title,
                content=parsed.content,
                level=parsed.level,
                fmt=parsed.fmt,
                channels=_normalize_channels_arg(parsed.channels),
                profile=parsed.profile,
                url=parsed.url,
                analyze=parsed.analyze,
                server=parsed.server,
                api_key=parsed.api_key,
            )
            _safe_print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:
            _safe_print(f"[OmniPush CLI Error] {exc}", stream=sys.stderr)
            return 1

    if parsed.command == "run":
        from omnipush.cli_runner import normalize_wrapped_command, run_wrapped_command

        cmd_tokens = (
            explicit_wrapped_cmd
            if explicit_wrapped_cmd is not None
            else list(parsed.wrapped_command or [])
        )
        try:
            clean_tokens = normalize_wrapped_command(cmd_tokens)
        except ValueError:
            _safe_print(
                "[OmniPush CLI Error] 请在 `--` 后指定要执行的命令，例如: python -m omnipush run -- python train.py",
                stream=sys.stderr,
            )
            return 2

        return run_wrapped_command(
            clean_tokens,
            title=parsed.title,
            channels=_normalize_channels_arg(parsed.channels),
            profile=parsed.profile,
            only_on_failure=parsed.only_on_failure,
            no_analyze=parsed.no_analyze,
            server=parsed.server,
            api_key=parsed.api_key,
            db_path=parsed.db_path,
        )

    if parsed.command == "mcp-proxy":
        from omnipush.mcp.guard_proxy import run_stdio_mcp_proxy
        from omnipush.mcp.stdio_server import configure_stderr_only_logging

        configure_stderr_only_logging(os.environ.get("OMNIPUSH_LOG_LEVEL", "WARNING"))

        cmd_tokens = (
            explicit_wrapped_cmd
            if explicit_wrapped_cmd is not None
            else list(parsed.upstream_command or [])
        )
        if cmd_tokens and cmd_tokens[0] == "--":
            cmd_tokens = cmd_tokens[1:]

        if not parsed.upstream_id and not cmd_tokens:
            _safe_print(
                "[OmniPush CLI Error] 请指定 `--upstream <upstream_id>` 或在 `--` 后指定上游 MCP 命令，"
                "例如: python -m omnipush mcp-proxy -- npx -y @modelcontextprotocol/server-postgres",
                stream=sys.stderr,
            )
            return 2

        try:
            asyncio.run(
                run_stdio_mcp_proxy(
                    upstream_id=parsed.upstream_id,
                    command_tokens=cmd_tokens or None,
                    db_path=parsed.db_path,
                    timeout_seconds=parsed.timeout,
                    profile=parsed.profile,
                )
            )
            return 0
        except KeyError as exc:
            _safe_print(f"[OmniPush MCP Proxy Error] {exc}", stream=sys.stderr)
            return 1
        except ValueError as exc:
            _safe_print(f"[OmniPush MCP Proxy Error] {exc}", stream=sys.stderr)
            return 2

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
