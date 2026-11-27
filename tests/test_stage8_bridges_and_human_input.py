from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx
import websockets
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from omnipush import (
    ChannelDeliveryResult,
    ChannelInstance,
    MessageLevel,
    OmniPushEngine,
    OmniPushStorage,
    PushDispatchReport,
    PushMessage,
)
from omnipush.bridges import (
    DINGTALK_STREAM_SUBSCRIPTIONS,
    WAKE_FALLBACK_HINT,
    ChatOpsRouter,
    DingTalkStreamBridge,
    FeishuWSBridge,
    OneBotWSBridge,
    Pbbp2Frame,
    WeChatClawBotBridge,
    WeComAiBotWSBridge,
    decode_pbbp2_frame,
    encode_pbbp2_frame,
)
from omnipush.channels.system_custom import CustomWebhookChannel
from omnipush.mcp.protocol import OmniPushMCPServer
from omnipush.media import MediaManager
from omnipush.models import ApprovalInputField
from omnipush.server import ApprovalManager, SECRET_MASK, create_app

# Valid 1x1 transparent PNG image for offline multimodal attachment tests
TINY_PNG_BYTES: bytes = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
TINY_PNG_B64: str = base64.b64encode(TINY_PNG_BYTES).decode("ascii")


def _ws_request_path(ws: Any) -> str:
    """Read request path compatibly across websockets legacy & asyncio servers."""
    req = getattr(ws, "request", None)
    if req is not None and getattr(req, "path", None):
        return str(req.path)
    return str(getattr(ws, "path", "") or "")


def _ws_request_headers(ws: Any) -> Dict[str, str]:
    """Read incoming handshake headers compatibly across websockets versions."""
    req = getattr(ws, "request", None)
    raw = (
        getattr(req, "headers", None)
        if req is not None
        else getattr(ws, "request_headers", None)
    )
    if raw is None:
        return {}
    return {str(k).lower(): str(v) for k, v in raw.items()}


