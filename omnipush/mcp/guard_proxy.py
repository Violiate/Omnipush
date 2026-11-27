from __future__ import annotations

import asyncio
import fnmatch
import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, IO, List, Literal, Optional, Set, Tuple, Union

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.mcp.guard_proxy")

from omnipush.channels.base import get_shared_ssl_context
from omnipush.mcp.protocol import (
    DEFAULT_GATEWAY_URL,
    JSONRPC_INTERNAL_ERROR,
    JSONRPC_INVALID_REQUEST,
    JSONRPC_PARSE_ERROR,
    _EphemeralApprovalHTTPServer,
)
from omnipush.mcp.stdio_server import configure_stderr_only_logging
from omnipush.models import MCPGuardRule, MCPUpstreamConfig
from omnipush.server.approvals import ApprovalManager
from omnipush.storage import OmniPushStorage

DEFAULT_HIGH_RISK_RULES: List[MCPGuardRule] = [
    MCPGuardRule(
        name="默认高危工具拦截",
        tool_pattern="*delete*,*drop*,*remove*,*exec*,*truncate*,*destroy*,*write*,*kill*",
        arg_regex="",
        action="require_approval",
    )
]


def evaluate_guard_rules(
    tool_name: str,
    arguments: Dict[str, Any],
    rules: List[MCPGuardRule],
) -> Tuple[Literal["allow", "deny", "require_approval"], Optional[MCPGuardRule]]:
    """
    Evaluate ordered `MCPGuardRule` rules against a `tools/call` invocation.
    Returns `(action, matched_rule)` on first match, or `("allow", None)` when no rule matches.
    """
    tool_lower = str(tool_name or "").strip().lower()
    args_json: Optional[str] = None

    for rule in rules:
        raw_pattern = str(rule.tool_pattern or "").strip()
        if raw_pattern:
            patterns = [p.strip().lower() for p in raw_pattern.split(",") if p.strip()]
            tool_matched = any(
                fnmatch.fnmatchcase(tool_lower, pat) for pat in patterns
            )
        else:
            tool_matched = True

        if not tool_matched:
            continue

        raw_regex = str(rule.arg_regex or "").strip()
        if raw_regex:
            if args_json is None:
                args_json = json.dumps(
                    arguments if arguments is not None else {},
                    ensure_ascii=False,
                )
            try:
                if not re.search(raw_regex, args_json):
                    continue
            except re.error as exc:
                logger.warning(
                    f"Invalid MCP guard rule arg_regex '{raw_regex}' in rule '{rule.name}': {exc}"
                )
                continue

        return rule.action, rule

    return "allow", None


def _build_jsonrpc_error(
    req_id: Any, code: int, message: str
) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": code,
            "message": message,
        },
    }


def _build_tool_error_result(req_id: Any, text: str) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "content": [{"type": "text", "text": text}],
            "isError": True,
        },
    }


