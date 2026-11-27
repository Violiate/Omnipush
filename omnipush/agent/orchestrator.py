from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any, Dict, Optional, Set, Tuple, Union

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.agent.orchestrator")

from omnipush.agent.analyzers import (
    AgentAnalysisResult,
    AgentConfig,
    CLIAgentAnalyzer,
    LLMApiAnalyzer,
    load_agent_config,
    mask_agent_config,
    resolve_effective_engine,
    save_agent_config,
)
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
)
from omnipush.storage import OmniPushStorage

INTERNAL_EXEMPT_SOURCES: frozenset[str] = frozenset(
    {
        "approval",
        "dnd_flush",
        "channel_test",
        "channel_test_draft",
        "runbook_report",
    }
)


def is_strict_agent_loop_message(msg: PushMessage) -> bool:
    """Return True if `msg` is an AI follow-up or explicitly carries `skip_agent=True`."""
    return msg.source == "agent_followup" or bool(msg.extra.get("skip_agent"))


class AgentOrchestrator:
    """
    Coordinates automatic (`async_followup` / `inline_enrich`) and on-demand AI Agent diagnostics
    on top of `OmniPushEngine` and `OmniPushStorage`.
    """

    def __init__(
        self,
        storage: Optional[OmniPushStorage] = None,
        engine: Optional[OmniPushEngine] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        attach_to_engine: bool = True,
        approval_manager: Optional[Any] = None,
        runbook_executor: Optional[Any] = None,
    ) -> None:
        self.engine = engine
        self.storage = storage if storage is not None else (engine.storage if engine else None)
        self.http_client = http_client
        self.approval_manager = approval_manager
        self.runbook_executor = runbook_executor
        self._background_tasks: Set[asyncio.Task[Any]] = set()
        self._attached = False

        if attach_to_engine and self.engine is not None:
            self.attach(self.engine)

    @property
    def pending_tasks_count(self) -> int:
        return len(self._background_tasks)

    def attach(self, engine: OmniPushEngine) -> None:
        self.engine = engine
        if self.storage is None:
            self.storage = engine.storage
        engine.add_pre_dispatch_hook(self._pre_dispatch_hook)
        engine.subscribe(self._on_engine_event)
        self._attached = True

    def detach(self) -> None:
        if self.engine is not None and self._attached:
            self.engine.remove_pre_dispatch_hook(self._pre_dispatch_hook)
            self.engine.unsubscribe(self._on_engine_event)
            self._attached = False

    def get_config(self) -> AgentConfig:
        return load_agent_config(self.storage)

    def update_config(
        self, updates: Union[AgentConfig, Dict[str, Any]]
    ) -> AgentConfig:
        if self.storage is None:
            raise RuntimeError("Cannot persist AgentConfig when storage is None.")
        return save_agent_config(self.storage, updates)

    def get_masked_config(self, reveal_secrets: bool = False) -> Dict[str, Any]:
        return mask_agent_config(self.get_config(), reveal_secrets=reveal_secrets)

    def should_auto_trigger(
        self,
        msg: PushMessage,
        trigger_agent_flag: bool,
        config: Optional[AgentConfig] = None,
    ) -> bool:
        if is_strict_agent_loop_message(msg):
            return False
        if msg.source in INTERNAL_EXEMPT_SOURCES and not msg.analyze:
            return False

        cfg = config or self.get_config()
        effective_engine = resolve_effective_engine(
            cfg, has_injected_http_client=(self.http_client is not None)
        )
        if effective_engine is None:
            return False

        # Explicit per-message `analyze=True` works on-demand even when global `agent_enabled=False`
        if msg.analyze:
            return True

        return bool(cfg.agent_enabled and trigger_agent_flag)

    async def _pre_dispatch_hook(
        self,
        msg: PushMessage,
        active_profile: Optional[RoutingProfile],
        should_trigger_agent: bool,
    ) -> Optional[Tuple[PushMessage, str]]:
        """
        Pre-delivery hook for `agent_dispatch_strategy == 'inline_enrich'`.
        Never raises: any timeout or error falls through cleanly so original notification delivery proceeds.
        """
        cfg = self.get_config()
        if cfg.agent_dispatch_strategy != "inline_enrich":
            return None
        if not self.should_auto_trigger(msg, should_trigger_agent, config=cfg):
            return None

        try:
            result = await self.analyze_message(
                msg,
                push_followup=False,
                persist_to_history=False,
                config=cfg,
            )
            if result.success and result.analysis:
                enriched_body = (
                    f"{msg.content}\n\n---\n### 🤖 AI 智能诊断摘要\n{result.analysis}"
                )
                enriched_msg = msg.model_copy(update={"content": enriched_body})
                return enriched_msg, result.analysis
        except Exception as exc:  # pragma: no cover
            logger.warning(f"inline_enrich hook unexpected error (ignored): {exc}")
        return None

    def _on_engine_event(self, event: Dict[str, Any]) -> None:
        if event.get("event") != "message.dispatched":
            return

        msg = event.get("message")
        report = event.get("report")
        trigger_flag = bool(event.get("trigger_agent"))

        if not isinstance(msg, PushMessage):
            return
        if is_strict_agent_loop_message(msg):
            return
        if isinstance(report, PushDispatchReport) and report.agent_analysis:
            # Already enriched inline prior to delivery
            return

        cfg = self.get_config()
        if cfg.agent_dispatch_strategy != "async_followup":
            return
        if not self.should_auto_trigger(msg, trigger_flag, config=cfg):
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover
            return

        task = loop.create_task(
            self._safe_background_analyze(msg, cfg),
            name=f"omnipush-agent-{msg.id}",
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _safe_background_analyze(
        self, msg: PushMessage, cfg: AgentConfig
    ) -> None:
        try:
            await self.analyze_message(
                msg,
                push_followup=cfg.agent_push_followup,
                persist_to_history=True,
                config=cfg,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover
            logger.warning(f"Background AI Agent diagnosis failed for '{msg.id}': {exc}")

    async def analyze_message(
        self,
        msg: PushMessage,
        push_followup: Optional[bool] = None,
        persist_to_history: bool = True,
        config: Optional[AgentConfig] = None,
    ) -> AgentAnalysisResult:
        """
        Execute AI diagnosis on `msg` using the configured engine (`llm_api` or `cli`),
        persist conclusions & tool logs, emit SSE events, and optionally push a follow-up report.
        """
        cfg = config or self.get_config()
        engine_type = resolve_effective_engine(
            cfg, has_injected_http_client=(self.http_client is not None)
        )

        if engine_type is None:
            err_text = (
                "AI Agent 未配置可用引擎凭据（请配置 agent_api_key / 本地 Ollama agent_base_url "
                "或 agent_cli_command）。"
            )
            if self.storage is not None:
                self.storage.add_agent_log(
                    event_type="agent.skipped",
                    summary=err_text,
                    message_id=msg.id,
                    detail={"mode": cfg.agent_mode},
                )
            return AgentAnalysisResult(
                message_id=msg.id,
                success=False,
                engine="none",
                error=err_text,
            )

        if self.storage is not None:
            self.storage.add_agent_log(
                event_type="agent.started",
                summary=f"Starting AI diagnosis via '{engine_type}' for '{msg.title}'",
                message_id=msg.id,
                detail={
                    "engine": engine_type,
                    "model": cfg.agent_model if engine_type == "llm_api" else str(cfg.agent_cli_command),
                },
            )

        if engine_type == "llm_api":
            analyzer_llm = LLMApiAnalyzer(
                storage=self.storage, http_client=self.http_client
            )
            result = await analyzer_llm.analyze(msg, cfg)
        else:
            analyzer_cli = CLIAgentAnalyzer(storage=self.storage)
            result = await analyzer_cli.analyze(msg, cfg)

        if result.success and result.analysis:
            if persist_to_history and self.storage is not None:
                self.storage.update_agent_analysis(msg.id, result.analysis)

            do_followup = (
                cfg.agent_push_followup
                if push_followup is None
                else bool(push_followup)
            )
            if (
                do_followup
                and self.engine is not None
                and not is_strict_agent_loop_message(msg)
            ):
                followup_msg = PushMessage(
                    title=f"🤖 [AI 诊断] {msg.title}",
                    content=result.analysis,
                    format=MessageFormat.MARKDOWN,
                    level=MessageLevel.INFO,
                    channels=msg.channels,
                    profile=msg.profile,
                    tags=[*msg.tags, "ai-diagnosis"],
                    analyze=False,
                    source="agent_followup",
                    extra={
                        "skip_agent": True,
                        "bypass_dedup": True,
                        "respect_dnd": False,
                        "origin_message_id": msg.id,
                    },
                )
                followup_report = await self.engine.dispatch(followup_msg)
                result.followup_message_id = followup_report.message_id

            if (
                cfg.agent_suggest_runbooks
                and result.recommended_runbook_id
                and self.storage is not None
            ):
                rb = self.storage.get_runbook(result.recommended_runbook_id)
                if rb is not None and rb.enabled:
                    reason_text = result.recommended_runbook_reason or "AI 诊断推荐该白名单自愈动作"
                    if rb.require_approval and self.approval_manager is not None:
                        desc_lines = [
                            f"- **触发告警**: {msg.title} (`{msg.id}`)",
                            f"- **推荐动作**: {rb.name} (`{rb.id}`)",
                            f"- **动作说明**: {rb.description or '无'}",
                            f"- **AI 推荐理由**: {reason_text}",
                            f"- **执行类型**: `{rb.action_type}`",
                        ]
                        if rb.action_type == "exec_argv" and rb.exec_argv:
                            desc_lines.append(
                                f"- **白名单命令**: `{' '.join(rb.exec_argv)}`"
                            )
                        elif rb.action_type == "http_request" and rb.http_config.get("url"):
                            desc_lines.append(
                                f"- **白名单接口**: `{rb.http_config.get('method', 'POST')} {rb.http_config.get('url')}`"
                            )
                        if rb.verify_url:
                            desc_lines.append(f"- **复测接口**: `{rb.verify_url}`")
                        desc_lines.extend(
                            [
                                "",
                                "### AI 诊断摘要",
                                result.analysis[:1500],
                            ]
                        )

                        create_kwargs: Dict[str, Any] = {
                            "title": f"🛠️ AI 建议执行自愈动作：{rb.name}",
                            "description": "\n".join(desc_lines),
                            "options": ["approve_runbook", "ignore"],
                            "requester": "ai_agent",
                            "channels": msg.channels,
                            "profile": msg.profile,
                            "metadata": {
                                "runbook_id": rb.id,
                                "origin_message_id": msg.id,
                                "reason": result.recommended_runbook_reason or "",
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

                        try:
                            apr_rec, _apr_url, _apr_rep = (
                                await self.approval_manager.create_approval(**create_kwargs)
                            )
                            self.storage.add_agent_log(
                                event_type="agent.runbook_suggested",
                                summary=(
                                    f"AI suggested whitelisted runbook '{rb.name}' ({rb.id}) "
                                    f"and created approval '{apr_rec.id}'"
                                ),
                                message_id=msg.id,
                                detail={
                                    "runbook_id": rb.id,
                                    "runbook_name": rb.name,
                                    "reason": result.recommended_runbook_reason or "",
                                    "require_approval": True,
                                    "approval_id": apr_rec.id,
                                },
                            )
                        except Exception as exc:  # pragma: no cover
                            logger.warning(
                                f"Failed to create runbook approval for '{rb.id}': {exc}"
                            )
                    elif not rb.require_approval:
                        self.storage.add_agent_log(
                            event_type="agent.runbook_suggested",
                            summary=(
                                f"AI suggested auto-executable runbook '{rb.name}' ({rb.id})"
                            ),
                            message_id=msg.id,
                            detail={
                                "runbook_id": rb.id,
                                "runbook_name": rb.name,
                                "reason": result.recommended_runbook_reason or "",
                                "require_approval": False,
                                "auto_executed": self.runbook_executor is not None,
                            },
                        )
                        if self.runbook_executor is not None:
                            try:
                                await self.runbook_executor.execute(
                                    rb.id,
                                    triggered_by="ai_agent_auto",
                                    origin_message_id=msg.id,
                                    push_report=True,
                                )
                            except Exception as exc:  # pragma: no cover
                                logger.warning(
                                    f"Auto-execution of runbook '{rb.id}' failed: {exc}"
                                )

            if self.storage is not None:
                self.storage.add_agent_log(
                    event_type="agent.completed",
                    summary=f"AI diagnosis completed via '{engine_type}' ({result.latency_ms} ms)",
                    message_id=msg.id,
                    detail={
                        "engine": engine_type,
                        "model": result.model,
                        "latency_ms": result.latency_ms,
                        "tool_calls_count": len(result.tool_calls),
                        "followup_message_id": result.followup_message_id,
                        "recommended_runbook_id": result.recommended_runbook_id,
                    },
                )

            if self.engine is not None:
                await self.engine._emit_event(
                    "agent.completed",
                    {
                        "message_id": msg.id,
                        "diagnosis": result.analysis,
                        "result": result,
                    },
                )
        else:
            if self.storage is not None:
                self.storage.add_agent_log(
                    event_type="agent.failed",
                    summary=f"AI diagnosis failed via '{engine_type}': {result.error}",
                    message_id=msg.id,
                    detail={
                        "engine": engine_type,
                        "error": result.error,
                        "latency_ms": result.latency_ms,
                    },
                )
            if self.engine is not None:
                await self.engine._emit_event(
                    "agent.failed",
                    {
                        "message_id": msg.id,
                        "error": result.error,
                        "result": result,
                    },
                )

        return result

    async def wait_pending(self, timeout: Optional[float] = 10.0) -> None:
        """Wait for all active background diagnostic tasks to complete."""
        while self._background_tasks:
            snapshot = list(self._background_tasks)
            done, pending = await asyncio.wait(snapshot, timeout=timeout)
            if pending and timeout is not None:
                break

    async def shutdown(
        self, cancel_running: bool = False, timeout: float = 3.0
    ) -> None:
        """Detach from engine and cleanly drain or cancel any running background tasks."""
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