async def _wait_until(
    predicate: Any,
    timeout: float = 3.0,
    interval: float = 0.01,
) -> bool:
    """Poll `predicate()` until truthy or `timeout` seconds elapse."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


async def _shutdown_app_state(app: Any) -> None:
    """Explicitly shut down every runtime subsystem attached to a FastAPI app."""
    await app.state.remote_bridge.shutdown()
    await app.state.watcher_manager.shutdown()
    await app.state.escalation_manager.shutdown()
    await app.state.watchdog_manager.shutdown()
    await app.state.runbook_executor.shutdown()
    await app.state.mcp_guard_manager.shutdown()
    await app.state.agent_orchestrator.shutdown()
    mcp_hub = getattr(app.state, "mcp_sse_hub", None)
    if mcp_hub is not None:
        mcp_hub.shutdown()
    app.state.sse_hub.shutdown()
    app.state.approval_manager.shutdown()


class _FakeReverseWebSocket:
    """In-memory FastAPI-compatible WebSocket double for testing `handle_reverse_ws`."""

    def __init__(
        self,
        incoming_messages: Optional[List[str]] = None,
        headers: Optional[Dict[str, str]] = None,
        query_params: Optional[Dict[str, str]] = None,
    ) -> None:
        self._incoming = list(incoming_messages or [])
        self.headers = dict(headers or {})
        self.query_params = dict(query_params or {})
        self.accepted = False
        self.closed = False
        self.close_code: Optional[int] = None
        self.close_reason: Optional[str] = None
        self.sent_texts: List[str] = []

    async def accept(self) -> None:
        self.accepted = True

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True
        self.close_code = code
        self.close_reason = reason

    async def receive_text(self) -> Optional[str]:
        if not self._incoming:
            return None
        await asyncio.sleep(0)
        return self._incoming.pop(0)

    async def send_text(self, text: str) -> None:
        self.sent_texts.append(text)


# ---------------------------------------------------------------------------
# 1. Personal WeChat Official ClawBot Bridge (`WeChatClawBotBridge`)
# ---------------------------------------------------------------------------


class TestStage8WeChatClawBotBridge(unittest.IsolatedAsyncioTestCase):
    """Acceptance tests for WeChat ClawBot QR login, long-polling, ChatOps & ret=-2 wake fallback."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "test_stage8_clawbot.db"
        self.media_dir = Path(self._tmp_dir.name) / "media"
        self.storage = OmniPushStorage(self.db_path)
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )
        self.app = create_app(
            engine=self.engine,
            storage=self.storage,
            approval_manager=self.approval_manager,
        )
        self.media_manager = MediaManager(
            storage=self.storage, media_dir=self.media_dir
        )
        self.app.state.media_manager = self.media_manager
        self.engine.media_manager = self.media_manager

        self.ilink_requests: List[Dict[str, Any]] = []
        self.qrcode_status_queue: List[Dict[str, Any]] = []
        self.getupdates_queue: List[Dict[str, Any]] = []
        self.sendmessage_response: Dict[str, Any] = {"ret": 0, "errmsg": "ok"}

        def _mock_ilink_handler(request: httpx.Request) -> httpx.Response:
            body_json: Any = None
            if request.content:
                body_json = json.loads(request.content.decode("utf-8"))
            self.ilink_requests.append(
                {
                    "method": request.method,
                    "url": str(request.url),
                    "path": request.url.path,
                    "params": dict(request.url.params),
                    "headers": {k.lower(): v for k, v in request.headers.items()},
                    "json": body_json,
                }
            )

            path = request.url.path
            if path.endswith("/ilink/bot/get_bot_qrcode"):
                return httpx.Response(
                    200,
                    json={
                        "qrcode": "qr_token_wx_001",
                        "qrcode_img_content": "https://ilinkai.mock/qr/qr_token_wx_001",
                    },
                )
            if path.endswith("/ilink/bot/get_qrcode_status"):
                if self.qrcode_status_queue:
                    return httpx.Response(200, json=self.qrcode_status_queue.pop(0))
                return httpx.Response(200, json={"status": "wait"})
            if path.endswith("/ilink/bot/getupdates"):
                if self.getupdates_queue:
                    return httpx.Response(200, json=self.getupdates_queue.pop(0))
                return httpx.Response(200, json={"ret": 0, "get_updates_buf": "", "msgs": []})
            if path.endswith("/ilink/bot/sendmessage"):
                return httpx.Response(200, json=dict(self.sendmessage_response))
            return httpx.Response(200, json={"ret": 0})

        self.mock_http = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_ilink_handler)
        )
        self.clawbot: WeChatClawBotBridge = self.app.state.remote_bridge.wechat_clawbot
        self.clawbot._http_client = self.mock_http

        self.fallback_dispatches: List[Tuple[str, PushMessage, Dict[str, Any]]] = []

        async def _fake_webhook_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.fallback_dispatches.append((channel_id, msg, dict(config)))
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                raw_response={"ok": True},
            )

        self._p_webhook = patch.object(
            CustomWebhookChannel, "_do_send", side_effect=_fake_webhook_send
        )
        self._p_webhook.start()

        self.api_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 55001)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.api_client.aclose()
        await _shutdown_app_state(self.app)
        await self.mock_http.aclose()
        self._p_webhook.stop()
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_1_default_opt_in_disabled(self) -> None:
        """All interactive bridges default to opt-in `enabled = False` with zero background loops."""
        cfg = self.clawbot.get_config(mask_secret=False)
        self.assertFalse(cfg["enabled"])
        self.assertFalse(self.clawbot.start())
        self.assertFalse(self.clawbot.is_running)

        resp = await self.api_client.get("/api/v1/bridges/status")
        self.assertEqual(resp.status_code, 200)
        bridges = resp.json()["bridges"]
        for name in (
            "wechat_clawbot",
            "wecom_aibot",
            "dingtalk_stream",
            "feishu_ws",
            "onebot_ws",
        ):
            self.assertIn(name, bridges)
            self.assertFalse(bridges[name]["enabled"])
            self.assertFalse(bridges[name]["running"])

    async def test_2_qrcode_login_flow_and_auto_whitelist(self) -> None:
        """QR code endpoint -> poll confirmed persists credentials and auto-whitelists `ilink_user_id`."""
        qr_resp = await self.api_client.post("/api/v1/bridges/wechat-clawbot/qrcode")
        self.assertEqual(qr_resp.status_code, 200)
        qr_data = qr_resp.json()
        self.assertTrue(qr_data["ok"])
        self.assertEqual(qr_data["qrcode"], "qr_token_wx_001")
        self.assertEqual(
            qr_data["qrcode_img_content"], "https://ilinkai.mock/qr/qr_token_wx_001"
        )

        # Verify request params and Base64 X-WECHAT-UIN header
        first_req = self.ilink_requests[-1]
        self.assertEqual(first_req["params"].get("bot_type"), "3")
        uin_decoded = base64.b64decode(first_req["headers"]["x-wechat-uin"]).decode("utf-8")
        self.assertTrue(uin_decoded.isdigit())
        self.assertGreater(int(uin_decoded), 0)

        # First status check: still waiting
        self.qrcode_status_queue.append({"status": "wait"})
        wait_resp = await self.api_client.get(
            "/api/v1/bridges/wechat-clawbot/qrcode-status",
            params={"qrcode": "qr_token_wx_001"},
        )
        self.assertEqual(wait_resp.status_code, 200)
        self.assertEqual(wait_resp.json()["status"], "wait")
        self.assertFalse(wait_resp.json()["confirmed"])

        # Second status check: confirmed!
        self.qrcode_status_queue.append(
            {
                "status": "confirmed",
                "bot_token": "ilink_secret_bot_tok_999",
                "ilink_bot_id": "bot_wx_888",
                "ilink_user_id": "wx_user_owner_777",
                "baseurl": "https://ilinkai-region2.weixin.qq.com/",
            }
        )
        ok_resp = await self.api_client.get(
            "/api/v1/bridges/wechat-clawbot/qrcode-status",
            params={"qrcode": "qr_token_wx_001"},
        )
        self.assertEqual(ok_resp.status_code, 200)
        ok_body = ok_resp.json()
        self.assertTrue(ok_body["ok"])
        self.assertEqual(ok_body["status"], "confirmed")
        self.assertTrue(ok_body["confirmed"])
        self.assertEqual(ok_body["bot_token"], SECRET_MASK)
        self.assertEqual(ok_body["ilink_bot_id"], "bot_wx_888")
        self.assertEqual(ok_body["ilink_user_id"], "wx_user_owner_777")
        self.assertEqual(ok_body["base_url"], "https://ilinkai-region2.weixin.qq.com")
        self.assertIn("wx_user_owner_777", ok_body["allowed_user_ids"])

        # Verify persisted unmasked configuration in SQLite
        persisted = self.clawbot.get_config(mask_secret=False)
        self.assertEqual(persisted["bot_token"], "ilink_secret_bot_tok_999")
        self.assertEqual(persisted["ilink_bot_id"], "bot_wx_888")
        self.assertEqual(persisted["ilink_user_id"], "wx_user_owner_777")
        self.assertEqual(persisted["base_url"], "https://ilinkai-region2.weixin.qq.com")
        self.assertIn("wx_user_owner_777", persisted["allowed_user_ids"])
        # Opt-in preserved: QR login alone does not flip enabled=True
        self.assertFalse(persisted["enabled"])

    async def test_3_long_polling_headers_cursor_whitelist_and_chatops(self) -> None:
        """`poll_once()` checks auth headers, advances cursor, blocks strangers, routes `1`/`/pending`/`/input`."""
        self.storage.set_setting(
            self.clawbot.setting_key,
            {
                "enabled": True,
                "base_url": "https://ilinkai.weixin.qq.com",
                "bot_token": "tok_clawbot_live_123",
                "ilink_bot_id": "bot_1",
                "ilink_user_id": "wx_owner",
                "allowed_user_ids": ["wx_owner"],
            },
        )

        # Seed approval #1 (standard quick-approval)
        apr1, _, _ = await self.approval_manager.create_approval(
            title="生产部署确认",
            description="发布 v2.8.0",
            options=["approve", "reject"],
            wait=False,
        )

        # Cycle 1: stranger tries "1" (must be blocked) + authorized user sends "/pending"
        self.getupdates_queue.append(
            {
                "ret": 0,
                "get_updates_buf": "cursor_buf_1",
                "msgs": [
                    {
                        "from_user_id": "wx_stranger_evil",
                        "context_token": "ctx_stranger",
                        "item_list": [{"type": 1, "text_item": {"text": "1"}}],
                    },
                    {
                        "from_user_id": "wx_owner",
                        "context_token": "ctx_owner_v1",
                        "item_list": [{"type": 1, "text_item": {"text": "/pending"}}],
                    },
                ],
            }
        )

        count1 = await self.clawbot.poll_once()
        self.assertEqual(count1, 2)
        self.assertEqual(self.clawbot.cursor, "cursor_buf_1")
        self.assertEqual(self.clawbot.get_context_token("wx_owner"), "ctx_owner_v1")

        # Validate getupdates request headers & body
        getupd_reqs = [
            r for r in self.ilink_requests if r["path"].endswith("/ilink/bot/getupdates")
        ]
        self.assertEqual(len(getupd_reqs), 1)
        hdrs = getupd_reqs[0]["headers"]
        self.assertEqual(hdrs["authorizationtype"], "ilink_bot_token")
        self.assertEqual(hdrs["authorization"], "Bearer tok_clawbot_live_123")
        uin_int = int(base64.b64decode(hdrs["x-wechat-uin"]).decode("utf-8"))
        self.assertGreaterEqual(uin_int, 1)
        self.assertLessEqual(uin_int, (1 << 32) - 1)
        self.assertEqual(getupd_reqs[0]["json"]["get_updates_buf"], "")

        # Stranger did NOT approve apr1
        still_pending = self.approval_manager.get_approval(apr1.id)
        assert still_pending is not None
        self.assertEqual(still_pending.status, "pending")

        # Only authorized user got a reply via sendmessage
        send_reqs = [
            r for r in self.ilink_requests if r["path"].endswith("/ilink/bot/sendmessage")
        ]
        self.assertEqual(len(send_reqs), 1)
        send_hdrs = send_reqs[0]["headers"]
        self.assertEqual(send_hdrs["authorizationtype"], "ilink_bot_token")
        self.assertEqual(send_hdrs["authorization"], "Bearer tok_clawbot_live_123")
        send_uin = int(base64.b64decode(send_hdrs["x-wechat-uin"]).decode("utf-8"))
        self.assertGreaterEqual(send_uin, 1)
        msg_payload = send_reqs[0]["json"]["msg"]
        self.assertEqual(msg_payload["to_user_id"], "wx_owner")
        self.assertEqual(msg_payload["context_token"], "ctx_owner_v1")
        self.assertEqual(msg_payload["message_type"], 2)
        self.assertEqual(msg_payload["message_state"], 2)
        # Valid UUID client_id
        uuid.UUID(msg_payload["client_id"])
        reply_text = msg_payload["item_list"][0]["text_item"]["text"]
        self.assertIn(apr1.id, reply_text)
        self.assertIn("生产部署确认", reply_text)

        # Cycle 2: verify cursor propagation & quick-approve with "1"
        self.getupdates_queue.append(
            {
                "ret": 0,
                "get_updates_buf": "cursor_buf_2",
                "msgs": [
                    {
                        "from_user_id": "wx_owner",
                        "context_token": "ctx_owner_v2",
                        "item_list": [{"type": 1, "text_item": {"text": "1"}}],
                    }
                ],
            }
        )
        count2 = await self.clawbot.poll_once()
        self.assertEqual(count2, 1)
        self.assertEqual(self.clawbot.cursor, "cursor_buf_2")

        getupd_reqs = [
            r for r in self.ilink_requests if r["path"].endswith("/ilink/bot/getupdates")
        ]
        self.assertEqual(getupd_reqs[1]["json"]["get_updates_buf"], "cursor_buf_1")

        decided1 = self.approval_manager.get_approval(apr1.id)
        assert decided1 is not None
        self.assertEqual(decided1.status, "approved")
        self.assertEqual(decided1.decision, "approve")

        # Cycle 3: human-input approval resolved via "/input 839201"
        apr2, _, _ = await self.approval_manager.create_approval(
            title="银行短信验证码接力",
            options=["submit", "reject"],
            input_fields=[
                ApprovalInputField(
                    key="otp", label="短信验证码", field_type="text", required=True
                )
            ],
            wait=False,
        )
        self.getupdates_queue.append(
            {
                "ret": 0,
                "get_updates_buf": "cursor_buf_3",
                "msgs": [
                    {
                        "from_user_id": "wx_owner",
                        "context_token": "ctx_owner_v3",
                        "item_list": [
                            {"type": 1, "text_item": {"text": "/input 839201"}}
                        ],
                    }
                ],
            }
        )
        count3 = await self.clawbot.poll_once()
        self.assertEqual(count3, 1)
        decided2 = self.approval_manager.get_approval(apr2.id)
        assert decided2 is not None
        self.assertEqual(decided2.status, "approved")
        self.assertEqual(decided2.input_values, {"otp": "839201"})

        send_reqs = [
            r for r in self.ilink_requests if r["path"].endswith("/ilink/bot/sendmessage")
        ]
        self.assertGreaterEqual(len(send_reqs), 3)
        last_msg = send_reqs[-1]["json"]["msg"]
        self.assertEqual(last_msg["context_token"], "ctx_owner_v3")
        uuid.UUID(last_msg["client_id"])
        self.assertIn("839201", last_msg["item_list"][0]["text_item"]["text"])

    async def test_4_dormant_session_ret_minus_2_evicts_token_and_wakes_fallback(self) -> None:
        """On `ret == -2`, evicts cached `context_token`, does NOT retry/loop, and dispatches wake fallback."""
        self.storage.save_channel(
            ChannelInstance(
                id="ch_wake_fb",
                channel_type="custom_webhook",
                name="备用唤醒渠道",
                enabled=True,
                config={"url": "https://fallback.mock/hook"},
            )
        )
        self.storage.set_setting(
            self.clawbot.setting_key,
            {
                "enabled": True,
                "base_url": "https://ilinkai.weixin.qq.com",
                "bot_token": "tok_clawbot_live_123",
                "allowed_user_ids": ["wx_owner"],
                "wake_fallback_channel_id": "ch_wake_fb",
            },
        )
        self.clawbot.set_context_token("wx_owner", "stale_ctx_tok_001")
        self.sendmessage_response = {"ret": -2, "errmsg": "session dormant"}

        res = await self.clawbot.send_text(
            to_user_id="wx_owner",
            text="高危数据库迁移等待您的批复",
            fallback_title="【待审批】数据库迁移",
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["ret"], -2)
        self.assertTrue(res["fallback_sent"])

        # Token evicted immediately
        self.assertIsNone(self.clawbot.get_context_token("wx_owner"))

        # Exactly 1 sendmessage call — ZERO retry loops!
        send_reqs = [
            r for r in self.ilink_requests if r["path"].endswith("/ilink/bot/sendmessage")
        ]
        self.assertEqual(len(send_reqs), 1)

        # Wake fallback channel dispatched with wake-up hint
        self.assertEqual(len(self.fallback_dispatches), 1)
        fb_cid, fb_msg, _ = self.fallback_dispatches[0]
        self.assertEqual(fb_cid, "ch_wake_fb")
        self.assertIn("高危数据库迁移等待您的批复", fb_msg.content)
        self.assertIn(WAKE_FALLBACK_HINT.strip(), fb_msg.content)

        # Subsequent send with no cached token skips sendmessage entirely and wakes fallback directly
        res2 = await self.clawbot.send_text(
            to_user_id="wx_owner",
            text="第二条待审批提醒",
        )
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["ret"], -2)
        self.assertEqual(res2["reason"], "missing_context_token")
        self.assertTrue(res2["fallback_sent"])
        send_reqs_after = [
            r for r in self.ilink_requests if r["path"].endswith("/ilink/bot/sendmessage")
        ]
        self.assertEqual(len(send_reqs_after), 1)
        self.assertEqual(len(self.fallback_dispatches), 2)


