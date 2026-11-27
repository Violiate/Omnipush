from __future__ import annotations

import asyncio
import json
import logging
import os
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple, Union

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.mcp.protocol")

from omnipush import __version__
from omnipush.agent.orchestrator import AgentOrchestrator
from omnipush.channels.base import get_shared_ssl_context
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    ApprovalInputField,
    MessageFormat,
    MessageLevel,
    PushMessage,
)
from omnipush.server.approvals import (
    ApprovalConflictError,
    ApprovalManager,
    ApprovalNotFoundError,
    render_approval_html,
    render_approval_not_found_html,
)
from omnipush.server.auth import mask_channel_instance, resolve_configured_api_key
from omnipush.storage import OmniPushStorage

SUPPORTED_PROTOCOL_VERSIONS: Tuple[str, ...] = ("2024-11-05", "2025-03-26")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_GATEWAY_URL = "http://127.0.0.1:8765"

# Standard JSON-RPC 2.0 Error Codes
JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603


class JsonRpcError(Exception):
    """Structured JSON-RPC 2.0 protocol error."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class _EphemeralApprovalHTTPServer:
    """
    Lightweight stdlib `asyncio.start_server` HTTP listener spawned on-demand when `ask_human_decision`
    is invoked in standalone `stdio` mode without a running OmniPush gateway process.
    Serves `/approve/{token}` and `/approve/{token}/decide` on `127.0.0.1:0` and cleans up automatically.
    """

    def __init__(
        self,
        approval_manager: ApprovalManager,
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        self.approval_manager = approval_manager
        self.host = host
        self.port = port
        self._server: Optional[asyncio.AbstractServer] = None
        self.bound_port: int = 0

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.bound_port}"

    async def start(self) -> "_EphemeralApprovalHTTPServer":
        self._server = await asyncio.start_server(
            self._handle_client, host=self.host, port=self.port
        )
        sockets = self._server.sockets or []
        if sockets:
            self.bound_port = int(sockets[0].getsockname()[1])
        return self

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def __aenter__(self) -> "_EphemeralApprovalHTTPServer":
        return await self.start()

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            header_data = await asyncio.wait_for(
                reader.readuntil(b"\r\n\r\n"), timeout=10.0
            )
        except Exception:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return

        try:
            header_text = header_data.decode("latin-1", errors="replace")
            lines = header_text.split("\r\n")
            req_line = lines[0].split(" ")
            if len(req_line) < 2:
                await self._write_response(writer, 400, "text/plain", b"Bad Request")
                return

            method = req_line[0].upper()
            raw_target = req_line[1]
            parsed_url = urllib.parse.urlparse(raw_target)
            path = parsed_url.path

            headers: Dict[str, str] = {}
            for hline in lines[1:]:
                if ":" in hline:
                    k, v = hline.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            content_len = int(headers.get("content-length") or 0)
            body_bytes = b""
            if content_len > 0:
                body_bytes = await asyncio.wait_for(
                    reader.readexactly(min(content_len, 65536)), timeout=10.0
                )

            await self._dispatch_http(writer, method, path, headers, body_bytes)
        except Exception as exc:
            err_json = json.dumps({"detail": str(exc)}, ensure_ascii=False).encode("utf-8")
            await self._write_response(writer, 500, "application/json; charset=utf-8", err_json)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _dispatch_http(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        path: str,
        headers: Dict[str, str],
        body_bytes: bytes,
    ) -> None:
        parts = [p for p in path.strip("/").split("/") if p]
        if len(parts) == 2 and parts[0] == "media" and method == "GET":
            token = urllib.parse.unquote(parts[1])
            try:
                from omnipush.media import MediaManager

                mm = MediaManager(storage=self.approval_manager.storage)
                located = mm.get_media_file(token)
            except Exception:
                located = None
            if located is None:
                await self._write_response(
                    writer,
                    404,
                    "application/json; charset=utf-8",
                    b'{"detail":"Media not found"}',
                )
                return
            file_path, _fname, mime_type = located
            await self._write_response(
                writer, 200, mime_type or "application/octet-stream", file_path.read_bytes()
            )
            return

        if len(parts) == 2 and parts[0] == "approve" and method == "GET":
            token = urllib.parse.unquote(parts[1])
            record = self.approval_manager.get_approval_by_token(token)
            if record is None:
                html_404 = render_approval_not_found_html().encode("utf-8")
                await self._write_response(writer, 404, "text/html; charset=utf-8", html_404)
                return
            html_ok = render_approval_html(record).encode("utf-8")
            await self._write_response(writer, 200, "text/html; charset=utf-8", html_ok)
            return

        if (
            len(parts) == 3
            and parts[0] == "approve"
            and parts[2] == "decide"
            and method == "POST"
        ):
            token = urllib.parse.unquote(parts[1])
            raw_text = body_bytes.decode("utf-8", errors="replace").strip()
            ctype = headers.get("content-type", "").lower()
            decision = ""
            comment: Optional[str] = None
            input_values: Optional[Dict[str, Any]] = None

            if "application/json" in ctype or raw_text.startswith("{"):
                parsed_body = json.loads(raw_text or "{}")
                decision = str(parsed_body.get("decision") or "").strip()
                raw_c = parsed_body.get("comment")
                comment = str(raw_c).strip() if raw_c else None
                raw_iv = parsed_body.get("input_values")
                if isinstance(raw_iv, dict):
                    input_values = raw_iv
            else:
                qs = urllib.parse.parse_qs(raw_text, keep_blank_values=True)
                decision = str((qs.get("decision") or [""])[0]).strip()
                raw_c2 = (qs.get("comment") or [None])[0]
                comment = str(raw_c2).strip() if raw_c2 else None

            if not decision:
                await self._write_response(
                    writer,
                    422,
                    "application/json; charset=utf-8",
                    json.dumps({"detail": "Field 'decision' is required."}).encode("utf-8"),
                )
                return

            try:
                updated = await self.approval_manager.decide(
                    identifier=token,
                    decision=decision,
                    comment=comment,
                    by_token=True,
                    input_values=input_values,
                )
                await self._write_response(
                    writer,
                    200,
                    "application/json; charset=utf-8",
                    updated.model_dump_json().encode("utf-8"),
                )
            except ApprovalNotFoundError as exc:
                await self._write_response(
                    writer,
                    404,
                    "application/json; charset=utf-8",
                    json.dumps({"detail": str(exc)}).encode("utf-8"),
                )
            except ApprovalConflictError as exc:
                await self._write_response(
                    writer,
                    409,
                    "application/json; charset=utf-8",
                    json.dumps({"detail": str(exc)}).encode("utf-8"),
                )
            except ValueError as exc:
                await self._write_response(
                    writer,
                    422,
                    "application/json; charset=utf-8",
                    json.dumps({"detail": str(exc)}).encode("utf-8"),
                )
            return

        await self._write_response(
            writer,
            404,
            "application/json; charset=utf-8",
            b'{"detail":"Not Found"}',
        )

    @staticmethod
    async def _write_response(
        writer: asyncio.StreamWriter,
        status_code: int,
        content_type: str,
        body: bytes,
    ) -> None:
        reasons = {
            200: "OK",
            400: "Bad Request",
            404: "Not Found",
            409: "Conflict",
            422: "Unprocessable Entity",
            500: "Internal Server Error",
        }
        reason = reasons.get(status_code, "OK")
        head = (
            f"HTTP/1.1 {status_code} {reason}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("latin-1")
        writer.write(head + body)
        await writer.drain()


MCP_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "name": "send_notification",
        "description": (
            "发送多渠道推送通知（Send a multi-channel notification via OmniPush）。"
            "支持 Markdown/HTML/纯文本、告警级别路由、指定渠道或策略组，以及可选触发 AI 排障分析。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "通知标题（Notification title）",
                    "default": "OmniPush MCP 通知",
                },
                "content": {
                    "type": "string",
                    "description": "通知正文内容，支持 Markdown（Notification body content）",
                },
                "level": {
                    "type": "string",
                    "enum": ["debug", "info", "success", "warning", "error", "critical"],
                    "description": "通知重要级别（Severity level，critical 可穿透免打扰）",
                    "default": "info",
                },
                "format": {
                    "type": "string",
                    "enum": ["text", "markdown", "html"],
                    "description": "正文格式（Body format）",
                    "default": "markdown",
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：指定推送渠道 ID、名称或类型列表",
                },
                "profile": {
                    "type": "string",
                    "description": "可选：指定路由策略组名称（Routing profile name）",
                },
                "url": {
                    "type": "string",
                    "description": "可选：点击跳转链接（Optional jump URL）",
                },
                "analyze": {
                    "type": "boolean",
                    "description": "是否按需触发 AI Agent 排障诊断（Trigger AI diagnosis）",
                    "default": False,
                },
            },
            "required": ["content"],
        },
    },
    {
        "name": "ask_human_decision",
        "description": (
            "向人类管理员手机/IM 发送带远程审批卡片链接的交互式确认请求，并异步挂起等待人类点击批复"
            "（Human-in-the-Loop remote approval: sends mobile approval link and suspends until decided or timeout）。"
            "适用于高危部署、删库变更、生产回滚等需人工授权的关键操作。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "待审批事项标题（Approval request title）",
                },
                "description": {
                    "type": "string",
                    "description": "审批背景说明，支持 Markdown（Detailed context in Markdown）",
                    "default": "",
                },
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选审批按钮列表（Decision options，默认 ['approve', 'reject']）",
                    "default": ["approve", "reject"],
                },
                "requester": {
                    "type": "string",
                    "description": "发起方标识（Requester identifier）",
                    "default": "mcp-agent",
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：指定接收审批通知的渠道列表",
                },
                "profile": {
                    "type": "string",
                    "description": "可选：指定路由策略组名称",
                },
                "timeout_seconds": {
                    "type": "number",
                    "description": "最长挂起等待秒数（Max wait seconds，默认 300）",
                    "default": 300,
                },
            },
            "required": ["title"],
        },
    },
    {
        "name": "list_push_channels",
        "description": (
            "列出所有已配置的推送渠道实例（敏感密钥已脱敏）及智能路由策略组"
            "（List all configured push channels with masked secrets and routing profiles）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled_only": {
                    "type": "boolean",
                    "description": "仅返回已启用的渠道（Only enabled channels）",
                    "default": False,
                },
            },
        },
    },
    {
        "name": "get_recent_notifications",
        "description": (
            "查询近期推送历史记录与 AI 诊断结论（Query recent push notifications and AI diagnoses）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "返回最大条数（1~100，默认 20）",
                    "default": 20,
                },
                "level": {
                    "type": "string",
                    "description": "按级别过滤（debug/info/success/warning/error/critical）",
                },
                "search": {
                    "type": "string",
                    "description": "按标题或正文关键词搜索",
                },
            },
        },
    },
    {
        "name": "flush_dnd_digest",
        "description": (
            "立即排空并合并发送免打扰队列中暂存的所有通知摘要"
            "（Flush and dispatch consolidated digest of queued Do-Not-Disturb notifications）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "可选：自定义汇总通知标题",
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：指定汇总投递渠道",
                },
                "profile": {
                    "type": "string",
                    "description": "可选：指定汇总路由策略组",
                },
            },
        },
    },
    {
        "name": "trigger_agent_diagnosis",
        "description": (
            "对指定历史消息 ID 或传入的告警标题与内容立即执行 AI Agent 排障诊断并返回报告"
            "（Trigger immediate AI Agent troubleshooting diagnosis for a message_id or ad-hoc alert）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "message_id": {
                    "type": "string",
                    "description": "可选：已有推送记录的 message_id",
                },
                "title": {
                    "type": "string",
                    "description": "当未提供 message_id 时，待分析的告警标题",
                    "default": "MCP 告警诊断请求",
                },
                "content": {
                    "type": "string",
                    "description": "当未提供 message_id 时，待分析的告警详情正文",
                },
                "level": {
                    "type": "string",
                    "enum": ["debug", "info", "success", "warning", "error", "critical"],
                    "description": "告警级别（默认 error）",
                    "default": "error",
                },
                "push_followup": {
                    "type": "boolean",
                    "description": "诊断完成后是否同步推送报告通知（默认 false）",
                    "default": False,
                },
            },
        },
    },
    {
        "name": "ask_human_input",
        "description": (
            "向人类手机网页或免公网双向聊天框发送带动态表单与可选截图/二维码的交互请求，并异步挂起等待人类填写提交"
            "（Human-in-the-Loop structured input & captcha relay: sends optional images and input form fields, "
            "suspending until the human fills and submits values or times out）。"
            "适用于自动化登录验证码接力、二维码扫码确认、生产配置参数回填等场景。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "请求人类填写的事项标题（Request title）",
                },
                "description": {
                    "type": "string",
                    "description": "背景说明，支持 Markdown（Context description in Markdown）",
                    "default": "",
                },
                "input_fields": {
                    "type": "array",
                    "description": (
                        "期望人类填写的表单字段列表，每项包含 {key, label, field_type?, required?, placeholder?, options?}；"
                        "若省略则默认生成单个回复输入框 {key: 'answer', label: '回复内容', field_type: 'text', required: true}。"
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string"},
                            "label": {"type": "string"},
                            "field_type": {
                                "type": "string",
                                "enum": ["text", "password", "number", "select"],
                                "default": "text",
                            },
                            "required": {"type": "boolean", "default": True},
                            "placeholder": {"type": "string", "default": ""},
                            "options": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                        "required": ["key", "label"],
                    },
                },
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "提交按钮选项列表（默认 ['submit', 'reject']）",
                    "default": ["submit", "reject"],
                },
                "requester": {
                    "type": "string",
                    "description": "发起方标识（Requester identifier）",
                    "default": "mcp-agent",
                },
                "attachment_base64": {
                    "description": (
                        "可选：Base64 图片字符串（支持 data URI），或对象列表 "
                        "[{base64_data, filename?, mime_type?}]，用于在审批页居中展示验证码/二维码大图。"
                    ),
                },
                "attachment_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：本机图片文件路径列表（仅在本地 stdio 模式或 media_allowed_dirs 白名单内允许读取）。",
                },
                "timeout_seconds": {
                    "type": "number",
                    "description": "最长挂起等待秒数（默认 300）",
                    "default": 300,
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：指定推送渠道列表",
                },
                "profile": {
                    "type": "string",
                    "description": "可选：指定路由策略组名称",
                },
            },
            "required": ["title"],
        },
    },
]

TOOLS_DEFINITIONS: List[Dict[str, Any]] = MCP_TOOLS_SCHEMA

MCP_RESOURCES_LIST: List[Dict[str, Any]] = [
    {
        "uri": "omnipush://stats",
        "name": "OmniPush 网关全局统计概览 (Gateway Statistics)",
        "description": "推送总数、成功率、各级别统计、渠道数、免打扰暂存数与待审批数。",
        "mimeType": "application/json",
    },
    {
        "uri": "omnipush://channels",
        "name": "已配置推送渠道与路由策略 (Channels & Routing Profiles)",
        "description": "当前已注册的推送渠道实例（脱敏）与路由策略组列表。",
        "mimeType": "application/json",
    },
    {
        "uri": "omnipush://history/recent",
        "name": "近期推送历史与 AI 诊断记录 (Recent Notification History)",
        "description": "最近 20 条通知投递状态及关联的 AI 诊断报告。",
        "mimeType": "application/json",
    },
    {
        "uri": "omnipush://approvals/pending",
        "name": "待处理远程人工审批列表 (Pending Human Approvals)",
        "description": "所有处于 pending 状态的远程人工审批单。",
        "mimeType": "application/json",
    },
]

MCP_PROMPTS_LIST: List[Dict[str, Any]] = [
    {
        "name": "alert_triage_summary",
        "description": "生成结构化告警分级研判、根因定位与应急处置清单提示词模板",
        "arguments": [
            {
                "name": "title",
                "description": "告警标题",
                "required": True,
            },
            {
                "name": "content",
                "description": "告警详情或堆栈日志",
                "required": True,
            },
            {
                "name": "level",
                "description": "告警级别（如 error / critical）",
                "required": False,
            },
        ],
    }
]


class OmniPushMCPServer:
    """
    Native JSON-RPC 2.0 Model Context Protocol (MCP) Server for OmniPush.
    Compatible with MCP `2024-11-05` and `2025-03-26` across `stdio`, Streamable HTTP (`POST /mcp`),
    and HTTP+SSE (`GET /mcp/sse` + `POST /mcp/messages`).
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: Optional[ApprovalManager] = None,
        agent_orchestrator: Optional[AgentOrchestrator] = None,
        standalone_stdio: bool = False,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.approval_manager = approval_manager or ApprovalManager(
            storage=storage, engine=engine
        )
        self.agent_orchestrator = agent_orchestrator or AgentOrchestrator(
            storage=storage, engine=engine, attach_to_engine=False
        )
        self.standalone_stdio = standalone_stdio
        self.http_client = http_client

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 Envelope Dispatcher
    # ------------------------------------------------------------------
    @staticmethod
    def _build_error_response(
        req_id: Any, code: int, message: str, data: Any = None
    ) -> Dict[str, Any]:
        err_obj: Dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err_obj["data"] = data
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": err_obj,
        }

    async def handle_raw_payload(
        self,
        payload: Any,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Union[Dict[str, Any], List[Dict[str, Any]]]]:
        """
        Process a parsed JSON-RPC 2.0 request (single object or batch array).
        Returns `None` for notifications (no `id`), a response `dict` for single calls,
        or a `list` of response dicts for non-empty batch responses.
        """
        if isinstance(payload, list):
            if not payload:
                return self._build_error_response(
                    None, JSONRPC_INVALID_REQUEST, "Empty JSON-RPC batch array."
                )
            responses = await asyncio.gather(
                *(self._handle_single_message(item, context=context) for item in payload)
            )
            filtered = [r for r in responses if r is not None]
            return filtered if filtered else None

        if isinstance(payload, dict):
            return await self._handle_single_message(payload, context=context)

        return self._build_error_response(
            None, JSONRPC_INVALID_REQUEST, "JSON-RPC payload must be an object or array."
        )

    async def _handle_single_message(
        self,
        msg: Any,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(msg, dict):
            return self._build_error_response(
                None, JSONRPC_INVALID_REQUEST, "Invalid JSON-RPC request item."
            )

        is_notification = "id" not in msg or msg["id"] is None and str(
            msg.get("method") or ""
        ).startswith("notifications/")
        req_id = msg.get("id")

        if msg.get("jsonrpc") != "2.0":
            if "id" not in msg:
                return None
            return self._build_error_response(
                req_id, JSONRPC_INVALID_REQUEST, "Field 'jsonrpc' must equal '2.0'."
            )

        method = msg.get("method")
        if not isinstance(method, str) or not method.strip():
            if "id" not in msg:
                return None
            return self._build_error_response(
                req_id, JSONRPC_INVALID_REQUEST, "Field 'method' must be a non-empty string."
            )

        params = msg.get("params")
        if params is not None and not isinstance(params, dict):
            if is_notification:
                return None
            return self._build_error_response(
                req_id, JSONRPC_INVALID_PARAMS, "Field 'params' must be an object."
            )
        safe_params: Dict[str, Any] = params or {}

        # Handle Notifications (no response body)
        if "id" not in msg:
            await self._handle_notification(method, safe_params)
            return None

        try:
            result = await self._dispatch_method(method, safe_params, context=context)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": result,
            }
        except JsonRpcError as jerr:
            return self._build_error_response(req_id, jerr.code, jerr.message, jerr.data)
        except Exception as exc:
            logger.warning(f"MCP internal error on method '{method}': {exc}")
            return self._build_error_response(
                req_id, JSONRPC_INTERNAL_ERROR, f"{type(exc).__name__}: {exc}"
            )

    async def _handle_notification(
        self, method: str, params: Dict[str, Any]
    ) -> None:
        # Standard MCP lifecycle notifications (`notifications/initialized`, `notifications/cancelled`, etc.)
        logger.debug(f"Received MCP notification: {method}")

    async def _dispatch_method(
        self,
        method: str,
        params: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if method == "initialize":
            requested_ver = str(params.get("protocolVersion") or "").strip()
            negotiated = (
                requested_ver
                if requested_ver in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {
                    "name": "omnipush-mcp",
                    "version": __version__,
                },
            }

        if method == "ping":
            return {}

        if method == "tools/list":
            return {"tools": MCP_TOOLS_SCHEMA}

        if method == "tools/call":
            return await self._handle_tools_call(params, context=context)

        if method == "resources/list":
            return {"resources": MCP_RESOURCES_LIST}

        if method == "resources/read":
            return self._handle_resources_read(params, context=context)

        if method == "prompts/list":
            return {"prompts": MCP_PROMPTS_LIST}

        if method == "prompts/get":
            return self._handle_prompts_get(params)

        raise JsonRpcError(
            JSONRPC_METHOD_NOT_FOUND, f"MCP method not found: '{method}'."
        )

    # ------------------------------------------------------------------
    # MCP Resources & Prompts
    # ------------------------------------------------------------------
    def _compute_stats_dict(self) -> Dict[str, Any]:
        total = self.storage.count_history()
        ok = self.storage.count_history(overall_success=True)
        channels = self.storage.list_channels(enabled_only=False)
        return {
            "total_pushes": total,
            "success_pushes": ok,
            "failed_pushes": max(0, total - ok),
            "success_rate": round((ok / total) * 100.0, 2) if total > 0 else 0.0,
            "by_level": {
                lvl.value: self.storage.count_history(level=lvl.value)
                for lvl in MessageLevel
            },
            "channels_total": len(channels),
            "channels_enabled": sum(1 for c in channels if c.enabled),
            "profiles_count": len(self.storage.list_profiles()),
            "dnd_queued_count": self.storage.count_dnd_queue(),
            "pending_approvals_count": self.approval_manager.count_pending(),
        }

    def _handle_resources_read(
        self,
        params: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        uri = str(params.get("uri") or "").strip()
        if not uri:
            raise JsonRpcError(JSONRPC_INVALID_PARAMS, "Missing 'uri' parameter.")

        base_url = str((context or {}).get("base_url") or DEFAULT_GATEWAY_URL).rstrip("/")

        if uri == "omnipush://stats":
            payload: Any = self._compute_stats_dict()
        elif uri == "omnipush://channels":
            channels = [
                mask_channel_instance(ch, reveal_secrets=False).model_dump(mode="json")
                for ch in self.storage.list_channels(enabled_only=False)
            ]
            profiles = [
                p.model_dump(mode="json") for p in self.storage.list_profiles()
            ]
            payload = {"channels": channels, "profiles": profiles}
        elif uri == "omnipush://history/recent":
            payload = {
                "total": self.storage.count_history(),
                "items": self.storage.list_history(limit=20),
            }
        elif uri == "omnipush://approvals/pending":
            pending = self.approval_manager.list_approvals(status="pending", limit=50)
            payload = [
                {
                    **r.model_dump(mode="json"),
                    "approval_url": self.approval_manager.build_approval_url(
                        r.token, base_url
                    ),
                }
                for r in pending
            ]
        else:
            raise JsonRpcError(
                JSONRPC_INVALID_PARAMS, f"Unknown resource URI: '{uri}'."
            )

        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                }
            ]
        }

    def _handle_prompts_get(self, params: Dict[str, Any]) -> Dict[str, Any]:
        name = str(params.get("name") or "").strip()
        if name != "alert_triage_summary":
            raise JsonRpcError(
                JSONRPC_INVALID_PARAMS, f"Unknown prompt template: '{name}'."
            )

        args = params.get("arguments") or {}
        title = str(args.get("title") or "未命名告警")
        content = str(args.get("content") or "（未提供详情）")
        level = str(args.get("level") or "error").upper()

        prompt_text = (
            f"请作为资深 SRE 排障专家，针对以下 `{level}` 级别告警进行研判：\n\n"
            f"**告警标题**：{title}\n"
            f"**告警详情**：\n{content}\n\n"
            "请按以下结构输出 Markdown 报告：\n"
            "1. **故障现象与根因假设**\n"
            "2. **业务影响面评估**\n"
            "3. **分步排查命令与止损修复建议**\n"
            "4. **是否需要调用 `ask_human_decision` 申请人工变更授权**"
        )
        return {
            "description": "结构化告警研判与排障摘要提示词模板",
            "messages": [
                {
                    "role": "user",
                    "content": {
                        "type": "text",
                        "text": prompt_text,
                    },
                }
            ],
        }

    # ------------------------------------------------------------------
    # MCP Six Core Tools Execution
    # ------------------------------------------------------------------
    @staticmethod
    def _tool_response(data: Any, is_error: bool = False) -> Dict[str, Any]:
        text = (
            data
            if isinstance(data, str)
            else json.dumps(data, ensure_ascii=False, indent=2)
        )
        return {
            "content": [{"type": "text", "text": text}],
            "isError": is_error,
        }

    async def _handle_tools_call(
        self,
        params: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        tool_name = str(params.get("name") or "").strip()
        if not tool_name:
            raise JsonRpcError(JSONRPC_INVALID_PARAMS, "Missing tool 'name'.")

        raw_args = params.get("arguments")
        if raw_args is not None and not isinstance(raw_args, dict):
            raise JsonRpcError(
                JSONRPC_INVALID_PARAMS, "Tool 'arguments' must be an object."
            )
        args: Dict[str, Any] = raw_args or {}

        try:
            if tool_name == "send_notification":
                return await self._tool_send_notification(args)
            if tool_name == "ask_human_decision":
                return await self._tool_ask_human_decision(args, context=context)
            if tool_name == "ask_human_input":
                return await self._tool_ask_human_input(args, context=context)
            if tool_name == "list_push_channels":
                return self._tool_list_push_channels(args)
            if tool_name == "get_recent_notifications":
                return self._tool_get_recent_notifications(args)
            if tool_name == "flush_dnd_digest":
                return await self._tool_flush_dnd_digest(args)
            if tool_name == "trigger_agent_diagnosis":
                return await self._tool_trigger_agent_diagnosis(args)
        except JsonRpcError:
            raise
        except Exception as exc:
            return self._tool_response(
                {"ok": False, "tool": tool_name, "error": f"{type(exc).__name__}: {exc}"},
                is_error=True,
            )

        raise JsonRpcError(JSONRPC_INVALID_PARAMS, f"Unknown tool: '{tool_name}'.")

    async def _tool_send_notification(self, args: Dict[str, Any]) -> Dict[str, Any]:
        content = str(args.get("content") or "").strip()
        if not content:
            return self._tool_response(
                {"ok": False, "error": "Field 'content' is required."},
                is_error=True,
            )

        title = str(args.get("title") or "OmniPush MCP 通知")
        level = MessageLevel(str(args.get("level") or "info").lower())
        fmt = MessageFormat(str(args.get("format") or "markdown").lower())
        channels = args.get("channels")
        if isinstance(channels, str):
            channels = [c.strip() for c in channels.split(",") if c.strip()]

        msg = PushMessage(
            title=title,
            content=content,
            level=level,
            format=fmt,
            channels=channels,
            profile=args.get("profile"),
            url=args.get("url"),
            analyze=bool(args.get("analyze", False)),
            source="mcp",
        )
        report = await self.engine.dispatch(msg)
        return self._tool_response(report.model_dump(mode="json"), is_error=False)

    async def _probe_live_gateway(self, gateway_url: str) -> bool:
        health_url = f"{gateway_url.rstrip('/')}/api/v1/health"
        try:
            if self.http_client is not None:
                resp = await self.http_client.get(health_url, timeout=1.5)
            else:
                async with httpx.AsyncClient(
                    timeout=1.5, verify=get_shared_ssl_context()
                ) as client:
                    resp = await client.get(health_url)
            if resp.status_code == 200:
                body = resp.json()
                return isinstance(body, dict) and body.get("service") == "omnipush"
        except Exception:
            pass
        return False

    async def _delegate_approval_to_gateway(
        self,
        gateway_url: str,
        title: str,
        description: str,
        options: List[str],
        requester: str,
        channels: Optional[List[str]],
        profile: Optional[str],
        timeout_seconds: float,
        input_fields: Optional[List[Dict[str, Any]]] = None,
        attachment_tokens: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        api_key = resolve_configured_api_key(self.storage)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        clamped_wait = max(0.1, min(float(timeout_seconds), 600.0))
        req_payload: Dict[str, Any] = {
            "title": title,
            "description": description,
            "options": options,
            "requester": requester,
            "expires_in_seconds": max(60, int(clamped_wait) + 120),
            "channels": channels,
            "profile": profile,
            "wait": True,
            "wait_timeout": clamped_wait,
        }
        if input_fields:
            req_payload["input_fields"] = input_fields
        if attachment_tokens:
            req_payload["attachment_tokens"] = attachment_tokens
        url = f"{gateway_url.rstrip('/')}/api/v1/approvals"

        if self.http_client is not None:
            resp = await self.http_client.post(
                url,
                headers=headers,
                json=req_payload,
                timeout=clamped_wait + 10.0,
            )
        else:
            async with httpx.AsyncClient(
                timeout=clamped_wait + 10.0,
                verify=get_shared_ssl_context(),
            ) as client:
                resp = await client.post(url, headers=headers, json=req_payload)

        if resp.status_code >= 400:
            raise RuntimeError(
                f"Gateway /api/v1/approvals returned HTTP {resp.status_code}: {resp.text[:300]}"
            )
        data = resp.json()
        status_val = data.get("status", "pending")
        out: Dict[str, Any] = {
            "approval_id": data.get("id"),
            "status": status_val,
            "approved": status_val == "approved",
            "decision": data.get("decision"),
            "comment": data.get("comment"),
            "timed_out": status_val in ("pending", "expired"),
            "decided_at": data.get("decided_at"),
            "approval_url": data.get("approval_url"),
            "via": "gateway",
        }
        if input_fields or "input_values" in data:
            out["input_values"] = data.get("input_values") or {}
        return out

    def _persist_input_attachments(
        self,
        attachment_base64: Any = None,
        attachment_paths: Any = None,
    ) -> List[str]:
        """Persist base64 images and/or authorized local paths via MediaManager, returning media tokens."""
        tokens: List[str] = []
        if not attachment_base64 and not attachment_paths:
            return tokens

        from omnipush.media import MediaManager

        media_mgr = MediaManager(storage=self.storage)

        b64_items: List[Dict[str, Any]] = []
        if isinstance(attachment_base64, str) and attachment_base64.strip():
            b64_items.append({"base64_data": attachment_base64.strip()})
        elif isinstance(attachment_base64, dict):
            b64_items.append(attachment_base64)
        elif isinstance(attachment_base64, list):
            for item in attachment_base64:
                if isinstance(item, str) and item.strip():
                    b64_items.append({"base64_data": item.strip()})
                elif isinstance(item, dict):
                    b64_items.append(item)

        for idx, item in enumerate(b64_items):
            b64_val = str(
                item.get("base64_data") or item.get("data") or ""
            ).strip()
            if not b64_val:
                continue
            fname = str(item.get("filename") or f"input_image_{idx + 1}.png")
            mtype = item.get("mime_type")
            meta = media_mgr.save_base64(
                b64_val,
                filename=fname,
                mime_type=str(mtype) if mtype else None,
            )
            tok = str(meta.get("token") or "").strip()
            if tok:
                tokens.append(tok)

        path_items: List[str] = []
        if isinstance(attachment_paths, str) and attachment_paths.strip():
            path_items.append(attachment_paths.strip())
        elif isinstance(attachment_paths, list):
            for p in attachment_paths:
                ps = str(p or "").strip()
                if ps:
                    path_items.append(ps)

        for local_path in path_items:
            meta = media_mgr.save_local_file(
                local_path,
                trusted_local=self.standalone_stdio,
            )
            tok = str(meta.get("token") or "").strip()
            if tok:
                tokens.append(tok)

        return tokens

    async def _tool_ask_human_input(
        self,
        args: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        title = str(args.get("title") or "").strip()
        if not title:
            return self._tool_response(
                {"ok": False, "error": "Field 'title' is required."},
                is_error=True,
            )

        description = str(args.get("description") or "")
        raw_fields = args.get("input_fields")
        parsed_fields: List[ApprovalInputField] = []
        if isinstance(raw_fields, list) and raw_fields:
            for item in raw_fields:
                if isinstance(item, ApprovalInputField):
                    parsed_fields.append(item)
                elif isinstance(item, dict):
                    parsed_fields.append(ApprovalInputField.model_validate(item))
        if not parsed_fields:
            parsed_fields = [
                ApprovalInputField(
                    key="answer",
                    label="回复内容",
                    field_type="text",
                    required=True,
                )
            ]

        raw_options = args.get("options")
        options = (
            [str(x).strip() for x in raw_options if str(x).strip()]
            if isinstance(raw_options, list) and raw_options
            else ["submit", "reject"]
        )
        requester = str(args.get("requester") or "mcp-agent").strip() or "mcp-agent"
        channels = args.get("channels")
        if isinstance(channels, str):
            channels = [c.strip() for c in channels.split(",") if c.strip()]
        profile = args.get("profile")
        timeout_seconds = max(0.05, float(args.get("timeout_seconds") or 300.0))
        expires_in = max(60, int(timeout_seconds) + 120)

        attachment_tokens = self._persist_input_attachments(
            attachment_base64=args.get("attachment_base64"),
            attachment_paths=args.get("attachment_paths"),
        )

        if self.standalone_stdio:
            candidate_gateway = (
                os.environ.get("OMNIPUSH_SERVER_URL", "").strip()
                or DEFAULT_GATEWAY_URL
            ).rstrip("/")
            if await self._probe_live_gateway(candidate_gateway):
                gw_result = await self._delegate_approval_to_gateway(
                    gateway_url=candidate_gateway,
                    title=title,
                    description=description,
                    options=options,
                    requester=requester,
                    channels=channels,
                    profile=profile,
                    timeout_seconds=timeout_seconds,
                    input_fields=[f.model_dump(mode="json") for f in parsed_fields],
                    attachment_tokens=attachment_tokens,
                )
                gw_result.setdefault("input_values", {})
                return self._tool_response(gw_result, is_error=False)

            async with _EphemeralApprovalHTTPServer(self.approval_manager) as temp_http:
                record, approval_url, push_report = (
                    await self.approval_manager.create_approval(
                        title=title,
                        description=description,
                        options=options,
                        requester=requester,
                        expires_in_seconds=expires_in,
                        channels=channels,
                        profile=profile,
                        base_url=temp_http.base_url,
                        wait=True,
                        wait_timeout=timeout_seconds,
                        input_fields=parsed_fields,
                        attachment_tokens=attachment_tokens,
                    )
                )
                return self._tool_response(
                    {
                        "approval_id": record.id,
                        "status": record.status,
                        "approved": record.status == "approved",
                        "decision": record.decision,
                        "comment": record.comment,
                        "input_values": record.input_values,
                        "attachment_tokens": record.attachment_tokens,
                        "timed_out": record.status in ("pending", "expired"),
                        "decided_at": record.decided_at,
                        "approval_url": approval_url,
                        "push_overall_success": push_report.overall_success,
                        "via": "ephemeral_local_http",
                    },
                    is_error=False,
                )

        req_base = str((context or {}).get("base_url") or DEFAULT_GATEWAY_URL).rstrip("/")
        record, approval_url, push_report = await self.approval_manager.create_approval(
            title=title,
            description=description,
            options=options,
            requester=requester,
            expires_in_seconds=expires_in,
            channels=channels,
            profile=profile,
            base_url=req_base,
            wait=True,
            wait_timeout=timeout_seconds,
            input_fields=parsed_fields,
            attachment_tokens=attachment_tokens,
        )
        return self._tool_response(
            {
                "approval_id": record.id,
                "status": record.status,
                "approved": record.status == "approved",
                "decision": record.decision,
                "comment": record.comment,
                "input_values": record.input_values,
                "attachment_tokens": record.attachment_tokens,
                "timed_out": record.status in ("pending", "expired"),
                "decided_at": record.decided_at,
                "approval_url": approval_url,
                "push_overall_success": push_report.overall_success,
            },
            is_error=False,
        )

    async def _tool_ask_human_decision(
        self,
        args: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        title = str(args.get("title") or "").strip()
        if not title:
            return self._tool_response(
                {"ok": False, "error": "Field 'title' is required."},
                is_error=True,
            )

        description = str(args.get("description") or "")
        raw_options = args.get("options")
        options = (
            [str(x).strip() for x in raw_options if str(x).strip()]
            if isinstance(raw_options, list) and raw_options
            else ["approve", "reject"]
        )
        requester = str(args.get("requester") or "mcp-agent").strip() or "mcp-agent"
        channels = args.get("channels")
        if isinstance(channels, str):
            channels = [c.strip() for c in channels.split(",") if c.strip()]
        profile = args.get("profile")
        timeout_seconds = max(0.05, float(args.get("timeout_seconds") or 300.0))
        expires_in = max(60, int(timeout_seconds) + 120)

        # In standalone stdio mode, prefer delegating to a live OmniPush gateway if reachable;
        # otherwise spin up a temporary local HTTP approval listener for `/approve/{token}`.
        if self.standalone_stdio:
            candidate_gateway = (
                os.environ.get("OMNIPUSH_SERVER_URL", "").strip()
                or DEFAULT_GATEWAY_URL
            ).rstrip("/")
            if await self._probe_live_gateway(candidate_gateway):
                gw_result = await self._delegate_approval_to_gateway(
                    gateway_url=candidate_gateway,
                    title=title,
                    description=description,
                    options=options,
                    requester=requester,
                    channels=channels,
                    profile=profile,
                    timeout_seconds=timeout_seconds,
                )
                return self._tool_response(gw_result, is_error=False)

            async with _EphemeralApprovalHTTPServer(self.approval_manager) as temp_http:
                record, approval_url, push_report = (
                    await self.approval_manager.create_approval(
                        title=title,
                        description=description,
                        options=options,
                        requester=requester,
                        expires_in_seconds=expires_in,
                        channels=channels,
                        profile=profile,
                        base_url=temp_http.base_url,
                        wait=True,
                        wait_timeout=timeout_seconds,
                    )
                )
                return self._tool_response(
                    {
                        "approval_id": record.id,
                        "status": record.status,
                        "approved": record.status == "approved",
                        "decision": record.decision,
                        "comment": record.comment,
                        "timed_out": record.status in ("pending", "expired"),
                        "decided_at": record.decided_at,
                        "approval_url": approval_url,
                        "push_overall_success": push_report.overall_success,
                        "via": "ephemeral_local_http",
                    },
                    is_error=False,
                )

        # Gateway-mounted mode (Streamable HTTP / SSE)
        req_base = str((context or {}).get("base_url") or DEFAULT_GATEWAY_URL).rstrip("/")
        record, approval_url, push_report = await self.approval_manager.create_approval(
            title=title,
            description=description,
            options=options,
            requester=requester,
            expires_in_seconds=expires_in,
            channels=channels,
            profile=profile,
            base_url=req_base,
            wait=True,
            wait_timeout=timeout_seconds,
        )
        return self._tool_response(
            {
                "approval_id": record.id,
                "status": record.status,
                "approved": record.status == "approved",
                "decision": record.decision,
                "comment": record.comment,
                "timed_out": record.status in ("pending", "expired"),
                "decided_at": record.decided_at,
                "approval_url": approval_url,
                "push_overall_success": push_report.overall_success,
            },
            is_error=False,
        )

    def _tool_list_push_channels(self, args: Dict[str, Any]) -> Dict[str, Any]:
        enabled_only = bool(args.get("enabled_only", False))
        channels = [
            mask_channel_instance(ch, reveal_secrets=False).model_dump(mode="json")
            for ch in self.storage.list_channels(enabled_only=enabled_only)
        ]
        profiles = [
            p.model_dump(mode="json") for p in self.storage.list_profiles()
        ]
        return self._tool_response(
            {
                "channels_count": len(channels),
                "channels": channels,
                "profiles_count": len(profiles),
                "profiles": profiles,
            },
            is_error=False,
        )

    def _tool_get_recent_notifications(self, args: Dict[str, Any]) -> Dict[str, Any]:
        limit = max(1, min(int(args.get("limit") or 20), 100))
        level = args.get("level")
        search = args.get("search")
        items = self.storage.list_history(
            limit=limit,
            level=str(level).lower() if level else None,
            search=str(search) if search else None,
        )
        total = self.storage.count_history(
            level=str(level).lower() if level else None,
            search=str(search) if search else None,
        )
        return self._tool_response(
            {
                "total": total,
                "returned": len(items),
                "items": items,
            },
            is_error=False,
        )

    async def _tool_flush_dnd_digest(self, args: Dict[str, Any]) -> Dict[str, Any]:
        channels = args.get("channels")
        if isinstance(channels, str):
            channels = [c.strip() for c in channels.split(",") if c.strip()]

        report = await self.engine.flush_dnd_queue(
            title=args.get("title"),
            channels=channels,
            profile=args.get("profile"),
        )
        if report is None:
            return self._tool_response(
                {"flushed": False, "message": "免打扰队列为空，无需汇总发送。"},
                is_error=False,
            )
        return self._tool_response(
            {"flushed": True, **report.model_dump(mode="json")},
            is_error=False,
        )

    async def _tool_trigger_agent_diagnosis(
        self, args: Dict[str, Any]
    ) -> Dict[str, Any]:
        msg_id = str(args.get("message_id") or "").strip()
        push_followup = bool(args.get("push_followup", False))

        if msg_id:
            hist = self.storage.get_history(msg_id)
            if hist is None:
                return self._tool_response(
                    {"ok": False, "error": f"Message '{msg_id}' not found in push_history."},
                    is_error=True,
                )
            msg = PushMessage(
                id=hist["message_id"],
                title=hist["title"],
                content=hist["content"],
                format=MessageFormat(hist["format"]),
                level=MessageLevel(hist["level"]),
                url=hist.get("url"),
                tags=hist.get("tags") or [],
                profile=hist.get("profile"),
                source=hist.get("source") or "history",
                created_at=hist["created_at"],
            )
            persist_hist = True
        else:
            content = str(args.get("content") or "").strip()
            if not content:
                return self._tool_response(
                    {
                        "ok": False,
                        "error": "Provide either 'message_id' or non-empty 'content'.",
                    },
                    is_error=True,
                )
            title = str(args.get("title") or "MCP 告警诊断请求")
            level = MessageLevel(str(args.get("level") or "error").lower())
            msg = PushMessage(
                title=title,
                content=content,
                level=level,
                source="mcp_diagnosis",
            )
            persist_hist = False

        res = await self.agent_orchestrator.analyze_message(
            msg,
            push_followup=push_followup,
            persist_to_history=persist_hist,
        )
        return self._tool_response(
            res.model_dump(mode="json"),
            is_error=not res.success,
        )
