from __future__ import annotations

import asyncio
import json
import logging
import sys
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Dict, List, Optional, Tuple, Union

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.server.app")

from omnipush import __version__
from omnipush.agent import AgentOrchestrator
from omnipush.backup import BackupManager
from omnipush.channels import get_channel_plugin, list_channel_specs, resolve_channel_type
from omnipush.engine import OmniPushEngine
from omnipush.rules import MessageRule, RuleManager
from omnipush.server.remote_bridge import RemoteAccessBridge
from omnipush.watchdog import WatchdogItem, WatchdogManager

if TYPE_CHECKING:
    from omnipush.mcp.protocol import OmniPushMCPServer
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelInstance,
    ChannelSpec,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
    utc_now_iso,
)
from omnipush.server.approvals import (
    ApprovalConflictError,
    ApprovalManager,
    ApprovalNotFoundError,
    SSEEventHub,
    render_approval_html,
    render_approval_not_found_html,
)
from omnipush.server.auth import (
    apply_settings_update,
    mask_channel_instance,
    mask_settings_dict,
    parse_token_and_target,
    resolve_configured_api_key,
    resolve_target_routing,
    restore_masked_channel_config,
    verify_api_auth,
)
from omnipush.server.webhooks import normalize_inbound_webhook
from omnipush.storage import OmniPushStorage


# ---------------------------------------------------------------------------
# Request / Response Schemas
# ---------------------------------------------------------------------------


def _parse_csv_list(raw: Optional[str]) -> Optional[List[str]]:
    if raw is None:
        return None
    items = [part.strip() for part in str(raw).split(",") if part.strip()]
    return items or None


class PushAPIRequest(BaseModel):
    """REST JSON payload for `POST /api/v1/push` (accepts `content` or alias `message`, plus optional body `token`/`api_key`)."""

    model_config = ConfigDict(extra="ignore")

    token: Optional[str] = None
    api_key: Optional[str] = None
    title: str = "有新推送消息"
    content: str
    format: MessageFormat = MessageFormat.MARKDOWN
    level: MessageLevel = MessageLevel.INFO
    url: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    channels: Optional[List[str]] = None
    profile: Optional[str] = None
    analyze: bool = False
    extra: Dict[str, Any] = Field(default_factory=dict)
    source: str = "rest_api"
    adhoc_channels: Optional[List[ChannelInstance]] = None

    @model_validator(mode="before")
    @classmethod
    def _compat_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            patched = dict(data)
            if "content" not in patched and "message" in patched:
                patched["content"] = patched["message"]
            if isinstance(patched.get("channels"), str):
                patched["channels"] = _parse_csv_list(patched["channels"])
            if isinstance(patched.get("tags"), str):
                patched["tags"] = _parse_csv_list(patched["tags"]) or []
            if not patched.get("source"):
                patched["source"] = "rest_api"
            return patched
        return data


class ChannelCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Optional[str] = None
    channel_type: str
    name: str = ""
    enabled: bool = True
    config: Dict[str, Any] = Field(default_factory=dict)
    fallback_channel_id: Optional[str] = None
    max_retries: int = Field(default=2, ge=0)


class ChannelUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    channel_type: Optional[str] = None
    name: Optional[str] = None
    enabled: Optional[bool] = None
    config: Optional[Dict[str, Any]] = None
    fallback_channel_id: Optional[str] = None
    max_retries: Optional[int] = Field(default=None, ge=0)


class ChannelTestMessageRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: Optional[str] = None
    content: Optional[str] = None
    format: MessageFormat = MessageFormat.MARKDOWN
    level: MessageLevel = MessageLevel.INFO
    url: Optional[str] = None


class DraftChannelTestRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    channel_type: str
    config: Dict[str, Any] = Field(default_factory=dict)
    channel_id: Optional[str] = None
    title: str = "[测试] OmniPush 草稿渠道连通性测试"
    content: str = "这是一条来自 OmniPush 网关的草稿渠道在线连通性测试通知。"
    format: MessageFormat = MessageFormat.MARKDOWN
    level: MessageLevel = MessageLevel.INFO
    url: Optional[str] = None


class ProfileCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    channel_ids: List[str] = Field(default_factory=list)
    failover_channel_ids: List[str] = Field(default_factory=list)
    dedup_window_seconds: int = Field(default=0, ge=0)
    respect_dnd: bool = True
    trigger_agent_on_levels: List[MessageLevel] = Field(
        default_factory=lambda: [MessageLevel.ERROR, MessageLevel.CRITICAL]
    )


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    description: Optional[str] = None
    channel_ids: Optional[List[str]] = None
    failover_channel_ids: Optional[List[str]] = None
    dedup_window_seconds: Optional[int] = Field(default=None, ge=0)
    respect_dnd: Optional[bool] = None
    trigger_agent_on_levels: Optional[List[MessageLevel]] = None


class DndFlushRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: Optional[str] = None
    channels: Optional[List[str]] = None
    profile: Optional[str] = None


class ApprovalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str
    description: str = ""
    options: List[str] = Field(default_factory=lambda: ["approve", "reject"])
    requester: str = "system"
    expires_in_seconds: int = Field(default=1800, ge=1)
    channels: Optional[List[str]] = None
    profile: Optional[str] = None
    wait: bool = False
    wait_timeout: float = Field(default=30.0, gt=0.0, le=600.0)


class AgentAnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message_id: Optional[str] = None
    title: str = "手动排障分析请求"
    content: Optional[str] = None
    level: MessageLevel = MessageLevel.ERROR
    format: MessageFormat = MessageFormat.MARKDOWN
    channels: Optional[List[str]] = None
    profile: Optional[str] = None
    push_followup: bool = False


async def _extract_decision_fields(request: Request) -> Tuple[str, Optional[str]]:
    """Extract `(decision, comment)` from either JSON body or HTML form submission."""
    content_type = request.headers.get("content-type", "").lower()
    data: Dict[str, Any] = {}

    if "application/json" in content_type:
        try:
            parsed = await request.json()
            if isinstance(parsed, dict):
                data = parsed
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid JSON payload: {exc}",
            ) from exc
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        data = {
            "decision": form.get("decision"),
            "comment": form.get("comment"),
        }
    else:
        raw_bytes = await request.body()
        if raw_bytes:
            raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
            if raw_text.startswith("{"):
                try:
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, dict):
                        data = parsed
                except json.JSONDecodeError:
                    pass
            if not data:
                qs = urllib.parse.parse_qs(raw_text, keep_blank_values=True)
                if qs:
                    data = {
                        "decision": (qs.get("decision") or [""])[0],
                        "comment": (qs.get("comment") or [None])[0],
                    }

    decision = str(data.get("decision") or "").strip()
    if not decision:
        raise HTTPException(
            status_code=422,
            detail="Field 'decision' is required and must not be empty.",
        )

    raw_comment = data.get("comment")
    comment = (
        str(raw_comment).strip()
        if raw_comment is not None and str(raw_comment).strip()
        else None
    )
    return decision, comment


