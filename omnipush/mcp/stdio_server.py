from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any, IO, Optional, Set, Union

try:
    from loguru import logger
    _HAS_LOGURU = True
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.mcp.stdio")
    _HAS_LOGURU = False


def configure_stderr_only_logging(level: str = "WARNING") -> None:
    """
    Guarantee zero log pollution on `sys.stdout` in MCP `stdio` mode.
    Redirects both `loguru` and standard library `logging` strictly to `sys.stderr`.
    """
    if _HAS_LOGURU:
        try:
            logger.remove()
            logger.add(sys.stderr, level=level.upper(), enqueue=False)
        except Exception:  # pragma: no cover
            pass

    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        if isinstance(handler, logging.StreamHandler) and getattr(
            handler, "stream", None
        ) is not sys.stderr:
            handler.setStream(sys.stderr)
    if not root_logger.handlers:
        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler.setLevel(getattr(logging, level.upper(), logging.WARNING))
        root_logger.addHandler(stderr_handler)


class StdioMCPTransport:
    """
    Asynchronous JSON-RPC 2.0 `stdio` transport for `OmniPushMCPServer`.
    Reads newline-delimited UTF-8 JSON requests concurrently and writes atomic
    single-line UTF-8 JSON responses to `stdout`.
    """

    def __init__(
        self,
        mcp_server: Any,
        stdin: Optional[IO[Any]] = None,
        stdout: Optional[IO[Any]] = None,
    ) -> None:
        self.mcp_server = mcp_server
        self._stdin = stdin if stdin is not None else sys.stdin
        self._stdout = stdout if stdout is not None else sys.stdout
        self._write_lock = asyncio.Lock()
        self._active_tasks: Set[asyncio.Task[Any]] = set()

    async def write_json_line(self, payload: Any) -> None:
        line_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        async with self._write_lock:
            buf = getattr(self._stdout, "buffer", None)
            if buf is not None:
                buf.write(line_str.encode("utf-8"))
                buf.flush()
            else:
                self._stdout.write(line_str)
                self._stdout.flush()

    async def _handle_line(self, raw_line: str) -> None:
        stripped = raw_line.strip()
        if not stripped:
            return

        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            err_frame = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32700,
                    "message": f"Parse error: {exc}",
                },
            }
            await self.write_json_line(err_frame)
            return

        response = await self.mcp_server.handle_raw_payload(parsed)
        if response is not None:
            await self.write_json_line(response)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        line_queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        in_buf = getattr(self._stdin, "buffer", None)

        def _stdin_reader() -> None:
            try:
                while True:
                    if in_buf is not None:
                        raw_bytes = in_buf.readline()
                        if not raw_bytes:
                            break
                        text = raw_bytes.decode("utf-8", errors="replace")
                    else:
                        text = self._stdin.readline()
                        if not text:
                            break
                    try:
                        loop.call_soon_threadsafe(line_queue.put_nowait, text)
                    except RuntimeError:
                        return
            except Exception as exc:  # pragma: no cover
                logger.debug(f"MCP stdin reader stopped: {exc}")
            finally:
                try:
                    loop.call_soon_threadsafe(line_queue.put_nowait, None)
                except RuntimeError:
                    pass

        reader_thread = threading.Thread(
            target=_stdin_reader, name="omnipush-mcp-stdin", daemon=True
        )
        reader_thread.start()

        try:
            while True:
                line = await line_queue.get()
                if line is None:
                    break
                task = asyncio.create_task(self._handle_line(line))
                self._active_tasks.add(task)
                task.add_done_callback(self._active_tasks.discard)
        finally:
            if self._active_tasks:
                await asyncio.gather(*list(self._active_tasks), return_exceptions=True)


async def run_stdio_mcp_server(
    db_path: Optional[Union[str, Path]] = None,
    stdin: Optional[IO[Any]] = None,
    stdout: Optional[IO[Any]] = None,
) -> None:
    """
    Initialize OmniPush storage, engine, approval manager, AI orchestrator, and run
    the `stdio` MCP server until `stdin` closes, redirecting stray `sys.stdout` writes to `sys.stderr`.
    """
    log_level = os.environ.get("OMNIPUSH_LOG_LEVEL", "WARNING")
    configure_stderr_only_logging(level=log_level)

    real_stdout = stdout if stdout is not None else sys.stdout
    real_stdin = stdin if stdin is not None else sys.stdin

    original_sys_stdout = sys.stdout
    if stdout is None:
        # Shield protocol channel from any accidental print() calls inside user plugins/scripts
        sys.stdout = sys.stderr

    # Import OmniPush runtime modules after stderr logging redirection is active
    from omnipush.agent.orchestrator import AgentOrchestrator
    from omnipush.engine import OmniPushEngine
    from omnipush.mcp.protocol import OmniPushMCPServer
    from omnipush.server.approvals import ApprovalManager
    from omnipush.storage import OmniPushStorage

    resolved_db = (
        db_path
        if db_path is not None
        else os.environ.get("OMNIPUSH_DB_PATH") or OmniPushStorage.DEFAULT_DB_PATH
    )
    storage = OmniPushStorage(resolved_db)
    engine = OmniPushEngine(storage=storage)
    approval_manager = ApprovalManager(storage=storage, engine=engine)
    agent_orchestrator = AgentOrchestrator(storage=storage, engine=engine)
    mcp_server = OmniPushMCPServer(
        storage=storage,
        engine=engine,
        approval_manager=approval_manager,
        agent_orchestrator=agent_orchestrator,
        standalone_stdio=True,
    )
    transport = StdioMCPTransport(
        mcp_server=mcp_server,
        stdin=real_stdin,
        stdout=real_stdout,
    )

    try:
        await transport.run()
    finally:
        await agent_orchestrator.shutdown()
        approval_manager.shutdown()
        storage.close()
        if stdout is None:
            sys.stdout = original_sys_stdout


def main(argv: Optional[list[str]] = None) -> None:
    configure_stderr_only_logging(os.environ.get("OMNIPUSH_LOG_LEVEL", "WARNING"))
    parser = argparse.ArgumentParser(
        prog="omnipush.mcp",
        description="OmniPush Bidirectional MCP Server (stdio JSON-RPC 2.0)",
    )
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="Optional SQLite database path (defaults to OMNIPUSH_DB_PATH or data/omnipush.db)",
    )
    args = parser.parse_args(argv)
    asyncio.run(run_stdio_mcp_server(db_path=args.db_path))


if __name__ == "__main__":
    main()