class MCPGuardProxy:
    """
    Zero-code-change Security Guard Proxy wrapping any upstream MCP Server (stdio or HTTP).
    Transparently forwards `initialize`, `tools/list`, `resources/*`, `notifications/*`, etc.,
    while intercepting `tools/call` against `MCPGuardRule` policies for allow / deny / human approval.
    """

    def __init__(
        self,
        upstream: MCPUpstreamConfig,
        approval_manager: ApprovalManager,
        storage: Optional[OmniPushStorage] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        upstream_caller: Optional[
            Callable[[Dict[str, Any]], Awaitable[Optional[Dict[str, Any]]]]
        ] = None,
    ) -> None:
        self.upstream = upstream
        self.approval_manager = approval_manager
        self.storage = storage
        self.http_client = http_client
        self.upstream_caller = upstream_caller

        self._stdio_proc: Optional[asyncio.subprocess.Process] = None
        self._stdio_lock = asyncio.Lock()
        self._stdio_stderr_task: Optional[asyncio.Task[Any]] = None

    def _audit_log(
        self,
        event_type: str,
        summary: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> None:
        if self.storage is None:
            return
        try:
            self.storage.add_agent_log(
                event_type=event_type,
                summary=summary,
                detail={
                    "upstream_id": self.upstream.id,
                    "upstream_name": self.upstream.name,
                    **(detail or {}),
                },
            )
        except Exception as exc:  # pragma: no cover
            logger.debug(f"MCPGuardProxy audit log skipped: {exc}")

    # ------------------------------------------------------------------
    # Upstream Transport Adapters (HTTP & Stdio)
    # ------------------------------------------------------------------
    async def _drain_stderr(self, proc: asyncio.subprocess.Process) -> None:
        if proc.stderr is None:
            return
        try:
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if text:
                    logger.debug(
                        f"[MCP Upstream:{self.upstream.name}] {text}"
                    )
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover
            pass

    async def _ensure_stdio_process(self) -> asyncio.subprocess.Process:
        if self._stdio_proc is not None and self._stdio_proc.returncode is None:
            return self._stdio_proc

        await self.close()

        cmd = str(self.upstream.command or "").strip()
        if not cmd:
            raise RuntimeError(
                f"MCP upstream '{self.upstream.name}' has empty stdio command."
            )

        resolved_exe = shutil.which(cmd) or cmd
        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        child_env["PYTHONUTF8"] = "1"
        for k, v in (self.upstream.env or {}).items():
            child_env[str(k)] = str(v)

        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if sys.platform == "win32"
            else 0
        )

        proc = await asyncio.create_subprocess_exec(
            resolved_exe,
            *[str(a) for a in (self.upstream.args or [])],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=child_env,
            creationflags=creationflags,
        )
        self._stdio_proc = proc
        self._stdio_stderr_task = asyncio.create_task(
            self._drain_stderr(proc),
            name=f"omnipush-mcp-upstream-stderr-{self.upstream.id}",
        )
        return proc

    async def _forward_stdio(
        self, req: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        is_notification = "id" not in req
        req_id = req.get("id")

        async with self._stdio_lock:
            proc = await self._ensure_stdio_process()
            assert proc.stdin is not None
            assert proc.stdout is not None

            wire = (
                json.dumps(req, ensure_ascii=False, separators=(",", ":")) + "\n"
            ).encode("utf-8")
            proc.stdin.write(wire)
            await proc.stdin.drain()

            if is_notification:
                return None

            timeout_sec = max(30.0, float(self.upstream.approval_timeout_seconds))
            deadline = asyncio.get_running_loop().time() + timeout_sec
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"Timed out waiting for stdio upstream '{self.upstream.name}' response."
                    )
                raw_line = await asyncio.wait_for(
                    proc.stdout.readline(), timeout=remaining
                )
                if not raw_line:
                    raise RuntimeError(
                        f"Upstream stdio MCP server '{self.upstream.name}' closed stdout unexpectedly."
                    )
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    logger.debug(
                        f"Ignoring non-JSON line from upstream '{self.upstream.name}': {text[:200]}"
                    )
                    continue
                if isinstance(parsed, dict):
                    # Skip unsolicited upstream notifications without id
                    if "id" not in parsed:
                        continue
                    if parsed.get("id") == req_id:
                        return parsed
                    # Return response if upstream returned matching single-turn frame
                    return parsed

    @staticmethod
    def _parse_http_jsonrpc_response(resp: httpx.Response) -> Optional[Dict[str, Any]]:
        content_type = resp.headers.get("content-type", "").lower()
        body_text = (resp.text or "").strip()
        if not body_text:
            return None

        if "text/event-stream" in content_type:
            last_obj: Optional[Dict[str, Any]] = None
            for line in body_text.splitlines():
                stripped = line.strip()
                if stripped.startswith("data:"):
                    data_str = stripped[5:].strip()
                    if not data_str:
                        continue
                    try:
                        parsed = json.loads(data_str)
                        if isinstance(parsed, dict):
                            last_obj = parsed
                    except json.JSONDecodeError:
                        continue
            return last_obj

        parsed_json = resp.json()
        return parsed_json if isinstance(parsed_json, dict) else None

    async def _forward_http(
        self, req: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        url = str(self.upstream.http_url or "").strip()
        if not url:
            raise RuntimeError(
                f"MCP upstream '{self.upstream.name}' has empty http_url."
            )

        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        for k, v in (self.upstream.http_headers or {}).items():
            headers[str(k)] = str(v)

        timeout_sec = max(30.0, float(self.upstream.approval_timeout_seconds))
        if self.http_client is not None:
            resp = await self.http_client.post(
                url, json=req, headers=headers, timeout=timeout_sec
            )
        else:
            async with httpx.AsyncClient(
                timeout=timeout_sec,
                verify=get_shared_ssl_context(),
            ) as client:
                resp = await client.post(url, json=req, headers=headers)

        if "id" not in req and (resp.status_code == 202 or not resp.content.strip()):
            return None

        if resp.status_code >= 400:
            try:
                err_parsed = resp.json()
                if isinstance(err_parsed, dict) and "jsonrpc" in err_parsed:
                    return err_parsed
            except Exception:
                pass
            if "id" not in req:
                return None
            return _build_jsonrpc_error(
                req.get("id"),
                JSONRPC_INTERNAL_ERROR,
                f"Upstream MCP HTTP {resp.status_code}: {(resp.text or '')[:300]}",
            )

        return self._parse_http_jsonrpc_response(resp)

    async def _forward_to_upstream(
        self, req: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        if self.upstream_caller is not None:
            return await self.upstream_caller(req)
        if self.upstream.transport == "http":
            return await self._forward_http(req)
        if self.upstream.transport == "stdio":
            return await self._forward_stdio(req)
        raise ValueError(
            f"Unsupported MCP upstream transport: '{self.upstream.transport}'"
        )

    async def close(self) -> None:
        """Cleanly terminate any spawned stdio upstream child process."""
        if self._stdio_stderr_task is not None:
            self._stdio_stderr_task.cancel()
            try:
                await self._stdio_stderr_task
            except (asyncio.CancelledError, Exception):
                pass
            self._stdio_stderr_task = None

        proc = self._stdio_proc
        self._stdio_proc = None
        if proc is not None:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            if proc.returncode is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 Guard Interception Pipeline
    # ------------------------------------------------------------------
    async def handle_jsonrpc(
        self,
        payload: Any,
        *,
        base_url: str = DEFAULT_GATEWAY_URL,
    ) -> Any:
        """
        Process a single JSON-RPC request dict or a batch array through the security guard.
        Returns `None` for notifications with no response, a dict for single calls, or a list for batches.
        """
        if isinstance(payload, list):
            if not payload:
                return _build_jsonrpc_error(
                    None, JSONRPC_INVALID_REQUEST, "Empty JSON-RPC batch array."
                )
            results = await asyncio.gather(
                *(
                    self._handle_single_request(item, base_url=base_url)
                    for item in payload
                )
            )
            non_empty = [r for r in results if r is not None]
            return non_empty if non_empty else None

        if isinstance(payload, dict):
            return await self._handle_single_request(payload, base_url=base_url)

        return _build_jsonrpc_error(
            None,
            JSONRPC_INVALID_REQUEST,
            "JSON-RPC payload must be an object or array.",
        )

    async def _request_human_approval(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        base_url: str,
    ) -> Any:
        pretty_args = json.dumps(arguments, ensure_ascii=False, indent=2)
        create_kwargs: Dict[str, Any] = {
            "title": f"🛡️ AI 请求执行高危工具 `{tool_name}`",
            "description": (
                f"上游 MCP: **{self.upstream.name}**\n\n"
                f"```json\n{pretty_args}\n```"
            ),
            "options": ["approve", "reject"],
            "requester": f"mcp_guard:{self.upstream.name}",
            "expires_in_seconds": self.upstream.approval_timeout_seconds,
            "profile": self.upstream.approval_profile,
            "base_url": base_url,
            "wait": True,
            "wait_timeout": float(self.upstream.approval_timeout_seconds),
            "metadata": {
                "mcp_upstream_id": self.upstream.id,
                "tool_name": tool_name,
            },
        }
        try:
            sig = inspect.signature(self.approval_manager.create_approval)
            accepts_metadata = "metadata" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in sig.parameters.values()
            )
        except (TypeError, ValueError):
            accepts_metadata = True
        if not accepts_metadata:
            create_kwargs.pop("metadata", None)

        record, _approval_url, _push_report = (
            await self.approval_manager.create_approval(**create_kwargs)
        )
        return record

    async def _handle_single_request(
        self,
        req: Any,
        *,
        base_url: str,
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(req, dict):
            return _build_jsonrpc_error(
                None, JSONRPC_INVALID_REQUEST, "Invalid JSON-RPC request item."
            )

        req_id = req.get("id")
        is_notification = "id" not in req
        method = str(req.get("method") or "").strip()

        if method == "tools/call":
            params = req.get("params") if isinstance(req.get("params"), dict) else {}
            tool_name = str(params.get("name") or "").strip()
            raw_args = params.get("arguments")
            arguments: Dict[str, Any] = (
                raw_args
                if isinstance(raw_args, dict)
                else ({} if raw_args is None else {"_value": raw_args})
            )

            effective_rules = (
                self.upstream.rules
                if self.upstream.rules
                else DEFAULT_HIGH_RISK_RULES
            )
            action, matched = evaluate_guard_rules(
                tool_name, arguments, effective_rules
            )

            if action == "deny":
                rule_name = matched.name if matched is not None else "SecurityPolicy"
                self._audit_log(
                    "mcp_guard.denied",
                    f"Blocked MCP tool '{tool_name}' on upstream '{self.upstream.name}' (rule: {rule_name})",
                    {"tool_name": tool_name, "rule_name": rule_name},
                )
                if is_notification:
                    return None
                return _build_tool_error_result(
                    req_id,
                    f"操作被安全策略拦截 (Rule: {rule_name})：禁止调用工具 `{tool_name}`。",
                )

            if action == "require_approval":
                rule_name = matched.name if matched is not None else "SecurityPolicy"
                self._audit_log(
                    "mcp_guard.approval_requested",
                    f"Intercepted high-risk MCP tool '{tool_name}' for human approval (rule: {rule_name})",
                    {"tool_name": tool_name, "rule_name": rule_name},
                )
                record = await self._request_human_approval(
                    tool_name=tool_name,
                    arguments=arguments,
                    base_url=base_url,
                )

                if record.status == "approved":
                    self._audit_log(
                        "mcp_guard.approved",
                        f"Human approved MCP tool '{tool_name}' (approval_id={record.id})",
                        {
                            "tool_name": tool_name,
                            "approval_id": record.id,
                            "comment": record.comment,
                        },
                    )
                    try:
                        return await self._forward_to_upstream(req)
                    except Exception as exc:
                        if is_notification:
                            return None
                        return _build_jsonrpc_error(
                            req_id,
                            JSONRPC_INTERNAL_ERROR,
                            f"Upstream MCP error after approval: {type(exc).__name__}: {exc}",
                        )

                if record.status == "rejected":
                    self._audit_log(
                        "mcp_guard.rejected",
                        f"Human rejected MCP tool '{tool_name}' (approval_id={record.id})",
                        {
                            "tool_name": tool_name,
                            "approval_id": record.id,
                            "comment": record.comment,
                        },
                    )
                    if is_notification:
                        return None
                    return _build_tool_error_result(
                        req_id,
                        f"操作已被人类管理员远程拒绝。管理员批示：{record.comment or '无附加批示'}",
                    )

                self._audit_log(
                    "mcp_guard.timeout",
                    f"Approval timed out for MCP tool '{tool_name}' (approval_id={record.id})",
                    {
                        "tool_name": tool_name,
                        "approval_id": record.id,
                        "status": record.status,
                    },
                )
                if is_notification:
                    return None
                return _build_tool_error_result(
                    req_id,
                    "操作审批超时未获批准，已自动拦截。",
                )

            # action == "allow"
            self._audit_log(
                "mcp_guard.allowed",
                f"Allowed MCP tool '{tool_name}' on upstream '{self.upstream.name}'",
                {
                    "tool_name": tool_name,
                    "rule_name": matched.name if matched is not None else None,
                },
            )

        # Forward allowed tools/call and all other MCP methods transparently
        try:
            return await self._forward_to_upstream(req)
        except Exception as exc:
            if is_notification:
                return None
            return _build_jsonrpc_error(
                req_id,
                JSONRPC_INTERNAL_ERROR,
                f"Upstream MCP error: {type(exc).__name__}: {exc}",
            )


class MCPGuardManager:
    """
    Manages configured `MCPUpstreamConfig` records and caches live `MCPGuardProxy` instances
    for HTTP gateway routing (`POST /mcp/proxy/{upstream_id}`) with clean subprocess shutdown.
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        approval_manager: ApprovalManager,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.storage = storage
        self.approval_manager = approval_manager
        self.http_client = http_client
        self._proxies: Dict[str, MCPGuardProxy] = {}
        self._retired_proxies: List[MCPGuardProxy] = []

    def save_upstream(
        self, upstream: Union[MCPUpstreamConfig, Dict[str, Any]]
    ) -> MCPUpstreamConfig:
        item = (
            upstream
            if isinstance(upstream, MCPUpstreamConfig)
            else MCPUpstreamConfig.model_validate(upstream)
        )
        saved = self.storage.save_mcp_upstream(item)
        old_proxy = self._proxies.pop(saved.id, None)
        if old_proxy is not None:
            self._retired_proxies.append(old_proxy)
        return saved

    def get_upstream(self, upstream_id: str) -> Optional[MCPUpstreamConfig]:
        return self.storage.get_mcp_upstream(upstream_id)

    def list_upstreams(self, enabled_only: bool = False) -> List[MCPUpstreamConfig]:
        return self.storage.list_mcp_upstreams(enabled_only=enabled_only)

    def delete_upstream(self, upstream_id: str) -> bool:
        old_proxy = self._proxies.pop(upstream_id, None)
        if old_proxy is not None:
            self._retired_proxies.append(old_proxy)
        return self.storage.delete_mcp_upstream(upstream_id)

    def get_proxy(self, upstream_id: str) -> Optional[MCPGuardProxy]:
        upstream = self.storage.get_mcp_upstream(upstream_id)
        if upstream is None:
            old_proxy = self._proxies.pop(upstream_id, None)
            if old_proxy is not None:
                self._retired_proxies.append(old_proxy)
            return None

        cached = self._proxies.get(upstream_id)
        if cached is not None:
            if cached.upstream.updated_at == upstream.updated_at:
                return cached
            self._retired_proxies.append(cached)

        proxy = MCPGuardProxy(
            upstream=upstream,
            approval_manager=self.approval_manager,
            storage=self.storage,
            http_client=self.http_client,
        )
        self._proxies[upstream_id] = proxy
        return proxy

    async def shutdown(self) -> None:
        """Close all active and retired `MCPGuardProxy` instances and terminate stdio children."""
        all_proxies = list(self._proxies.values()) + list(self._retired_proxies)
        self._proxies.clear()
        self._retired_proxies.clear()
        if all_proxies:
            await asyncio.gather(
                *(p.close() for p in all_proxies),
                return_exceptions=True,
            )


async def run_stdio_mcp_proxy(
    upstream_id: Optional[str] = None,
    command_tokens: Optional[List[str]] = None,
    db_path: Optional[Union[str, Path]] = None,
    timeout_seconds: int = 300,
    profile: Optional[str] = None,
    stdin: Optional[IO[Any]] = None,
    stdout: Optional[IO[Any]] = None,
    start_ephemeral_http: bool = True,
) -> None:
    """
    Run `MCPGuardProxy` over newline-delimited JSON-RPC 2.0 `stdio` until `stdin` closes.
    Redirects all logging strictly to `sys.stderr` to protect the stdout JSON-RPC channel.
    """
    log_level = os.environ.get("OMNIPUSH_LOG_LEVEL", "WARNING")
    configure_stderr_only_logging(level=log_level)

    real_stdout = stdout if stdout is not None else sys.stdout
    real_stdin = stdin if stdin is not None else sys.stdin

    original_sys_stdout = sys.stdout
    if stdout is None:
        sys.stdout = sys.stderr

    from omnipush.engine import OmniPushEngine

    resolved_db = (
        db_path
        if db_path is not None
        else os.environ.get("OMNIPUSH_DB_PATH") or OmniPushStorage.DEFAULT_DB_PATH
    )
    storage = OmniPushStorage(resolved_db)
    engine = OmniPushEngine(storage=storage)
    approval_manager = ApprovalManager(storage=storage, engine=engine)
    ephemeral_http: Optional[_EphemeralApprovalHTTPServer] = None
    proxy: Optional[MCPGuardProxy] = None

    try:
        if upstream_id:
            upstream = storage.get_mcp_upstream(upstream_id)
            if upstream is None:
                raise KeyError(
                    f"MCP guard upstream '{upstream_id}' not found in database '{resolved_db}'."
                )
        elif command_tokens:
            clean_cmd = [str(t) for t in command_tokens if str(t) != ""]
            if clean_cmd and clean_cmd[0] == "--":
                clean_cmd = clean_cmd[1:]
            if not clean_cmd:
                raise ValueError(
                    "Upstream command after `--` must not be empty."
                )
            upstream = MCPUpstreamConfig(
                id="mcp_stdio_adhoc",
                name=f"stdio:{Path(clean_cmd[0]).name}",
                enabled=True,
                transport="stdio",
                command=clean_cmd[0],
                args=clean_cmd[1:],
                rules=list(DEFAULT_HIGH_RISK_RULES),
                approval_timeout_seconds=max(10, int(timeout_seconds)),
                approval_profile=profile,
            )
        else:
            raise ValueError(
                "Either `--upstream <upstream_id>` or `-- <command> <args...>` must be provided."
            )

        effective_base_url = (
            os.environ.get("OMNIPUSH_SERVER_URL", "").strip()
            or DEFAULT_GATEWAY_URL
        ).rstrip("/")
        if start_ephemeral_http and not storage.get_setting("public_base_url", None):
            try:
                ephemeral_http = await _EphemeralApprovalHTTPServer(
                    approval_manager
                ).start()
                effective_base_url = ephemeral_http.base_url
            except OSError:
                ephemeral_http = None

        proxy = MCPGuardProxy(
            upstream=upstream,
            approval_manager=approval_manager,
            storage=storage,
        )

        write_lock = asyncio.Lock()
        active_tasks: Set[asyncio.Task[Any]] = set()

        async def _write_json_line(payload: Any) -> None:
            line_str = (
                json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                + "\n"
            )
            async with write_lock:
                buf = getattr(real_stdout, "buffer", None)
                if buf is not None:
                    buf.write(line_str.encode("utf-8"))
                    buf.flush()
                else:
                    real_stdout.write(line_str)
                    real_stdout.flush()

        async def _handle_line(raw_line: str) -> None:
            stripped = raw_line.strip()
            if not stripped:
                return
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError as exc:
                await _write_json_line(
                    _build_jsonrpc_error(
                        None, JSONRPC_PARSE_ERROR, f"Parse error: {exc}"
                    )
                )
                return

            assert proxy is not None
            response = await proxy.handle_jsonrpc(
                parsed, base_url=effective_base_url
            )
            if response is not None:
                await _write_json_line(response)

        loop = asyncio.get_running_loop()
        line_queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        in_buf = getattr(real_stdin, "buffer", None)

        def _stdin_reader() -> None:
            try:
                while True:
                    if in_buf is not None:
                        raw_bytes = in_buf.readline()
                        if not raw_bytes:
                            break
                        text = raw_bytes.decode("utf-8", errors="replace")
                    else:
                        text = real_stdin.readline()
                        if not text:
                            break
                    try:
                        loop.call_soon_threadsafe(line_queue.put_nowait, text)
                    except RuntimeError:
                        return
            except Exception as exc:  # pragma: no cover
                logger.debug(f"MCP guard proxy stdin reader stopped: {exc}")
            finally:
                try:
                    loop.call_soon_threadsafe(line_queue.put_nowait, None)
                except RuntimeError:
                    pass

        reader_thread = threading.Thread(
            target=_stdin_reader,
            name="omnipush-mcp-proxy-stdin",
            daemon=True,
        )
        reader_thread.start()

        try:
            while True:
                line = await line_queue.get()
                if line is None:
                    break
                task = asyncio.create_task(_handle_line(line))
                active_tasks.add(task)
                task.add_done_callback(active_tasks.discard)
        finally:
            if active_tasks:
                await asyncio.gather(*list(active_tasks), return_exceptions=True)

    finally:
        if proxy is not None:
            await proxy.close()
        if ephemeral_http is not None:
            await ephemeral_http.close()
        approval_manager.shutdown()
        storage.close()
        if stdout is None:
            sys.stdout = original_sys_stdout