# ---------------------------------------------------------------------------
# 2. WeCom AI Bot WebSocket Bridge (`WeComAiBotWSBridge`)
# ---------------------------------------------------------------------------


class TestStage8WeComAiBotWSBridge(unittest.IsolatedAsyncioTestCase):
    """Loopback WebSocket test for WeCom AI Bot subscribe handshake & msg callback approval."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "wecom.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )
        self.chatops = ChatOpsRouter(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
        )
        self.bridge = WeComAiBotWSBridge(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            chatops_router=self.chatops,
        )
        self._ws_server: Any = None

    async def asyncTearDown(self) -> None:
        await self.bridge.shutdown()
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()
            self._ws_server = None
        self.approval_manager.shutdown()
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_wecom_subscribe_stranger_block_and_authorized_approval(self) -> None:
        received_frames: List[Dict[str, Any]] = []
        subscribe_seen = asyncio.Event()
        reply_seen = asyncio.Event()
        server_ws_holder: List[Any] = []

        async def _mock_wecom_server(ws: Any) -> None:
            server_ws_holder.append(ws)
            try:
                async for raw in ws:
                    frame = json.loads(raw)
                    received_frames.append(frame)
                    if frame.get("cmd") == "aibot_subscribe":
                        subscribe_seen.set()
                        await ws.send(
                            json.dumps(
                                {
                                    "cmd": "aibot_subscribe_resp",
                                    "headers": frame.get("headers") or {},
                                    "body": {"errcode": 0, "errmsg": "ok"},
                                }
                            )
                        )
                    elif frame.get("cmd") == "aibot_respond_msg":
                        reply_seen.set()
            except websockets.exceptions.ConnectionClosed:
                pass

        self._ws_server = await websockets.serve(_mock_wecom_server, "127.0.0.1", 0)
        port = self._ws_server.sockets[0].getsockname()[1]

        apr, _, _ = await self.approval_manager.create_approval(
            title="企微生产热更新审批",
            options=["approve", "reject"],
            wait=False,
        )

        # Default disabled check
        self.assertFalse(self.bridge.get_config()["enabled"])

        status = self.bridge.update_config(
            {
                "enabled": True,
                "ws_url": f"ws://127.0.0.1:{port}",
                "bot_id": "wecom_bot_001",
                "secret": "wecom_sec_super_secret",
                "allowed_user_ids": ["wecom_alice"],
                "heartbeat_interval_seconds": 60,
            }
        )
        self.assertEqual(status["secret"], SECRET_MASK)
        self.assertTrue(status["running"])

        # 1) Verify initial aibot_subscribe frame
        await asyncio.wait_for(subscribe_seen.wait(), timeout=3.0)
        sub_frame = received_frames[0]
        self.assertEqual(sub_frame["cmd"], "aibot_subscribe")
        self.assertEqual(sub_frame["body"]["bot_id"], "wecom_bot_001")
        self.assertEqual(sub_frame["body"]["secret"], "wecom_sec_super_secret")
        self.assertTrue(sub_frame["headers"]["req_id"])

        server_ws = server_ws_holder[0]

        # 2) Push stranger aibot_msg_callback -> ignored
        await server_ws.send(
            json.dumps(
                {
                    "cmd": "aibot_msg_callback",
                    "headers": {"req_id": "req_stranger_1"},
                    "body": {
                        "from": {"userid": "stranger_eve"},
                        "text": {"content": "1"},
                    },
                }
            )
        )
        await asyncio.sleep(0.1)
        self.assertEqual(
            [f for f in received_frames if f.get("cmd") == "aibot_respond_msg"], []
        )
        still_pending = self.approval_manager.get_approval(apr.id)
        assert still_pending is not None
        self.assertEqual(still_pending.status, "pending")

        # 3) Push authorized aibot_msg_callback approving the pending approval
        await server_ws.send(
            json.dumps(
                {
                    "cmd": "aibot_msg_callback",
                    "headers": {"req_id": "req_alice_77"},
                    "body": {
                        "from": {"userid": "wecom_alice"},
                        "text": {"content": "1"},
                    },
                }
            )
        )
        await asyncio.wait_for(reply_seen.wait(), timeout=3.0)

        resp_frames = [
            f for f in received_frames if f.get("cmd") == "aibot_respond_msg"
        ]
        self.assertEqual(len(resp_frames), 1)
        resp_f = resp_frames[0]
        self.assertEqual(resp_f["headers"]["req_id"], "req_alice_77")
        self.assertTrue(resp_f["body"]["finish"])
        self.assertEqual(resp_f["body"]["msgtype"], "text")
        self.assertTrue(resp_f["body"]["stream_id"])
        self.assertIn("企微生产热更新审批", resp_f["body"]["text"]["content"])

        decided = self.approval_manager.get_approval(apr.id)
        assert decided is not None
        self.assertEqual(decided.status, "approved")
        self.assertEqual(decided.decision, "approve")


# ---------------------------------------------------------------------------
# 3. DingTalk Stream Bridge (`DingTalkStreamBridge`)
# ---------------------------------------------------------------------------


class TestStage8DingTalkStreamBridge(unittest.IsolatedAsyncioTestCase):
    """Loopback WebSocket + MockTransport test for DingTalk Stream open/connect/Ack/sessionWebhook."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "dingtalk.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )
        self.chatops = ChatOpsRouter(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
        )
        self.http_requests: List[Dict[str, Any]] = []
        self.mock_ws_endpoint: str = ""
        self._ws_server: Any = None

        def _mock_dt_http(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8")) if request.content else {}
            self.http_requests.append(
                {"url": str(request.url), "path": request.url.path, "json": body}
            )
            if request.url.path.endswith("/v1.0/gateway/connections/open"):
                return httpx.Response(
                    200,
                    json={
                        "endpoint": self.mock_ws_endpoint,
                        "ticket": "dt_ticket_xyz_99",
                    },
                )
            if str(request.url).startswith("https://dt.mock.local/session/webhook"):
                return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
            return httpx.Response(404, json={"error": "not_found"})

        self.mock_http = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_dt_http)
        )
        self.bridge = DingTalkStreamBridge(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            chatops_router=self.chatops,
            http_client=self.mock_http,
        )

    async def asyncTearDown(self) -> None:
        await self.bridge.shutdown()
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()
            self._ws_server = None
        await self.mock_http.aclose()
        self.approval_manager.shutdown()
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_dingtalk_open_connect_immediate_ack_and_session_webhook_reply(self) -> None:
        connected_paths: List[str] = []
        received_acks: List[Dict[str, Any]] = []
        connected_ev = asyncio.Event()
        ack_count_events: Dict[int, asyncio.Event] = {
            1: asyncio.Event(),
            2: asyncio.Event(),
            3: asyncio.Event(),
        }
        server_ws_holder: List[Any] = []

        async def _mock_dt_ws_server(ws: Any) -> None:
            connected_paths.append(_ws_request_path(ws))
            server_ws_holder.append(ws)
            connected_ev.set()
            try:
                async for raw in ws:
                    ack = json.loads(raw)
                    received_acks.append(ack)
                    ev = ack_count_events.get(len(received_acks))
                    if ev is not None:
                        ev.set()
            except websockets.exceptions.ConnectionClosed:
                pass

        self._ws_server = await websockets.serve(_mock_dt_ws_server, "127.0.0.1", 0)
        port = self._ws_server.sockets[0].getsockname()[1]
        self.mock_ws_endpoint = f"ws://127.0.0.1:{port}/stream"

        apr, _, _ = await self.approval_manager.create_approval(
            title="钉钉灰度发布审批",
            options=["approve", "reject"],
            wait=False,
        )

        self.assertFalse(self.bridge.get_config()["enabled"])
        self.bridge.update_config(
            {
                "enabled": True,
                "client_id": "ding_client_01",
                "client_secret": "ding_secret_01",
                "allowed_user_ids": ["staff_alice"],
            }
        )

        await asyncio.wait_for(connected_ev.wait(), timeout=3.0)

        # Verify POST /v1.0/gateway/connections/open payload
        open_reqs = [
            r
            for r in self.http_requests
            if r["path"].endswith("/v1.0/gateway/connections/open")
        ]
        self.assertEqual(len(open_reqs), 1)
        self.assertEqual(open_reqs[0]["json"]["clientId"], "ding_client_01")
        self.assertEqual(open_reqs[0]["json"]["clientSecret"], "ding_secret_01")
        self.assertEqual(
            open_reqs[0]["json"]["subscriptions"], DINGTALK_STREAM_SUBSCRIPTIONS
        )

        # Verify WS connected with ?ticket=...
        self.assertEqual(connected_paths[0], "/stream?ticket=dt_ticket_xyz_99")
        server_ws = server_ws_holder[0]

        # 1) Stranger callback: must STILL receive immediate Ack, but NO approval and NO webhook reply
        await server_ws.send(
            json.dumps(
                {
                    "type": "CALLBACK",
                    "headers": {
                        "messageId": "dt_msg_stranger_1",
                        "topic": "/v1.0/im/bot/messages/get",
                    },
                    "data": json.dumps(
                        {
                            "senderStaffId": "staff_stranger",
                            "text": {"content": "1"},
                            "sessionWebhook": "https://dt.mock.local/session/webhook",
                        }
                    ),
                }
            )
        )
        await asyncio.wait_for(ack_count_events[1].wait(), timeout=3.0)
        ack1 = received_acks[0]
        self.assertEqual(ack1["code"], 200)
        self.assertEqual(ack1["headers"]["messageId"], "dt_msg_stranger_1")
        self.assertEqual(ack1["data"], '{"status":"SUCCESS"}')

        await asyncio.sleep(0.05)
        still_pending = self.approval_manager.get_approval(apr.id)
        assert still_pending is not None
        self.assertEqual(still_pending.status, "pending")
        self.assertEqual(
            [r for r in self.http_requests if "session/webhook" in r["url"]], []
        )

        # 2) Authorized callback: immediate Ack + ChatOps execution + POST to sessionWebhook
        await server_ws.send(
            json.dumps(
                {
                    "type": "CALLBACK",
                    "headers": {
                        "messageId": "dt_msg_ok_2",
                        "topic": "/v1.0/im/bot/messages/get",
                    },
                    "data": json.dumps(
                        {
                            "senderStaffId": "staff_alice",
                            "text": {"content": "1"},
                            "sessionWebhook": "https://dt.mock.local/session/webhook",
                        }
                    ),
                }
            )
        )
        await asyncio.wait_for(ack_count_events[2].wait(), timeout=3.0)
        ack2 = received_acks[1]
        self.assertEqual(ack2["code"], 200)
        self.assertEqual(ack2["headers"]["messageId"], "dt_msg_ok_2")
        self.assertEqual(ack2["headers"]["contentType"], "application/json")
        self.assertEqual(ack2["data"], '{"status":"SUCCESS"}')

        ok_posted = await _wait_until(
            lambda: any("session/webhook" in r["url"] for r in self.http_requests),
            timeout=3.0,
        )
        self.assertTrue(ok_posted)

        decided = self.approval_manager.get_approval(apr.id)
        assert decided is not None
        self.assertEqual(decided.status, "approved")

        wh_reqs = [r for r in self.http_requests if "session/webhook" in r["url"]]
        self.assertEqual(len(wh_reqs), 1)
        self.assertEqual(wh_reqs[0]["json"]["msgtype"], "text")
        self.assertIn("钉钉灰度发布审批", wh_reqs[0]["json"]["text"]["content"])

        # 3) SYSTEM ping frame -> echoes messageId and opaque data
        await server_ws.send(
            json.dumps(
                {
                    "type": "SYSTEM",
                    "headers": {"messageId": "dt_ping_3", "topic": "ping"},
                    "data": '{"opaque":"hb_42"}',
                }
            )
        )
        await asyncio.wait_for(ack_count_events[3].wait(), timeout=3.0)
        ack3 = received_acks[2]
        self.assertEqual(ack3["code"], 200)
        self.assertEqual(ack3["headers"]["messageId"], "dt_ping_3")
        self.assertEqual(ack3["data"], '{"opaque":"hb_42"}')


