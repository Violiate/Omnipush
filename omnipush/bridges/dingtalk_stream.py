from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Union

import httpx
import websockets

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.bridges.dingtalk_stream")

from omnipush.bridges.base import BaseInteractiveBridge, build_ws_connect_kwargs
from omnipush.engine import OmniPushEngine
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.bridges.chatops import ChatOpsRouter
    from omnipush.server.approvals import ApprovalManager

DINGTALK_STREAM_SETTING_KEY = "dingtalk_stream_bridge"
DEFAULT_DINGTALK_API_BASE = "https://api.dingtalk.com"

DINGTALK_STREAM_SUBSCRIPTIONS = [
    {"type": "CALLBACK", "topic": "/v1.0/im/bot/messages/get"},
    {"type": "CALLBACK", "topic": "/v1.0/card/instances/callback"},
]


class DingTalkStreamBridge(BaseInteractiveBridge):
    """
    DingTalk Stream Mode NAT-free bidirectional bridge.

    1. Calls `POST {api_base}/v1.0/gateway/connections/open` to obtain dynamic WSS `endpoint` + `ticket`.
    2. Connects via outbound WebSocket to `{endpoint}?ticket={ticket}`.
    3. Immediately acknowledges every incoming frame with `code=200` + matching `messageId`,
       then verifies sender whitelist (`senderStaffId`/`senderId`), runs `ChatOpsRouter`, and
       POSTs the reply to `sessionWebhook` when present.
    """

    bridge_name = "dingtalk_stream"
    setting_key = DINGTALK_STREAM_SETTING_KEY
    secret_fields = ("client_secret",)
    default_config = {
        "enabled": False,
        "api_base": DEFAULT_DINGTALK_API_BASE,
        "client_id": "",
        "client_secret": "",
        "allowed_user_ids": [],
    }

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: ApprovalManager,
        chatops_router: Optional[ChatOpsRouter] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        ws_connect: Optional[Callable[..., Any]] = None,
    ) -> None:
        super().__init__(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=chatops_router,
            http_client=http_client,
        )
        self._ws_connect = ws_connect or websockets.connect

    def _normalize_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        cfg["api_base"] = (
            str(cfg.get("api_base") or DEFAULT_DINGTALK_API_BASE).strip().rstrip("/")
            or DEFAULT_DINGTALK_API_BASE
        )
        cfg["client_id"] = str(cfg.get("client_id") or "").strip()
        return cfg

    def _has_required_credentials(self, cfg: Dict[str, Any]) -> bool:
        return bool(str(cfg.get("client_id") or "").strip()) and bool(
            str(cfg.get("client_secret") or "").strip()
        )

    async def open_connection(
        self, client: Optional[httpx.AsyncClient] = None
    ) -> Dict[str, str]:
        """Step 1: Request Stream gateway WSS `endpoint` and `ticket` from DingTalk API."""
        cfg = self.get_config(mask_secret=False)
        url = f"{cfg['api_base']}/v1.0/gateway/connections/open"
        payload = {
            "clientId": cfg["client_id"],
            "clientSecret": cfg["client_secret"],
            "subscriptions": list(DINGTALK_STREAM_SUBSCRIPTIONS),
        }
        async with self._borrow_client(explicit_client=client, timeout=15.0) as http:
            resp = await http.post(url, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(
                    f"DingTalk connections/open HTTP {resp.status_code}: {resp.text[:200]}"
                )
            data = resp.json() if resp.content else {}
            endpoint = str(data.get("endpoint") or "").strip()
            ticket = str(data.get("ticket") or "").strip()
            if not endpoint or not ticket:
                raise RuntimeError(
                    f"DingTalk connections/open missing endpoint/ticket: {data}"
                )
            sep = "&" if "?" in endpoint else "?"
            return {
                "endpoint": endpoint,
                "ticket": ticket,
                "ws_url": f"{endpoint}{sep}ticket={ticket}",
            }

    @staticmethod
    def _build_ack_frame(message_id: str, data_payload: Optional[str] = None) -> Dict[str, Any]:
        return {
            "code": 200,
            "headers": {
                "contentType": "application/json",
                "messageId": message_id,
            },
            "message": "OK",
            "data": (
                data_payload
                if data_payload is not None
                else json.dumps({"status": "SUCCESS"}, separators=(",", ":"))
            ),
        }

    async def _post_session_webhook(
        self,
        session_webhook: str,
        reply_text: str,
        client: Optional[httpx.AsyncClient] = None,
    ) -> bool:
        webhook_url = str(session_webhook or "").strip()
        if not webhook_url:
            return False
        payload = {
            "msgtype": "text",
            "text": {"content": reply_text},
        }
        try:
            async with self._borrow_client(explicit_client=client, timeout=12.0) as http:
                resp = await http.post(webhook_url, json=payload)
                return 200 <= resp.status_code < 300
        except Exception as exc:
            self.last_error = f"DingTalk sessionWebhook reply failed: {exc}"
            logger.warning(self.last_error)
            return False

    async def handle_frame(
        self,
        raw_frame: Union[str, bytes, Dict[str, Any]],
        ws: Any,
        client: Optional[httpx.AsyncClient] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Handle a single DingTalk Stream frame:
        1. Immediately send standard Ack JSON back over `ws`.
        2. Verify sender whitelist (`senderStaffId`/`senderId`).
        3. Route IM text to `ChatOpsRouter` (or process interactive card action) and reply via `sessionWebhook`.
        """
        if isinstance(raw_frame, dict):
            frame = raw_frame
        else:
            text_raw = (
                raw_frame.decode("utf-8", errors="replace")
                if isinstance(raw_frame, (bytes, bytearray))
                else str(raw_frame)
            )
            try:
                frame = json.loads(text_raw)
            except json.JSONDecodeError:
                return None

        if not isinstance(frame, dict):
            return None

        headers = frame.get("headers") or {}
        message_id = str(headers.get("messageId") or "").strip()
        topic = str(headers.get("topic") or "").strip()
        frame_type = str(frame.get("type") or "").strip().upper()

        # System ping / disconnect frames
        if frame_type == "SYSTEM":
            if topic == "ping":
                ack = self._build_ack_frame(
                    message_id, data_payload=str(frame.get("data") or "")
                )
                await ws.send(json.dumps(ack, ensure_ascii=False))
                return {"kind": "system_ping", "ack": ack}
            if topic == "disconnect":
                return {"kind": "system_disconnect"}
            return {"kind": "system"}

        # Immediately ACK callback frames before any business logic
        ack = self._build_ack_frame(message_id)
        await ws.send(json.dumps(ack, ensure_ascii=False))

        raw_data = frame.get("data")
        if isinstance(raw_data, str):
            try:
                data_obj = json.loads(raw_data)
            except json.JSONDecodeError:
                data_obj = {}
        elif isinstance(raw_data, dict):
            data_obj = raw_data
        else:
            data_obj = {}

        # Interactive Card Callback
        if topic == "/v1.0/card/instances/callback" or "cardPrivateData" in data_obj:
            sender = str(
                data_obj.get("userId")
                or data_obj.get("senderStaffId")
                or data_obj.get("senderId")
                or ""
            ).strip()
            if not self.is_sender_authorized(sender):
                sender_name = str(
                    data_obj.get("senderNick")
                    or data_obj.get("userName")
                    or ""
                ).strip()
                self.record_unverified_sender(
                    sender_id=sender,
                    sender_name=sender_name,
                    sample_text="[卡片交互]",
                )
                return {"kind": "card", "ack": ack, "authorized": False}
            content_raw = data_obj.get("content") or data_obj.get("cardPrivateData")
            if isinstance(content_raw, str):
                try:
                    content_obj = json.loads(content_raw)
                except json.JSONDecodeError:
                    content_obj = {}
            elif isinstance(content_raw, dict):
                content_obj = content_raw
            else:
                content_obj = {}
            params = (
                content_obj.get("cardPrivateData", {}).get("params")
                if isinstance(content_obj.get("cardPrivateData"), dict)
                else content_obj.get("params")
            ) or content_obj
            if isinstance(params, dict):
                apr_id = str(params.get("approval_id") or "").strip()
                decision = str(params.get("decision") or "").strip()
                if apr_id and decision:
                    try:
                        await self.approval_manager.decide(
                            apr_id,
                            decision=decision,
                            comment=params.get("comment") or "通过钉钉卡片按钮批复",
                            input_values=params.get("input_values"),
                        )
                    except (RuntimeError, ValueError) as exc:
                        logger.debug(f"DingTalk card decision skipped: {exc}")
            return {"kind": "card", "ack": ack, "authorized": True}

        # Standard IM Bot Message Callback
        sender_staff_id = str(data_obj.get("senderStaffId") or "").strip()
        sender_id = str(data_obj.get("senderId") or "").strip()
        sender_nick = str(data_obj.get("senderNick") or "").strip()
        text_obj = data_obj.get("text")
        if isinstance(text_obj, dict):
            text = str(text_obj.get("content") or "").strip()
        else:
            text = str(data_obj.get("content") or "").strip()

        extra_ids = [sender_id] if sender_id else None
        if not self.is_sender_authorized(sender_staff_id, extra_ids=extra_ids):
            self.record_unverified_sender(
                sender_id=sender_staff_id or sender_id,
                sender_name=sender_nick,
                sample_text=text,
            )
            logger.debug(
                f"DingTalkStreamBridge blocked unauthorized sender staff={sender_staff_id!r} id={sender_id!r}"
            )
            return {"kind": "message", "ack": ack, "authorized": False}

        reply: Optional[str] = None
        if text and self.chatops_router is not None:
            reply = await self.chatops_router.handle_text(
                text,
                sender_id=sender_staff_id or sender_id,
                source="dingtalk_stream",
            )

        session_webhook = str(data_obj.get("sessionWebhook") or "").strip()
        webhook_posted = False
        if reply and session_webhook:
            webhook_posted = await self._post_session_webhook(
                session_webhook, reply, client=client
            )

        return {
            "kind": "message",
            "ack": ack,
            "authorized": True,
            "reply": reply,
            "webhook_posted": webhook_posted,
        }

    async def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            cfg = self.get_config(mask_secret=False)
            if not cfg.get("enabled") or not self._has_required_credentials(cfg):
                break
            try:
                conn_info = await self.open_connection()
                ws_url = conn_info["ws_url"]
                connect_kwargs = build_ws_connect_kwargs(self._ws_connect, ws_url)
                async with self._ws_connect(ws_url, **connect_kwargs) as ws:
                    self._connected = True
                    self.last_error = None
                    backoff = 1.0
                    async for raw_msg in ws:
                        if self._stop_event.is_set():
                            break
                        res = await self.handle_frame(raw_msg, ws)
                        if isinstance(res, dict) and res.get("kind") == "system_disconnect":
                            break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connected = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"DingTalkStreamBridge error: {self.last_error}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(30.0, backoff * 2.0)
            finally:
                self._connected = False


__all__ = [
    "DINGTALK_STREAM_SETTING_KEY",
    "DEFAULT_DINGTALK_API_BASE",
    "DINGTALK_STREAM_SUBSCRIPTIONS",
    "DingTalkStreamBridge",
]
