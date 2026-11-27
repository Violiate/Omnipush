from __future__ import annotations

import asyncio
import hmac
import inspect
import json
import logging
import uuid
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, List, Optional, Set, Union

import httpx
import websockets

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.bridges.onebot_ws")

from omnipush.bridges.base import BaseInteractiveBridge, build_ws_connect_kwargs
from omnipush.engine import OmniPushEngine
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.bridges.chatops import ChatOpsRouter
    from omnipush.server.approvals import ApprovalManager

ONEBOT_WS_SETTING_KEY = "onebot_ws_bridge"
DEFAULT_ONEBOT_WS_URL = "ws://127.0.0.1:3001"


class OneBotWSBridge(BaseInteractiveBridge):
    """
    QQ OneBot v11 bidirectional WebSocket bridge supporting both:
    - `forward_ws`: outbound connection to NapCat / LLOneBot / Lagrange (`ws://127.0.0.1:3001`)
    - `reverse_ws`: FastAPI WebSocket endpoint handler (`handle_reverse_ws`) with `access_token` auth
    """

    bridge_name = "onebot_ws"
    setting_key = ONEBOT_WS_SETTING_KEY
    secret_fields = ("access_token",)
    default_config = {
        "enabled": False,
        "mode": "forward_ws",
        "ws_url": DEFAULT_ONEBOT_WS_URL,
        "access_token": "",
        "allowed_user_ids": [],
        "allowed_group_ids": [],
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
        self._active_reverse_ws: Set[Any] = set()

    def _normalize_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        mode = str(cfg.get("mode") or "forward_ws").strip().lower()
        if mode not in ("forward_ws", "reverse_ws"):
            mode = "forward_ws"
        cfg["mode"] = mode
        cfg["ws_url"] = (
            str(cfg.get("ws_url") or DEFAULT_ONEBOT_WS_URL).strip()
            or DEFAULT_ONEBOT_WS_URL
        )
        return cfg

    def _has_required_credentials(self, cfg: Dict[str, Any]) -> bool:
        if cfg.get("mode") == "reverse_ws":
            return True
        return bool(str(cfg.get("ws_url") or "").strip())

    def _build_security_warning(self, raw_cfg: Dict[str, Any]) -> Optional[str]:
        if (
            raw_cfg.get("enabled")
            and not raw_cfg.get("allowed_user_ids")
            and not raw_cfg.get("allowed_group_ids")
        ):
            return (
                "已开启机器人，但还没绑定你本人的账号。"
                "请用手机给机器人发一句“你好”，然后在下方点击「一键绑定我本人」即可！"
            )
        return None

    def is_sender_authorized(
        self, sender_id: str, extra_ids: Optional[List[str]] = None
    ) -> bool:
        """
        Fail-closed authorization against `allowed_user_ids` and `allowed_group_ids`.
        Denies all when both lists are empty.
        """
        cfg = self.get_config(mask_secret=False)
        allowed_users = set(cfg.get("allowed_user_ids") or [])
        allowed_groups = set(cfg.get("allowed_group_ids") or [])
        if not allowed_users and not allowed_groups:
            return False

        uid = str(sender_id or "").strip()
        if uid and uid in allowed_users:
            return True
        for gid in extra_ids or []:
            g_clean = str(gid or "").strip()
            if g_clean and (g_clean in allowed_groups or g_clean in allowed_users):
                return True
        return False

    @staticmethod
    def _extract_message_text(event: Dict[str, Any]) -> str:
        msg = event.get("message")
        if isinstance(msg, list):
            parts: List[str] = []
            for seg in msg:
                if isinstance(seg, dict) and seg.get("type") == "text":
                    txt = str((seg.get("data") or {}).get("text") or "")
                    if txt:
                        parts.append(txt)
            joined = "".join(parts).strip()
            if joined:
                return joined
        elif isinstance(msg, str) and msg.strip():
            return msg.strip()
        return str(event.get("raw_message") or "").strip()

    async def handle_event(
        self,
        raw_event: Union[str, bytes, Dict[str, Any]],
        send_json_fn: Callable[[Dict[str, Any]], Awaitable[Any]],
    ) -> Optional[Dict[str, Any]]:
        """Process a single OneBot v11 WS event and send back `send_msg` action if warranted."""
        if isinstance(raw_event, dict):
            event = raw_event
        else:
            raw_str = (
                raw_event.decode("utf-8", errors="replace")
                if isinstance(raw_event, (bytes, bytearray))
                else str(raw_event)
            )
            try:
                event = json.loads(raw_str)
            except json.JSONDecodeError:
                return None

        if not isinstance(event, dict):
            return None
        if event.get("post_type") != "message":
            return None

        message_type = str(event.get("message_type") or "private").strip()
        user_id = str(event.get("user_id") or "").strip()
        group_id = str(event.get("group_id") or "").strip()
        text = self._extract_message_text(event)

        extra_ids = [group_id] if group_id else None
        if not self.is_sender_authorized(user_id, extra_ids=extra_ids):
            sender_obj = event.get("sender") if isinstance(event.get("sender"), dict) else {}
            sender_name = str(
                sender_obj.get("card")
                or sender_obj.get("nickname")
                or ""
            ).strip()
            self.record_unverified_sender(
                sender_id=user_id,
                sender_name=sender_name,
                sample_text=text,
            )
            logger.debug(
                f"OneBotWSBridge blocked unauthorized message user_id={user_id!r} group_id={group_id!r}"
            )
            return None

        if not text or self.chatops_router is None:
            return None

        reply = await self.chatops_router.handle_text(
            text,
            sender_id=user_id or group_id,
            source="onebot_ws",
            reply_on_unknown=(message_type == "private"),
        )
        if not reply:
            return None

        params: Dict[str, Any] = {
            "message_type": message_type,
            "message": reply,
        }
        if message_type == "group" and group_id:
            params["group_id"] = int(group_id) if group_id.isdigit() else group_id
        else:
            params["user_id"] = int(user_id) if user_id.isdigit() else user_id

        action_payload: Dict[str, Any] = {
            "action": "send_msg",
            "params": params,
            "echo": f"op_{uuid.uuid4().hex[:10]}",
        }
        res = send_json_fn(action_payload)
        if inspect.isawaitable(res):
            await res
        return action_payload

    async def handle_frame(
        self,
        raw_frame: Union[str, bytes, Dict[str, Any]],
        ws: Any,
    ) -> Optional[Dict[str, Any]]:
        """Convenience alias for WS frame dispatch (mirrors other bridges)."""

        async def _send(payload: Dict[str, Any]) -> None:
            if hasattr(ws, "send"):
                await ws.send(json.dumps(payload, ensure_ascii=False))
            elif hasattr(ws, "send_text"):
                await ws.send_text(json.dumps(payload, ensure_ascii=False))
            elif hasattr(ws, "send_json"):
                await ws.send_json(payload)

        return await self.handle_event(raw_frame, _send)

    @staticmethod
    def _extract_ws_token(websocket: Any) -> str:
        # 1) Query param `?access_token=...`
        qp = getattr(websocket, "query_params", None)
        if qp is not None:
            q_tok = str(qp.get("access_token") or "").strip()
            if q_tok:
                return q_tok
        # 2) Header `Authorization: Bearer <tok>` or `Token <tok>`
        headers = getattr(websocket, "headers", None)
        if headers is not None:
            auth = str(
                headers.get("authorization") or headers.get("Authorization") or ""
            ).strip()
            if auth.lower().startswith("bearer "):
                return auth[7:].strip()
            if auth.lower().startswith("token "):
                return auth[6:].strip()
            if auth:
                return auth
        return ""

    async def handle_reverse_ws(self, websocket: Any) -> None:
        """
        FastAPI-compatible reverse WebSocket endpoint handler (`/api/v1/bridges/onebot/ws`).
        Verifies bridge enabled state and optional `access_token` before accepting frames.
        """
        cfg = self.get_config(mask_secret=False)
        if not cfg.get("enabled"):
            close_fn = getattr(websocket, "close", None)
            if callable(close_fn):
                res = close_fn(code=1008, reason="OneBot reverse WS bridge is disabled")
                if inspect.isawaitable(res):
                    await res
            return

        expected_token = str(cfg.get("access_token") or "").strip()
        if expected_token:
            provided = self._extract_ws_token(websocket)
            if not provided or not hmac.compare_digest(
                provided.encode("utf-8"), expected_token.encode("utf-8")
            ):
                close_fn = getattr(websocket, "close", None)
                if callable(close_fn):
                    res = close_fn(code=1008, reason="Unauthorized access_token")
                    if inspect.isawaitable(res):
                        await res
                return

        accept_fn = getattr(websocket, "accept", None)
        if callable(accept_fn):
            res = accept_fn()
            if inspect.isawaitable(res):
                await res

        self._active_reverse_ws.add(websocket)
        self._connected = True
        self.last_error = None

        async def _send_json(payload: Dict[str, Any]) -> None:
            if hasattr(websocket, "send_text"):
                await websocket.send_text(json.dumps(payload, ensure_ascii=False))
            elif hasattr(websocket, "send_json"):
                await websocket.send_json(payload)
            elif hasattr(websocket, "send"):
                await websocket.send(json.dumps(payload, ensure_ascii=False))

        try:
            while True:
                if hasattr(websocket, "receive_text"):
                    raw_msg = await websocket.receive_text()
                elif hasattr(websocket, "recv"):
                    raw_msg = await websocket.recv()
                else:
                    break
                if raw_msg is None:
                    break
                await self.handle_event(raw_msg, _send_json)
        except Exception:
            # Normal WebSocketDisconnect or client EOF
            pass
        finally:
            self._active_reverse_ws.discard(websocket)
            if not self._active_reverse_ws and not self.is_running:
                self._connected = False

    def start(self) -> bool:
        cfg = self.get_config(mask_secret=False)
        if not cfg.get("enabled"):
            return False
        if cfg.get("mode") == "reverse_ws":
            # Reverse WS is passive (served by FastAPI WebSocket route); no outbound loop needed.
            return True
        return super().start()

    async def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            cfg = self.get_config(mask_secret=False)
            if not cfg.get("enabled") or cfg.get("mode") != "forward_ws":
                break
            ws_url = str(cfg.get("ws_url") or "").strip()
            if not ws_url:
                break

            headers: Dict[str, str] = {}
            tok = str(cfg.get("access_token") or "").strip()
            if tok:
                headers["Authorization"] = f"Bearer {tok}"

            try:
                connect_kwargs = build_ws_connect_kwargs(
                    self._ws_connect, ws_url, headers=headers or None
                )
                async with self._ws_connect(ws_url, **connect_kwargs) as ws:
                    self._connected = True
                    self.last_error = None
                    backoff = 1.0
                    async for raw_msg in ws:
                        if self._stop_event.is_set():
                            break
                        await self.handle_frame(raw_msg, ws)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connected = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"OneBotWSBridge forward_ws error: {self.last_error}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(30.0, backoff * 2.0)
            finally:
                if not self._active_reverse_ws:
                    self._connected = False

    async def shutdown(self) -> None:
        for ws in list(self._active_reverse_ws):
            close_fn = getattr(ws, "close", None)
            if callable(close_fn):
                try:
                    res = close_fn(code=1001, reason="Server shutting down")
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    pass
        self._active_reverse_ws.clear()
        await super().shutdown()


__all__ = [
    "ONEBOT_WS_SETTING_KEY",
    "DEFAULT_ONEBOT_WS_URL",
    "OneBotWSBridge",
]