# ---------------------------------------------------------------------------
# 4. Feishu WebSocket Bridge & Pure-Python `pbbp2` Protobuf Codec
# ---------------------------------------------------------------------------


class TestStage8FeishuWSBridgeAndPbbp2(unittest.IsolatedAsyncioTestCase):
    """Tests pure-Python `pbbp2` protobuf wire codec round-trip & binary WS bridge."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "feishu.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )
        self.chatops = ChatOpsRouter(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
        )
        self.http_requests: List[Dict[str, Any]] = []
        self.mock_ws_url: str = ""
        self._ws_server: Any = None

        def _mock_feishu_http(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8")) if request.content else {}
            self.http_requests.append(
                {
                    "url": str(request.url),
                    "path": request.url.path,
                    "params": dict(request.url.params),
                    "headers": {k.lower(): v for k, v in request.headers.items()},
                    "json": body,
                }
            )
            if request.url.path.endswith("/callback/ws/endpoint"):
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "URL": self.mock_ws_url,
                            "ClientConfig": {"PingInterval": 30},
                        },
                    },
                )
            if request.url.path.endswith("/open-apis/auth/v3/tenant_access_token/internal"):
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "tenant_access_token": "t-feishu-tenant-token-888",
                        "expire": 7200,
                    },
                )
            if request.url.path.endswith("/open-apis/im/v1/messages"):
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"message_id": "om_reply_001"}},
                )
            return httpx.Response(404, json={"code": 404})

        self.mock_http = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_feishu_http)
        )
        self.bridge = FeishuWSBridge(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            chatops_router=self.chatops,
            http_client=self.mock_http,
        )

    async def asyncTearDown(self) -> None:
        await self.bridge.shutdown()
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()
            self._ws_server = None
        await self.mock_http.aclose()
        self.approval_manager.shutdown()
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_1_pbbp2_roundtrip_all_9_fields_utf8_and_large_varints(self) -> None:
        """Pure-Python `encode_pbbp2_frame` -> `decode_pbbp2_frame` preserves all 9 protobuf fields."""
        utf8_payload = json.dumps(
            {"event": "飞书长连接测试🚀", "status": "批准通过", "code": 200},
            ensure_ascii=False,
        ).encode("utf-8")

        original = Pbbp2Frame(
            seq_id=(1 << 62) + 9876543210,
            log_id=(1 << 58) + 1234567890,
            service=33554433,
            method=1,
            headers={
                "type": "event",
                "message_id": "om_中文_hdr_01",
                "biz_rt": "15",
                "trace": "trace-飞书-αβγ",
            },
            payload_encoding="utf-8",
            payload_type="application/json",
            payload=utf8_payload,
            log_id_new="log-new-2026-中文-9f8e7d",
        )

        encoded = encode_pbbp2_frame(original)
        self.assertIsInstance(encoded, bytes)
        self.assertGreater(len(encoded), len(utf8_payload))

        decoded = decode_pbbp2_frame(encoded)
        self.assertEqual(decoded.seq_id, original.seq_id)
        self.assertEqual(decoded.log_id, original.log_id)
        self.assertEqual(decoded.service, original.service)
        self.assertEqual(decoded.method, original.method)
        self.assertEqual(decoded.headers, original.headers)
        self.assertEqual(decoded.payload_encoding, original.payload_encoding)
        self.assertEqual(decoded.payload_type, original.payload_type)
        self.assertEqual(decoded.payload, original.payload)
        self.assertEqual(decoded.log_id_new, original.log_id_new)

        # Signed negative int32 service and default empty frame edge cases
        neg_frame = Pbbp2Frame(seq_id=1, log_id=2, service=-12345, method=0)
        dec_neg = decode_pbbp2_frame(encode_pbbp2_frame(neg_frame))
        self.assertEqual(dec_neg.service, -12345)
        self.assertEqual(dec_neg.method, 0)

        empty_dec = decode_pbbp2_frame(encode_pbbp2_frame(Pbbp2Frame()))
        self.assertEqual(empty_dec.seq_id, 0)
        self.assertEqual(empty_dec.headers, {})
        self.assertEqual(empty_dec.payload, b"")

        # Truncated binary data raises ValueError cleanly
        with self.assertRaises(ValueError):
            decode_pbbp2_frame(b"\x08\x80\x80")

    async def test_2_feishu_binary_ws_message_and_card_trigger_ack_and_openapi_reply(self) -> None:
        """Binary WS receives `im.message.receive_v1` & `card.action.trigger`, Acks <3s, replies via OpenAPI."""
        received_acks: List[Tuple[float, Pbbp2Frame]] = []
        connected_ev = asyncio.Event()
        ack_events: Dict[int, asyncio.Event] = {
            1: asyncio.Event(),
            2: asyncio.Event(),
            3: asyncio.Event(),
        }
        server_ws_holder: List[Any] = []

        async def _mock_feishu_ws_server(ws: Any) -> None:
            server_ws_holder.append(ws)
            connected_ev.set()
            try:
                async for raw in ws:
                    self.assertIsInstance(raw, (bytes, bytearray))
                    frame = decode_pbbp2_frame(bytes(raw))
                    if frame.method == 1:
                        received_acks.append((time.monotonic(), frame))
                        ev = ack_events.get(len(received_acks))
                        if ev is not None:
                            ev.set()
            except websockets.exceptions.ConnectionClosed:
                pass

        self._ws_server = await websockets.serve(_mock_feishu_ws_server, "127.0.0.1", 0)
        port = self._ws_server.sockets[0].getsockname()[1]
        self.mock_ws_url = f"ws://127.0.0.1:{port}/ws?service_id=4201"

        apr1, _, _ = await self.approval_manager.create_approval(
            title="飞书文本批复工单",
            options=["approve", "reject"],
            wait=False,
        )
        apr2, _, _ = await self.approval_manager.create_approval(
            title="飞书交互卡片工单",
            options=["approve", "reject"],
            wait=False,
        )

        self.assertFalse(self.bridge.get_config()["enabled"])
        self.bridge.update_config(
            {
                "enabled": True,
                "app_id": "cli_feishu_test_01",
                "app_secret": "sec_feishu_test_01",
                "allowed_user_ids": ["ou_feishu_admin"],
            }
        )

        await asyncio.wait_for(connected_ev.wait(), timeout=3.0)
        server_ws = server_ws_holder[0]

        # Verify endpoint fetch request
        ep_reqs = [
            r for r in self.http_requests if r["path"].endswith("/callback/ws/endpoint")
        ]
        self.assertEqual(len(ep_reqs), 1)
        self.assertEqual(ep_reqs[0]["json"]["AppID"], "cli_feishu_test_01")
        self.assertEqual(ep_reqs[0]["json"]["AppSecret"], "sec_feishu_test_01")

        # Case A: `im.message.receive_v1` from authorized user
        msg_event_payload = json.dumps(
            {
                "schema": "2.0",
                "header": {"event_type": "im.message.receive_v1"},
                "event": {
                    "sender": {"sender_id": {"open_id": "ou_feishu_admin"}},
                    "message": {
                        "chat_id": "oc_feishu_chat_1",
                        "content": json.dumps(
                            {"text": f"@_user_1 /approve {apr1.id} 飞书文字确认"}
                        ),
                    },
                },
            },
            ensure_ascii=False,
        ).encode("utf-8")

        t0 = time.monotonic()
        await server_ws.send(
            encode_pbbp2_frame(
                Pbbp2Frame(
                    seq_id=7001,
                    log_id=8001,
                    service=4201,
                    method=1,
                    headers={"type": "event", "message_id": "fm_001"},
                    payload_type="application/json",
                    payload=msg_event_payload,
                )
            )
        )
        await asyncio.wait_for(ack_events[1].wait(), timeout=3.0)
        ack_ts1, ack1 = received_acks[0]
        self.assertLess(ack_ts1 - t0, 3.0)
        self.assertEqual(ack1.seq_id, 7001)
        self.assertEqual(ack1.log_id, 8001)
        self.assertEqual(ack1.service, 4201)
        self.assertEqual(ack1.method, 1)
        self.assertEqual(ack1.payload, b'{"code":200}')

        msg_replied = await _wait_until(
            lambda: any(
                r["path"].endswith("/open-apis/im/v1/messages")
                for r in self.http_requests
            ),
            timeout=3.0,
        )
        self.assertTrue(msg_replied)

        dec1 = self.approval_manager.get_approval(apr1.id)
        assert dec1 is not None
        self.assertEqual(dec1.status, "approved")
        self.assertEqual(dec1.comment, "飞书文字确认")

        # Verify tenant_access_token + message reply OpenAPI calls
        tok_reqs = [
            r
            for r in self.http_requests
            if r["path"].endswith("/open-apis/auth/v3/tenant_access_token/internal")
        ]
        self.assertEqual(len(tok_reqs), 1)
        im_reqs = [
            r for r in self.http_requests if r["path"].endswith("/open-apis/im/v1/messages")
        ]
        self.assertEqual(len(im_reqs), 1)
        self.assertEqual(
            im_reqs[0]["headers"]["authorization"],
            "Bearer t-feishu-tenant-token-888",
        )
        self.assertEqual(im_reqs[0]["params"]["receive_id_type"], "chat_id")
        self.assertEqual(im_reqs[0]["json"]["receive_id"], "oc_feishu_chat_1")
        self.assertIn(apr1.id, json.loads(im_reqs[0]["json"]["content"])["text"])

        # Case B: stranger message is still Acked <3s, but blocked from approving apr2
        stranger_payload = json.dumps(
            {
                "header": {"event_type": "im.message.receive_v1"},
                "event": {
                    "sender": {"sender_id": {"open_id": "ou_stranger_999"}},
                    "message": {
                        "chat_id": "oc_stranger",
                        "content": json.dumps({"text": "1"}),
                    },
                },
            }
        ).encode("utf-8")
        await server_ws.send(
            encode_pbbp2_frame(
                Pbbp2Frame(
                    seq_id=7002,
                    log_id=8002,
                    service=4201,
                    method=1,
                    headers={"type": "event"},
                    payload=stranger_payload,
                )
            )
        )
        await asyncio.wait_for(ack_events[2].wait(), timeout=3.0)
        self.assertEqual(received_acks[1][1].payload, b'{"code":200}')
        await asyncio.sleep(0.05)
        still_p2 = self.approval_manager.get_approval(apr2.id)
        assert still_p2 is not None
        self.assertEqual(still_p2.status, "pending")

        # Case C: `card.action.trigger` interactive card button click
        card_payload = json.dumps(
            {
                "header": {"event_type": "card.action.trigger"},
                "event": {
                    "operator": {"open_id": "ou_feishu_admin"},
                    "action": {
                        "value": {
                            "approval_id": apr2.id,
                            "decision": "approve",
                            "comment": "卡片按钮一键批准",
                        }
                    },
                },
            },
            ensure_ascii=False,
        ).encode("utf-8")

        t2 = time.monotonic()
        await server_ws.send(
            encode_pbbp2_frame(
                Pbbp2Frame(
                    seq_id=7003,
                    log_id=8003,
                    service=4201,
                    method=1,
                    headers={"type": "card"},
                    payload=card_payload,
                )
            )
        )
        await asyncio.wait_for(ack_events[3].wait(), timeout=3.0)
        ack_ts3, ack3 = received_acks[2]
        self.assertLess(ack_ts3 - t2, 3.0)
        self.assertEqual(ack3.seq_id, 7003)
        self.assertEqual(ack3.log_id, 8003)
        self.assertEqual(ack3.service, 4201)
        self.assertEqual(ack3.payload, b'{"code":200}')

        card_replied = await _wait_until(
            lambda: len(
                [
                    r
                    for r in self.http_requests
                    if r["path"].endswith("/open-apis/im/v1/messages")
                ]
            )
            >= 2,
            timeout=3.0,
        )
        self.assertTrue(card_replied)

        dec2 = self.approval_manager.get_approval(apr2.id)
        assert dec2 is not None
        self.assertEqual(dec2.status, "approved")
        self.assertEqual(dec2.comment, "卡片按钮一键批准")

        im_reqs_all = [
            r for r in self.http_requests if r["path"].endswith("/open-apis/im/v1/messages")
        ]
        self.assertEqual(len(im_reqs_all), 2)
        self.assertEqual(im_reqs_all[1]["params"]["receive_id_type"], "open_id")
        self.assertEqual(im_reqs_all[1]["json"]["receive_id"], "ou_feishu_admin")
        self.assertIn(apr2.id, json.loads(im_reqs_all[1]["json"]["content"])["text"])
        # Cached tenant_access_token was reused (still 1 auth call)
        tok_reqs_after = [
            r
            for r in self.http_requests
            if r["path"].endswith("/open-apis/auth/v3/tenant_access_token/internal")
        ]
        self.assertEqual(len(tok_reqs_after), 1)


# ---------------------------------------------------------------------------
# 5. QQ OneBot v11 WebSocket Bridge (`OneBotWSBridge`)
# ---------------------------------------------------------------------------


class TestStage8OneBotWSBridge(unittest.IsolatedAsyncioTestCase):
    """Forward WS loopback server tests & direct async `handle_reverse_ws` tests."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "onebot.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )
        self.chatops = ChatOpsRouter(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
        )
        self.bridge = OneBotWSBridge(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            chatops_router=self.chatops,
        )
        self._ws_server: Any = None

    async def asyncTearDown(self) -> None:
        await self.bridge.shutdown()
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()
            self._ws_server = None
        self.approval_manager.shutdown()
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_1_forward_ws_whitelist_status_dnd_and_approval(self) -> None:
        """Forward WS enforces whitelist, routes `/status`, `/dnd on|off`, `1`, and replies via `send_msg`."""
        received_actions: List[Dict[str, Any]] = []
        handshake_headers: Dict[str, str] = {}
        connected_ev = asyncio.Event()
        action_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        server_ws_holder: List[Any] = []

        async def _mock_onebot_server(ws: Any) -> None:
            handshake_headers.update(_ws_request_headers(ws))
            server_ws_holder.append(ws)
            connected_ev.set()
            try:
                async for raw in ws:
                    payload = json.loads(raw)
                    received_actions.append(payload)
                    await action_queue.put(payload)
            except websockets.exceptions.ConnectionClosed:
                pass

        self._ws_server = await websockets.serve(_mock_onebot_server, "127.0.0.1", 0)
        port = self._ws_server.sockets[0].getsockname()[1]

        apr, _, _ = await self.approval_manager.create_approval(
            title="QQ机器人重启审批",
            options=["approve", "reject"],
            wait=False,
        )

        self.assertFalse(self.bridge.get_config()["enabled"])
        self.bridge.update_config(
            {
                "enabled": True,
                "mode": "forward_ws",
                "ws_url": f"ws://127.0.0.1:{port}",
                "access_token": "ob_fwd_secret_token",
                "allowed_user_ids": ["10001"],
                "allowed_group_ids": ["888001"],
            }
        )

        await asyncio.wait_for(connected_ev.wait(), timeout=3.0)
        self.assertEqual(
            handshake_headers.get("authorization"), "Bearer ob_fwd_secret_token"
        )
        server_ws = server_ws_holder[0]

        # 1) Stranger message blocked
        await server_ws.send(
            json.dumps(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 99999,
                    "raw_message": "1",
                }
            )
        )
        await asyncio.sleep(0.08)
        self.assertEqual(len(received_actions), 0)
        still_p = self.approval_manager.get_approval(apr.id)
        assert still_p is not None
        self.assertEqual(still_p.status, "pending")

        # 2) Authorized `/status`
        await server_ws.send(
            json.dumps(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 10001,
                    "raw_message": "/status",
                }
            )
        )
        act_status = await asyncio.wait_for(action_queue.get(), timeout=3.0)
        self.assertEqual(act_status["action"], "send_msg")
        self.assertEqual(act_status["params"]["message_type"], "private")
        self.assertEqual(act_status["params"]["user_id"], 10001)
        self.assertIn("OmniPush 系统运行快照", act_status["params"]["message"])

        # 3) Authorized `/dnd on`
        await server_ws.send(
            json.dumps(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 10001,
                    "raw_message": "/dnd on",
                }
            )
        )
        act_dnd_on = await asyncio.wait_for(action_queue.get(), timeout=3.0)
        self.assertEqual(act_dnd_on["action"], "send_msg")
        self.assertIn("免打扰模式已开启", act_dnd_on["params"]["message"])
        self.assertTrue(self.storage.get_setting("dnd_enabled"))

        # 4) Authorized `/dnd off`
        await server_ws.send(
            json.dumps(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 10001,
                    "raw_message": "/dnd off",
                }
            )
        )
        act_dnd_off = await asyncio.wait_for(action_queue.get(), timeout=3.0)
        self.assertEqual(act_dnd_off["action"], "send_msg")
        self.assertIn("免打扰模式已关闭", act_dnd_off["params"]["message"])
        self.assertFalse(self.storage.get_setting("dnd_enabled"))

        # 5) Authorized `1` quick approval
        await server_ws.send(
            json.dumps(
                {
                    "post_type": "message",
                    "message_type": "private",
                    "user_id": 10001,
                    "raw_message": "1",
                }
            )
        )
        act_apr = await asyncio.wait_for(action_queue.get(), timeout=3.0)
        self.assertEqual(act_apr["action"], "send_msg")
        self.assertIn("QQ机器人重启审批", act_apr["params"]["message"])
        decided = self.approval_manager.get_approval(apr.id)
        assert decided is not None
        self.assertEqual(decided.status, "approved")

        # 6) Group segment-array message in allowed_group_ids
        await server_ws.send(
            json.dumps(
                {
                    "post_type": "message",
                    "message_type": "group",
                    "user_id": 55555,
                    "group_id": 888001,
                    "message": [{"type": "text", "data": {"text": "/pending"}}],
                }
            )
        )
        act_grp = await asyncio.wait_for(action_queue.get(), timeout=3.0)
        self.assertEqual(act_grp["action"], "send_msg")
        self.assertEqual(act_grp["params"]["message_type"], "group")
        self.assertEqual(act_grp["params"]["group_id"], 888001)
        self.assertIn("没有待处理审批", act_grp["params"]["message"])

    async def test_2_reverse_ws_handler_auth_and_reply(self) -> None:
        """`handle_reverse_ws` rejects disabled/unauthorized sockets with 1008 and serves authorized clients."""
        # Disabled bridge -> rejected with 1008
        ws_disabled = _FakeReverseWebSocket()
        await self.bridge.handle_reverse_ws(ws_disabled)
        self.assertFalse(ws_disabled.accepted)
        self.assertTrue(ws_disabled.closed)
        self.assertEqual(ws_disabled.close_code, 1008)

        # Configure reverse_ws with access_token
        self.bridge.update_config(
            {
                "enabled": True,
                "mode": "reverse_ws",
                "access_token": "rev_secret_888",
                "allowed_user_ids": ["20002"],
            }
        )

        # Unauthorized token -> rejected with 1008
        ws_bad = _FakeReverseWebSocket(
            headers={"Authorization": "Bearer wrong_token"}
        )
        await self.bridge.handle_reverse_ws(ws_bad)
        self.assertFalse(ws_bad.accepted)
        self.assertTrue(ws_bad.closed)
        self.assertEqual(ws_bad.close_code, 1008)

        # Authorized token + pending approval -> accepted, handled, replied
        apr, _, _ = await self.approval_manager.create_approval(
            title="反向WS审批验证",
            options=["approve", "reject"],
            wait=False,
        )
        ws_ok = _FakeReverseWebSocket(
            incoming_messages=[
                json.dumps(
                    {
                        "post_type": "message",
                        "message_type": "private",
                        "user_id": 20002,
                        "raw_message": "1",
                    }
                )
            ],
            headers={"Authorization": "Bearer rev_secret_888"},
        )
        await self.bridge.handle_reverse_ws(ws_ok)
        self.assertTrue(ws_ok.accepted)
        self.assertEqual(len(ws_ok.sent_texts), 1)
        sent = json.loads(ws_ok.sent_texts[0])
        self.assertEqual(sent["action"], "send_msg")
        self.assertEqual(sent["params"]["user_id"], 20002)
        self.assertIn("反向WS审批验证", sent["params"]["message"])

        dec = self.approval_manager.get_approval(apr.id)
        assert dec is not None
        self.assertEqual(dec.status, "approved")


