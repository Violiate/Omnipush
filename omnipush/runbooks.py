from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Set, Union

import httpx
from pydantic import BaseModel, ConfigDict, Field

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.runbooks")

from omnipush.channels.base import get_shared_ssl_context
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    MessageFormat,
    MessageLevel,
    PushMessage,
    RunbookItem,
    utc_now_iso,
)
from omnipush.storage import OmniPushStorage

MAX_OUTPUT_TAIL_CHARS = 4000


def _truncate_tail(text: str, max_chars: int = MAX_OUTPUT_TAIL_CHARS) -> str:
    """Keep the trailing `max_chars` characters cleanly."""
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    return text[-max_chars:]


class RunbookExecutionResult(BaseModel):
    """Structured outcome of executing a whitelisted remediation Runbook."""

    model_config = ConfigDict(extra="ignore")

    runbook_id: str
    runbook_name: str
    success: bool
    action_type: str
    exit_code: Optional[int] = None
    http_status: Optional[int] = None
    stdout_tail: str = ""
    stderr_tail: str = ""
    verify_status_code: Optional[int] = None
    verify_ok: Optional[bool] = None
    error: Optional[str] = None
    duration_ms: float = 0.0
    executed_at: str = Field(default_factory=utc_now_iso)


class RunbookExecutor:
    """
    Safe whitelisted auto-remediation executor for OmniPush Stage 10.1.

    Security Iron Law:
    - Never invokes `shell=True` or executes arbitrary model-constructed shell strings.
    - Only executes administrator-whitelisted `RunbookItem` entries stored in SQLite via
      either `asyncio.create_subprocess_exec(*exec_argv)` or pure `httpx` HTTP requests.
    - Listens for `approval.decided` events (`decision == "approve_runbook"`) to complete
      the AI diagnosis -> human approval -> remediation -> health check -> push report loop.
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: Optional[OmniPushEngine] = None,
        approval_manager: Optional[Any] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        attach_to_engine: bool = True,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.approval_manager = approval_manager
        self.http_client = http_client
        self._background_tasks: Set[asyncio.Task[Any]] = set()
        self._attached = False

        if attach_to_engine and self.engine is not None:
            self.attach(self.engine)

    @property
    def pending_tasks_count(self) -> int:
        return len(self._background_tasks)

    def attach(self, engine: OmniPushEngine) -> None:
        self.engine = engine
        engine.subscribe(self._on_engine_event)
        self._attached = True

    def detach(self) -> None:
        if self.engine is not None and self._attached:
            self.engine.unsubscribe(self._on_engine_event)
            self._attached = False

    # ------------------------------------------------------------------
    # CRUD Wrappers
    # ------------------------------------------------------------------
    def save_runbook(self, runbook: Union[RunbookItem, Dict[str, Any]]) -> RunbookItem:
        item = (
            runbook
            if isinstance(runbook, RunbookItem)
            else RunbookItem.model_validate(runbook)
        )
        return self.storage.save_runbook(item)

    def get_runbook(self, runbook_id: str) -> Optional[RunbookItem]:
        return self.storage.get_runbook(runbook_id)

    def list_runbooks(self, enabled_only: bool = False) -> List[RunbookItem]:
        return self.storage.list_runbooks(enabled_only=enabled_only)

    def delete_runbook(self, runbook_id: str) -> bool:
        return self.storage.delete_runbook(runbook_id)

    # ------------------------------------------------------------------
    # Safe Whitelisted Execution
    # ------------------------------------------------------------------
    async def _run_exec_argv(
        self, runbook: RunbookItem
    ) -> tuple[bool, Optional[int], str, str, Optional[str]]:
        clean_argv = [str(arg) for arg in (runbook.exec_argv or []) if str(arg) != ""]
        if not clean_argv or not clean_argv[0].strip():
            raise ValueError(
                f"Runbook '{runbook.id}' has empty exec_argv; execution rejected."
            )

        resolved_exe = shutil.which(clean_argv[0]) or clean_argv[0]
        final_argv = [resolved_exe, *clean_argv[1:]]
        cwd = (runbook.working_dir or "").strip() or None
        timeout_sec = max(1.0, float(runbook.timeout_seconds))

        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        child_env["PYTHONUTF8"] = "1"
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if sys.platform == "win32"
            else 0
        )

        proc: Optional[asyncio.subprocess.Process] = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *final_argv,
                cwd=cwd,
                env=child_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
            )
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=timeout_sec,
            )
            stdout_tail = _truncate_tail(
                stdout_bytes.decode("utf-8", errors="replace").strip()
            )
            stderr_tail = _truncate_tail(
                stderr_bytes.decode("utf-8", errors="replace").strip()
            )
            exit_code = proc.returncode
            success = exit_code == 0
            error: Optional[str] = None
            if not success:
                detail_msg = stderr_tail or stdout_tail
                error = (
                    f"Process exited with code {exit_code}: {detail_msg[-500:]}"
                    if detail_msg
                    else f"Process exited with code {exit_code}"
                )
            return success, exit_code, stdout_tail, stderr_tail, error

        except asyncio.TimeoutError:
            if proc is not None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await proc.communicate()
                except Exception:
                    try:
                        await proc.wait()
                    except Exception:
                        pass
            exit_code = proc.returncode if proc is not None else None
            return (
                False,
                exit_code,
                "",
                "",
                f"Runbook timed out after {timeout_sec}s (process killed).",
            )
        except Exception as exc:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            return False, None, "", "", f"{type(exc).__name__}: {exc}"

    async def _run_http_request(
        self, runbook: RunbookItem
    ) -> tuple[bool, Optional[int], str, str, Optional[str]]:
        cfg = dict(runbook.http_config or {})
        url = str(cfg.get("url") or "").strip()
        if not url:
            raise ValueError(
                f"Runbook '{runbook.id}' has empty http_config.url; execution rejected."
            )

        method = str(cfg.get("method") or "POST").strip().upper()
        headers = {
            str(k): str(v) for k, v in (cfg.get("headers") or {}).items()
        }
        timeout_sec = max(1.0, float(runbook.timeout_seconds))

        req_kwargs: Dict[str, Any] = {"headers": headers}
        if cfg.get("json") is not None:
            req_kwargs["json"] = cfg["json"]
        elif cfg.get("body") is not None:
            raw_body = cfg["body"]
            if isinstance(raw_body, (dict, list)):
                req_kwargs["json"] = raw_body
            else:
                req_kwargs["content"] = str(raw_body).encode("utf-8")

        try:
            if self.http_client is not None:
                resp = await asyncio.wait_for(
                    self.http_client.request(method, url, **req_kwargs),
                    timeout=timeout_sec,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=timeout_sec,
                    verify=get_shared_ssl_context(),
                ) as client:
                    resp = await asyncio.wait_for(
                        client.request(method, url, **req_kwargs),
                        timeout=timeout_sec,
                    )

            http_status = int(resp.status_code)
            stdout_tail = _truncate_tail((resp.text or "").strip())
            success = 200 <= http_status < 400
            error = (
                None
                if success
                else f"HTTP {http_status}: {stdout_tail[-500:]}"
            )
            return success, http_status, stdout_tail, "", error

        except asyncio.TimeoutError:
            return (
                False,
                None,
                "",
                "",
                f"HTTP runbook timed out after {timeout_sec}s.",
            )
        except Exception as exc:
            return False, None, "", "", f"{type(exc).__name__}: {exc}"

    async def _run_verify_url(
        self, runbook: RunbookItem
    ) -> tuple[Optional[int], Optional[bool], Optional[str]]:
        verify_url = (runbook.verify_url or "").strip()
        if not verify_url:
            return None, None, None

        delay = max(0, int(runbook.verify_delay_seconds or 0))
        if delay > 0:
            await asyncio.sleep(delay)

        timeout_sec = min(30.0, max(3.0, float(runbook.timeout_seconds)))
        try:
            if self.http_client is not None:
                resp = await asyncio.wait_for(
                    self.http_client.get(verify_url), timeout=timeout_sec
                )
            else:
                async with httpx.AsyncClient(
                    timeout=timeout_sec,
                    verify=get_shared_ssl_context(),
                ) as client:
                    resp = await asyncio.wait_for(
                        client.get(verify_url), timeout=timeout_sec
                    )
            code = int(resp.status_code)
            ok = 200 <= code < 400
            return code, ok, None
        except Exception as exc:
            return None, False, f"Health verify failed: {type(exc).__name__}: {exc}"

    def _build_report_markdown(
        self,
        runbook: RunbookItem,
        result: RunbookExecutionResult,
        triggered_by: str,
    ) -> str:
        status_badge = "✅ 成功" if result.success else "❌ 失败"
        lines: List[str] = [
            f"- **动作名称**: {runbook.name} (`{runbook.id}`)",
            f"- **执行类型**: `{result.action_type}`",
            f"- **触发来源**: `{triggered_by}`",
            f"- **执行状态**: {status_badge}",
            f"- **耗时**: `{result.duration_ms} ms`",
        ]
        if result.exit_code is not None:
            lines.append(f"- **退出码 (Exit Code)**: `{result.exit_code}`")
        if result.http_status is not None:
            lines.append(f"- **HTTP 状态码**: `{result.http_status}`")
        if runbook.verify_url:
            v_state = (
                f"✅ 通过 (HTTP {result.verify_status_code})"
                if result.verify_ok
                else f"❌ 异常 (HTTP {result.verify_status_code if result.verify_status_code is not None else 'N/A'})"
            )
            lines.append(f"- **健康复测 ({runbook.verify_url})**: {v_state}")
        if result.error:
            lines.append(f"- **错误信息**: `{result.error}`")
        if result.stdout_tail:
            lines.extend(
                [
                    "",
                    "### 标准输出摘要 (stdout)",
                    "```text",
                    result.stdout_tail,
                    "```",
                ]
            )
        if result.stderr_tail:
            lines.extend(
                [
                    "",
                    "### 错误输出摘要 (stderr)",
                    "```text",
                    result.stderr_tail,
                    "```",
                ]
            )
        return "\n".join(lines)

    async def execute(
        self,
        runbook_id: str,
        *,
        triggered_by: str = "manual",
        origin_message_id: Optional[str] = None,
        push_report: bool = True,
        allow_disabled: bool = False,
    ) -> RunbookExecutionResult:
        """
        Execute a whitelisted `RunbookItem` safely by ID, optionally verify `verify_url`,
        record an audit entry in `agent_logs`, and dispatch a follow-up report notification.
        """
        runbook = self.storage.get_runbook(runbook_id)
        if runbook is None:
            raise KeyError(f"Runbook '{runbook_id}' not found.")
        if not runbook.enabled and not allow_disabled:
            raise PermissionError("Runbook is disabled.")

        start = time.perf_counter()
        exit_code: Optional[int] = None
        http_status: Optional[int] = None
        stdout_tail = ""
        stderr_tail = ""
        error: Optional[str] = None

        if runbook.action_type == "exec_argv":
            success, exit_code, stdout_tail, stderr_tail, error = (
                await self._run_exec_argv(runbook)
            )
        elif runbook.action_type == "http_request":
            success, http_status, stdout_tail, stderr_tail, error = (
                await self._run_http_request(runbook)
            )
        else:
            raise ValueError(
                f"Unsupported runbook action_type: '{runbook.action_type}'"
            )

        verify_status_code: Optional[int] = None
        verify_ok: Optional[bool] = None
        if (runbook.verify_url or "").strip():
            verify_status_code, verify_ok, verify_err = await self._run_verify_url(
                runbook
            )
            if verify_err and not error:
                error = verify_err

        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        result = RunbookExecutionResult(
            runbook_id=runbook.id,
            runbook_name=runbook.name,
            success=success,
            action_type=runbook.action_type,
            exit_code=exit_code,
            http_status=http_status,
            stdout_tail=stdout_tail,
            stderr_tail=stderr_tail,
            verify_status_code=verify_status_code,
            verify_ok=verify_ok,
            error=error,
            duration_ms=duration_ms,
        )

        detail_payload = result.model_dump(mode="json")
        detail_payload["triggered_by"] = triggered_by
        self.storage.add_agent_log(
            event_type="runbook.executed",
            summary=(
                f"Runbook '{runbook.name}' ({runbook.id}) "
                f"{'succeeded' if result.success else 'failed'} in {duration_ms} ms "
                f"(triggered_by={triggered_by})"
            ),
            message_id=origin_message_id,
            detail=detail_payload,
        )

        if self.engine is not None:
            await self.engine._emit_event(
                "runbook.executed",
                {
                    "runbook_id": runbook.id,
                    "runbook_name": runbook.name,
                    "triggered_by": triggered_by,
                    "origin_message_id": origin_message_id,
                    "result": result,
                },
            )

        if push_report and self.engine is not None:
            report_level = (
                MessageLevel.SUCCESS
                if result.success and (result.verify_ok is not False)
                else MessageLevel.ERROR
            )
            report_msg = PushMessage(
                title=f"🛠️ 自愈动作执行结果报告：{runbook.name}",
                content=self._build_report_markdown(runbook, result, triggered_by),
                format=MessageFormat.MARKDOWN,
                level=report_level,
                tags=["runbook", "auto-remediation"],
                analyze=False,
                source="runbook_report",
                extra={
                    "skip_agent": True,
                    "bypass_dedup": True,
                    "respect_dnd": False,
                    "runbook_id": runbook.id,
                    "origin_message_id": origin_message_id,
                },
            )
            try:
                await self.engine.dispatch(report_msg)
            except Exception as exc:  # pragma: no cover
                logger.warning(
                    f"Failed to push runbook execution report for '{runbook.id}': {exc}"
                )

        return result

    # ------------------------------------------------------------------
    # Approval Event Auto-Remediation Loop
    # ------------------------------------------------------------------
    def _on_engine_event(self, event: Dict[str, Any]) -> None:
        if event.get("event") != "approval.decided":
            return

        approval = event.get("approval")
        if approval is None:
            return

        if isinstance(approval, dict):
            decision = approval.get("decision")
            metadata = approval.get("metadata")
            approval_id = str(approval.get("id") or "")
        else:
            decision = getattr(approval, "decision", None)
            metadata = getattr(approval, "metadata", None)
            approval_id = str(getattr(approval, "id", "") or "")

        if decision != "approve_runbook":
            return
        if not isinstance(metadata, dict):
            return
        runbook_id = str(metadata.get("runbook_id") or "").strip()
        if not runbook_id:
            return

        origin_message_id = metadata.get("origin_message_id")
        if origin_message_id is not None:
            origin_message_id = str(origin_message_id)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover
            return

        task = loop.create_task(
            self._safe_execute_from_approval(
                runbook_id=runbook_id,
                triggered_by=f"approval:{approval_id}",
                origin_message_id=origin_message_id,
            ),
            name=f"omnipush-runbook-{runbook_id}",
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _safe_execute_from_approval(
        self,
        runbook_id: str,
        triggered_by: str,
        origin_message_id: Optional[str] = None,
    ) -> None:
        try:
            await self.execute(
                runbook_id,
                triggered_by=triggered_by,
                origin_message_id=origin_message_id,
                push_report=True,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                f"Auto-remediation runbook '{runbook_id}' triggered by {triggered_by} failed: {exc}"
            )
            self.storage.add_agent_log(
                event_type="runbook.failed",
                summary=f"Failed to trigger runbook '{runbook_id}' from {triggered_by}: {exc}",
                message_id=origin_message_id,
                detail={
                    "runbook_id": runbook_id,
                    "triggered_by": triggered_by,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )

    async def wait_pending(self, timeout: Optional[float] = 10.0) -> None:
        """Wait for all active background runbook execution tasks to complete."""
        while self._background_tasks:
            snapshot = list(self._background_tasks)
            _, pending = await asyncio.wait(snapshot, timeout=timeout)
            if pending and timeout is not None:
                break

    async def shutdown(
        self, cancel_running: bool = False, timeout: float = 3.0
    ) -> None:
        """Detach event listener and cleanly drain or cancel running runbook tasks."""
        self.detach()
        if not self._background_tasks:
            return

        snapshot = list(self._background_tasks)
        if not cancel_running:
            _, pending = await asyncio.wait(snapshot, timeout=max(0.05, timeout))
        else:
            pending = set(snapshot)

        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._background_tasks.clear()
