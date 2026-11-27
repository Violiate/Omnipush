from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Union

import httpx
import websockets

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.bridges.wecom_aibot_ws")

from omnipush.bridges.base import BaseInteractiveBridge, build_ws_connect_kwargs
from omnipush.engine import OmniPushEngine
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.bridges.chatops import ChatOpsRouter
    from omnipush.server.approvals import ApprovalManager

WECOM_AIBOT_SETTING_KEY = "wecom_aibot_bridge"
DEFAULT_WECOM_WS_URL = "wss://openws.work.weixin.qq.com"


class WeComAiBotWSBridge(BaseInteractiveBridge):
    """
    WeCom (Enterprise WeChat) AI Bot outbound WebSocket long-connection bridge.

    - Connects outbound to `wss://openws.work.weixin.qq.com` (zero public IP required).
    - Sends initial `aibot_subscribe` handshake frame with `bot_id` & `secret`.
    - Maintains 30-second `{"cmd": "ping"}` keepalive heartbeat with exponential backoff reconnect.
    - Handles `aibot_msg_callback` frames gated strictly by `allowed_user_ids` and replies
      with `aibot_respond_msg`.
    """

    bridge_name = "wecom_aibot"
    setting_key = WECOM_AIBOT_SETTING_KEY
    secret_fields = ("secret",)
    default_config = {
        "enabled": False,
        "ws_url": DEFAULT_WECOM_WS_URL,
        "bot_id": "",
        "secret": "",
        "allowed_user_ids": [],
        "heartbeat_interval_seconds": 30,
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
        cfg["ws_url"] = (
            str(cfg.get("ws_url") or DEFAULT_WECOM_WS_URL).strip()
            or DEFAULT_WECOM_WS_URL
        )
        cfg["bot_id"] = str(cfg.get("bot_id") or "").strip()
        try:
            hb = int(cfg.get("heartbeat_interval_seconds", 30))
        except (TypeError, ValueError):
            hb = 30
        cfg["heartbeat_interval_seconds"] = max(5, min(300, hb))
        return cfg

    def _has_required_credentials(self, cfg: Dict[str, Any]) -> bool:
        return bool(str(cfg.get("bot_id") or "").strip()) and bool(
            str(cfg.get("secret") or "").strip()
        )

    @staticmethod
    def build_subscribe_frame(bot_id: str, secret: str) -> Dict[str, Any]:
        return {
            "cmd": "aibot_subscribe",
            "headers": {"req_id": str(uuid.uuid4())},
            "body": {
                "bot_id": bot_id,
                "secret": secret,
            },
        }

    @staticmethod
    def _extract_callback_info(
        frame: Dict[str, Any]
    ) -> tuple[str, str, str, str]:
        headers = frame.get("headers") or {}
        req_id = str(headers.get("req_id") or uuid.uuid4())
        body = frame.get("body") or {}
        from_obj = body.get("from") or {}
        userid = str(
            (from_obj.get("userid") if isinstance(from_obj, dict) else "")
            or body.get("userid")
            or ""
        ).strip()
        chatid = str(body.get("chatid") or "").strip()
        text_obj = body.get("text")
        if isinstance(text_obj, dict):
            text = str(text_obj.get("content") or "").strip()
        else:
            text = str(body.get("content") or "").strip()
        return req_id, userid, chatid, text

    async def handle_frame(
        self,
        raw_frame: Union[str, bytes, Dict[str, Any]],
        ws: Any,
    ) -> Optional[Dict[str, Any]]:
        """Process a single incoming JSON frame from WeCom AI Bot WebSocket."""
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

        cmd = str(frame.get("cmd") or "").strip()
        if cmd in ("pong", "aibot_subscribe_resp", "aibot_subscribe"):
            return None

        if cmd != "aibot_msg_callback":
            return None

        req_id, userid, chatid, text = self._extract_callback_info(frame)
        extra_ids = [chatid] if chatid else None
        if not self.is_sender_authorized(userid, extra_ids=extra_ids):
            body_obj = frame.get("body") if isinstance(frame.get("body"), dict) else {}
            from_obj = (
                body_obj.get("from")
                if isinstance(body_obj.get("from"), dict)
                else {}
            )
            sender_name = str(
                from_obj.get("name")
                or from_obj.get("alias")
                or body_obj.get("sender_name")
                or ""
            ).strip()
            self.record_unverified_sender(
                sender_id=userid or chatid,
                sender_name=sender_name,
                sample_text=text,
            )
            logger.debug(
                f"WeComAiBotWSBridge blocked unauthorized sender userid={userid!r} chatid={chatid!r}"
            )
            return None

        if not text or self.chatops_router is None:
            return None

        reply = await self.chatops_router.handle_text(
            text,
            sender_id=userid or chatid,
            source="wecom_aibot",
        )
        if not reply:
            return None

        resp_frame: Dict[str, Any] = {
            "cmd": "aibot_respond_msg",
            "headers": {"req_id": req_id},
            "body": {
                "stream_id": str(uuid.uuid4()),
                "finish": True,
                "msgtype": "text",
                "text": {"content": reply},
            },
        }
        await ws.send(json.dumps(resp_frame, ensure_ascii=False))
        return resp_frame

    async def _heartbeat_loop(self, ws: Any, interval_seconds: float) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=max(1.0, interval_seconds)
                )
                break
            except asyncio.TimeoutError:
                pass
            await ws.send(json.dumps({"cmd": "ping"}))

    async def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            cfg = self.get_config(mask_secret=False)
            if not cfg.get("enabled") or not self._has_required_credentials(cfg):
                break

            ws_url = cfg["ws_url"]
            hb_task: Optional[asyncio.Task[None]] = None
            try:
                connect_kwargs = build_ws_connect_kwargs(self._ws_connect, ws_url)
                async with self._ws_connect(ws_url, **connect_kwargs) as ws:
                    sub_frame = self.build_subscribe_frame(cfg["bot_id"], cfg["secret"])
                    await ws.send(json.dumps(sub_frame, ensure_ascii=False))
                    self._connected = True
                    self.last_error = None
                    backoff = 1.0

                    hb_task = asyncio.create_task(
                        self._heartbeat_loop(
                            ws, float(cfg.get("heartbeat_interval_seconds", 30))
                        )
                    )
                    async for raw_msg in ws:
                        if self._stop_event.is_set():
                            break
                        await self.handle_frame(raw_msg, ws)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connected = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"WeComAiBotWSBridge connection error: {self.last_error}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(30.0, backoff * 2.0)
            finally:
                self._connected = False
                if hb_task is not None:
                    hb_task.cancel()
                    await asyncio.gather(hb_task, return_exceptions=True)


__all__ = [
    "WECOM_AIBOT_SETTING_KEY",
    "DEFAULT_WECOM_WS_URL",
    "WeComAiBotWSBridge",
]