class TestStage8OneBotReverseWSFastAPIRoute(unittest.TestCase):
    """End-to-end FastAPI `/api/v1/bridges/onebot/ws` reverse WS route test."""

    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "onebot_fastapi.db"
        self.storage = OmniPushStorage(self.db_path)
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)

    def tearDown(self) -> None:
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    def test_fastapi_onebot_reverse_ws_token_rejection_and_authorized_chatops(self) -> None:
        with TestClient(self.app) as client:
            cfg_resp = client.put(
                "/api/v1/bridges/onebot-ws",
                json={
                    "enabled": True,
                    "mode": "reverse_ws",
                    "access_token": "fastapi_ob_tok_123",
                    "allowed_user_ids": ["30003"],
                },
            )
            self.assertEqual(cfg_resp.status_code, 200)
            self.assertEqual(cfg_resp.json()["access_token"], SECRET_MASK)

            # Wrong access_token rejected
            with self.assertRaises(WebSocketDisconnect) as ctx:
                with client.websocket_connect(
                    "/api/v1/bridges/onebot/ws?access_token=invalid_tok"
                ) as ws:
                    ws.receive_text()
            self.assertEqual(ctx.exception.code, 1008)

            # Valid access_token accepted & serves ChatOps
            with client.websocket_connect(
                "/api/v1/bridges/onebot/ws?access_token=fastapi_ob_tok_123"
            ) as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "post_type": "message",
                            "message_type": "private",
                            "user_id": 30003,
                            "raw_message": "/help",
                        }
                    )
                )
                reply = json.loads(ws.receive_text())
                self.assertEqual(reply["action"], "send_msg")
                self.assertEqual(reply["params"]["user_id"], 30003)
                self.assertIn("/pending", reply["params"]["message"])


