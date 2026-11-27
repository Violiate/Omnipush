from __future__ import annotations

import asyncio
import json
import logging
import sys
import urllib.parse
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Dict, List, Literal, Optional, Tuple, Union

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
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
from omnipush.escalation import EscalationManager, render_ack_html
from omnipush.inboxes import InboxManager
from omnipush.media import MediaManager
from omnipush.rules import MessageRule, RuleManager
from omnipush.runbooks import RunbookExecutor
from omnipush.server.remote_bridge import RemoteAccessBridge
from omnipush.smtp_relay import SmtpRelayManager
from omnipush.topics import TopicManager, render_subscribe_html, render_unsubscribe_html
from omnipush.watchdog import WatchdogItem, WatchdogManager
from omnipush.watchers import WatcherManager

if TYPE_CHECKING:
    from omnipush.mcp.guard_proxy import MCPGuardManager
    from omnipush.mcp.protocol import OmniPushMCPServer
from omnipush.models import (
    AppToken,
    ApprovalInputField,
    ChannelDeliveryResult,
    ChannelInstance,
    ChannelSpec,
    EscalationRecord,
    MCPGuardRule,
    MCPUpstreamConfig,
    MediaAttachment,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
    RunbookItem,
    TopicItem,
    TopicSubscriber,
    WatcherItem,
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
    SECRET_MASK,
    apply_settings_update,
    mask_app_token,
    mask_app_token_value,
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
    attachments: List[MediaAttachment] = Field(default_factory=list)
    topic: Optional[str] = None
    require_ack: bool = False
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
            if isinstance(patched.get("attachments"), str):
                raw_att = patched["attachments"].strip()
                if raw_att.startswith("["):
                    try:
                        parsed_att = json.loads(raw_att)
                        if isinstance(parsed_att, list):
                            patched["attachments"] = parsed_att
                    except json.JSONDecodeError:
                        pass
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
    dedup_mode: Literal["smart", "exact"] = "smart"
    respect_dnd: bool = True
    escalation_enabled: bool = False
    escalation_ack_timeout_seconds: int = Field(default=180, ge=10)
    escalation_channel_ids: List[str] = Field(default_factory=list)
    trigger_agent_on_levels: List[MessageLevel] = Field(
        default_factory=lambda: [MessageLevel.ERROR, MessageLevel.CRITICAL]
    )


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    description: Optional[str] = None
    channel_ids: Optional[List[str]] = None
    failover_channel_ids: Optional[List[str]] = None
    dedup_window_seconds: Optional[int] = Field(default=None, ge=0)
    dedup_mode: Optional[Literal["smart", "exact"]] = None
    respect_dnd: Optional[bool] = None
    escalation_enabled: Optional[bool] = None
    escalation_ack_timeout_seconds: Optional[int] = Field(default=None, ge=10)
    escalation_channel_ids: Optional[List[str]] = None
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
    input_fields: List[ApprovalInputField] = Field(default_factory=list)
    attachment_tokens: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class AppTokenCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Optional[str] = None
    name: str
    enabled: bool = True
    default_profile: Optional[str] = None
    allowed_channels: List[str] = Field(default_factory=list)
    allowed_topics: List[str] = Field(default_factory=list)
    rate_limit_per_minute: int = Field(default=60, ge=0)


class AppTokenUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: Optional[str] = None
    enabled: Optional[bool] = None
    default_profile: Optional[str] = None
    allowed_channels: Optional[List[str]] = None
    allowed_topics: Optional[List[str]] = None
    rate_limit_per_minute: Optional[int] = Field(default=None, ge=0)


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


def _is_sensitive_mcp_key(key: str) -> bool:
    """Identify secret keys inside MCP upstream `env` / `http_headers` mappings."""
    kl = str(key or "").strip().lower()
    if not kl:
        return False
    if kl.endswith(("_key", "-key", "_secret", "-secret", "_token", "-token", "_password", "-password")):
        return True
    return any(
        marker in kl
        for marker in (
            "secret",
            "token",
            "password",
            "passwd",
            "api_key",
            "apikey",
            "api-key",
            "auth",
            "credential",
            "private_key",
            "cookie",
            "dsn",
        )
    )


def _mask_mcp_mapping(
    mapping: Optional[Dict[str, str]], reveal_secrets: bool = False
) -> Dict[str, str]:
    if not mapping:
        return {}
    if reveal_secrets:
        return dict(mapping)
    out: Dict[str, str] = {}
    for k, v in mapping.items():
        if _is_sensitive_mcp_key(k) and v not in (None, ""):
            out[k] = SECRET_MASK
        else:
            out[k] = v
    return out


def _restore_masked_mcp_mapping(
    incoming: Optional[Dict[str, Any]], existing: Optional[Dict[str, str]]
) -> Dict[str, str]:
    """Restore any entry submitted as `SECRET_MASK` from `existing`."""
    if not isinstance(incoming, dict):
        return dict(existing or {})
    prev = existing or {}
    merged: Dict[str, str] = {}
    for k, v in incoming.items():
        key_str = str(k)
        if v == SECRET_MASK and key_str in prev:
            merged[key_str] = str(prev[key_str])
        elif v is not None:
            merged[key_str] = str(v)
    return merged


def _mask_mcp_upstream(
    upstream: MCPUpstreamConfig, reveal_secrets: bool = False
) -> MCPUpstreamConfig:
    if reveal_secrets:
        return upstream
    return upstream.model_copy(
        update={
            "env": _mask_mcp_mapping(upstream.env, reveal_secrets=False),
            "http_headers": _mask_mcp_mapping(
                upstream.http_headers, reveal_secrets=False
            ),
        }
    )


def _assemble_subscriber_config(
    data: Dict[str, Any], channel_type: str
) -> Dict[str, Any]:
    """Assemble subscriber channel config from nested `config` dict and/or flat form/JSON keys."""
    meta_keys = {"subscriber_name", "channel_type", "invite_code", "config"}
    cfg: Dict[str, Any] = {}

    raw_cfg = data.get("config")
    if isinstance(raw_cfg, dict):
        cfg.update(raw_cfg)
    elif isinstance(raw_cfg, str) and raw_cfg.strip().startswith("{"):
        try:
            parsed = json.loads(raw_cfg)
            if isinstance(parsed, dict):
                cfg.update(parsed)
        except json.JSONDecodeError:
            pass

    for k, v in data.items():
        if k in meta_keys or k in cfg or v is None:
            continue
        if isinstance(v, str):
            stripped = v.strip()
            if stripped == "":
                continue
            cfg[k] = stripped
        else:
            cfg[k] = v

    canonical = (
        resolve_channel_type(channel_type) or str(channel_type or "").strip().lower()
    )
    if canonical in ("bark", "wecom_webhook"):
        if "token" not in cfg and cfg.get("key"):
            cfg["token"] = cfg["key"]
    elif canonical in ("feishu", "dingtalk"):
        if "token" not in cfg and cfg.get("webhook_url"):
            cfg["token"] = cfg["webhook_url"]
    elif canonical == "custom_webhook":
        if "url" not in cfg and cfg.get("webhook_url"):
            cfg["url"] = cfg["webhook_url"]
    elif canonical == "smtp":
        alias_map = {
            "smtp_host": "host",
            "mail_host": "host",
            "smtp_port": "port",
            "mail_port": "port",
            "smtp_user": "user",
            "mail_user": "user",
            "smtp_password": "password",
            "mail_pass": "password",
            "to_addrs": "receivers",
        }
        for alias, target_key in alias_map.items():
            if target_key not in cfg and alias in cfg and cfg[alias] not in (None, ""):
                cfg[target_key] = cfg[alias]
        if "port" in cfg and isinstance(cfg["port"], str) and cfg["port"].isdigit():
            cfg["port"] = int(cfg["port"])

    return cfg


def _mask_subscriber_config(
    channel_type: str, config: Dict[str, Any], reveal_secrets: bool = False
) -> Dict[str, Any]:
    if reveal_secrets or not config:
        return dict(config or {})
    dummy = ChannelInstance(
        id="sub_mask_tmp", channel_type=channel_type, config=dict(config)
    )
    masked = dict(mask_channel_instance(dummy, reveal_secrets=False).config)
    for k, v in list(masked.items()):
        kl = str(k).strip().lower()
        if v not in (None, "") and (
            kl
            in (
                "token",
                "secret",
                "password",
                "passwd",
                "mail_pass",
                "smtp_password",
                "key",
                "api_key",
                "access_token",
                "bot_token",
            )
            or kl.endswith(("_secret", "_password", "_token", "_api_key"))
        ):
            masked[k] = SECRET_MASK
    return masked


async def _extract_decision_fields(
    request: Request,
) -> Tuple[str, Optional[str], Optional[Dict[str, Any]]]:
    """Extract `(decision, comment, input_values)` from either JSON body or HTML form submission."""
    content_type = request.headers.get("content-type", "").lower()
    data: Dict[str, Any] = {}
    extracted_inputs: Dict[str, Any] = {}
    has_explicit_inputs = False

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
    elif "multipart/form-data" in content_type:
        form = await request.form()
        data = {
            "decision": form.get("decision"),
            "comment": form.get("comment"),
        }
        raw_iv = form.get("input_values")
        if isinstance(raw_iv, str) and raw_iv.strip().startswith("{"):
            try:
                parsed_iv = json.loads(raw_iv)
                if isinstance(parsed_iv, dict):
                    extracted_inputs.update(parsed_iv)
                    has_explicit_inputs = True
            except json.JSONDecodeError:
                pass
        for k, v in form.items():
            if k != "input_values" and k.startswith("input_") and len(k) > 6 and isinstance(v, str):
                extracted_inputs[k[6:]] = v.strip()
                has_explicit_inputs = True
    else:
        raw_bytes = await request.body()
        if raw_bytes:
            raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
            if (
                "application/x-www-form-urlencoded" not in content_type
                and raw_text.startswith("{")
            ):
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
                    raw_iv_list = qs.get("input_values")
                    if raw_iv_list and raw_iv_list[0].strip().startswith("{"):
                        try:
                            parsed_iv = json.loads(raw_iv_list[0])
                            if isinstance(parsed_iv, dict):
                                extracted_inputs.update(parsed_iv)
                                has_explicit_inputs = True
                        except json.JSONDecodeError:
                            pass
                    for k, vals in qs.items():
                        if k != "input_values" and k.startswith("input_") and len(k) > 6 and vals:
                            extracted_inputs[k[6:]] = str(vals[0]).strip()
                            has_explicit_inputs = True

    if isinstance(data.get("input_values"), dict):
        extracted_inputs.update(data["input_values"])
        has_explicit_inputs = True
    for k, v in data.items():
        if k != "input_values" and k.startswith("input_") and len(k) > 6:
            extracted_inputs[k[6:]] = v.strip() if isinstance(v, str) else v
            has_explicit_inputs = True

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
    input_values: Optional[Dict[str, Any]] = (
        extracted_inputs if has_explicit_inputs else None
    )
    return decision, comment, input_values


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
    from omnipush.mcp.guard_proxy import MCPGuardManager

    resolved_media = MediaManager(storage=resolved_storage)
    resolved_engine.media_manager = resolved_media

    resolved_escalation = EscalationManager(
        storage=resolved_storage,
        engine=resolved_engine,
    )
    resolved_engine.escalation_manager = resolved_escalation

    resolved_topics = TopicManager(
        storage=resolved_storage,
        engine=resolved_engine,
    )
    resolved_engine.topic_manager = resolved_topics

    resolved_approvals = approval_manager or ApprovalManager(
        storage=resolved_storage,
        engine=resolved_engine,
    )
    resolved_runbooks = RunbookExecutor(
        storage=resolved_storage,
        engine=resolved_engine,
        approval_manager=resolved_approvals,
    )
    if agent_orchestrator is not None:
        resolved_orchestrator = agent_orchestrator
        if getattr(resolved_orchestrator, "approval_manager", None) is None:
            resolved_orchestrator.approval_manager = resolved_approvals
        if getattr(resolved_orchestrator, "runbook_executor", None) is None:
            resolved_orchestrator.runbook_executor = resolved_runbooks
    else:
        resolved_orchestrator = AgentOrchestrator(
            storage=resolved_storage,
            engine=resolved_engine,
            approval_manager=resolved_approvals,
            runbook_executor=resolved_runbooks,
        )

    resolved_watchers = WatcherManager(
        storage=resolved_storage,
        engine=resolved_engine,
        agent_orchestrator=resolved_orchestrator,
    )
    resolved_mcp_guard = MCPGuardManager(
        storage=resolved_storage,
        approval_manager=resolved_approvals,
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
    resolved_remote_bridge.attach_managers(
        runbook_executor=resolved_runbooks,
        watchdog_manager=resolved_watchdogs,
        watcher_manager=resolved_watchers,
    )
    resolved_inboxes = InboxManager(
        storage=resolved_storage,
        engine=resolved_engine,
        agent_orchestrator=resolved_orchestrator,
    )
    resolved_smtp_relay = SmtpRelayManager(
        storage=resolved_storage,
        engine=resolved_engine,
    )
    sse_hub = SSEEventHub(engine=resolved_engine)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        logger.debug("OmniPush FastAPI gateway starting up...")
        resolved_watchdogs.start(poll_interval_seconds=15.0)
        resolved_remote_bridge.start()
        resolved_escalation.start()
        resolved_watchers.start()
        resolved_inboxes.start()
        resolved_smtp_relay.start()
        try:
            yield
        finally:
            await resolved_smtp_relay.shutdown()
            await resolved_inboxes.shutdown()
            await resolved_remote_bridge.shutdown()
            await resolved_watchers.shutdown()
            await resolved_escalation.shutdown()
            await resolved_watchdogs.shutdown()
            await resolved_runbooks.shutdown()
            await resolved_mcp_guard.shutdown()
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
    app.state.media_manager = resolved_media
    app.state.escalation_manager = resolved_escalation
    app.state.topic_manager = resolved_topics
    app.state.approval_manager = resolved_approvals
    app.state.runbook_executor = resolved_runbooks
    app.state.agent_orchestrator = resolved_orchestrator
    app.state.watcher_manager = resolved_watchers
    app.state.mcp_guard_manager = resolved_mcp_guard
    app.state.mcp_server = resolved_mcp
    app.state.rule_manager = resolved_rules
    app.state.watchdog_manager = resolved_watchdogs
    app.state.backup_manager = resolved_backup
    app.state.remote_bridge = resolved_remote_bridge
    app.state.inbox_manager = resolved_inboxes
    app.state.smtp_relay_manager = resolved_smtp_relay
    app.state.sse_hub = sse_hub
    app.state.owns_storage = owns_storage

    # ------------------------------------------------------------------
    # 1. Public Endpoints (Health Probe, Media, Ack, Topics, Mobile Approvals, OneBot WS)
    # ------------------------------------------------------------------

    @app.get("/api/v1/health", tags=["system"])
    async def health_check() -> Dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "service": "omnipush",
        }

    @app.get("/media/{token}", tags=["media-public"])
    async def public_media_preview(token: str, request: Request) -> Response:
        mm: MediaManager = request.app.state.media_manager
        located = mm.get_media_file(token)
        if located is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Media not found or expired.",
            )
        file_path, filename, mime_type = located
        try:
            content = file_path.read_bytes()
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Media file is unavailable.",
            ) from exc

        ascii_name = (
            filename.encode("ascii", "ignore")
            .decode("ascii")
            .replace('"', "")
            .replace("\\", "")
            .strip()
            or "attachment"
        )
        utf8_name = urllib.parse.quote(filename, safe="")
        content_disp = f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'
        return Response(
            content=content,
            media_type=mime_type or "application/octet-stream",
            headers={
                "Content-Disposition": content_disp,
                "Cache-Control": "private, max-age=3600",
            },
        )

    @app.get("/ack/{token}", response_class=HTMLResponse, tags=["escalations-public"])
    async def public_escalation_ack_page(token: str, request: Request) -> HTMLResponse:
        em: EscalationManager = request.app.state.escalation_manager
        rec = em.get_escalation_by_token(token)
        return HTMLResponse(
            content=render_ack_html(rec),
            status_code=status.HTTP_200_OK if rec is not None else status.HTTP_404_NOT_FOUND,
        )

    @app.post("/ack/{token}", tags=["escalations-public"])
    async def public_escalation_ack_submit(token: str, request: Request) -> Response:
        em: EscalationManager = request.app.state.escalation_manager
        accept = request.headers.get("accept", "").lower()
        wants_json = "application/json" in accept and "text/html" not in accept

        updated = em.ack_by_token(token)
        if updated is None:
            if wants_json:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Escalation token not found.",
                )
            return HTMLResponse(
                content=render_ack_html(None),
                status_code=status.HTTP_404_NOT_FOUND,
            )

        if wants_json:
            return JSONResponse(
                content={"ok": True, "escalation": updated.model_dump(mode="json")},
                status_code=status.HTTP_200_OK,
            )
        return HTMLResponse(
            content=render_ack_html(updated, just_acked=True),
            status_code=status.HTTP_200_OK,
        )

    @app.get("/subscribe/{slug}", response_class=HTMLResponse, tags=["topics-public"])
    async def public_topic_subscribe_page(slug: str, request: Request) -> HTMLResponse:
        tm: TopicManager = request.app.state.topic_manager
        topic = tm.get_topic(slug)
        if topic is None or not topic.enabled or not topic.allow_public_subscribe:
            return HTMLResponse(
                content=render_subscribe_html(None),
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return HTMLResponse(
            content=render_subscribe_html(topic),
            status_code=status.HTTP_200_OK,
        )

    @app.post("/subscribe/{slug}", tags=["topics-public"])
    async def public_topic_subscribe_submit(slug: str, request: Request) -> Response:
        tm: TopicManager = request.app.state.topic_manager
        content_type = request.headers.get("content-type", "").lower()
        accept = request.headers.get("accept", "").lower()
        is_json_body = "application/json" in content_type
        wants_json = is_json_body or (
            "application/json" in accept and "text/html" not in accept
        )

        data: Dict[str, Any] = {}
        if is_json_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    data = parsed
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid JSON payload: {exc}",
                ) from exc
        elif "multipart/form-data" in content_type:
            form = await request.form()
            for k, v in form.items():
                if isinstance(v, str):
                    data[k] = v
        else:
            raw_bytes = await request.body()
            if raw_bytes:
                raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
                if (
                    "application/x-www-form-urlencoded" not in content_type
                    and raw_text.startswith("{")
                ):
                    try:
                        parsed = json.loads(raw_text)
                        if isinstance(parsed, dict):
                            data = parsed
                            wants_json = True
                    except json.JSONDecodeError:
                        pass
                if not data:
                    qs = urllib.parse.parse_qs(raw_text, keep_blank_values=True)
                    for k, vals in qs.items():
                        data[k] = vals[0] if len(vals) == 1 else vals

        subscriber_name = str(data.get("subscriber_name") or "").strip()
        channel_type = str(data.get("channel_type") or "").strip()
        raw_invite = data.get("invite_code")
        invite_code = (
            str(raw_invite).strip()
            if raw_invite is not None and str(raw_invite).strip()
            else None
        )
        config = _assemble_subscriber_config(data, channel_type)

        topic = tm.get_topic(slug)
        try:
            sub = tm.subscribe(
                slug,
                channel_type=channel_type,
                config=config,
                subscriber_name=subscriber_name,
                invite_code=invite_code,
                require_public=True,
            )
        except KeyError as exc:
            if wants_json:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
                ) from exc
            return HTMLResponse(
                content=render_subscribe_html(None),
                status_code=status.HTTP_404_NOT_FOUND,
            )
        except PermissionError as exc:
            if wants_json:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
                ) from exc
            return HTMLResponse(
                content=render_subscribe_html(topic, error_msg=str(exc)),
                status_code=status.HTTP_403_FORBIDDEN,
            )
        except ValueError as exc:
            if wants_json:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
                ) from exc
            return HTMLResponse(
                content=render_subscribe_html(topic, error_msg=str(exc)),
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        req_base = str(request.base_url).rstrip("/")
        base_url = tm.resolve_base_url(req_base)
        unsub_url = f"{base_url}/unsubscribe/{sub.unsubscribe_token}"

        if wants_json:
            return JSONResponse(
                content={
                    "ok": True,
                    "subscriber": sub.model_dump(mode="json"),
                    "unsubscribe_url": unsub_url,
                    "unsubscribe_token": sub.unsubscribe_token,
                },
                status_code=status.HTTP_200_OK,
            )
        return HTMLResponse(
            content=render_subscribe_html(
                topic,
                success_msg="订阅成功！您已加入本主题的推送接收列表。",
                unsub_url=unsub_url,
            ),
            status_code=status.HTTP_200_OK,
        )

    @app.api_route(
        "/unsubscribe/{token}",
        methods=["GET", "POST"],
        tags=["topics-public"],
    )
    async def public_topic_unsubscribe(token: str, request: Request) -> Response:
        tm: TopicManager = request.app.state.topic_manager
        sub = tm.unsubscribe_by_token(token)
        accept = request.headers.get("accept", "").lower()
        wants_json = "application/json" in accept and "text/html" not in accept

        if wants_json:
            if sub is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Unsubscribe token not found or already unsubscribed.",
                )
            return JSONResponse(
                content={
                    "ok": True,
                    "unsubscribed": True,
                    "subscriber": sub.model_dump(mode="json"),
                },
                status_code=status.HTTP_200_OK,
            )

        return HTMLResponse(
            content=render_unsubscribe_html(sub),
            status_code=status.HTTP_200_OK if sub is not None else status.HTTP_404_NOT_FOUND,
        )

    @app.websocket("/api/v1/bridges/onebot/ws")
    async def onebot_reverse_ws_endpoint(websocket: WebSocket) -> None:
        await websocket.app.state.remote_bridge.onebot_ws.handle_reverse_ws(websocket)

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
        decision, comment, input_values = await _extract_decision_fields(request)
        try:
            updated = await mgr.decide(
                identifier=token,
                decision=decision,
                comment=comment,
                by_token=True,
                input_values=input_values,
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

    def _require_admin_auth(request: Request) -> None:
        if getattr(request.state, "app_token", None) is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="子应用推送密钥无权执行管理员操作，请使用管理员访问密码。",
            )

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
        watcher_mgr: WatcherManager = request.app.state.watcher_manager
        rb: RemoteAccessBridge = request.app.state.remote_bridge

        all_rules = rm.list_rules()
        all_watchdogs = wm.list_watchdogs()
        watchdogs_overdue_count = sum(
            1 for w in all_watchdogs if w.enabled and w.status == "overdue"
        )

        all_watchers = watcher_mgr.list_watchers(enabled_only=False)
        watchers_count = len(all_watchers)
        watchers_active_count = sum(1 for w in all_watchers if w.enabled)

        bridges_online_count = 1 if rb.telegram_poller.is_running else 0
        for br in rb._interactive_bridges.values():
            if br.is_connected or br.is_running:
                bridges_online_count += 1

        today_utc_prefix = datetime.now(timezone.utc).date().isoformat()
        dedup_suppressed_today = 0
        try:
            with st._lock:
                conn = st._require_conn()
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM push_history "
                    "WHERE suppressed_by_dedup = 1 AND created_at LIKE ?",
                    (f"{today_utc_prefix}%",),
                ).fetchone()
                dedup_suppressed_today = int(row["cnt"]) if row else 0
        except Exception:
            dedup_suppressed_today = 0

        runbooks_count = len(st.list_runbooks(enabled_only=False))
        topics_count = len(st.list_topics())
        app_tokens_count = len(st.list_app_tokens())
        mcp_upstreams_count = len(st.list_mcp_upstreams(enabled_only=False))
        escalations_pending_count = len(
            st.list_escalations(status="pending", limit=10000)
        )
        sr_mgr: SmtpRelayManager = request.app.state.smtp_relay_manager
        smtp_relay_accounts_count = len(st.list_smtp_relay_accounts())
        smtp_relay_upstreams_count = len(st.list_smtp_relay_upstreams(enabled_only=False))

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
            "watchers_count": watchers_count,
            "watchers_active_count": watchers_active_count,
            "bridges_online_count": bridges_online_count,
            "dedup_suppressed_today": dedup_suppressed_today,
            "runbooks_count": runbooks_count,
            "topics_count": topics_count,
            "app_tokens_count": app_tokens_count,
            "mcp_upstreams_count": mcp_upstreams_count,
            "escalations_pending_count": escalations_pending_count,
            "smtp_relay_running": sr_mgr.running,
            "smtp_relay_accounts_count": smtp_relay_accounts_count,
            "smtp_relay_upstreams_count": smtp_relay_upstreams_count,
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

        # Enforce scoped sub-application AppToken routing boundaries
        app_token: Optional[AppToken] = getattr(request.state, "app_token", None)
        if app_token is not None:
            if (
                not effective_profile
                and not effective_channels
                and not payload.topic
                and app_token.default_profile
            ):
                effective_profile = app_token.default_profile

            if app_token.allowed_channels:
                allowed_ch_set = set(app_token.allowed_channels)
                if effective_channels:
                    disallowed = [
                        sel for sel in effective_channels if sel not in allowed_ch_set
                    ]
                    if disallowed:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=(
                                f"App token '{app_token.name}' is not permitted to push to "
                                f"channels: {disallowed}"
                            ),
                        )
                elif not effective_profile and not payload.topic:
                    effective_channels = list(app_token.allowed_channels)

            if (
                app_token.allowed_topics
                and payload.topic
                and payload.topic not in app_token.allowed_topics
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        f"App token '{app_token.name}' is not permitted to push to "
                        f"topic '{payload.topic}'."
                    ),
                )

        # Strictly guard local_path attachments over REST even if caller spoofs `source`
        if payload.attachments:
            mm: MediaManager = request.app.state.media_manager
            for att in payload.attachments:
                if att.local_path:
                    raw_lp = str(att.local_path).strip()
                    if "\x00" in raw_lp:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Invalid NUL byte in local_path",
                        )
                    permitted_dirs = mm._get_allowed_dirs(None)
                    try:
                        resolved_lp = Path(raw_lp).expanduser().resolve()
                    except OSError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Access denied for local_path '{raw_lp}': {exc}",
                        ) from exc
                    if not permitted_dirs or not any(
                        resolved_lp != d and resolved_lp.is_relative_to(d)
                        for d in permitted_dirs
                    ):
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=(
                                f"Access denied for local_path '{raw_lp}': "
                                "not in media_allowed_dirs"
                            ),
                        )

        req_base = str(request.base_url).rstrip("/")
        msg_extra = {
            **payload.extra,
            "_base_url": req_base,
            "_trusted_local_media": False,
        }
        msg = PushMessage(
            title=payload.title,
            content=payload.content,
            format=payload.format,
            level=payload.level,
            url=payload.url,
            tags=payload.tags,
            channels=effective_channels,
            profile=effective_profile,
            attachments=payload.attachments,
            topic=payload.topic,
            require_ack=payload.require_ack,
            extra=msg_extra,
            analyze=payload.analyze,
            source=payload.source or "rest_api",
        )
        try:
            return await eng.dispatch(msg, adhoc_channels=payload.adhoc_channels)
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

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
        _require_admin_auth(request)
        st: OmniPushStorage = request.app.state.storage
        all_settings = st.get_all_settings()
        return mask_settings_dict(all_settings, reveal_secrets=reveal_secrets)

    @protected.put("/api/v1/settings", tags=["settings"])
    async def update_settings(
        payload: Dict[str, Any],
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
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
            input_fields=payload.input_fields,
            attachment_tokens=payload.attachment_tokens,
            metadata=payload.metadata,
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
        decision, comment, input_values = await _extract_decision_fields(request)
        try:
            updated = await mgr.decide(
                identifier=approval_id,
                decision=decision,
                comment=comment,
                by_token=False,
                input_values=input_values,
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
        _require_admin_auth(request)
        bm: BackupManager = request.app.state.backup_manager
        return bm.export_backup(include_secrets=include_secrets)

    @protected.post("/api/v1/backup/import", tags=["backup"])
    async def import_backup_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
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
        for br in rb._interactive_bridges.values():
            br.stop()
        closing_tasks = list(rb.telegram_poller._closing_tasks)
        for br in rb._interactive_bridges.values():
            closing_tasks.extend(br._closing_tasks)
        if closing_tasks:
            await asyncio.gather(*closing_tasks, return_exceptions=True)
        rb.start()
        sr_mgr_imp = getattr(request.app.state, "smtp_relay_manager", None)
        if sr_mgr_imp is not None:
            try:
                await sr_mgr_imp.reload()
            except Exception as exc:
                logger.warning(f"SMTP relay reload after backup import failed: {exc}")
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

    # --- Stage 7: Multimodal Media, Storm Guard, Escalations, App Tokens, Topics ---

    @protected.post("/api/v1/media/upload", tags=["media"])
    async def upload_media_endpoint(request: Request) -> Dict[str, Any]:
        mm: MediaManager = request.app.state.media_manager
        mgr: ApprovalManager = request.app.state.approval_manager
        content_type = request.headers.get("content-type", "").lower()

        try:
            if "multipart/form-data" in content_type:
                form = await request.form()
                upload = form.get("file")
                if upload is None or not hasattr(upload, "read"):
                    raise HTTPException(
                        status_code=422,
                        detail="Multipart field 'file' is required.",
                    )
                raw_bytes = await upload.read()
                fname = str(
                    form.get("filename")
                    or getattr(upload, "filename", None)
                    or "upload.bin"
                )
                mtype_raw = form.get("mime_type") or getattr(upload, "content_type", None)
                mtype = str(mtype_raw).strip() if mtype_raw and str(mtype_raw).strip() else None
                raw_ttl = form.get("ttl_hours")
                ttl_val = int(raw_ttl) if raw_ttl not in (None, "") else None
                meta = mm.save_bytes(
                    raw_bytes, filename=fname, mime_type=mtype, ttl_hours=ttl_val
                )
            else:
                try:
                    data = await request.json()
                except Exception as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Invalid JSON payload: {exc}",
                    ) from exc
                if not isinstance(data, dict):
                    raise HTTPException(
                        status_code=422,
                        detail="JSON payload must be an object.",
                    )
                b64_data = data.get("base64_data")
                if not isinstance(b64_data, str) or not b64_data.strip():
                    raise HTTPException(
                        status_code=422,
                        detail="Field 'base64_data' is required.",
                    )
                fname = str(data.get("filename") or "attachment.png")
                mtype_raw = data.get("mime_type")
                mtype = str(mtype_raw).strip() if mtype_raw and str(mtype_raw).strip() else None
                raw_ttl = data.get("ttl_hours")
                ttl_val = int(raw_ttl) if raw_ttl not in (None, "") else None
                meta = mm.save_base64(
                    b64_data, filename=fname, mime_type=mtype, ttl_hours=ttl_val
                )
        except HTTPException:
            raise
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        req_base = str(request.base_url).rstrip("/")
        base_url = mgr.resolve_base_url(req_base)
        token = meta["token"]
        return {
            "token": token,
            "filename": meta["filename"],
            "mime_type": meta["mime_type"],
            "size_bytes": meta["size_bytes"],
            "expires_at": meta["expires_at"],
            "preview_url": f"{base_url}/media/{token}",
        }

    @protected.post("/api/v1/storm/flush", tags=["storm"])
    async def flush_storm_buffer_endpoint(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        eng: OmniPushEngine = request.app.state.engine
        source = (
            str(payload.get("source")).strip()
            if isinstance(payload, dict) and payload.get("source")
            else None
        )
        report = await eng.flush_storm_buffer(source=source)
        if report is None:
            return {
                "flushed": False,
                "message_id": "",
                "title": "告警风暴缓冲区为空",
                "suppressed_by_dedup": False,
                "dedup_count": 0,
                "queued_by_dnd": False,
                "storm_buffered": False,
                "results": {},
                "overall_success": True,
                "agent_analysis": None,
                "created_at": utc_now_iso(),
            }
        return {
            "flushed": True,
            **report.model_dump(mode="json"),
        }

    @protected.get("/api/v1/escalations", tags=["escalations"])
    async def list_escalations_endpoint(
        request: Request,
        status_filter: Optional[str] = Query(default=None, alias="status"),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> List[Dict[str, Any]]:
        em: EscalationManager = request.app.state.escalation_manager
        req_base = str(request.base_url).rstrip("/")
        base_url = em.resolve_base_url(req_base)
        records = em.list_escalations(status=status_filter, limit=limit)
        return [
            {
                **r.model_dump(mode="json"),
                "ack_url": f"{base_url}/ack/{r.token}",
            }
            for r in records
        ]

    @protected.post("/api/v1/escalations/{escalation_id}/ack", tags=["escalations"])
    async def ack_escalation_by_id_endpoint(
        escalation_id: str, request: Request
    ) -> Dict[str, Any]:
        em: EscalationManager = request.app.state.escalation_manager
        updated = em.ack_by_id(escalation_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Escalation '{escalation_id}' not found.",
            )
        req_base = str(request.base_url).rstrip("/")
        base_url = em.resolve_base_url(req_base)
        return {
            **updated.model_dump(mode="json"),
            "ok": True,
            "ack_url": f"{base_url}/ack/{updated.token}",
        }

    @protected.get(
        "/api/v1/app-tokens", response_model=List[AppToken], tags=["app-tokens"]
    )
    async def list_app_tokens_endpoint(
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> List[AppToken]:
        _require_admin_auth(request)
        st: OmniPushStorage = request.app.state.storage
        return [
            mask_app_token(t, reveal_secret=reveal_secrets)
            for t in st.list_app_tokens()
        ]

    @protected.post(
        "/api/v1/app-tokens", response_model=AppToken, tags=["app-tokens"]
    )
    async def create_app_token_endpoint(
        payload: AppTokenCreateRequest, request: Request
    ) -> AppToken:
        _require_admin_auth(request)
        st: OmniPushStorage = request.app.state.storage
        kwargs: Dict[str, Any] = {
            "name": payload.name,
            "enabled": payload.enabled,
            "default_profile": payload.default_profile,
            "allowed_channels": payload.allowed_channels,
            "allowed_topics": payload.allowed_topics,
            "rate_limit_per_minute": payload.rate_limit_per_minute,
        }
        if payload.id:
            kwargs["id"] = payload.id
        tok = AppToken(**kwargs)
        # Return full unmasked secret token once upon creation
        return st.save_app_token(tok)

    @protected.put(
        "/api/v1/app-tokens/{token_id}", response_model=AppToken, tags=["app-tokens"]
    )
    async def update_app_token_endpoint(
        token_id: str,
        payload: AppTokenUpdateRequest,
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> AppToken:
        _require_admin_auth(request)
        st: OmniPushStorage = request.app.state.storage
        existing = st.get_app_token(token_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"AppToken '{token_id}' not found.",
            )
        fields_set = payload.model_fields_set
        updates: Dict[str, Any] = {}
        if payload.name is not None:
            updates["name"] = payload.name
        if payload.enabled is not None:
            updates["enabled"] = payload.enabled
        if "default_profile" in fields_set:
            updates["default_profile"] = payload.default_profile
        if payload.allowed_channels is not None:
            updates["allowed_channels"] = payload.allowed_channels
        if payload.allowed_topics is not None:
            updates["allowed_topics"] = payload.allowed_topics
        if payload.rate_limit_per_minute is not None:
            updates["rate_limit_per_minute"] = payload.rate_limit_per_minute

        updated = existing.model_copy(update=updates)
        saved = st.save_app_token(updated)
        return mask_app_token(saved, reveal_secret=reveal_secrets)

    @protected.delete("/api/v1/app-tokens/{token_id}", tags=["app-tokens"])
    async def delete_app_token_endpoint(
        token_id: str, request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        st: OmniPushStorage = request.app.state.storage
        deleted = st.delete_app_token(token_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"AppToken '{token_id}' not found.",
            )
        return {"deleted": True, "id": token_id}

    def _serialize_topic(
        topic: TopicItem, tm: TopicManager, request: Request
    ) -> Dict[str, Any]:
        req_base = str(request.base_url).rstrip("/")
        base_url = tm.resolve_base_url(req_base)
        subs = tm.list_subscribers(slug=topic.slug, enabled_only=False)
        return {
            **topic.model_dump(mode="json"),
            "subscriber_count": len(subs),
            "subscribe_url": f"{base_url}/subscribe/{topic.slug}",
        }

    def _serialize_subscriber(
        sub: TopicSubscriber,
        tm: TopicManager,
        request: Request,
        reveal_secrets: bool = False,
    ) -> Dict[str, Any]:
        req_base = str(request.base_url).rstrip("/")
        base_url = tm.resolve_base_url(req_base)
        dumped = sub.model_dump(mode="json")
        dumped["config"] = _mask_subscriber_config(
            sub.channel_type, sub.config, reveal_secrets=reveal_secrets
        )
        dumped["unsubscribe_url"] = f"{base_url}/unsubscribe/{sub.unsubscribe_token}"
        return dumped

    @protected.get("/api/v1/topics", tags=["topics"])
    async def list_topics_endpoint(request: Request) -> List[Dict[str, Any]]:
        tm: TopicManager = request.app.state.topic_manager
        return [_serialize_topic(t, tm, request) for t in tm.list_topics()]

    @protected.post("/api/v1/topics", tags=["topics"])
    async def create_topic_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        tm: TopicManager = request.app.state.topic_manager
        try:
            saved = tm.save_topic(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _serialize_topic(saved, tm, request)

    @protected.put("/api/v1/topics/{slug}", tags=["topics"])
    async def update_topic_endpoint(
        slug: str, payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        tm: TopicManager = request.app.state.topic_manager
        existing = tm.get_topic(slug)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Topic '{slug}' not found.",
            )
        merged = {**existing.model_dump(mode="json"), **payload, "slug": existing.slug}
        try:
            saved = tm.save_topic(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _serialize_topic(saved, tm, request)

    @protected.delete("/api/v1/topics/{slug}", tags=["topics"])
    async def delete_topic_endpoint(slug: str, request: Request) -> Dict[str, Any]:
        tm: TopicManager = request.app.state.topic_manager
        deleted = tm.delete_topic(slug)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Topic '{slug}' not found.",
            )
        return {"deleted": True, "slug": slug}

    @protected.get("/api/v1/topics/{slug}/subscribers", tags=["topics"])
    async def list_topic_subscribers_endpoint(
        slug: str,
        request: Request,
        enabled_only: bool = Query(default=False),
        reveal_secrets: bool = Query(default=False),
    ) -> List[Dict[str, Any]]:
        tm: TopicManager = request.app.state.topic_manager
        if tm.get_topic(slug) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Topic '{slug}' not found.",
            )
        subs = tm.list_subscribers(slug=slug, enabled_only=enabled_only)
        return [
            _serialize_subscriber(s, tm, request, reveal_secrets=reveal_secrets)
            for s in subs
        ]

    @protected.post("/api/v1/topics/{slug}/subscribers", tags=["topics"])
    async def add_topic_subscriber_endpoint(
        slug: str,
        payload: Dict[str, Any],
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        tm: TopicManager = request.app.state.topic_manager
        subscriber_name = str(payload.get("subscriber_name") or "").strip()
        channel_type = str(payload.get("channel_type") or "").strip()
        config = _assemble_subscriber_config(payload, channel_type)
        try:
            sub = tm.subscribe(
                slug,
                channel_type=channel_type,
                config=config,
                subscriber_name=subscriber_name,
                require_public=False,
            )
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        return _serialize_subscriber(sub, tm, request, reveal_secrets=reveal_secrets)

    @protected.delete("/api/v1/topics/{slug}/subscribers/{sub_id}", tags=["topics"])
    async def delete_topic_subscriber_endpoint(
        slug: str, sub_id: str, request: Request
    ) -> Dict[str, Any]:
        tm: TopicManager = request.app.state.topic_manager
        sub = tm.get_subscriber(sub_id)
        if sub is None or sub.topic_slug != slug:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Subscriber '{sub_id}' not found under topic '{slug}'.",
            )
        tm.delete_subscriber(sub_id)
        return {"deleted": True, "id": sub_id, "topic_slug": slug}

    # --- Stage 8: Interactive NAT-Free Bridges & ChatOps (Fixed routes BEFORE {bridge_name}) ---

    @protected.get("/api/v1/bridges/status", tags=["bridges"])
    async def get_all_bridges_status_endpoint(request: Request) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        return await rb.get_status_async()

    @protected.put("/api/v1/bridges/chatops/config", tags=["bridges"])
    async def update_chatops_config_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        st: OmniPushStorage = request.app.state.storage
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        if "chatops_enabled" in payload:
            st.set_setting("chatops_enabled", bool(payload["chatops_enabled"]))
        elif "enabled" in payload:
            st.set_setting("chatops_enabled", bool(payload["enabled"]))
        return {
            "chatops_enabled": rb.chatops_router.is_chatops_enabled(),
            "status": rb.get_status(),
        }

    @protected.post("/api/v1/bridges/wechat-clawbot/qrcode", tags=["bridges"])
    async def get_wechat_clawbot_qrcode_endpoint(request: Request) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        return await rb.wechat_clawbot.get_qrcode()

    @protected.get("/api/v1/bridges/wechat-clawbot/qrcode-status", tags=["bridges"])
    async def poll_wechat_clawbot_qrcode_status_endpoint(
        request: Request,
        qrcode: str = Query(...),
    ) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        return await rb.wechat_clawbot.poll_qrcode_status(qrcode)

    @protected.post("/api/v1/bridges/tailscale/start", tags=["bridges"])
    async def start_tailscale_funnel_endpoint(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        st: OmniPushStorage = request.app.state.storage
        body_dict = payload if isinstance(payload, dict) else {}
        raw_port = body_dict.get("port")
        if raw_port in (None, ""):
            req_host = (request.url.hostname or "").lower()
            req_port = request.url.port
            if (
                req_port
                and req_port not in (80, 443)
                and req_host in ("127.0.0.1", "localhost", "::1")
            ):
                port = int(req_port)
            else:
                port = 8765
        else:
            try:
                port = int(raw_port)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="端口号必须是 1~65535 之间的整数。",
                ) from exc
        if port < 1 or port > 65535:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="端口号必须在 1~65535 之间。",
            )
        custom_bin = str(body_dict.get("custom_bin") or "").strip()
        try:
            if custom_bin:
                ts_st = await rb.tailscale_manager.start(
                    port=port, custom_bin=custom_bin
                )
            else:
                ts_st = await rb.tailscale_manager.start(port=port)
        except RuntimeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        pub_val = st.get_setting("public_base_url", "")
        return {
            "ok": True,
            "tailscale": ts_st,
            "public_base_url": "" if pub_val is None else str(pub_val),
            "status": rb.get_status(),
        }

    @protected.post("/api/v1/bridges/tailscale/stop", tags=["bridges"])
    async def stop_tailscale_funnel_endpoint(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        st: OmniPushStorage = request.app.state.storage
        body_dict = payload if isinstance(payload, dict) else {}
        custom_bin = str(body_dict.get("custom_bin") or "").strip()
        if custom_bin:
            ts_st = await rb.tailscale_manager.stop(custom_bin=custom_bin)
        else:
            ts_st = await rb.tailscale_manager.stop()
        pub_val = st.get_setting("public_base_url", "")
        return {
            "ok": True,
            "tailscale": ts_st,
            "public_base_url": "" if pub_val is None else str(pub_val),
            "status": rb.get_status(),
        }

    @protected.put("/api/v1/bridges/{bridge_name}", tags=["bridges"])
    async def update_interactive_bridge_endpoint(
        bridge_name: str, payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        normalized_name = bridge_name.strip().lower().replace("-", "_")
        try:
            return rb.update_bridge_config(normalized_name, payload)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc

    @protected.post("/api/v1/bridges/{bridge_name}/trust-last-sender", tags=["bridges"])
    async def trust_last_bridge_sender_endpoint(
        bridge_name: str, request: Request
    ) -> Dict[str, Any]:
        rb: RemoteAccessBridge = request.app.state.remote_bridge
        try:
            return rb.trust_last_sender(bridge_name)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    # --- Stage 9: Zero-Code Active Watchers ---

    @protected.get(
        "/api/v1/watchers", response_model=List[WatcherItem], tags=["watchers"]
    )
    async def list_watchers_endpoint(
        request: Request,
        enabled_only: bool = Query(default=False),
    ) -> List[WatcherItem]:
        wm: WatcherManager = request.app.state.watcher_manager
        return wm.list_watchers(enabled_only=enabled_only)

    @protected.post(
        "/api/v1/watchers", response_model=WatcherItem, tags=["watchers"]
    )
    async def create_watcher_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> WatcherItem:
        wm: WatcherManager = request.app.state.watcher_manager
        try:
            return wm.save_watcher(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @protected.post("/api/v1/watchers/preview-target", tags=["watchers"])
    async def preview_watcher_target_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        wm: WatcherManager = request.app.state.watcher_manager
        body = payload if isinstance(payload, dict) else {}
        watcher_type = str(body.get("watcher_type") or "").strip()
        url = str(body.get("url") or "").strip()
        try:
            return await wm.preview_target(watcher_type=watcher_type, url=url)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"读取目标网址失败：{exc}",
            ) from exc

    @protected.put(
        "/api/v1/watchers/{watcher_id}", response_model=WatcherItem, tags=["watchers"]
    )
    async def update_watcher_endpoint(
        watcher_id: str, payload: Dict[str, Any], request: Request
    ) -> WatcherItem:
        wm: WatcherManager = request.app.state.watcher_manager
        existing = wm.get_watcher(watcher_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Watcher '{watcher_id}' not found.",
            )
        merged = {**existing.model_dump(mode="json"), **payload, "id": watcher_id}
        try:
            return wm.save_watcher(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @protected.delete("/api/v1/watchers/{watcher_id}", tags=["watchers"])
    async def delete_watcher_endpoint(
        watcher_id: str, request: Request
    ) -> Dict[str, Any]:
        wm: WatcherManager = request.app.state.watcher_manager
        deleted = wm.delete_watcher(watcher_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Watcher '{watcher_id}' not found.",
            )
        return {"deleted": True, "id": watcher_id}

    @protected.post("/api/v1/watchers/{watcher_id}/check", tags=["watchers"])
    async def check_watcher_now_endpoint(
        watcher_id: str,
        request: Request,
        force_notify: bool = Query(default=False),
        dry_run: bool = Query(default=False),
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        wm: WatcherManager = request.app.state.watcher_manager
        body = payload if isinstance(payload, dict) else {}
        eff_force = bool(body.get("force_notify", force_notify))
        eff_dry = bool(body.get("dry_run", dry_run))
        try:
            return await wm.check_watcher(
                watcher_id, force_notify=eff_force, dry_run=eff_dry
            )
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Watcher '{watcher_id}' not found.",
            ) from exc

    # --- Stage 10.1: Whitelisted Auto-Remediation Runbooks ---

    @protected.get(
        "/api/v1/runbooks", response_model=List[RunbookItem], tags=["runbooks"]
    )
    async def list_runbooks_endpoint(
        request: Request,
        enabled_only: bool = Query(default=False),
    ) -> List[RunbookItem]:
        re_exec: RunbookExecutor = request.app.state.runbook_executor
        return re_exec.list_runbooks(enabled_only=enabled_only)

    @protected.post(
        "/api/v1/runbooks", response_model=RunbookItem, tags=["runbooks"]
    )
    async def create_runbook_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> RunbookItem:
        re_exec: RunbookExecutor = request.app.state.runbook_executor
        try:
            return re_exec.save_runbook(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @protected.put(
        "/api/v1/runbooks/{runbook_id}", response_model=RunbookItem, tags=["runbooks"]
    )
    async def update_runbook_endpoint(
        runbook_id: str, payload: Dict[str, Any], request: Request
    ) -> RunbookItem:
        re_exec: RunbookExecutor = request.app.state.runbook_executor
        existing = re_exec.get_runbook(runbook_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Runbook '{runbook_id}' not found.",
            )
        merged = {**existing.model_dump(mode="json"), **payload, "id": runbook_id}
        try:
            return re_exec.save_runbook(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @protected.delete("/api/v1/runbooks/{runbook_id}", tags=["runbooks"])
    async def delete_runbook_endpoint(
        runbook_id: str, request: Request
    ) -> Dict[str, Any]:
        re_exec: RunbookExecutor = request.app.state.runbook_executor
        deleted = re_exec.delete_runbook(runbook_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Runbook '{runbook_id}' not found.",
            )
        return {"deleted": True, "id": runbook_id}

    @protected.post("/api/v1/runbooks/{runbook_id}/execute", tags=["runbooks"])
    async def execute_runbook_endpoint(
        runbook_id: str,
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        re_exec: RunbookExecutor = request.app.state.runbook_executor
        body = payload if isinstance(payload, dict) else {}
        triggered_by = str(body.get("triggered_by") or "manual_api").strip() or "manual_api"
        origin_msg_id = body.get("origin_message_id")
        push_report = bool(body.get("push_report", True))
        allow_disabled = bool(body.get("allow_disabled", False))
        try:
            result = await re_exec.execute(
                runbook_id,
                triggered_by=triggered_by,
                origin_message_id=str(origin_msg_id) if origin_msg_id else None,
                push_report=push_report,
                allow_disabled=allow_disabled,
            )
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return result.model_dump(mode="json")

    # --- Stage 10.2: MCP Security Guard Upstreams ---

    def _serialize_mcp_upstream(
        upstream: MCPUpstreamConfig,
        request: Request,
        reveal_secrets: bool = False,
    ) -> Dict[str, Any]:
        mgr: ApprovalManager = request.app.state.approval_manager
        req_base = str(request.base_url).rstrip("/")
        base_url = mgr.resolve_base_url(req_base)
        masked = _mask_mcp_upstream(upstream, reveal_secrets=reveal_secrets)
        return {
            **masked.model_dump(mode="json"),
            "proxy_url": f"{base_url}/mcp/proxy/{upstream.id}",
        }

    @protected.get("/api/v1/mcp-guard/upstreams", tags=["mcp-guard"])
    async def list_mcp_guard_upstreams_endpoint(
        request: Request,
        enabled_only: bool = Query(default=False),
        reveal_secrets: bool = Query(default=False),
    ) -> List[Dict[str, Any]]:
        guard_mgr: MCPGuardManager = request.app.state.mcp_guard_manager
        return [
            _serialize_mcp_upstream(up, request, reveal_secrets=reveal_secrets)
            for up in guard_mgr.list_upstreams(enabled_only=enabled_only)
        ]

    @protected.post("/api/v1/mcp-guard/upstreams", tags=["mcp-guard"])
    async def create_mcp_guard_upstream_endpoint(
        payload: Dict[str, Any],
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        guard_mgr: MCPGuardManager = request.app.state.mcp_guard_manager
        try:
            saved = guard_mgr.save_upstream(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _serialize_mcp_upstream(saved, request, reveal_secrets=reveal_secrets)

    @protected.put("/api/v1/mcp-guard/upstreams/{upstream_id}", tags=["mcp-guard"])
    async def update_mcp_guard_upstream_endpoint(
        upstream_id: str,
        payload: Dict[str, Any],
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> Dict[str, Any]:
        guard_mgr: MCPGuardManager = request.app.state.mcp_guard_manager
        existing = guard_mgr.get_upstream(upstream_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"MCP guard upstream '{upstream_id}' not found.",
            )
        patched = dict(payload)
        if "env" in patched and isinstance(patched["env"], dict):
            patched["env"] = _restore_masked_mcp_mapping(patched["env"], existing.env)
        if "http_headers" in patched and isinstance(patched["http_headers"], dict):
            patched["http_headers"] = _restore_masked_mcp_mapping(
                patched["http_headers"], existing.http_headers
            )
        merged = {**existing.model_dump(mode="json"), **patched, "id": upstream_id}
        try:
            saved = guard_mgr.save_upstream(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _serialize_mcp_upstream(saved, request, reveal_secrets=reveal_secrets)

    @protected.delete("/api/v1/mcp-guard/upstreams/{upstream_id}", tags=["mcp-guard"])
    async def delete_mcp_guard_upstream_endpoint(
        upstream_id: str, request: Request
    ) -> Dict[str, Any]:
        guard_mgr: MCPGuardManager = request.app.state.mcp_guard_manager
        deleted = guard_mgr.delete_upstream(upstream_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"MCP guard upstream '{upstream_id}' not found.",
            )
        return {"deleted": True, "id": upstream_id}

    # --- Stage 12: No-Public-IP Permanent Inboxes (Cloud Mailbox & IMAP Email) ---

    @protected.get("/api/v1/inboxes/status", tags=["inboxes"])
    async def get_inboxes_status_endpoint(request: Request) -> Dict[str, Any]:
        im: InboxManager = request.app.state.inbox_manager
        return im.get_status()

    @protected.put("/api/v1/inboxes/cloud-mailbox", tags=["inboxes"])
    async def update_cloud_mailbox_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        im: InboxManager = request.app.state.inbox_manager
        try:
            return im.cloud_mailbox.update_config(payload)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    @protected.post("/api/v1/inboxes/cloud-mailbox/generate", tags=["inboxes"])
    async def generate_cloud_mailbox_code_endpoint(request: Request) -> Dict[str, Any]:
        im: InboxManager = request.app.state.inbox_manager
        result = im.cloud_mailbox.generate_inbox_code()
        if isinstance(result, dict):
            return result
        return {"ok": True, "inbox_code": str(result)}

    @protected.put("/api/v1/inboxes/imap", tags=["inboxes"])
    async def update_imap_inbox_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        im: InboxManager = request.app.state.inbox_manager
        try:
            return im.imap_email.update_config(payload)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    @protected.post("/api/v1/inboxes/imap/test", tags=["inboxes"])
    async def test_imap_inbox_connection_endpoint(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        im: InboxManager = request.app.state.inbox_manager
        body_dict = payload if isinstance(payload, dict) else {}
        try:
            result = await im.imap_email.test_connection(body_dict)
        except HTTPException:
            raise
        except Exception as exc:
            raw_err = str(exc).strip()
            if raw_err and any("\u4e00" <= ch <= "\u9fff" for ch in raw_err):
                detail = raw_err
            elif raw_err:
                detail = f"邮箱连接测试失败，请检查服务器地址、端口或授权码：{raw_err}"
            else:
                detail = "邮箱连接测试失败，请检查服务器地址、端口或授权码。"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=detail,
            ) from exc

        if isinstance(result, dict) and result.get("ok") is False:
            raw_err = str(
                result.get("detail")
                or result.get("error")
                or result.get("message")
                or ""
            ).strip()
            if raw_err and any("\u4e00" <= ch <= "\u9fff" for ch in raw_err):
                detail = raw_err
            elif raw_err:
                detail = f"邮箱连接测试失败：{raw_err}"
            else:
                detail = "邮箱连接测试失败，请检查邮箱账号、授权码和网络状态。"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=detail,
            )
        return result

    # --- Stage 13: SMTP Relay (Multi-Password Credential Isolation & Multi-Upstream Mail Gateway) ---

    @protected.get("/api/v1/smtp-relay/status", tags=["smtp-relay"])
    async def get_smtp_relay_status_endpoint(request: Request) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        return sr.get_status()

    @protected.put("/api/v1/smtp-relay/config", tags=["smtp-relay"])
    async def update_smtp_relay_config_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        try:
            return await sr.update_config(payload)
        except (ValueError, ValidationError, OSError, RuntimeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    @protected.get("/api/v1/smtp-relay/upstreams", tags=["smtp-relay"])
    async def list_smtp_relay_upstreams_endpoint(
        request: Request,
        reveal_secrets: bool = Query(default=False),
    ) -> List[Dict[str, Any]]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        return sr.list_upstreams(reveal_secrets=reveal_secrets)

    @protected.post(
        "/api/v1/smtp-relay/upstreams",
        status_code=status.HTTP_201_CREATED,
        tags=["smtp-relay"],
    )
    async def create_smtp_relay_upstream_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        try:
            return sr.create_upstream(payload)
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    @protected.post(
        "/api/v1/smtp-relay/upstreams/import-channels", tags=["smtp-relay"]
    )
    async def import_smtp_relay_upstreams_endpoint(
        request: Request,
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        return sr.import_from_smtp_channels()

    @protected.post("/api/v1/smtp-relay/upstreams/test", tags=["smtp-relay"])
    async def test_smtp_relay_upstream_endpoint(
        request: Request,
        payload: Optional[Dict[str, Any]] = Body(default=None),
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        body_dict = payload if isinstance(payload, dict) else {}
        try:
            result = await sr.test_upstream(body_dict)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"发件邮箱连接测试失败：{exc}",
            ) from exc

        if isinstance(result, dict) and result.get("ok") is False:
            detail = str(
                result.get("detail")
                or result.get("error")
                or result.get("message")
                or "发件邮箱连接测试失败，请检查服务器、端口或授权码。"
            ).strip()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=detail,
            )
        return result

    @protected.put(
        "/api/v1/smtp-relay/upstreams/{upstream_id}", tags=["smtp-relay"]
    )
    async def update_smtp_relay_upstream_endpoint(
        upstream_id: str, payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        try:
            return sr.update_upstream(upstream_id, payload)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"发件邮箱出口 '{upstream_id}' 不存在。",
            ) from exc
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    @protected.delete(
        "/api/v1/smtp-relay/upstreams/{upstream_id}", tags=["smtp-relay"]
    )
    async def delete_smtp_relay_upstream_endpoint(
        upstream_id: str, request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        deleted = sr.delete_upstream(upstream_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"发件邮箱出口 '{upstream_id}' 不存在。",
            )
        return {"deleted": True, "id": upstream_id}

    @protected.get("/api/v1/smtp-relay/accounts", tags=["smtp-relay"])
    async def list_smtp_relay_accounts_endpoint(
        request: Request,
    ) -> List[Dict[str, Any]]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        return sr.list_accounts()

    @protected.post(
        "/api/v1/smtp-relay/accounts",
        status_code=status.HTTP_201_CREATED,
        tags=["smtp-relay"],
    )
    async def create_smtp_relay_account_endpoint(
        payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        try:
            account, password = sr.create_account(payload)
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        return {"account": account, "password": password}

    @protected.put(
        "/api/v1/smtp-relay/accounts/{account_id}", tags=["smtp-relay"]
    )
    async def update_smtp_relay_account_endpoint(
        account_id: str, payload: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        try:
            return sr.update_account(account_id, payload)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"独立发信密码 '{account_id}' 不存在。",
            ) from exc
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    @protected.post(
        "/api/v1/smtp-relay/accounts/{account_id}/rotate", tags=["smtp-relay"]
    )
    async def rotate_smtp_relay_account_password_endpoint(
        account_id: str, request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        try:
            account, password = sr.rotate_account_password(account_id)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"独立发信密码 '{account_id}' 不存在。",
            ) from exc
        return {"account": account, "password": password}

    @protected.delete(
        "/api/v1/smtp-relay/accounts/{account_id}", tags=["smtp-relay"]
    )
    async def delete_smtp_relay_account_endpoint(
        account_id: str, request: Request
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        deleted = sr.delete_account(account_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"独立发信密码 '{account_id}' 不存在。",
            )
        return {"deleted": True, "id": account_id}

    @protected.get("/api/v1/smtp-relay/logs", tags=["smtp-relay"])
    async def list_smtp_relay_logs_endpoint(
        request: Request,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        account_id: Optional[str] = Query(default=None),
        status_filter: Optional[str] = Query(default=None, alias="status"),
    ) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        return sr.list_logs(
            limit=limit,
            offset=offset,
            account_id=account_id,
            status=status_filter,
        )

    @protected.delete("/api/v1/smtp-relay/logs", tags=["smtp-relay"])
    async def clear_smtp_relay_logs_endpoint(request: Request) -> Dict[str, Any]:
        _require_admin_auth(request)
        sr: SmtpRelayManager = request.app.state.smtp_relay_manager
        return {"cleared": sr.clear_logs()}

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