# ---------------------------------------------------------------------------
# FastAPI Application Factory
# ---------------------------------------------------------------------------


def create_app(
    engine: Optional[Union[OmniPushEngine, OmniPushStorage, str, Path]] = None,
    storage: Optional[OmniPushStorage] = None,
    db_path: Optional[Union[str, Path]] = None,
    approval_manager: Optional[ApprovalManager] = None,
    agent_orchestrator: Optional[AgentOrchestrator] = None,
    mcp_server: Optional[OmniPushMCPServer] = None,
) -> FastAPI:
    """
    Create and configure the OmniPush FastAPI gateway application.

    Mounts `app.state.storage`, `app.state.engine`, `app.state.approval_manager`,
    `app.state.agent_orchestrator`, `app.state.mcp_server`, and `app.state.sse_hub`
    eagerly so both ASGI lifespan servers (Uvicorn/TestClient) and stateless
    `httpx.ASGITransport` test clients work seamlessly.
    """
    if isinstance(engine, (str, Path)) and db_path is None:
        db_path = engine
        engine = None
    elif isinstance(engine, OmniPushStorage) and storage is None:
        storage = engine
        engine = None

    owns_storage = False

    if isinstance(engine, OmniPushEngine) and storage is None:
        if engine.storage is not None:
            resolved_storage = engine.storage
        else:
            resolved_storage = OmniPushStorage(db_path)
            engine.storage = resolved_storage
            owns_storage = True
        resolved_engine = engine
    elif storage is not None:
        resolved_storage = storage
        resolved_engine = (
            engine
            if isinstance(engine, OmniPushEngine)
            else OmniPushEngine(storage=resolved_storage)
        )
    else:
        resolved_storage = OmniPushStorage(db_path)
        owns_storage = True
        resolved_engine = OmniPushEngine(storage=resolved_storage)

    from omnipush.mcp import OmniPushMCPServer, mount_mcp_routes

    resolved_approvals = approval_manager or ApprovalManager(
        storage=resolved_storage,
        engine=resolved_engine,
    )
    resolved_orchestrator = agent_orchestrator or AgentOrchestrator(
        storage=resolved_storage,
        engine=resolved_engine,
    )
    resolved_mcp = mcp_server or OmniPushMCPServer(
        storage=resolved_storage,
        engine=resolved_engine,
        approval_manager=resolved_approvals,
        agent_orchestrator=resolved_orchestrator,
        standalone_stdio=False,
    )
    resolved_rules: RuleManager = resolved_engine.rule_manager
    resolved_watchdogs = WatchdogManager(
        storage=resolved_storage,
        engine=resolved_engine,
    )
    resolved_backup = BackupManager(
        storage=resolved_storage,
        engine=resolved_engine,
        rule_manager=resolved_rules,
        watchdog_manager=resolved_watchdogs,
    )
    resolved_remote_bridge = RemoteAccessBridge(
        storage=resolved_storage,
        engine=resolved_engine,
        approval_manager=resolved_approvals,
    )
    sse_hub = SSEEventHub(engine=resolved_engine)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        logger.debug("OmniPush FastAPI gateway starting up...")
        resolved_watchdogs.start(poll_interval_seconds=15.0)
        resolved_remote_bridge.start()
        try:
            yield
        finally:
            await resolved_remote_bridge.shutdown()
            await resolved_watchdogs.shutdown()
            await resolved_orchestrator.shutdown()
            mcp_hub = getattr(app_instance.state, "mcp_sse_hub", None)
            if mcp_hub is not None:
                mcp_hub.shutdown()
            sse_hub.shutdown()
            resolved_approvals.shutdown()
            if owns_storage:
                resolved_storage.close()
            logger.debug("OmniPush FastAPI gateway shut down cleanly.")

    app = FastAPI(
        title="OmniPush Universal Notification & Approval Hub",
        version=__version__,
        description=(
            "Local/Remote Dual-Mode Notification Gateway, Universal Inbound Webhook "
            "Adapter, SSE Event Stream, Bidirectional MCP Server, and AI Agent Diagnostic Hub."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.storage = resolved_storage
    app.state.engine = resolved_engine
    app.state.approval_manager = resolved_approvals
    app.state.agent_orchestrator = resolved_orchestrator
    app.state.mcp_server = resolved_mcp
    app.state.rule_manager = resolved_rules
    app.state.watchdog_manager = resolved_watchdogs
    app.state.backup_manager = resolved_backup
    app.state.remote_bridge = resolved_remote_bridge
    app.state.sse_hub = sse_hub
    app.state.owns_storage = owns_storage

    # ------------------------------------------------------------------
    # 1. Public Endpoints (Health Probe & Mobile Token Approval Pages)
    # ------------------------------------------------------------------

    @app.get("/api/v1/health", tags=["system"])
    async def health_check() -> Dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "service": "omnipush",
        }

    @app.api_route("/ping/{slug}", methods=["GET", "POST"], tags=["watchdogs-public"])
    async def public_watchdog_ping(
        slug: str,
        request: Request,
        note: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        wm: WatchdogManager = request.app.state.watchdog_manager
        effective_note = note or ""
        if not effective_note and request.method == "POST":
            raw_body = (await request.body()).decode("utf-8", errors="replace").strip()
            if raw_body:
                try:
                    parsed_body = json.loads(raw_body)
                    if isinstance(parsed_body, dict):
                        effective_note = str(
                            parsed_body.get("note") or parsed_body.get("msg") or ""
                        ).strip()
                    else:
                        effective_note = raw_body[:200]
                except json.JSONDecodeError:
                    effective_note = raw_body[:200]
        try:
            updated = await wm.record_ping(slug, note=effective_note)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Watchdog '{slug}' not found.",
            ) from exc
        return {
            "ok": True,
            "id": updated.id,
            "slug": updated.slug,
            "name": updated.name,
            "status": updated.status,
            "last_ping_at": updated.last_ping_at,
        }

    @app.get("/approve/{token}", response_class=HTMLResponse, tags=["approvals-mobile"])
    async def mobile_approval_page(token: str, request: Request) -> HTMLResponse:
        mgr: ApprovalManager = request.app.state.approval_manager
        record = mgr.get_approval_by_token(token)
        if record is None:
            return HTMLResponse(
                content=render_approval_not_found_html(),
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return HTMLResponse(
            content=render_approval_html(record),
            status_code=status.HTTP_200_OK,
        )

    @app.post("/approve/{token}/decide", tags=["approvals-mobile"])
    async def mobile_approval_decide(token: str, request: Request) -> Dict[str, Any]:
        mgr: ApprovalManager = request.app.state.approval_manager
        decision, comment = await _extract_decision_fields(request)
        try:
            updated = await mgr.decide(
                identifier=token,
                decision=decision,
                comment=comment,
                by_token=True,
            )
        except ApprovalNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ApprovalConflictError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

        return updated.model_dump(mode="json")

    # ------------------------------------------------------------------
    # 2. Protected REST & Bark-Style Endpoints (Dual-Mode Auth)
    # ------------------------------------------------------------------

    protected = APIRouter(dependencies=[Depends(verify_api_auth)])

    @protected.get("/api/v1/stats", tags=["system"])
    async def get_dashboard_stats(request: Request) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        mgr: ApprovalManager = request.app.state.approval_manager

        total_pushes = st.count_history()
        success_pushes = st.count_history(overall_success=True)
        failed_pushes = max(0, total_pushes - success_pushes)
        success_rate = (
            round((success_pushes / total_pushes) * 100.0, 2)
            if total_pushes > 0
            else 0.0
        )

        by_level: Dict[str, int] = {
            lvl.value: st.count_history(level=lvl.value) for lvl in MessageLevel
        }

        all_channels = st.list_channels(enabled_only=False)
        channels_total = len(all_channels)
        channels_enabled = sum(1 for c in all_channels if c.enabled)
        profiles_count = len(st.list_profiles())
        dnd_queued_count = st.count_dnd_queue()
        pending_approvals_count = mgr.count_pending()

        rm: RuleManager = request.app.state.rule_manager
        wm: WatchdogManager = request.app.state.watchdog_manager
        all_rules = rm.list_rules()
        all_watchdogs = wm.list_watchdogs()
        watchdogs_overdue_count = sum(
            1 for w in all_watchdogs if w.enabled and w.status == "overdue"
        )

        return {
            "total_pushes": total_pushes,
            "success_pushes": success_pushes,
            "failed_pushes": failed_pushes,
            "success_rate": success_rate,
            "by_level": by_level,
            "channels_total": channels_total,
            "channels_enabled": channels_enabled,
            "profiles_count": profiles_count,
            "dnd_queued_count": dnd_queued_count,
            "pending_approvals_count": pending_approvals_count,
            "rules_count": len(all_rules),
            "rules_enabled_count": sum(1 for r in all_rules if r.enabled),
            "watchdogs_count": len(all_watchdogs),
            "watchdogs_overdue_count": watchdogs_overdue_count,
        }

    # --- Push Dispatch Endpoints ---

    async def _parse_push_api_request(request: Request) -> PushAPIRequest:
        content_type = request.headers.get("content-type", "").lower()
        raw_bytes = await request.body()
        raw_dict: Dict[str, Any] = {k: v for k, v in request.query_params.items()}

        if raw_bytes:
            raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
            if "application/json" in content_type or raw_text.startswith("{"):
                try:
                    parsed = json.loads(raw_text)
                except json.JSONDecodeError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Invalid JSON payload: {exc}",
                    ) from exc
                if not isinstance(parsed, dict):
                    raise HTTPException(
                        status_code=422,
                        detail="JSON body must be an object.",
                    )
                raw_dict.update(parsed)
            elif "multipart/form-data" in content_type:
                form = await request.form()
                for k, v in form.items():
                    if isinstance(v, str):
                        raw_dict[k] = v
            else:
                qs = urllib.parse.parse_qs(raw_text, keep_blank_values=True)
                for k, vals in qs.items():
                    raw_dict[k] = vals[0] if len(vals) == 1 else vals

        try:
            return PushAPIRequest.model_validate(raw_dict)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.errors(),
            ) from exc

    @protected.post(
        "/api/v1/push",
        response_model=PushDispatchReport,
        tags=["push"],
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": PushAPIRequest.model_json_schema()
                    },
                    "application/x-www-form-urlencoded": {
                        "schema": PushAPIRequest.model_json_schema()
                    },
                },
            }
        },
    )
    async def rest_push(request: Request) -> PushDispatchReport:
        payload = await _parse_push_api_request(request)
        eng: OmniPushEngine = request.app.state.engine
        st: OmniPushStorage = request.app.state.storage

        effective_profile = payload.profile
        effective_channels = payload.channels
        if not effective_profile and not effective_channels:
            target = getattr(request.state, "auth_target", None)
            if not target:
                inline_tok = payload.token or payload.api_key
                if inline_tok and "@" in inline_tok:
                    _, target = parse_token_and_target(
                        inline_tok,
                        resolve_configured_api_key(st),
                        bypass_auth=True,
                    )
            if target:
                effective_profile, effective_channels = resolve_target_routing(
                    target, st
                )

        msg = PushMessage(
            title=payload.title,
            content=payload.content,
            format=payload.format,
            level=payload.level,
            url=payload.url,
            tags=payload.tags,
            channels=effective_channels,
            profile=effective_profile,
            extra=payload.extra,
            analyze=payload.analyze,
            source=payload.source or "rest_api",
        )
        return await eng.dispatch(msg, adhoc_channels=payload.adhoc_channels)

    async def _handle_bark_get_push(
        request: Request,
        title: str,
        message: str,
        level: MessageLevel,
        fmt: MessageFormat,
        profile: Optional[str],
        channels: Optional[str],
        url: Optional[str],
        tags: Optional[str],
        analyze: bool,
    ) -> PushDispatchReport:
        eng: OmniPushEngine = request.app.state.engine
        st: OmniPushStorage = request.app.state.storage
        parsed_channels = _parse_csv_list(channels)
        effective_profile = profile
        if not effective_profile and not parsed_channels:
            auth_target = getattr(request.state, "auth_target", None)
            if auth_target:
                effective_profile, parsed_channels = resolve_target_routing(
                    auth_target, st
                )
        msg = PushMessage(
            title=title,
            content=message,
            format=fmt,
            level=level,
            url=url,
            tags=_parse_csv_list(tags) or [],
            channels=parsed_channels,
            profile=effective_profile,
            analyze=analyze,
            source="bark_url",
        )
        return await eng.dispatch(msg)

    @protected.get("/push/{message}", response_model=PushDispatchReport, tags=["push"])
    async def bark_push_message_only(
        message: str,
        request: Request,
        level: MessageLevel = Query(default=MessageLevel.INFO),
        format: MessageFormat = Query(default=MessageFormat.MARKDOWN),
        profile: Optional[str] = Query(default=None),
        channels: Optional[str] = Query(default=None),
        url: Optional[str] = Query(default=None),
        tags: Optional[str] = Query(default=None),
        analyze: bool = Query(default=False),
    ) -> PushDispatchReport:
        return await _handle_bark_get_push(
            request=request,
            title="OmniPush 通知",
            message=message,
            level=level,
            fmt=format,
            profile=profile,
            channels=channels,
            url=url,
            tags=tags,
            analyze=analyze,
        )

    @protected.get(
        "/push/{title}/{message}", response_model=PushDispatchReport, tags=["push"]
    )
    async def bark_push_title_and_message(
        title: str,
        message: str,
        request: Request,
        level: MessageLevel = Query(default=MessageLevel.INFO),
        format: MessageFormat = Query(default=MessageFormat.MARKDOWN),
        profile: Optional[str] = Query(default=None),
        channels: Optional[str] = Query(default=None),
        url: Optional[str] = Query(default=None),
        tags: Optional[str] = Query(default=None),
        analyze: bool = Query(default=False),
    ) -> PushDispatchReport:
        return await _handle_bark_get_push(
            request=request,
            title=title,
            message=message,
            level=level,
            fmt=format,
            profile=profile,
            channels=channels,
            url=url,
            tags=tags,
            analyze=analyze,
        )

    # --- Channel Specs, Channels CRUD & Connectivity Testing ---

    @protected.get(
        "/api/v1/channel-specs", response_model=List[ChannelSpec], tags=["channels"]
    )
    async def get_channel_specs() -> List[ChannelSpec]:
        return list_channel_specs()

    @protected.get(
        "/api/v1/channels", response_model=List[ChannelInstance], tags=["channels"]
    )
    async def list_channels(
        request: Request,
        enabled_only: bool = Query(default=False),
        channel_type: Optional[str] = Query(default=None),
        reveal_secrets: bool = Query(default=False),
    ) -> List[ChannelInstance]:
        st: OmniPushStorage = request.app.state.storage
        canonical = (
            resolve_channel_type(channel_type) or channel_type
            if channel_type
            else None
        )
        items = st.list_channels(enabled_only=enabled_only, channel_type=canonical)
        return [
            mask_channel_instance(ch, reveal_secrets=reveal_secrets) for ch in items
        ]

    @protected.post(
        "/api/v1/channels/test-draft",
        response_model=ChannelDeliveryResult,
        tags=["channels"],
    )
    async def test_draft_channel(
        payload: DraftChannelTestRequest, request: Request
    ) -> ChannelDeliveryResult:
        st: OmniPushStorage = request.app.state.storage
        eng: OmniPushEngine = request.app.state.engine

        plugin = get_channel_plugin(payload.channel_type)
        if plugin is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported channel_type: '{payload.channel_type}'",
            )

        effective_config = dict(payload.config)
        if payload.channel_id:
            existing = st.get_channel(payload.channel_id)
            if existing is not None:
                effective_config = restore_masked_channel_config(
                    plugin.channel_type, effective_config, existing.config
                )

        test_msg = PushMessage(
            title=payload.title,
            content=payload.content,
            format=payload.format,
            level=payload.level,
            url=payload.url,
            source="channel_test_draft",
        )
        cid = payload.channel_id or f"draft_{plugin.channel_type}"
        async with plugin.get_http_client(
            None, timeout=eng.default_timeout, proxy=effective_config.get("proxy")
        ) as client:
            return await plugin.send(
                msg=test_msg,
                config=effective_config,
                client=client,
                channel_id=cid,
            )

    @protected.get(
        "/api/v1/channels/{channel_id}",
        response_model=ChannelInstance,
        tags=["channels"],
    )
    async def get_channel_detail(
        channel_id: str,
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> ChannelInstance:
        st: OmniPushStorage = request.app.state.storage
        ch = st.get_channel(channel_id)
        if ch is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel '{channel_id}' not found.",
            )
        return mask_channel_instance(ch, reveal_secrets=reveal_secrets)

    @protected.post(
        "/api/v1/channels", response_model=ChannelInstance, tags=["channels"]
    )
    async def create_channel(
        payload: ChannelCreateRequest,
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> ChannelInstance:
        st: OmniPushStorage = request.app.state.storage
        canonical_type = resolve_channel_type(payload.channel_type)
        if canonical_type is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported channel_type: '{payload.channel_type}'",
            )

        kwargs: Dict[str, Any] = {
            "channel_type": canonical_type,
            "name": payload.name,
            "enabled": payload.enabled,
            "config": payload.config,
            "fallback_channel_id": payload.fallback_channel_id,
            "max_retries": payload.max_retries,
        }
        if payload.id:
            kwargs["id"] = payload.id

        instance = ChannelInstance(**kwargs)
        saved = st.save_channel(instance)
        return mask_channel_instance(saved, reveal_secrets=reveal_secrets)

    @protected.put(
        "/api/v1/channels/{channel_id}",
        response_model=ChannelInstance,
        tags=["channels"],
    )
    async def update_channel(
        channel_id: str,
        payload: ChannelUpdateRequest,
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> ChannelInstance:
        st: OmniPushStorage = request.app.state.storage
        existing = st.get_channel(channel_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel '{channel_id}' not found.",
            )

        if payload.channel_type is not None:
            canonical_type = resolve_channel_type(payload.channel_type)
            if canonical_type is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Unsupported channel_type: '{payload.channel_type}'",
                )
        else:
            canonical_type = existing.channel_type

        if payload.config is not None:
            merged_config = restore_masked_channel_config(
                canonical_type, payload.config, existing.config
            )
        else:
            merged_config = dict(existing.config)

        fields_set = payload.model_fields_set
        updated = existing.model_copy(
            update={
                "channel_type": canonical_type,
                "name": payload.name if payload.name is not None else existing.name,
                "enabled": (
                    payload.enabled
                    if payload.enabled is not None
                    else existing.enabled
                ),
                "config": merged_config,
                "fallback_channel_id": (
                    payload.fallback_channel_id
                    if "fallback_channel_id" in fields_set
                    else existing.fallback_channel_id
                ),
                "max_retries": (
                    payload.max_retries
                    if payload.max_retries is not None
                    else existing.max_retries
                ),
            }
        )
        saved = st.save_channel(updated)
        return mask_channel_instance(saved, reveal_secrets=reveal_secrets)

    @protected.delete("/api/v1/channels/{channel_id}", tags=["channels"])
    async def delete_channel(channel_id: str, request: Request) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        deleted = st.delete_channel(channel_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel '{channel_id}' not found.",
            )
        return {"deleted": True, "id": channel_id}

    @protected.post(
        "/api/v1/channels/{channel_id}/test",
        response_model=ChannelDeliveryResult,
        tags=["channels"],
    )
    async def test_saved_channel(
        channel_id: str,
        request: Request,
        payload: Optional[ChannelTestMessageRequest] = Body(default=None),
    ) -> ChannelDeliveryResult:
        st: OmniPushStorage = request.app.state.storage
        eng: OmniPushEngine = request.app.state.engine

        ch = st.get_channel(channel_id)
        if ch is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Channel '{channel_id}' not found.",
            )

        plugin = get_channel_plugin(ch.channel_type)
        if plugin is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported channel_type: '{ch.channel_type}'",
            )

        req_title = (
            payload.title
            if payload and payload.title
            else f"[测试] OmniPush 渠道连通性验证 ({ch.name})"
        )
        req_content = (
            payload.content
            if payload and payload.content
            else f"渠道 **{ch.name}** (`{ch.channel_type}`) 在线投递连通性测试成功！"
        )

        test_msg = PushMessage(
            title=req_title,
            content=req_content,
            format=payload.format if payload else MessageFormat.MARKDOWN,
            level=payload.level if payload else MessageLevel.INFO,
            url=payload.url if payload else None,
            source="channel_test",
        )
        async with plugin.get_http_client(
            None, timeout=eng.default_timeout, proxy=ch.config.get("proxy")
        ) as client:
            return await plugin.send(
                msg=test_msg,
                config=ch.config,
                client=client,
                channel_id=ch.id,
            )

    # --- Routing Profiles CRUD ---

    @protected.get(
        "/api/v1/profiles", response_model=List[RoutingProfile], tags=["profiles"]
    )
    async def list_profiles(request: Request) -> List[RoutingProfile]:
        st: OmniPushStorage = request.app.state.storage
        return st.list_profiles()

    @protected.get(
        "/api/v1/profiles/{name}", response_model=RoutingProfile, tags=["profiles"]
    )
    async def get_profile(name: str, request: Request) -> RoutingProfile:
        st: OmniPushStorage = request.app.state.storage
        prof = st.get_profile(name)
        if prof is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Profile '{name}' not found.",
            )
        return prof

    @protected.post(
        "/api/v1/profiles", response_model=RoutingProfile, tags=["profiles"]
    )
    async def create_profile(
        payload: ProfileCreateRequest, request: Request
    ) -> RoutingProfile:
        st: OmniPushStorage = request.app.state.storage
        prof = RoutingProfile(**payload.model_dump())
        return st.save_profile(prof)

    @protected.put(
        "/api/v1/profiles/{name}", response_model=RoutingProfile, tags=["profiles"]
    )
    async def update_profile(
        name: str, payload: ProfileUpdateRequest, request: Request
    ) -> RoutingProfile:
        st: OmniPushStorage = request.app.state.storage
        existing = st.get_profile(name)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Profile '{name}' not found.",
            )

        updates = {
            k: v for k, v in payload.model_dump().items() if v is not None
        }
        updated = existing.model_copy(update=updates)
        return st.save_profile(updated)

    @protected.delete("/api/v1/profiles/{name}", tags=["profiles"])
    async def delete_profile(name: str, request: Request) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        deleted = st.delete_profile(name)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Profile '{name}' not found.",
            )
        return {"deleted": True, "name": name}

    # --- Do-Not-Disturb Digest Flush ---

    @protected.post("/api/v1/dnd/flush", tags=["dnd"])
    async def flush_dnd(
        request: Request,
        payload: Optional[DndFlushRequest] = Body(default=None),
    ) -> Dict[str, Any]:
        eng: OmniPushEngine = request.app.state.engine
        report = await eng.flush_dnd_queue(
            title=payload.title if payload else None,
            channels=payload.channels if payload else None,
            profile=payload.profile if payload else None,
        )
        if report is None:
            return {
                "flushed": False,
                "message_id": "",
                "title": "免打扰队列为空",
                "suppressed_by_dedup": False,
                "dedup_count": 0,
                "queued_by_dnd": False,
                "results": {},
                "overall_success": True,
                "agent_analysis": None,
                "created_at": utc_now_iso(),
            }
        return {
            "flushed": True,
            **report.model_dump(mode="json"),
        }

    # --- Global Settings CRUD (with secret masking & masked write protection) ---

    @protected.get("/api/v1/settings", tags=["settings"])
    async def get_settings(
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        all_settings = st.get_all_settings()
        return mask_settings_dict(all_settings, reveal_secrets=reveal_secrets)

    @protected.put("/api/v1/settings", tags=["settings"])
    async def update_settings(
        payload: Dict[str, Any],
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        apply_settings_update(st, payload)
        return mask_settings_dict(
            st.get_all_settings(), reveal_secrets=reveal_secrets
        )

    # --- Push History & Agent Diagnostic Logs ---

    @protected.get("/api/v1/history", tags=["history"])
    async def list_push_history(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        level: Optional[str] = Query(default=None),
        overall_success: Optional[bool] = Query(default=None),
        source: Optional[str] = Query(default=None),
        profile: Optional[str] = Query(default=None),
        search: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        total = st.count_history(
            level=level,
            overall_success=overall_success,
            source=source,
            profile=profile,
            search=search,
        )
        items = st.list_history(
            limit=limit,
            offset=offset,
            level=level,
            overall_success=overall_success,
            source=source,
            profile=profile,
            search=search,
        )
        return {
            "total": total,
            "items": items,
        }

    @protected.get("/api/v1/history/{message_id}", tags=["history"])
    async def get_push_history_detail(
        message_id: str, request: Request
    ) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        item = st.get_history(message_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"History message '{message_id}' not found.",
            )
        return item

    @protected.get("/api/v1/agent-logs", tags=["agent"])
    async def list_agent_logs(
        request: Request,
        message_id: Optional[str] = Query(default=None),
        event_type: Optional[str] = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> List[Dict[str, Any]]:
        st: OmniPushStorage = request.app.state.storage
        return st.list_agent_logs(
            message_id=message_id,
            event_type=event_type,
            limit=limit,
        )

    # --- Stage 3: AI Agent Config, On-Demand Analysis & MCP Snippets ---

    @protected.get("/api/v1/agent/config", tags=["agent"])
    async def get_agent_config_endpoint(
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        orch: AgentOrchestrator = request.app.state.agent_orchestrator
        return orch.get_masked_config(reveal_secrets=reveal_secrets)

    @protected.put("/api/v1/agent/config", tags=["agent"])
    async def update_agent_config_endpoint(
        payload: Dict[str, Any],
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        orch: AgentOrchestrator = request.app.state.agent_orchestrator
        try:
            orch.update_config(payload)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.errors(),
            ) from exc
        return orch.get_masked_config(reveal_secrets=reveal_secrets)

    @protected.post("/api/v1/agent/analyze", tags=["agent"])
    async def trigger_agent_analyze_endpoint(
        payload: AgentAnalyzeRequest,
        request: Request,
    ) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        orch: AgentOrchestrator = request.app.state.agent_orchestrator

        if payload.message_id:
            hist = st.get_history(payload.message_id)
            if hist is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"History message '{payload.message_id}' not found.",
                )
            target_msg = PushMessage(
                id=hist["message_id"],
                title=hist["title"],
                content=hist["content"],
                format=MessageFormat(hist["format"]),
                level=MessageLevel(hist["level"]),
                url=hist.get("url"),
                tags=hist.get("tags") or [],
                channels=payload.channels,
                profile=payload.profile or hist.get("profile"),
                source=hist.get("source") or "history",
                created_at=hist["created_at"],
            )
            persist_hist = True
        else:
            body_text = (payload.content or "").strip()
            if not body_text:
                raise HTTPException(
                    status_code=422,
                    detail="Provide either 'message_id' or non-empty 'content'.",
                )
            target_msg = PushMessage(
                title=payload.title,
                content=body_text,
                format=payload.format,
                level=payload.level,
                channels=payload.channels,
                profile=payload.profile,
                source="manual_analyze",
            )
            persist_hist = False

        result = await orch.analyze_message(
            target_msg,
            push_followup=payload.push_followup,
            persist_to_history=persist_hist,
        )
        logs = st.list_agent_logs(message_id=target_msg.id, limit=50)
        return {
            **result.model_dump(mode="json"),
            "logs": logs,
        }

    @protected.get("/api/v1/mcp/config-snippets", tags=["mcp"])
    async def get_mcp_config_snippets(request: Request) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        mgr: ApprovalManager = request.app.state.approval_manager

        python_exec = sys.executable
        project_root = str(Path(__file__).resolve().parents[2])
        req_base = str(request.base_url).rstrip("/")
        effective_base_url = mgr.resolve_base_url(req_base)

        db_path_str = (
            str(Path(st.db_path).resolve())
            if st.db_path != ":memory:"
            else st.DEFAULT_DB_PATH
        )

        has_api_key = bool(resolve_configured_api_key(st))
        auth_headers = (
            {"Authorization": "Bearer <YOUR_OMNIPUSH_API_KEY>"}
            if has_api_key
            else {}
        )

        stdio_server_entry: Dict[str, Any] = {
            "command": python_exec,
            "args": ["-m", "omnipush.mcp"],
            "cwd": project_root,
            "env": {
                "PYTHONPATH": project_root,
                "OMNIPUSH_DB_PATH": db_path_str,
                "OMNIPUSH_SERVER_URL": effective_base_url,
            },
        }
        stdio_config = {"mcpServers": {"omnipush": stdio_server_entry}}

        http_entry: Dict[str, Any] = {
            "type": "http",
            "url": f"{effective_base_url}/mcp",
        }
        if auth_headers:
            http_entry["headers"] = auth_headers
        http_config = {"mcpServers": {"omnipush": http_entry}}

        sse_entry: Dict[str, Any] = {
            "type": "sse",
            "url": f"{effective_base_url}/mcp/sse",
        }
        if auth_headers:
            sse_entry["headers"] = auth_headers
        sse_config = {"mcpServers": {"omnipush": sse_entry}}

        windsurf_remote_entry: Dict[str, Any] = {
            "serverUrl": f"{effective_base_url}/mcp/sse",
        }
        if auth_headers:
            windsurf_remote_entry["headers"] = auth_headers
        windsurf_remote_config = {"mcpServers": {"omnipush": windsurf_remote_entry}}

        def _fmt(obj: Any) -> str:
            return json.dumps(obj, ensure_ascii=False, indent=2)

        def _q(val: str) -> str:
            return json.dumps(str(val), ensure_ascii=False)

        codex_stdio_toml = "\n".join(
            [
                f'# 快捷方式：也可直接在终端执行 codex mcp add omnipush -- {_q(python_exec)} -m omnipush.mcp',
                "",
                "[mcp_servers.omnipush]",
                f"command = {_q(python_exec)}",
                'args = ["-m", "omnipush.mcp"]',
                f"cwd = {_q(project_root)}",
                "",
                "[mcp_servers.omnipush.env]",
                f"PYTHONPATH = {_q(project_root)}",
                f"OMNIPUSH_DB_PATH = {_q(db_path_str)}",
                f"OMNIPUSH_SERVER_URL = {_q(effective_base_url)}",
            ]
        )
        codex_http_lines = [
            f"# 快捷方式：也可直接在终端执行 codex mcp add omnipush --url {effective_base_url}/mcp",
            "",
            "[mcp_servers.omnipush]",
            f'url = {_q(f"{effective_base_url}/mcp")}',
        ]
        if has_api_key:
            codex_http_lines.append('bearer_token_env_var = "OMNIPUSH_API_KEY"')
        codex_http_toml = "\n".join(codex_http_lines)

        dsh_stdio_yaml = "\n".join(
            [
                "- id: mcp-omnipush",
                "  name: '@deepseek-ai/dsh-mcp-client'",
                "  config:",
                "    serverName: omnipush",
                "    transport: stdio",
                f"    command: {_q(python_exec)}",
                "    args:",
                "      - '-m'",
                "      - 'omnipush.mcp'",
                f"    cwd: {_q(project_root)}",
                "    env:",
                f"      PYTHONPATH: {_q(project_root)}",
                f"      OMNIPUSH_DB_PATH: {_q(db_path_str)}",
                f"      OMNIPUSH_SERVER_URL: {_q(effective_base_url)}",
            ]
        )
        dsh_http_lines = [
            "- id: mcp-omnipush",
            "  name: '@deepseek-ai/dsh-mcp-client'",
            "  config:",
            "    serverName: omnipush",
            "    transport: streamable-http",
            f'    url: {_q(f"{effective_base_url}/mcp")}',
        ]
        if has_api_key:
            dsh_http_lines.extend(
                [
                    "    headers:",
                    '      Authorization: "Bearer <YOUR_OMNIPUSH_API_KEY>"',
                ]
            )
        dsh_http_yaml = "\n".join(dsh_http_lines)

        return {
            "python_executable": python_exec,
            "project_root": project_root,
            "base_url": effective_base_url,
            "auth_required_for_remote": has_api_key,
            "endpoints": {
                "streamable_http": f"{effective_base_url}/mcp",
                "sse": f"{effective_base_url}/mcp/sse",
                "messages": f"{effective_base_url}/mcp/messages",
            },
            "stdio": {
                "config": stdio_config,
                "json": _fmt(stdio_config),
            },
            "http": {
                "config": http_config,
                "json": _fmt(http_config),
            },
            "sse": {
                "config": sse_config,
                "json": _fmt(sse_config),
            },
            "clients": {
                "claude_desktop": {
                    "name": "Claude Desktop",
                    "transport": "stdio",
                    "config": stdio_config,
                    "json": _fmt(stdio_config),
                },
                "claude_code": {
                    "name": "Claude Code (.mcp.json)",
                    "stdio": stdio_config,
                    "stdio_json": _fmt(stdio_config),
                    "http": http_config,
                    "http_json": _fmt(http_config),
                },
                "cursor": {
                    "name": "Cursor (.cursor/mcp.json)",
                    "stdio": stdio_config,
                    "stdio_json": _fmt(stdio_config),
                    "sse": sse_config,
                    "sse_json": _fmt(sse_config),
                },
                "windsurf": {
                    "name": "Windsurf (mcp_config.json)",
                    "stdio": stdio_config,
                    "stdio_json": _fmt(stdio_config),
                    "sse": windsurf_remote_config,
                    "sse_json": _fmt(windsurf_remote_config),
                },
                "antigravity": {
                    "name": "Google Antigravity",
                    "stdio": stdio_config,
                    "stdio_json": _fmt(stdio_config),
                    "http": http_config,
                    "http_json": _fmt(http_config),
                },
                "codex": {
                    "name": "OpenAI Codex CLI (~/.codex/config.toml)",
                    "format": "toml",
                    "stdio_json": codex_stdio_toml,
                    "http_json": codex_http_toml,
                },
                "deepseek_harness": {
                    "name": "DeepSeek Harness (@deepseek-ai/dsh)",
                    "format": "yaml",
                    "stdio_json": dsh_stdio_yaml,
                    "http_json": dsh_http_yaml,
                },
            },
        }

    # --- Third-Party Inbound Webhook Universal Adapter ---

    @protected.post("/api/v1/webhooks/{provider}", tags=["webhooks"])
    async def inbound_webhook(
        provider: str,
        request: Request,
        profile: Optional[str] = Query(default=None),
        channels: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        eng: OmniPushEngine = request.app.state.engine
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Expected JSON webhook payload: {exc}",
            ) from exc

        if not isinstance(body, dict):
            body = {"content": body}

        parsed_channels = _parse_csv_list(channels)
        effective_profile = profile
        if not effective_profile and not parsed_channels:
            auth_target = getattr(request.state, "auth_target", None)
            if auth_target:
                st: OmniPushStorage = request.app.state.storage
                effective_profile, parsed_channels = resolve_target_routing(
                    auth_target, st
                )

        msg = normalize_inbound_webhook(
            provider=provider,
            payload=body,
            headers=request.headers,
            channels=parsed_channels,
            profile=effective_profile,
        )
        report = await eng.dispatch(msg)
        return {
            "provider": provider,
            "source": msg.source,
            "normalized_level": msg.level.value,
            **report.model_dump(mode="json"),
        }

    # --- Human-in-the-Loop Approvals Management ---

    @protected.post("/api/v1/approvals", tags=["approvals"])
    async def create_approval_endpoint(
        payload: ApprovalCreateRequest, request: Request
    ) -> Dict[str, Any]:
        mgr: ApprovalManager = request.app.state.approval_manager
        req_base = str(request.base_url).rstrip("/")
        record, approval_url, push_report = await mgr.create_approval(
            title=payload.title,
            description=payload.description,
            options=payload.options,
            requester=payload.requester,
            expires_in_seconds=payload.expires_in_seconds,
            channels=payload.channels,
            profile=payload.profile,
            base_url=req_base,
            wait=payload.wait,
            wait_timeout=payload.wait_timeout,
        )
        return {
            **record.model_dump(mode="json"),
            "approval_url": approval_url,
            "push_report": push_report.model_dump(mode="json"),
        }

    @protected.get("/api/v1/approvals", tags=["approvals"])
    async def list_approvals_endpoint(
        request: Request,
        status_filter: Optional[str] = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> List[Dict[str, Any]]:
        mgr: ApprovalManager = request.app.state.approval_manager
        req_base = str(request.base_url).rstrip("/")
        records = mgr.list_approvals(status=status_filter, limit=limit)
        return [
            {
                **r.model_dump(mode="json"),
                "approval_url": mgr.build_approval_url(r.token, req_base),
            }
            for r in records
        ]

    @protected.get("/api/v1/approvals/{approval_id}", tags=["approvals"])
    async def get_approval_detail_endpoint(
        approval_id: str, request: Request
    ) -> Dict[str, Any]:
        mgr: ApprovalManager = request.app.state.approval_manager
        req_base = str(request.base_url).rstrip("/")
        record = mgr.get_approval(approval_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Approval '{approval_id}' not found.",
            )
        return {
            **record.model_dump(mode="json"),
            "approval_url": mgr.build_approval_url(record.token, req_base),
        }

    @protected.post("/api/v1/approvals/{approval_id}/decide", tags=["approvals"])
    async def decide_approval_by_id_endpoint(
        approval_id: str, request: Request
    ) -> Dict[str, Any]:
        mgr: ApprovalManager = request.app.state.approval_manager
        decision, comment = await _extract_decision_fields(request)
        try:
            updated = await mgr.decide(
                identifier=approval_id,
                decision=decision,
                comment=comment,
                by_token=False,
            )
        except ApprovalNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ApprovalConflictError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

        return updated.model_dump(mode="json")

    # --- Stage 6: Smart Rules, Watchdogs, Backup/Resend & Remote Approval Bridge ---

    @protected.get(
        "/api/v1/rules", response_model=List[MessageRule], tags=["rules"]
    )
    async def list_rules_endpoint(request: Request) -> List[MessageRule]:
        rm: RuleManager = request.app.state.rule_manager
        return rm.list_rules()

    @protected.post(
        "/api/v1/rules", response_model=MessageRule, tags=["rules"]
    )
    async def create_rule_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> MessageRule:
        rm: RuleManager = request.app.state.rule_manager
        try:
            return rm.save_rule(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc

    @protected.put(
        "/api/v1/rules/{rule_id}", response_model=MessageRule, tags=["rules"]
    )
    async def update_rule_endpoint(
        rule_id: str, payload: Dict[str, Any], request: Request
    ) -> MessageRule:
        rm: RuleManager = request.app.state.rule_manager
        existing = rm.get_rule(rule_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Rule '{rule_id}' not found.",
            )
        merged = {**existing.model_dump(mode="json"), **payload, "id": rule_id}
        try:
            return rm.save_rule(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc

    @protected.delete("/api/v1/rules/{rule_id}", tags=["rules"])
    async def delete_rule_endpoint(rule_id: str, request: Request) -> Dict[str, Any]:
        rm: RuleManager = request.app.state.rule_manager
        deleted = rm.delete_rule(rule_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Rule '{rule_id}' not found.",
            )
        return {"deleted": True, "id": rule_id}

    def _serialize_watchdog_with_url(
        item: WatchdogItem, request: Request
    ) -> Dict[str, Any]:
        mgr: ApprovalManager = request.app.state.approval_manager
        req_base = str(request.base_url).rstrip("/")
        base_url = mgr.resolve_base_url(req_base)
        return {
            **item.model_dump(mode="json"),
            "ping_url": f"{base_url}/ping/{item.slug}",
        }

    @protected.get("/api/v1/watchdogs", tags=["watchdogs"])
    async def list_watchdogs_endpoint(request: Request) -> List[Dict[str, Any]]:
        wm: WatchdogManager = request.app.state.watchdog_manager
        await wm.check_overdue()
        return [
            _serialize_watchdog_with_url(w, request) for w in wm.list_watchdogs()
        ]

    @protected.post("/api/v1/watchdogs", tags=["watchdogs"])
    async def create_watchdog_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        wm: WatchdogManager = request.app.state.watchdog_manager
        try:
            saved = wm.save_watchdog(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        return _serialize_watchdog_with_url(saved, request)

    @protected.put("/api/v1/watchdogs/{id_or_slug}", tags=["watchdogs"])
    async def update_watchdog_endpoint(
        id_or_slug: str, payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        wm: WatchdogManager = request.app.state.watchdog_manager
        existing = wm.get_watchdog(id_or_slug)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Watchdog '{id_or_slug}' not found.",
            )
        merged = {**existing.model_dump(mode="json"), **payload, "id": existing.id}
        try:
            saved = wm.save_watchdog(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        return _serialize_watchdog_with_url(saved, request)

    @protected.delete("/api/v1/watchdogs/{id_or_slug}", tags=["watchdogs"])
    async def delete_watchdog_endpoint(
        id_or_slug: str, request: Request
    ) -> Dict[str, Any]:
        wm: WatchdogManager = request.app.state.watchdog_manager
        deleted = wm.delete_watchdog(id_or_slug)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Watchdog '{id_or_slug}' not found.",
            )
        return {"deleted": True, "id": id_or_slug}

    @protected.post("/api/v1/watchdogs/{id_or_slug}/ping", tags=["watchdogs"])
    async def ping_watchdog_protected_endpoint(
        id_or_slug: str,
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        wm: WatchdogManager = request.app.state.watchdog_manager
        note = str((payload or {}).get("note") or "").strip()
        try:
            updated = await wm.record_ping(id_or_slug, note=note)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Watchdog '{id_or_slug}' not found.",
            ) from exc
        return _serialize_watchdog_with_url(updated, request)

    @protected.get("/api/v1/backup/export", tags=["backup"])
    async def export_backup_endpoint(
        request: Request,
        include_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        bm: BackupManager = request.app.state.backup_manager
        return bm.export_backup(include_secrets=include_secrets)

    @protected.post("/api/v1/backup/import", tags=["backup"])
    async def import_backup_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        bm: BackupManager = request.app.state.backup_manager
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        bundle = payload.get("bundle") if "bundle" in payload and isinstance(payload.get("bundle"), dict) else payload
        mode = str(payload.get("mode") or "merge").strip().lower()
        if mode not in ("merge", "replace"):
            mode = "merge"
        try:
            counts = bm.import_backup(bundle, mode=mode)  # type: ignore[arg-type]
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        rb.telegram_poller.stop()
        rb.start()
        return {"imported": True, "mode": mode, "counts": counts}

    @protected.post(
        "/api/v1/history/{message_id}/resend",
        response_model=PushDispatchReport,
        tags=["history"],
    )
    async def resend_history_message_endpoint(
        message_id: str, request: Request
    ) -> PushDispatchReport:
        bm: BackupManager = request.app.state.backup_manager
        try:
            return await bm.resend_message(message_id)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"History message '{message_id}' not found.",
            ) from exc

    @protected.get("/api/v1/remote-bridge/status", tags=["remote-bridge"])
    async def get_remote_bridge_status_endpoint(request: Request) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        return rb.get_status()

    @protected.put("/api/v1/remote-bridge/telegram", tags=["remote-bridge"])
    async def update_remote_bridge_telegram_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        return rb.update_telegram_config(payload)

    @protected.post("/api/v1/remote-bridge/tunnel/start", tags=["remote-bridge"])
    async def start_remote_bridge_tunnel_endpoint(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        body_dict = payload or {}
        req_base = str(request.base_url).rstrip("/")
        local_url = str(body_dict.get("local_url") or req_base or "http://127.0.0.1:8765").strip()
        custom_bin = str(body_dict.get("custom_bin") or "").strip()
        timeout = float(body_dict.get("timeout") or 15.0)
        tunnel_res = await rb.start_tunnel(
            local_url=local_url, custom_bin=custom_bin, timeout=timeout
        )
        return {
            "tunnel": tunnel_res,
            "status": rb.get_status(),
        }

    @protected.post("/api/v1/remote-bridge/tunnel/stop", tags=["remote-bridge"])
    async def stop_remote_bridge_tunnel_endpoint(request: Request) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        tunnel_res = await rb.stop_tunnel()
        return {
            "tunnel": tunnel_res,
            "status": rb.get_status(),
        }

    # --- Server-Sent Events (SSE) Real-Time Event Stream ---

    @protected.get("/api/v1/events", tags=["events"])
    async def stream_events(
        request: Request,
        heartbeat_seconds: float = Query(default=15.0, gt=0.0, le=300.0),
        max_events: Optional[int] = Query(default=None, ge=1),
    ) -> StreamingResponse:
        hub: SSEEventHub = request.app.state.sse_hub
        queue = hub.create_queue()

        async def event_generator() -> AsyncIterator[str]:
            delivered = 0
            try:
                yield ": connected\n\n"
                while True:
                    try:
                        item = await asyncio.wait_for(
                            queue.get(), timeout=heartbeat_seconds
                        )
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue

                    if item is None:
                        break

                    event_name = str(item.get("event") or "message")
                    data_str = json.dumps(item, ensure_ascii=False)
                    yield f"event: {event_name}\ndata: {data_str}\n\n"
                    delivered += 1
                    if max_events is not None and delivered >= max_events:
                        break
            finally:
                hub.remove_queue(queue)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    from omnipush.server.compat import mount_compat_routes
    from omnipush.web import mount_web_console

    app.include_router(protected)
    mount_mcp_routes(app, mcp_server=resolved_mcp)
    mount_web_console(app)
    mount_compat_routes(app)
    return app