# ---------------------------------------------------------------------------
# 6. Human Input Form Approval, MCP `ask_human_input` & ChatOps Relay
# ---------------------------------------------------------------------------


class TestStage8HumanInputAndChatOps(unittest.IsolatedAsyncioTestCase):
    """Tests multimodal human-input form approvals, MCP `ask_human_input`, and ChatOps commands."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "human_input.db"
        self.media_dir = Path(self._tmp_dir.name) / "media"
        self.storage = OmniPushStorage(self.db_path)
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )
        self.app = create_app(
            engine=self.engine,
            storage=self.storage,
            approval_manager=self.approval_manager,
        )
        self.media_manager = MediaManager(
            storage=self.storage, media_dir=self.media_dir
        )
        self.app.state.media_manager = self.media_manager
        self.engine.media_manager = self.media_manager

        self._p_media_default = patch.object(
            MediaManager, "DEFAULT_MEDIA_DIR", self.media_dir
        )
        self._p_media_default.start()

        self.delivered_webhooks: List[Tuple[str, PushMessage, Dict[str, Any]]] = []

        async def _fake_webhook_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.delivered_webhooks.append((channel_id, msg, dict(config)))
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                raw_response={"ok": True},
            )

        self._p_webhook = patch.object(
            CustomWebhookChannel, "_do_send", side_effect=_fake_webhook_send
        )
        self._p_webhook.start()

        self.mcp_server: OmniPushMCPServer = self.app.state.mcp_server
        self.chatops: ChatOpsRouter = self.app.state.remote_bridge.chatops_router

        self.api_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 55002)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.api_client.aclose()
        await _shutdown_app_state(self.app)
        self._p_webhook.stop()
        self._p_media_default.stop()
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_1_human_input_form_html_media_422_wakeup_and_password_masking(self) -> None:
        """Approval with text/password/select fields + image renders HTML, validates 422, wakes wait=True, masks password."""
        media_meta = self.media_manager.save_base64(
            TINY_PNG_B64, filename="captcha_qr.png", mime_type="image/png"
        )
        media_token = media_meta["token"]

        # Confirm public media route serves the image cleanly
        media_resp = await self.api_client.get(f"/media/{media_token}")
        self.assertEqual(media_resp.status_code, 200)
        self.assertEqual(media_resp.content, TINY_PNG_BYTES)

        fields = [
            ApprovalInputField(
                key="otp",
                label="动态验证码",
                field_type="text",
                required=True,
                placeholder="请输入 6 位数字",
            ),
            ApprovalInputField(
                key="pin",
                label="安全 PIN 码",
                field_type="password",
                required=True,
            ),
            ApprovalInputField(
                key="env",
                label="目标环境",
                field_type="select",
                required=False,
                options=["staging", "prod"],
            ),
        ]

        # Launch suspended wait=True approval coroutine
        wait_task = asyncio.create_task(
            self.approval_manager.create_approval(
                title="登录二次验证表单",
                description="请查看下方验证码图片并填写表单",
                options=["submit", "reject"],
                requester="login-bot",
                input_fields=fields,
                attachment_tokens=[media_token],
                wait=True,
                wait_timeout=10.0,
            )
        )

        appeared = await _wait_until(
            lambda: len(self.approval_manager.list_approvals(status="pending")) == 1,
            timeout=3.0,
        )
        self.assertTrue(appeared)
        pending_rec = self.approval_manager.list_approvals(status="pending")[0]

        # Verify GET /approve/{token} renders media image and dynamic form inputs
        page_resp = await self.api_client.get(f"/approve/{pending_rec.token}")
        self.assertEqual(page_resp.status_code, 200)
        html_body = page_resp.text
        self.assertIn(f'<img src="/media/{media_token}"', html_body)
        self.assertIn('data-input-key="otp"', html_body)
        self.assertIn('data-input-key="pin"', html_body)
        self.assertIn('type="password"', html_body)
        self.assertIn('data-input-key="env"', html_body)
        self.assertIn('<option value="staging">staging</option>', html_body)
        self.assertIn('<option value="prod">prod</option>', html_body)

        # Submitting with missing required `pin` field MUST return HTTP 422
        missing_resp = await self.api_client.post(
            f"/approve/{pending_rec.token}/decide",
            json={"decision": "submit", "input_values": {"otp": "839201"}},
        )
        self.assertEqual(missing_resp.status_code, 422)
        self.assertIn("pin", missing_resp.json()["detail"])
        self.assertFalse(wait_task.done())

        # Submitting with all required fields succeeds & wakes wait=True coroutine
        ok_resp = await self.api_client.post(
            f"/approve/{pending_rec.token}/decide",
            json={
                "decision": "submit",
                "comment": "已核对二维码",
                "input_values": {"otp": "839201", "pin": "secret99", "env": "prod"},
            },
        )
        self.assertEqual(ok_resp.status_code, 200)

        woken_rec, _, _ = await asyncio.wait_for(wait_task, timeout=3.0)
        self.assertEqual(woken_rec.status, "approved")
        self.assertEqual(woken_rec.decision, "submit")
        self.assertEqual(
            woken_rec.input_values,
            {"otp": "839201", "pin": "secret99", "env": "prod"},
        )

        # Read-only decided HTML page displays otp/env and masks password field as ********
        readonly_resp = await self.api_client.get(f"/approve/{pending_rec.token}")
        self.assertEqual(readonly_resp.status_code, 200)
        ro_html = readonly_resp.text
        self.assertIn("839201", ro_html)
        self.assertIn("prod", ro_html)
        self.assertIn("********", ro_html)
        self.assertNotIn("secret99", ro_html)

        # Replay prevention returns HTTP 409
        replay_resp = await self.api_client.post(
            f"/approve/{pending_rec.token}/decide",
            json={
                "decision": "submit",
                "input_values": {"otp": "000000", "pin": "other"},
            },
        )
        self.assertEqual(replay_resp.status_code, 409)

    async def test_2_mcp_ask_human_input_woken_by_chatops_input_and_code(self) -> None:
        """MCP `tools/call` -> `ask_human_input` suspended coroutine woken by `/input` and `/code`."""
        # 1) Verify `ask_human_input` is declared in tools/list
        list_resp = await self.mcp_server.handle_raw_payload(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        )
        assert isinstance(list_resp, dict)
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertIn("ask_human_input", tool_names)

        # 2) Invoke `ask_human_input` with single field + base64 image, wake via `/input 839201`
        mcp_task_1 = asyncio.create_task(
            self.mcp_server.handle_raw_payload(
                {
                    "jsonrpc": "2.0",
                    "id": 101,
                    "method": "tools/call",
                    "params": {
                        "name": "ask_human_input",
                        "arguments": {
                            "title": "控制台登录验证码",
                            "description": "请查看截图后回填验证码",
                            "input_fields": [
                                {
                                    "key": "otp",
                                    "label": "短信验证码",
                                    "field_type": "text",
                                    "required": True,
                                }
                            ],
                            "attachment_base64": TINY_PNG_B64,
                            "timeout_seconds": 10,
                        },
                    },
                },
                context={"base_url": "http://testserver"},
            )
        )

        self.assertTrue(
            await _wait_until(
                lambda: len(self.approval_manager.list_approvals(status="pending")) == 1,
                timeout=3.0,
            )
        )
        pending1 = self.approval_manager.list_approvals(status="pending")[0]
        self.assertEqual(len(pending1.attachment_tokens), 1)

        chat_reply_1 = await self.chatops.handle_text(
            "/input 839201", sender_id="admin_wx", source="wechat_clawbot"
        )
        assert chat_reply_1 is not None
        self.assertIn("表单已提交生效", chat_reply_1)
        self.assertIn("otp=839201", chat_reply_1)

        rpc_res_1 = await asyncio.wait_for(mcp_task_1, timeout=3.0)
        assert isinstance(rpc_res_1, dict)
        self.assertFalse(rpc_res_1["result"]["isError"])
        body_1 = json.loads(rpc_res_1["result"]["content"][0]["text"])
        self.assertEqual(body_1["status"], "approved")
        self.assertTrue(body_1["approved"])
        self.assertFalse(body_1["timed_out"])
        self.assertEqual(body_1["input_values"], {"otp": "839201"})
        self.assertEqual(body_1["attachment_tokens"], pending1.attachment_tokens)

        # 3) Invoke second `ask_human_input`, wake via `/code 654321`
        mcp_task_2 = asyncio.create_task(
            self.mcp_server.handle_raw_payload(
                {
                    "jsonrpc": "2.0",
                    "id": 102,
                    "method": "tools/call",
                    "params": {
                        "name": "ask_human_input",
                        "arguments": {
                            "title": "二次 MFA 验证码",
                            "input_fields": [
                                {
                                    "key": "mfa",
                                    "label": "MFA 动态码",
                                    "field_type": "text",
                                    "required": True,
                                }
                            ],
                            "timeout_seconds": 10,
                        },
                    },
                },
                context={"base_url": "http://testserver"},
            )
        )

        self.assertTrue(
            await _wait_until(
                lambda: len(self.approval_manager.list_approvals(status="pending")) == 1,
                timeout=3.0,
            )
        )
        chat_reply_2 = await self.chatops.handle_text(
            "/code 654321", sender_id="admin_qq", source="onebot_ws"
        )
        assert chat_reply_2 is not None
        self.assertIn("mfa=654321", chat_reply_2)

        rpc_res_2 = await asyncio.wait_for(mcp_task_2, timeout=3.0)
        assert isinstance(rpc_res_2, dict)
        self.assertFalse(rpc_res_2["result"]["isError"])
        body_2 = json.loads(rpc_res_2["result"]["content"][0]["text"])
        self.assertEqual(body_2["status"], "approved")
        self.assertEqual(body_2["input_values"], {"mfa": "654321"})

        # 4) Multi-field `/input otp=112233 pin=mysecret` masks password in chat reply
        mcp_task_3 = asyncio.create_task(
            self.mcp_server.handle_raw_payload(
                {
                    "jsonrpc": "2.0",
                    "id": 103,
                    "method": "tools/call",
                    "params": {
                        "name": "ask_human_input",
                        "arguments": {
                            "title": "多字段凭证回填",
                            "input_fields": [
                                {"key": "otp", "label": "验证码", "field_type": "text", "required": True},
                                {"key": "pin", "label": "口令", "field_type": "password", "required": True},
                            ],
                            "timeout_seconds": 10,
                        },
                    },
                },
                context={"base_url": "http://testserver"},
            )
        )
        self.assertTrue(
            await _wait_until(
                lambda: len(self.approval_manager.list_approvals(status="pending")) == 1,
                timeout=3.0,
            )
        )
        chat_reply_3 = await self.chatops.handle_text(
            "/input otp=112233 pin=mysecret", sender_id="admin_wx", source="wechat_clawbot"
        )
        assert chat_reply_3 is not None
        self.assertIn("otp=112233", chat_reply_3)
        self.assertIn("pin=********", chat_reply_3)
        self.assertNotIn("mysecret", chat_reply_3)

        rpc_res_3 = await asyncio.wait_for(mcp_task_3, timeout=3.0)
        assert isinstance(rpc_res_3, dict)
        body_3 = json.loads(rpc_res_3["result"]["content"][0]["text"])
        self.assertEqual(body_3["input_values"], {"otp": "112233", "pin": "mysecret"})

    async def test_3_chatops_commands_and_chatops_enabled_gating(self) -> None:
        """ChatOps `/help`, `/pending`, `/status`, `/recent`, `/dnd on|off|flush`, and `chatops_enabled=False`."""
        # Seed channel for DND flush
        self.storage.save_channel(
            ChannelInstance(
                id="ch_dnd_target",
                channel_type="custom_webhook",
                name="DND汇总渠道",
                enabled=True,
                config={"url": "https://dnd.mock/hook"},
            )
        )

        # Seed watchdogs (1 healthy, 1 pending)
        wm = self.app.state.watchdog_manager
        wm.save_watchdog({"name": "主库心跳", "slug": "db-hb", "interval_seconds": 60})
        await wm.record_ping("db-hb")
        wm.save_watchdog({"name": "备份任务", "slug": "bak-hb", "interval_seconds": 60})

        # Seed push history entries (including error & critical with AI analysis)
        now_iso = datetime.now(timezone.utc).isoformat()
        info_msg = PushMessage(
            title="构建成功", content="CI passed", level=MessageLevel.INFO, created_at=now_iso
        )
        self.storage.save_history(
            info_msg,
            PushDispatchReport(
                message_id=info_msg.id,
                title=info_msg.title,
                overall_success=True,
                created_at=now_iso,
            ),
        )
        err_msg = PushMessage(
            title="Redis 连接超时",
            content="timeout 5000ms",
            level=MessageLevel.ERROR,
            created_at=now_iso,
        )
        self.storage.save_history(
            err_msg,
            PushDispatchReport(
                message_id=err_msg.id,
                title=err_msg.title,
                overall_success=False,
                created_at=now_iso,
            ),
        )
        crit_msg = PushMessage(
            title="主数据库主从中断",
            content="replication lag > 300s",
            level=MessageLevel.CRITICAL,
            created_at=now_iso,
        )
        self.storage.save_history(
            crit_msg,
            PushDispatchReport(
                message_id=crit_msg.id,
                title=crit_msg.title,
                overall_success=False,
                agent_analysis="## 根因：主库 binlog 磁盘写满导致同步中断\n建议立即清理归档日志。",
                created_at=now_iso,
            ),
        )

        # Seed a pending human-input approval
        apr, _, _ = await self.approval_manager.create_approval(
            title="紧急开关变更",
            options=["submit", "reject"],
            input_fields=[
                ApprovalInputField(
                    key="otp", label="口令", field_type="text", required=True
                )
            ],
            wait=False,
        )

        # 1) /help
        help_text = await self.chatops.handle_text("/help")
        assert help_text is not None
        for cmd_hint in ("/pending", "/status", "/recent", "/dnd", "/input", "/code"):
            self.assertIn(cmd_hint, help_text)

        # 2) /pending
        pending_text = await self.chatops.handle_text("/pending")
        assert pending_text is not None
        self.assertIn(apr.id, pending_text)
        self.assertIn("紧急开关变更", pending_text)
        self.assertIn("otp", pending_text)

        # 3) /status
        status_text = await self.chatops.handle_text("/status")
        assert status_text is not None
        self.assertIn("OmniPush 系统运行快照", status_text)
        self.assertIn("GB 可用", status_text)
        self.assertIn("1/2 健康", status_text)
        self.assertIn("待处理审批：1 条", status_text)

        # 4) /recent
        recent_text = await self.chatops.handle_text("/recent")
        assert recent_text is not None
        self.assertIn("主数据库主从中断", recent_text)
        self.assertIn("Redis 连接超时", recent_text)
        self.assertIn("根因：主库 binlog 磁盘写满导致同步中断", recent_text)
        self.assertNotIn("构建成功", recent_text)

        # 5) /dnd on -> enqueue DND item -> /dnd flush -> /dnd off
        dnd_on = await self.chatops.handle_text("/dnd on")
        assert dnd_on is not None
        self.assertIn("免打扰模式已开启", dnd_on)
        self.assertTrue(self.storage.get_setting("dnd_enabled"))

        self.storage.enqueue_dnd(
            PushMessage(
                title="夜间低优通知",
                content="缓存刷新完成",
                channels=["ch_dnd_target"],
            )
        )
        self.assertEqual(self.storage.count_dnd_queue(), 1)
        self.delivered_webhooks.clear()

        dnd_flush = await self.chatops.handle_text("/dnd flush")
        assert dnd_flush is not None
        self.assertIn("已排空并发送免打扰队列汇总", dnd_flush)
        self.assertEqual(self.storage.count_dnd_queue(), 0)
        self.assertTrue(
            any(cid == "ch_dnd_target" for cid, _, _ in self.delivered_webhooks)
        )

        dnd_off = await self.chatops.handle_text("/dnd off")
        assert dnd_off is not None
        self.assertIn("免打扰模式已关闭", dnd_off)
        self.assertFalse(self.storage.get_setting("dnd_enabled"))

        # 6) Disable ChatOps via REST API (`chatops_enabled = False`) and verify strict gating
        cfg_resp = await self.api_client.put(
            "/api/v1/bridges/chatops/config",
            json={"chatops_enabled": False},
        )
        self.assertEqual(cfg_resp.status_code, 200)
        self.assertFalse(cfg_resp.json()["chatops_enabled"])

        for blocked_cmd in ("/status", "/recent", "/dnd on", "/run rb_any"):
            blocked_reply = await self.chatops.handle_text(blocked_cmd)
            assert blocked_reply is not None
            self.assertIn("ChatOps 远程运维指令当前已关闭", blocked_reply)
        self.assertFalse(self.storage.get_setting("dnd_enabled"))

        # Approval & info commands STILL work when chatops_enabled=False
        help_still_ok = await self.chatops.handle_text("/help")
        assert help_still_ok is not None
        self.assertIn("OmniPush 双向交互指令速查表", help_still_ok)

        pending_still_ok = await self.chatops.handle_text("/pending")
        assert pending_still_ok is not None
        self.assertIn(apr.id, pending_still_ok)

        input_still_ok = await self.chatops.handle_text(
            "/input 990011", sender_id="admin_ok", source="wechat_clawbot"
        )
        assert input_still_ok is not None
        self.assertIn("表单已提交生效", input_still_ok)
        final_apr = self.approval_manager.get_approval(apr.id)
        assert final_apr is not None
        self.assertEqual(final_apr.status, "approved")
        self.assertEqual(final_apr.input_values, {"otp": "990011"})


if __name__ == "__main__":
    unittest.main()
