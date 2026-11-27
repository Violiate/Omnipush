"""Stage 11 UX plain-language, onboarding, auto-trust sender, Chinese ChatOps & watcher preview tests."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

import httpx

from omnipush.bridges.chatops import ChatOpsRouter
from omnipush.bridges.feishu_ws import Pbbp2Frame, encode_pbbp2_frame
from omnipush.escalation import render_ack_html
from omnipush.models import (
    ApprovalInputField,
    ApprovalRecord,
    EscalationRecord,
    PushDispatchReport,
    PushMessage,
    RunbookItem,
    TopicItem,
    TopicSubscriber,
)
from omnipush.server.app import create_app
from omnipush.server.approvals import render_approval_html
from omnipush.server.remote_bridge import TELEGRAM_BRIDGE_SETTING_KEY
from omnipush.storage import OmniPushStorage
from omnipush.topics import render_subscribe_html, render_unsubscribe_html

WEB_STATIC_DIR = Path(__file__).resolve().parent.parent / "omnipush" / "web" / "static"


async def _shutdown_app_managers(app: Any) -> None:
    """Cleanly stop background managers attached to a test FastAPI app."""
    for attr in (
        "watcher_manager",
        "remote_bridge",
        "escalation_manager",
        "watchdog_manager",
        "mcp_guard_manager",
    ):
        mgr = getattr(app.state, attr, None)
        if mgr is not None and hasattr(mgr, "shutdown"):
            try:
                await mgr.shutdown()
            except Exception:
                pass
    engine = getattr(app.state, "engine", None)
    if engine is not None and hasattr(engine, "aclose"):
        try:
            await engine.aclose()
        except Exception:
            pass


class _DummyWebSocket:
    """Minimal in-memory WebSocket stub capturing sent text/binary frames."""

    def __init__(self) -> None:
        self.sent: List[Any] = []

    async def send(self, data: Any) -> None:
        self.sent.append(data)


class TestStage11UXPlainLanguageAndOnboarding(unittest.IsolatedAsyncioTestCase):
    """Stage 11 guillotine verification: zero jargon, auto-trust, Chinese ChatOps, watcher preview."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.storage = OmniPushStorage(self.tmp_root / "stage11_test.db")
        self.app = create_app(storage=self.storage)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 51100)),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmpdir.cleanup()

    # -----------------------------------------------------------------------
    # 1. Guillotine Jargon Blacklist Scan
    # -----------------------------------------------------------------------

    async def test_zero_jargon_black_words_in_ui_html_and_visible_templates(
        self,
    ) -> None:
        resp = await self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html_text = resp.text

        # Every single Stage 11 blacklisted jargon word MUST be 100% absent from index.html
        banned_html_words = (
            "pbbp2",
            "SSRF",
            "169.254.169.254",
            "exec_argv",
            "Ack Escalation",
            "Storm Guard",
            "Active Watchers",
            "ChatOps",
            "Runbooks",
            "AppTokens",
            "MCP 保镖上游",
            "智能掩码去重",
            "强触达阶梯升级",
            "本地日志异常流旁路监控",
            "正向 WS",
            "反向 WS",
            "Require Ack",
        )
        for word in banned_html_words:
            self.assertNotIn(
                word,
                html_text,
                f"Banned jargon word '{word}' still found in index.html!",
            )

        # Verify Stage 11 redesigned navigation, sub-tabs, platform picker, collapsible opt-ins
        for expected_ui_piece in (
            "日常收发",
            "自动盯梢（免写代码）",
            "手机互动与 AI 助手（选配）",
            "记录与安全",
            "免打扰·分组·多人订阅",
            "自动盯网页 / 显卡 / 任务",
            "在微信 / 飞书回消息控机",
            "AI 看报错与自动修复",
            "连接编程 AI 与安全锁",
            "发送记录·密码·换机备份",
            'id="routing-subtabs"',
            'id="history-subtabs"',
            'id="bridge-picker-tabs"',
            'id="storm-guard-body"',
            'id="escalation-body"',
        ):
            self.assertIn(expected_ui_piece, html_text)

        # Check standalone mobile HTML renderers (approvals.py, escalation.py, topics.py)
        sample_apr = ApprovalRecord(
            id="apr_stage11_sample",
            token="tok_stage11_apr",
            title="生产部署确认",
            description="请确认是否发布新版本",
            requester="deploy-bot",
            options=["approve", "reject"],
            input_fields=[
                ApprovalInputField(
                    key="otp", label="短信验证码", field_type="text", required=True
                )
            ],
        )
        apr_html = render_approval_html(sample_apr)

        sample_esc = EscalationRecord(
            id="esc_stage11_sample",
            message_id="msg_stage11_sample",
            token="tok_stage11_esc",
            title="数据库磁盘告警",
            ack_deadline_at="2026-12-01T00:00:00Z",
            escalation_channels=["ch_voice"],
        )
        esc_html = render_ack_html(sample_esc)
        self.assertIn("我已收到，不用再催", esc_html)
        self.assertNotIn("确认已知晓 (Ack)", esc_html)

        sample_topic = TopicItem(
            slug="gpu-idle",
            title="实验室显卡空闲提醒",
            description="显卡空闲时自动提醒",
        )
        sub_html = render_subscribe_html(sample_topic)
        unsub_html = render_unsubscribe_html(
            TopicSubscriber(
                id="sub_1",
                topic_slug="gpu-idle",
                subscriber_name="小明",
                channel_type="bark",
                channel_config={"key": "demo"},
                unsubscribe_token="unsub_tok_1",
            )
        )

        for label, rendered in (
            ("approvals.py", apr_html),
            ("escalation.py", esc_html),
            ("topics.py (subscribe)", sub_html),
            ("topics.py (unsubscribe)", unsub_html),
        ):
            for word in banned_html_words:
                self.assertNotIn(
                    word,
                    rendered,
                    f"Banned jargon word '{word}' found in {label} rendered HTML!",
                )

        # Check app.js for raw event_type rendering, raw JSON error prompts, and visible jargon
        app_js = (WEB_STATIC_DIR / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("escapeHtml(lg.event_type)", app_js)
        self.assertIn("分析完成", app_js)
        self.assertIn("分析出错", app_js)
        self.assertIn("已执行自动修复", app_js)
        self.assertNotIn("环境变量必须是合法 JSON", app_js)
        self.assertNotIn("请求头必须是合法 JSON", app_js)

        banned_js_visible_words = (
            "pbbp2",
            "SSRF",
            "169.254.169.254",
            "Ack Escalation",
            "Storm Guard",
            "Active Watchers",
            "MCP 保镖上游",
            "智能掩码去重",
            "强触达阶梯升级",
            "本地日志异常流旁路监控",
            "正向 WS",
            "反向 WS",
            "Require Ack",
            "确认已知晓 (Ack)",
        )
        for word in banned_js_visible_words:
            self.assertNotIn(
                word,
                app_js,
                f"Banned jargon word '{word}' still found in app.js!",
            )

    # -----------------------------------------------------------------------
    # 2. Auto-Detect & One-Click Trust Last Unverified Sender Across Bridges
    # -----------------------------------------------------------------------

    async def test_auto_detect_and_one_click_trust_last_sender_across_bridges(
        self,
    ) -> None:
        rb = self.app.state.remote_bridge
        apr, _, _ = await self.app.state.approval_manager.create_approval(
            title="验证陌生人拦截审批单",
            options=["approve", "reject"],
            wait=False,
        )

        # Inject offline mock HTTP clients into bridges so zero external calls can happen
        mock_http = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"code": 0, "ok": True, "result": []})
            )
        )
        self.addAsyncCleanup(mock_http.aclose)
        for b in (
            rb.feishu_ws,
            rb.dingtalk_stream,
            rb.wecom_aibot,
            rb.onebot_ws,
            rb.wechat_clawbot,
        ):
            b._http_client = mock_http

        # Configure empty whitelists (without starting real network loops)
        self.storage.set_setting(
            rb.feishu_ws.setting_key,
            {"enabled": True, "app_id": "cli_test", "app_secret": "sec_test", "allowed_user_ids": []},
        )
        self.storage.set_setting(
            rb.dingtalk_stream.setting_key,
            {"enabled": True, "client_id": "dt_id", "client_secret": "dt_sec", "allowed_user_ids": []},
        )
        self.storage.set_setting(
            rb.wecom_aibot.setting_key,
            {"enabled": True, "bot_id": "wc_id", "secret": "wc_sec", "allowed_user_ids": []},
        )
        self.storage.set_setting(
            rb.onebot_ws.setting_key,
            {"enabled": True, "mode": "reverse_ws", "allowed_user_ids": []},
        )
        self.storage.set_setting(
            TELEGRAM_BRIDGE_SETTING_KEY,
            {"enabled": True, "bot_token": "123456:MOCK_TOKEN", "allowed_chat_ids": []},
        )

        # (a) Feishu inbound "你好" from unverified open_id
        feishu_ws_stub = _DummyWebSocket()
        feishu_payload = json.dumps(
            {
                "schema": "2.0",
                "header": {"event_type": "im.message.receive_v1"},
                "event": {
                    "sender": {"sender_id": {"open_id": "ou_stage11_alice"}},
                    "message": {
                        "chat_id": "oc_chat_1",
                        "content": json.dumps({"text": "你好"}),
                    },
                },
            },
            ensure_ascii=False,
        ).encode("utf-8")
        feishu_frame = encode_pbbp2_frame(
            Pbbp2Frame(
                seq_id=101,
                log_id=201,
                service=301,
                method=1,
                headers={"type": "event", "message_id": "fm_stage11_1"},
                payload_type="application/json",
                payload=feishu_payload,
            )
        )
        await rb.feishu_ws.handle_binary_frame(feishu_frame, feishu_ws_stub, client=mock_http)

        # (b) DingTalk inbound "你好" from unverified staffId
        dt_ws_stub = _DummyWebSocket()
        dt_frame = json.dumps(
            {
                "type": "CALLBACK",
                "headers": {
                    "messageId": "dt_stage11_1",
                    "topic": "/v1.0/im/bot/messages/get",
                },
                "data": json.dumps(
                    {
                        "senderStaffId": "staff_stage11_bob",
                        "senderNick": "张三",
                        "text": {"content": "你好"},
                        "sessionWebhook": "https://dt.mock.local/wh",
                    },
                    ensure_ascii=False,
                ),
            },
            ensure_ascii=False,
        )
        await rb.dingtalk_stream.handle_frame(dt_frame, dt_ws_stub, client=mock_http)

        # (c) WeCom AI Bot inbound "你好" from unverified userid
        wc_ws_stub = _DummyWebSocket()
        wc_frame = json.dumps(
            {
                "cmd": "aibot_msg_callback",
                "headers": {"req_id": "wc_stage11_1"},
                "body": {
                    "from": {"userid": "wecom_stage11_carol", "name": "李四"},
                    "text": {"content": "你好"},
                },
            },
            ensure_ascii=False,
        )
        await rb.wecom_aibot.handle_frame(wc_frame, wc_ws_stub)

        # (d) QQ OneBot inbound "你好" from unverified user_id
        ob_sent: List[Dict[str, Any]] = []

        async def _ob_send_json(payload: Dict[str, Any]) -> None:
            ob_sent.append(payload)

        await rb.onebot_ws.handle_event(
            {
                "post_type": "message",
                "message_type": "private",
                "user_id": 888999000,
                "sender": {"nickname": "王五"},
                "raw_message": "你好",
            },
            _ob_send_json,
        )

        # (e) Telegram inbound "你好" via mock getUpdates poll_once()
        tg_updates = [
            {
                "update_id": 91001,
                "message": {
                    "message_id": 501,
                    "from": {"id": 777666555, "first_name": "赵六", "username": "zhaoliu"},
                    "chat": {"id": 777666555, "type": "private", "first_name": "赵六"},
                    "text": "你好",
                },
            }
        ]
        tg_client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"ok": True, "result": tg_updates if "getUpdates" in str(req.url) else True})
            )
        )
        self.addAsyncCleanup(tg_client.aclose)
        rb.telegram_poller._http_client = tg_client
        await rb.telegram_poller.poll_once()

        # Pending approval MUST remain untouched (all unverified senders safely blocked)
        still_pending = self.app.state.approval_manager.get_approval(apr.id)
        assert still_pending is not None
        self.assertEqual(still_pending.status, "pending")

        # Verify GET /api/v1/bridges/status exposes last_unverified_sender and plain-language warning
        status_resp = await self.client.get("/api/v1/bridges/status")
        self.assertEqual(status_resp.status_code, 200)
        st = status_resp.json()

        expected_senders = {
            "feishu_ws": "ou_stage11_alice",
            "dingtalk_stream": "staff_stage11_bob",
            "wecom_aibot": "wecom_stage11_carol",
            "onebot_ws": "888999000",
            "telegram": "777666555",
        }
        for bridge_name, expected_uid in expected_senders.items():
            info = st["telegram"] if bridge_name == "telegram" else st["bridges"][bridge_name]
            self.assertIn("一键绑定我本人", info.get("security_warning") or "")
            unverified = info.get("last_unverified_sender")
            self.assertIsInstance(
                unverified,
                dict,
                f"Expected last_unverified_sender dict for {bridge_name}, got {unverified!r}",
            )
            self.assertEqual(unverified["user_id"], expected_uid)
            self.assertIn("你好", unverified.get("sample_text", ""))

            # Disable auto-starting background network loop when trusting in test
            if bridge_name == "telegram":
                cfg = rb.telegram_poller.get_config(mask_secret=False)
                cfg["enabled"] = False
                self.storage.set_setting(TELEGRAM_BRIDGE_SETTING_KEY, cfg)
            else:
                b_obj = getattr(rb, bridge_name)
                cfg = b_obj.get_config(mask_secret=False)
                cfg["enabled"] = False
                self.storage.set_setting(b_obj.setting_key, cfg)

            # Call POST /api/v1/bridges/{bridge_name}/trust-last-sender
            trust_resp = await self.client.post(
                f"/api/v1/bridges/{bridge_name}/trust-last-sender"
            )
            self.assertEqual(
                trust_resp.status_code,
                200,
                f"trust-last-sender failed for {bridge_name}: {trust_resp.text}",
            )
            trust_body = trust_resp.json()
            self.assertTrue(trust_body["ok"])
            self.assertEqual(trust_body["trusted_user_id"], expected_uid)
            self.assertIsNone(trust_body["status"].get("last_unverified_sender"))

            if bridge_name == "telegram":
                self.assertIn(expected_uid, trust_body["status"]["allowed_chat_ids"])
                self.assertTrue(
                    expected_uid
                    in rb.telegram_poller.get_config(mask_secret=False)["allowed_chat_ids"]
                )
            else:
                b_obj = getattr(rb, bridge_name)
                self.assertIn(expected_uid, trust_body["status"]["allowed_user_ids"])
                self.assertTrue(b_obj.is_sender_authorized(expected_uid))

            # Calling trust-last-sender again when empty returns 400 cleanly
            empty_resp = await self.client.post(
                f"/api/v1/bridges/{bridge_name}/trust-last-sender"
            )
            self.assertEqual(empty_resp.status_code, 400)

        # Verify follow-up message from newly trusted QQ user now executes ChatOps
        await rb.onebot_ws.handle_event(
            {
                "post_type": "message",
                "message_type": "private",
                "user_id": 888999000,
                "raw_message": "同意",
            },
            _ob_send_json,
        )
        approved_now = self.app.state.approval_manager.get_approval(apr.id)
        assert approved_now is not None
        self.assertEqual(approved_now.status, "approved")

    # -----------------------------------------------------------------------
    # 3. Pure Chinese Natural-Language ChatOps Commands
    # -----------------------------------------------------------------------

    async def test_chinese_natural_language_chatops_commands(self) -> None:
        chatops: ChatOpsRouter = self.app.state.remote_bridge.chatops_router
        self.storage.set_setting("chatops_enabled", True)

        # Seed an error history item so `最近报错` returns rich content
        err_msg = PushMessage(
            title="数据库连接池告警",
            content="Timeout waiting for connection",
            level="error",
        )
        err_report = PushDispatchReport(
            message_id="msg_err_stage11",
            title=err_msg.title,
            overall_success=True,
            agent_analysis="根因：慢查询阻塞连接池",
        )
        self.storage.save_history(err_msg, err_report)

        # Seed an enabled runbook with a Chinese name
        rb_item = RunbookItem(
            id="rb_cn_cache",
            name="重启缓存服务",
            description="测试用中文名称修复动作",
            enabled=True,
            action_type="exec_argv",
            exec_argv=[sys.executable, "-c", "print('CACHE_RESTARTED_OK')"],
            timeout_seconds=15,
        )
        self.storage.save_runbook(rb_item)

        # Create a regular pending approval
        apr1, _, _ = await self.app.state.approval_manager.create_approval(
            title="发布 v2.2 确认",
            options=["approve", "reject"],
            wait=False,
        )

        # 1) 帮助 / 菜单 / ？
        for q in ("帮助", "菜单", "?", "？"):
            help_res = await chatops.handle_text(q)
            assert help_res is not None
            self.assertIn("帮助", help_res)
            self.assertIn("状态", help_res)
            self.assertIn("验证码", help_res)

        # 2) 状态 / 电脑状态
        status_res = await chatops.handle_text("状态")
        assert status_res is not None
        self.assertIn("OmniPush 系统运行快照", status_res)
        self.assertIn("GB 可用", status_res)

        status_res2 = await chatops.handle_text("电脑状态")
        assert status_res2 is not None
        self.assertIn("OmniPush 系统运行快照", status_res2)

        # 3) 待办 / 看审批
        pending_res = await chatops.handle_text("待办")
        assert pending_res is not None
        self.assertIn("发布 v2.2 确认", pending_res)

        pending_res2 = await chatops.handle_text("看审批")
        assert pending_res2 is not None
        self.assertIn(apr1.id, pending_res2)

        # 4) 最近报错 / 看报错
        recent_res = await chatops.handle_text("最近报错")
        assert recent_res is not None
        self.assertIn("数据库连接池告警", recent_res)

        recent_res2 = await chatops.handle_text("看报错")
        assert recent_res2 is not None
        self.assertIn("数据库连接池告警", recent_res2)

        # 5) 开启免打扰 / 关闭免打扰
        dnd_on = await chatops.handle_text("开启免打扰")
        assert dnd_on is not None
        self.assertIn("免打扰模式已开启", dnd_on)
        self.assertTrue(bool(self.storage.get_setting("dnd_enabled")))

        dnd_off = await chatops.handle_text("关闭免打扰")
        assert dnd_off is not None
        self.assertIn("免打扰模式已关闭", dnd_off)
        self.assertFalse(bool(self.storage.get_setting("dnd_enabled")))

        # 6) 同意 (approves single pending approval)
        ok_reply = await chatops.handle_text("同意", sender_id="owner_1", source="feishu_ws")
        assert ok_reply is not None
        self.assertIn("批复已生效", ok_reply)
        apr1_done = self.app.state.approval_manager.get_approval(apr1.id)
        assert apr1_done is not None
        self.assertEqual(apr1_done.status, "approved")

        # 7) 验证码 654321 (fills single pending human-input approval form)
        apr_otp, _, _ = await self.app.state.approval_manager.create_approval(
            title="请输入登录短信验证码",
            options=["submit", "reject"],
            input_fields=[
                ApprovalInputField(
                    key="otp", label="短信验证码", field_type="text", required=True
                )
            ],
            wait=False,
        )
        otp_reply = await chatops.handle_text(
            "验证码 654321", sender_id="owner_1", source="wechat_clawbot"
        )
        assert otp_reply is not None
        self.assertIn("表单已提交生效", otp_reply)
        apr_otp_done = self.app.state.approval_manager.get_approval(apr_otp.id)
        assert apr_otp_done is not None
        self.assertEqual(apr_otp_done.status, "approved")
        self.assertEqual(apr_otp_done.input_values, {"otp": "654321"})

        # 8) 修复 <动作中文名>
        run_reply = await chatops.handle_text("修复 重启缓存服务")
        assert run_reply is not None
        self.assertIn("重启缓存服务", run_reply)
        self.assertIn("CACHE_RESTARTED_OK", run_reply)

    # -----------------------------------------------------------------------
    # 4. Watcher Target Preview API (JSON fields, Webpage excerpt, RSS, SSRF)
    # -----------------------------------------------------------------------

    async def test_watcher_preview_target_json_fields_webpage_and_ssrf_safety(
        self,
    ) -> None:
        requested_urls: List[str] = []

        def _mock_handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            requested_urls.append(url)
            if url == "https://shop.mock.example/api/item":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {"price": 199, "title": "机械键盘", "on_sale": True},
                        "items": [
                            {"sku": "KB-01", "stock": 5},
                            {"sku": "KB-02", "stock": 0},
                        ],
                    },
                )
            if url == "https://news.mock.example/notice":
                return httpx.Response(
                    200,
                    text=(
                        "<html><head><title>官网公告</title>"
                        "<style>body{color:red;}</style>"
                        "<script>console.log('SECRET_NOISE');</script></head>"
                        "<body><h1>教务处最新通知</h1>"
                        "<p>2026年秋季奖学金评审结果已公示，请各位同学及时查看。</p>"
                        "</body></html>"
                    ),
                    headers={"content-type": "text/html; charset=utf-8"},
                )
            if url == "https://blog.mock.example/feed.xml":
                return httpx.Response(
                    200,
                    text=(
                        '<?xml version="1.0" encoding="UTF-8"?>'
                        "<rss version='2.0'><channel><title>测试博客</title>"
                        "<item><title>文章一：Python 异步实战</title><link>https://blog.mock.example/1</link></item>"
                        "<item><title>文章二：NAS 家庭折腾指南</title><link>https://blog.mock.example/2</link></item>"
                        "<item><title>文章三：显卡监控技巧</title><link>https://blog.mock.example/3</link></item>"
                        "<item><title>文章四：不应出现在前三条</title><link>https://blog.mock.example/4</link></item>"
                        "</channel></rss>"
                    ),
                    headers={"content-type": "application/xml"},
                )
            if url == "http://192.168.1.1/status":
                return httpx.Response(200, text="<html><body>路由器在线</body></html>")
            return httpx.Response(404, text="Not Found")

        mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler))
        self.addAsyncCleanup(mock_client.aclose)
        self.app.state.watcher_manager._http_client = mock_client

        # (a) JSON API preview -> flattened dot-paths including data.price & items.0.stock
        r_json = await self.client.post(
            "/api/v1/watchers/preview-target",
            json={
                "watcher_type": "json_api",
                "url": "https://shop.mock.example/api/item",
            },
        )
        self.assertEqual(r_json.status_code, 200, r_json.text)
        j_data = r_json.json()
        self.assertTrue(j_data["ok"])
        fields_by_path = {f["path"]: f for f in j_data["fields"]}
        self.assertIn("data.price", fields_by_path)
        self.assertEqual(fields_by_path["data.price"]["value"], 199)
        self.assertEqual(fields_by_path["data.price"]["type"], "number")
        self.assertIn("items.0.stock", fields_by_path)
        self.assertEqual(fields_by_path["items.0.stock"]["value"], 5)
        self.assertNotIn("items.1.stock", fields_by_path)
        self.assertLessEqual(len(j_data["fields"]), 40)

        # (b) Webpage preview -> clean visible excerpt <= 300 chars, scripts/styles stripped
        r_web = await self.client.post(
            "/api/v1/watchers/preview-target",
            json={
                "watcher_type": "webpage",
                "url": "https://news.mock.example/notice",
            },
        )
        self.assertEqual(r_web.status_code, 200, r_web.text)
        w_data = r_web.json()
        self.assertTrue(w_data["ok"])
        self.assertIn("教务处最新通知", w_data["excerpt"])
        self.assertNotIn("SECRET_NOISE", w_data["excerpt"])
        self.assertLessEqual(len(w_data["excerpt"]), 300)

        # (c) RSS preview -> top 3 entries
        r_rss = await self.client.post(
            "/api/v1/watchers/preview-target",
            json={
                "watcher_type": "rss",
                "url": "https://blog.mock.example/feed.xml",
            },
        )
        self.assertEqual(r_rss.status_code, 200, r_rss.text)
        rss_data = r_rss.json()
        self.assertTrue(rss_data["ok"])
        self.assertEqual(len(rss_data["entries"]), 3)
        self.assertIn("文章一", rss_data["entries"][0]["title"])

        # (d) SSRF cloud metadata hard-block (both with allow_lan=False and allow_lan=True)
        before_req_count = len(requested_urls)
        for allow_lan in (False, True):
            self.storage.set_setting("watcher_allow_lan_urls", allow_lan)
            r_meta = await self.client.post(
                "/api/v1/watchers/preview-target",
                json={
                    "watcher_type": "json_api",
                    "url": "http://169.254.169.254/latest/meta-data/",
                },
            )
            self.assertEqual(r_meta.status_code, 400)
        self.assertEqual(
            len(requested_urls),
            before_req_count,
            "Cloud metadata request MUST NEVER hit network/transport!",
        )

        # (e) LAN URL respects watcher_allow_lan_urls opt-in toggle
        self.storage.set_setting("watcher_allow_lan_urls", False)
        r_lan_blocked = await self.client.post(
            "/api/v1/watchers/preview-target",
            json={"watcher_type": "webpage", "url": "http://192.168.1.1/status"},
        )
        self.assertEqual(r_lan_blocked.status_code, 400)

        self.storage.set_setting("watcher_allow_lan_urls", True)
        r_lan_ok = await self.client.post(
            "/api/v1/watchers/preview-target",
            json={"watcher_type": "webpage", "url": "http://192.168.1.1/status"},
        )
        self.assertEqual(r_lan_ok.status_code, 200, r_lan_ok.text)
        self.assertIn("路由器在线", r_lan_ok.json()["excerpt"])


if __name__ == "__main__":
    unittest.main()
