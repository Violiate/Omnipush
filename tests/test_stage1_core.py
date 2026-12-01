from __future__ import annotations

import asyncio
import base64
import email
import hashlib
import hmac
import json
import os
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

try:
    import push as legacy_push
except ImportError:
    legacy_push = None
from omnipush import (
    ApprovalRecord,
    CHANNEL_REGISTRY,
    ChannelInstance,
    MessageFormat,
    MessageLevel,
    OmniPushEngine,
    OmniPushStorage,
    PushMessage,
    RoutingProfile,
    build_discord_embed,
    build_feishu_card,
    get_channel_plugin,
    is_in_dnd_window,
    list_channel_specs,
    markdown_to_html,
    markdown_to_plain_text,
    resolve_channel_type,
)
from omnipush.channels.domestic import WeComAppChannel


def make_mock_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> httpx.AsyncClient:
    """Create an httpx.AsyncClient backed by an in-memory MockTransport (zero network I/O)."""
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class TestChannelRegistryAndSpecs(unittest.TestCase):
    """1. Verify all 20 channels are registered with complete specs and aliases."""

    EXPECTED_20_TYPES = {
        # Domestic (10 + wechat_clawbot)
        "dingtalk",
        "feishu",
        "wecom_webhook",
        "wecom_app",
        "pushplus",
        "serverchan_turbo",
        "serverchan3",
        "wxpusher",
        "pushdeer",
        "onebot",
        "wechat_clawbot",
        # International (7)
        "bark",
        "telegram",
        "discord",
        "slack",
        "ntfy",
        "gotify",
        "pushover",
        # System & Custom (3 + voice_sms_webhook)
        "smtp",
        "desktop_toast",
        "custom_webhook",
        "voice_sms_webhook",
    }

    def test_twenty_channels_registered_and_specs_valid(self) -> None:
        specs = list_channel_specs()
        registered_types = {s.channel_type for s in specs}
        self.assertEqual(len(specs), len(self.EXPECTED_20_TYPES))
        self.assertEqual(registered_types, self.EXPECTED_20_TYPES)

        for spec in specs:
            self.assertTrue(spec.display_name, f"{spec.channel_type} missing display_name")
            self.assertIn(spec.category, ("domestic", "international", "system"))
            self.assertTrue(spec.description, f"{spec.channel_type} missing description")
            self.assertGreater(
                len(spec.config_fields),
                0,
                f"{spec.channel_type} must define self-describing config_fields",
            )
            for field in spec.config_fields:
                self.assertTrue(field.key)
                self.assertTrue(field.label)
                self.assertIn(
                    field.field_type,
                    ("text", "password", "number", "boolean", "select", "textarea"),
                )

    def test_channel_aliases_resolution(self) -> None:
        alias_expectations = {
            "dingding": "dingtalk",
            "DINGTALK": "dingtalk",
            "lark": "feishu",
            "wx": "wecom_webhook",
            "ftqq": "serverchan_turbo",
            "sc3": "serverchan3",
            "qq": "onebot",
            "napcat": "onebot",
            "tg": "telegram",
            "email": "smtp",
            "toast": "desktop_toast",
            "windows_toast": "desktop_toast",
            "webhook": "custom_webhook",
        }
        for alias, expected_canonical in alias_expectations.items():
            self.assertEqual(resolve_channel_type(alias), expected_canonical)
            plugin = get_channel_plugin(alias)
            self.assertIsNotNone(plugin)
            assert plugin is not None
            self.assertEqual(plugin.channel_type, expected_canonical)

        self.assertIsNone(resolve_channel_type("non_existent_channel"))
        self.assertIsNone(CHANNEL_REGISTRY.get("non_existent_channel"))


class TestFormatterAndXSS(unittest.TestCase):
    """3. Verify formatter conversions, rich cards, and strict XSS protection."""

    def test_markdown_to_html_xss_neutralization_and_formatting(self) -> None:
        malicious_md = (
            "# 部署报告 <script>alert('xss')</script>\n\n"
            "- 状态: **成功** & *稳定*\n"
            "- 危险链接: [点我](javascript:alert(1))\n"
            "- 安全链接: [控制台](https://example.com/panel?a=1&b=2)\n"
            "> 引用 `<img src=x onerror=alert(1)>`\n\n"
            "```python\nprint('<hello>')\n```"
        )
        rendered = markdown_to_html(
            title='告警 <img src=x onerror="evil()">',
            md_text=malicious_md,
            level=MessageLevel.ERROR,
            url="javascript:evil()",
        )
        # Raw script and event handler tags must never survive unescaped
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertNotIn("javascript:alert(1)", rendered)
        self.assertNotIn("javascript:evil()", rendered)
        self.assertIn('href="https://example.com/panel?a=1&amp;b=2"', rendered)
        self.assertIn("<strong", rendered)
        self.assertIn("<blockquote", rendered)
        self.assertIn("&lt;hello&gt;", rendered)
        # Error theme color banner (#dc2626)
        self.assertIn("#dc2626", rendered)

    def test_markdown_to_plain_text(self) -> None:
        md = (
            "## 数据库告警\n"
            "**CPU** 使用率超过 `95%`！\n"
            "- 节点 A\n"
            "- 详情见 [监控面板](https://grafana.local/d/1)\n"
            "```bash\ntop -b -n 1\n```"
        )
        plain = markdown_to_plain_text(md)
        self.assertNotIn("##", plain)
        self.assertNotIn("**", plain)
        self.assertNotIn("```", plain)
        self.assertIn("CPU 使用率超过 95%！", plain)
        self.assertIn("• 节点 A", plain)
        self.assertIn("监控面板 (https://grafana.local/d/1)", plain)
        self.assertIn("top -b -n 1", plain)

    def test_discord_and_feishu_cards(self) -> None:
        msg = PushMessage(
            title="集群节点离线",
            content="**Node-03** 心跳超时",
            level=MessageLevel.CRITICAL,
            url="https://status.example.com",
            tags=["k8s", "prod"],
        )
        embed = build_discord_embed(msg)
        self.assertEqual(embed["color"], 0xBE123C)
        self.assertEqual(embed["url"], "https://status.example.com")
        self.assertEqual(len(embed["fields"]), 1)

        card = build_feishu_card(msg)
        self.assertEqual(card["header"]["template"], "carmine")
        self.assertIn("CRITICAL", card["header"]["title"]["content"])
        action_blocks = [e for e in card["elements"] if e.get("tag") == "action"]
        self.assertEqual(len(action_blocks), 1)
        self.assertEqual(
            action_blocks[0]["actions"][0]["url"], "https://status.example.com"
        )


class TestChannelProtocolsAndSignatures(unittest.IsolatedAsyncioTestCase):
    """2. Verify exact cryptographic signatures and wire payloads across channels."""

    async def test_dingtalk_url_hmac_signature(self) -> None:
        captured: List[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            captured.append(req)
            return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

        plugin = get_channel_plugin("dingding")
        assert plugin is not None
        secret = "SEC_unit_test_secret_123"
        msg = PushMessage(title="构建完成", content="流水线 #42 通过", level=MessageLevel.SUCCESS)

        async with make_mock_client(handler) as client:
            res = await plugin.send(
                msg,
                {
                    "token": "ding_tok_abc",
                    "secret": secret,
                    "at_mobiles": "13800138000",
                },
                client=client,
            )

        self.assertTrue(res.success)
        self.assertEqual(len(captured), 1)
        parsed = urllib.parse.urlparse(str(captured[0].url))
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs["access_token"][0], "ding_tok_abc")
        ts = qs["timestamp"][0]
        actual_sign = qs["sign"][0]

        expected_raw = hmac.new(
            secret.encode("utf-8"),
            f"{ts}\n{secret}".encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()
        expected_sign = base64.b64encode(expected_raw).decode("utf-8")
        self.assertEqual(actual_sign, expected_sign)

        body = json.loads(captured[0].content.decode("utf-8"))
        self.assertEqual(body["msgtype"], "markdown")
        self.assertIn("13800138000", body["at"]["atMobiles"])

    async def test_feishu_official_body_signature_and_card(self) -> None:
        captured: List[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            captured.append(req)
            return httpx.Response(200, json={"code": 0, "msg": "success"})

        plugin = get_channel_plugin("lark")
        assert plugin is not None
        secret = "feishu_sec_xyz_987"
        msg = PushMessage(
            title="线上异常",
            content="订单服务延迟升高",
            level=MessageLevel.WARNING,
            url="https://trace.local/1",
        )

        async with make_mock_client(handler) as client:
            res = await plugin.send(
                msg,
                {"token": "hook_uuid_001", "secret": secret},
                client=client,
            )

        self.assertTrue(res.success)
        body = json.loads(captured[0].content.decode("utf-8"))
        self.assertEqual(body["msg_type"], "interactive")
        self.assertIn("timestamp", body)
        self.assertIn("sign", body)

        # Verify exact Feishu official algorithm: key = f"{timestamp}\n{secret}", msg = b""
        ts = body["timestamp"]
        self.assertEqual(len(ts), 10)  # Seconds precision
        string_to_sign = f"{ts}\n{secret}".encode("utf-8")
        expected_sign = base64.b64encode(
            hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
        ).decode("utf-8")
        self.assertEqual(body["sign"], expected_sign)
        self.assertEqual(body["card"]["header"]["template"], "orange")

    async def test_wecom_app_token_caching_and_auto_refresh(self) -> None:
        WeComAppChannel.clear_token_cache()
        token_calls = 0
        send_calls = 0

        def handler(req: httpx.Request) -> httpx.Response:
            nonlocal token_calls, send_calls
            if "/cgi-bin/gettoken" in req.url.path:
                token_calls += 1
                return httpx.Response(
                    200,
                    json={
                        "errcode": 0,
                        "access_token": f"CACHED_TOK_{token_calls}",
                        "expires_in": 7200,
                    },
                )
            if "/cgi-bin/message/send" in req.url.path:
                send_calls += 1
                # Simulate server-side token invalidation on the 3rd send call
                if send_calls == 3:
                    return httpx.Response(200, json={"errcode": 42001, "errmsg": "expired"})
                return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
            return httpx.Response(404)

        plugin = get_channel_plugin("wecom_app")
        assert plugin is not None
        cfg = {"corpid": "ww123", "corpsecret": "sec456", "agentid": 1000002}
        msg = PushMessage(title="巡检通知", content="一切正常")

        async with make_mock_client(handler) as client:
            r1 = await plugin.send(msg, cfg, client=client)
            r2 = await plugin.send(msg, cfg, client=client)
            # 1st and 2nd sends must share the same cached token (token_calls == 1)
            self.assertTrue(r1.success)
            self.assertTrue(r2.success)
            self.assertEqual(token_calls, 1)

            # 3rd send triggers 42001 -> auto-refresh token -> retry succeeds
            r3 = await plugin.send(msg, cfg, client=client)
            self.assertTrue(r3.success)
            self.assertEqual(token_calls, 2)
            self.assertEqual(send_calls, 4)

    async def test_serverchan3_uid_domain_routing(self) -> None:
        captured: List[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            captured.append(req)
            return httpx.Response(200, json={"code": 0, "message": "ok"})

        plugin = get_channel_plugin("sc3")
        assert plugin is not None
        sendkey = "sctp9527tabcdefg12345"
        msg = PushMessage(title="备份成功", content="快照已上传", tags=["backup", "nas"])

        async with make_mock_client(handler) as client:
            res = await plugin.send(
                msg,
                {"sendkey": sendkey, "short": "NAS 快照完成"},
                client=client,
            )

        self.assertTrue(res.success)
        self.assertEqual(
            str(captured[0].url),
            f"https://9527.push.ft07.com/send/{sendkey}.send",
        )
        payload = json.loads(captured[0].content.decode("utf-8"))
        self.assertEqual(payload["tags"], "backup|nas")
        self.assertEqual(payload["short"], "NAS 快照完成")

    async def test_ntfy_utf8_chinese_json_payload(self) -> None:
        captured: List[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            captured.append(req)
            return httpx.Response(200, json={"id": "ntfy_1", "event": "message"})

        plugin = get_channel_plugin("ntfy")
        assert plugin is not None
        msg = PushMessage(
            title="中文标题无乱码告警 🚀",
            content="数据库连接池已满",
            level=MessageLevel.CRITICAL,
            tags=["生产环境", "数据库"],
            url="https://db.local",
        )

        async with make_mock_client(handler) as client:
            res = await plugin.send(
                msg,
                {"topic": "ops_cn_alert", "token": "tk_secret999"},
                client=client,
            )

        self.assertTrue(res.success)
        req = captured[0]
        # Must POST to server root, NOT topic path with ASCII-unsafe Title headers
        self.assertEqual(str(req.url), "https://ntfy.sh")
        self.assertEqual(req.headers.get("Authorization"), "Bearer tk_secret999")
        payload = json.loads(req.content.decode("utf-8"))
        self.assertEqual(payload["topic"], "ops_cn_alert")
        self.assertEqual(payload["title"], "中文标题无乱码告警 🚀")
        self.assertEqual(payload["tags"], ["生产环境", "数据库"])
        self.assertEqual(payload["priority"], 5)
        self.assertEqual(payload["click"], "https://db.local")

    async def test_discord_embed_and_custom_webhook_json_escaping(self) -> None:
        captured: List[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            captured.append(req)
            if "discord.com" in req.url.host:
                return httpx.Response(204)
            return httpx.Response(200, json={"received": True})

        discord_plugin = get_channel_plugin("discord")
        webhook_plugin = get_channel_plugin("webhook")
        assert discord_plugin is not None and webhook_plugin is not None

        tricky_msg = PushMessage(
            title='引号"测试"\n换行标题',
            content='第一行\n第二行带 "双引号" 与反斜杠 C:\\logs\\app.log\t结束',
            level=MessageLevel.ERROR,
        )

        async with make_mock_client(handler) as client:
            d_res = await discord_plugin.send(
                tricky_msg,
                {"webhook_url": "https://discord.com/api/webhooks/1/tok"},
                client=client,
            )
            self.assertTrue(d_res.success)
            d_body = json.loads(captured[0].content.decode("utf-8"))
            self.assertEqual(d_body["embeds"][0]["color"], 0xDC2626)

            tpl = '{"alert_title": "{{title}}", "detail": "{{content}}", "lvl": "{{level}}"}'
            w_res = await webhook_plugin.send(
                tricky_msg,
                {
                    "url": "https://hooks.internal.local/ingest",
                    "headers": '{"X-Token": "abc"}',
                    "body_template": tpl,
                },
                client=client,
            )
            self.assertTrue(w_res.success)
            # Must parse cleanly as valid JSON despite quotes, backslashes, tabs, and newlines!
            parsed_webhook_json = json.loads(captured[1].content.decode("utf-8"))
            self.assertEqual(parsed_webhook_json["alert_title"], tricky_msg.title)
            self.assertEqual(parsed_webhook_json["detail"], tricky_msg.content)
            self.assertEqual(parsed_webhook_json["lvl"], "error")
            self.assertEqual(captured[1].headers.get("X-Token"), "abc")

    async def test_smtp_multipart_alternative_and_dedup_receivers(self) -> None:
        plugin = get_channel_plugin("smtp")
        assert plugin is not None
        msg = PushMessage(
            title="月度账单通知",
            content="本月消费 **¥128.00**\n- 计算资源: ¥100\n- 存储: ¥28",
            level=MessageLevel.INFO,
            url="https://billing.example.com",
        )

        mock_smtp_instance = MagicMock()
        with patch("omnipush.channels.system_custom.smtplib.SMTP") as mock_smtp_cls:
            mock_smtp_cls.return_value = mock_smtp_instance
            res = await plugin.send(
                msg,
                {
                    "host": "smtp.example.com",
                    "port": 587,
                    "use_ssl": False,
                    "user": "bot@example.com",
                    "password": "pwd",
                    "receivers": "a@example.com, b@example.com, a@example.com",
                },
            )

        self.assertTrue(res.success)
        mock_smtp_instance.starttls.assert_called_once()
        mock_smtp_instance.login.assert_called_once_with("bot@example.com", "pwd")
        send_args = mock_smtp_instance.sendmail.call_args[0]
        # Receivers deduplicated while preserving order
        self.assertEqual(send_args[1], ["a@example.com", "b@example.com"])

        parsed_email = email.message_from_string(send_args[2])
        self.assertEqual(parsed_email.get_content_type(), "multipart/alternative")
        subparts = parsed_email.get_payload()
        self.assertEqual(len(subparts), 2)
        self.assertEqual(subparts[0].get_content_type(), "text/plain")
        self.assertEqual(subparts[1].get_content_type(), "text/html")
        html_decoded = subparts[1].get_payload(decode=True).decode("utf-8")
        self.assertIn("¥128.00", html_decoded)
        self.assertIn("https://billing.example.com", html_decoded)

    async def test_remaining_channels_and_desktop_toast_safety(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            host = req.url.host
            if "qyapi.weixin.qq.com" in host:
                return httpx.Response(200, json={"errcode": 0})
            if "pushplus.plus" in host:
                return httpx.Response(200, json={"code": 200})
            if "sctapi.ftqq.com" in host:
                return httpx.Response(200, json={"code": 0})
            if "wxpusher.zjiecode.com" in host:
                return httpx.Response(200, json={"code": 1000, "success": True})
            if "pushdeer.com" in host:
                return httpx.Response(200, json={"code": 0})
            if "127.0.0.1" in host:
                return httpx.Response(200, json={"status": "ok", "retcode": 0})
            if "api.day.app" in host:
                body = json.loads(req.content.decode("utf-8"))
                assert body["level"] == "critical"
                return httpx.Response(200, json={"code": 200})
            if "api.telegram.org" in host:
                return httpx.Response(200, json={"ok": True})
            if "hooks.slack.com" in host:
                return httpx.Response(200, text="ok")
            if "gotify.local" in host:
                return httpx.Response(200, json={"id": 10})
            if "api.pushover.net" in host:
                body = json.loads(req.content.decode("utf-8"))
                assert body["retry"] == 60 and body["expire"] == 3600
                return httpx.Response(200, json={"status": 1})
            return httpx.Response(400)

        msg = PushMessage(
            title="全渠道测试 <tag>&'\"",
            content="测试内容 **OK**",
            level=MessageLevel.CRITICAL,
        )

        cases = [
            ("wecom_webhook", {"token": "wx_key"}),
            ("pushplus", {"token": "pp_tok"}),
            ("serverchan_turbo", {"token": "SCT_tok"}),
            ("wxpusher", {"app_token": "AT_1", "uids": "UID_1"}),
            ("pushdeer", {"pushkey": "PDU_1"}),
            ("onebot", {"base_url": "http://127.0.0.1:3000", "user_id": "10001", "group_id": "20002", "access_token": "ob_tok"}),
            ("bark", {"token": "bark_dev_key"}),
            ("telegram", {"bot_token": "123:ABC", "chat_id": "-1001"}),
            ("slack", {"webhook_url": "https://hooks.slack.com/services/T/B/X"}),
            ("gotify", {"server": "https://gotify.local", "token": "gt_tok"}),
            ("pushover", {"token": "po_tok", "user": "po_usr", "priority": 2}),
        ]

        async with make_mock_client(handler) as client:
            for ch_name, cfg in cases:
                plugin = get_channel_plugin(ch_name)
                assert plugin is not None
                res = await plugin.send(msg, cfg, client=client)
                self.assertTrue(res.success, f"{ch_name} failed: {res.error}")

        # Desktop toast: verify dry_run + XML escaping + URL protocol + mocked PowerShell subprocess
        toast_plugin = get_channel_plugin("desktop_toast")
        assert toast_plugin is not None
        dry_res = await toast_plugin.send(msg, {"dry_run": True})
        self.assertTrue(dry_res.success)
        toast_xml = dry_res.raw_response["toast_xml"]
        self.assertIn("&lt;tag&gt;&amp;&apos;&quot;", toast_xml)

        # Control chars stripped & only http(s) launch URLs accepted
        url_xml = toast_plugin.build_toast_xml("T\x00\x07itle", "B\x1fody", url="https://example.com/a?x=1&y=2")
        self.assertIn('activationType="protocol" launch="https://example.com/a?x=1&amp;y=2"', url_xml)
        self.assertNotIn("\x00", url_xml)
        self.assertNotIn("\x07", url_xml)
        unsafe_url_xml = toast_plugin.build_toast_xml("Title", "Body", url="javascript:alert(1)")
        self.assertNotIn("javascript:", unsafe_url_xml)
        self.assertTrue(unsafe_url_xml.startswith("<toast>"))

        mock_proc = AsyncMock()
        mock_proc.returncode = 0
        mock_proc.communicate = AsyncMock(return_value=(b"OMNIPUSH_TOAST_SETTING=Enabled\r\n", b""))
        with patch("omnipush.channels.system_custom.sys.platform", "win32"), patch.object(
            toast_plugin, "ensure_windows_aumid_registered", return_value="C:\\icon.png"
        ) as mock_reg, patch(
            "omnipush.channels.system_custom.asyncio.create_subprocess_exec",
            return_value=mock_proc,
        ) as mock_exec:
            win_res = await toast_plugin.send(msg, {"dry_run": False})
            self.assertTrue(win_res.success)
            mock_reg.assert_called_once_with("OmniPush")
            mock_exec.assert_called_once()
            self.assertIn("-EncodedCommand", mock_exec.call_args.args)

        # Honest diagnostic error when Windows notifications are disabled by user
        disabled_proc = AsyncMock()
        disabled_proc.returncode = 2
        disabled_proc.communicate = AsyncMock(
            return_value=(b"OMNIPUSH_TOAST_SETTING=DisabledForUser\r\n", b"")
        )
        with patch("omnipush.channels.system_custom.sys.platform", "win32"), patch.object(
            toast_plugin, "ensure_windows_aumid_registered", return_value=None
        ), patch(
            "omnipush.channels.system_custom.asyncio.create_subprocess_exec",
            return_value=disabled_proc,
        ):
            dis_res = await toast_plugin.send(msg, {"dry_run": False})
            self.assertFalse(dis_res.success)
            self.assertEqual(dis_res.status_code, 403)
            self.assertIn("通知", dis_res.error or "")

        with patch("omnipush.channels.system_custom.sys.platform", "linux"):
            linux_res = await toast_plugin.send(msg, {"dry_run": False})
            self.assertTrue(linux_res.success)
            self.assertTrue(linux_res.raw_response["degraded"])


class TestEngineAndStoragePipeline(unittest.IsolatedAsyncioTestCase):
    """4. Verify SQLite storage CRUD, retries, dual-level failover, dedup, and cross-midnight DND."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_file = Path(self._tmpdir.name) / "test_omnipush.db"
        self.storage = OmniPushStorage(self.db_file)
        self.current_time = datetime(2026, 11, 26, 14, 0, 0, tzinfo=timezone.utc)
        self.engine = OmniPushEngine(
            storage=self.storage,
            retry_base_delay=0.001,
            now_fn=lambda: self.current_time,
        )

    def tearDown(self) -> None:
        self.engine.close()
        # TemporaryDirectory cleanup on Windows proves `.close()` released all WAL/DB file locks!
        self._tmpdir.cleanup()

    def test_storage_crud_approvals_and_logs(self) -> None:
        # Settings
        self.storage.set_setting("theme", {"dark": True})
        self.assertEqual(self.storage.get_setting("theme"), {"dark": True})
        self.assertIn("theme", self.storage.get_all_settings())
        self.assertTrue(self.storage.delete_setting("theme"))

        # Approvals
        apr = self.storage.create_approval(
            ApprovalRecord(title="生产环境回滚审批", description="回滚至 v1.9.2", requester="deploy_agent")
        )
        fetched_by_id = self.storage.get_approval(apr.id)
        fetched_by_tok = self.storage.get_approval_by_token(apr.token)
        self.assertIsNotNone(fetched_by_id)
        self.assertIsNotNone(fetched_by_tok)
        assert fetched_by_tok is not None
        self.assertEqual(fetched_by_tok.status, "pending")

        updated_apr = self.storage.update_approval_status(
            apr.token,
            status="approved",
            decision="approve",
            comment="同意紧急回滚",
            by_token=True,
        )
        assert updated_apr is not None
        self.assertEqual(updated_apr.status, "approved")
        self.assertEqual(updated_apr.decision, "approve")
        self.assertIsNotNone(updated_apr.decided_at)
        self.assertEqual(len(self.storage.list_approvals(status="approved")), 1)

        # Agent diagnostic logs
        log_id = self.storage.add_agent_log(
            event_type="root_cause",
            summary="定位到 Redis 连接耗尽",
            message_id="msg_test_1",
            detail={"confidence": 0.94},
        )
        self.assertGreater(log_id, 0)
        logs = self.storage.list_agent_logs(message_id="msg_test_1")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["detail"]["confidence"], 0.94)

    async def test_retry_channel_failover_and_profile_failover(self) -> None:
        # Channel A: fails 2 times then succeeds on 3rd attempt (tests exponential retry)
        ch_flaky = self.storage.save_channel(
            ChannelInstance(
                id="ch_flaky",
                channel_type="custom_webhook",
                name="FlakyPrimary",
                config={"url": "https://mock.local/flaky"},
                max_retries=2,
            )
        )
        # Channel B: always fails, bound to per-channel fallback `ch_fb_single`
        ch_fb_single = self.storage.save_channel(
            ChannelInstance(
                id="ch_fb_single",
                channel_type="custom_webhook",
                name="SingleFallback",
                config={"url": "https://mock.local/single_fb"},
                max_retries=0,
            )
        )
        ch_dead_with_fb = self.storage.save_channel(
            ChannelInstance(
                id="ch_dead_with_fb",
                channel_type="custom_webhook",
                name="DeadPrimaryWithFB",
                config={"url": "https://mock.local/dead"},
                fallback_channel_id=ch_fb_single.id,
                max_retries=1,
            )
        )

        calls: Dict[str, int] = {}

        async def fake_do_send(
            self_ch: Any,
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> Any:
            url = config["url"]
            calls[url] = calls.get(url, 0) + 1
            from omnipush.models import ChannelDeliveryResult

            if url.endswith("/flaky"):
                ok = calls[url] >= 3
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type="custom_webhook",
                    success=ok,
                    status_code=200 if ok else 502,
                    error=None if ok else "Bad Gateway",
                )
            if url.endswith("/dead"):
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type="custom_webhook",
                    success=False,
                    status_code=500,
                    error="Internal Server Error",
                )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
            )

        events: List[Dict[str, Any]] = []
        self.engine.subscribe(lambda evt: events.append(evt))

        with patch.object(
            type(get_channel_plugin("custom_webhook")), "_do_send", new=fake_do_send
        ):
            report = await self.engine.dispatch(
                PushMessage(
                    title="主备切换验证",
                    content="测试重试与渠道级容灾",
                    channels=[ch_flaky.id, ch_dead_with_fb.id],
                )
            )

            self.assertTrue(report.overall_success)
            self.assertTrue(report.results["ch_flaky"].success)
            self.assertEqual(report.results["ch_flaky"].attempts, 3)
            self.assertFalse(report.results["ch_flaky"].used_fallback)

            self.assertFalse(report.results["ch_dead_with_fb"].success)
            self.assertEqual(report.results["ch_dead_with_fb"].attempts, 2)
            self.assertTrue(report.results["ch_fb_single"].success)
            self.assertTrue(report.results["ch_fb_single"].used_fallback)

            # Test Profile-level failover_channel_ids when primary has no single fallback
            ch_dead_no_fb = self.storage.save_channel(
                ChannelInstance(
                    id="ch_dead_no_fb",
                    channel_type="custom_webhook",
                    config={"url": "https://mock.local/dead"},
                    max_retries=0,
                )
            )
            ch_profile_backup = self.storage.save_channel(
                ChannelInstance(
                    id="ch_profile_backup",
                    channel_type="custom_webhook",
                    config={"url": "https://mock.local/profile_fb"},
                    max_retries=0,
                )
            )
            self.storage.save_profile(
                RoutingProfile(
                    name="critical_ops",
                    channel_ids=[ch_dead_no_fb.id],
                    failover_channel_ids=[ch_profile_backup.id],
                )
            )

            prof_report = await self.engine.dispatch(
                PushMessage(
                    title="路由组容灾",
                    content="主通道故障激活路由组备选",
                    profile="critical_ops",
                    level=MessageLevel.ERROR,
                )
            )
            self.assertTrue(prof_report.overall_success)
            self.assertFalse(prof_report.results["ch_dead_no_fb"].success)
            self.assertTrue(prof_report.results["ch_profile_backup"].success)
            self.assertTrue(prof_report.results["ch_profile_backup"].used_fallback)

        # Verify SQLite history persistence & agent_analysis update
        hist = self.storage.get_history(prof_report.message_id)
        self.assertIsNotNone(hist)
        self.assertTrue(
            self.storage.update_agent_analysis(
                prof_report.message_id, "AI 诊断：上游网关超时，已自动切流备用通道。"
            )
        )
        updated_hist = self.storage.get_history(prof_report.message_id)
        assert updated_hist is not None
        self.assertIn("AI 诊断", updated_hist["agent_analysis"])
        self.assertGreaterEqual(self.storage.count_history(), 2)
        self.assertTrue(any(e["event"] == "message.dispatched" and e["trigger_agent"] for e in events))

        # Verify dispatch_sync works seamlessly even inside a running event loop!
        sync_in_async_report = self.engine.dispatch_sync(
            PushMessage(title="同步接口兼容", content="在协程内安全调用"),
            adhoc_channels=[
                ChannelInstance(
                    id="adhoc_toast",
                    channel_type="desktop_toast",
                    config={"dry_run": True},
                )
            ],
        )
        self.assertTrue(sync_in_async_report.overall_success)

    async def test_dedup_window_and_cross_midnight_dnd_with_flush(self) -> None:
        toast_ch = self.storage.save_channel(
            ChannelInstance(
                id="ch_toast",
                channel_type="desktop_toast",
                config={"dry_run": True},
                max_retries=0,
            )
        )
        self.storage.save_profile(
            RoutingProfile(
                name="alert_dedup",
                channel_ids=[toast_ch.id],
                dedup_window_seconds=60,
                respect_dnd=True,
            )
        )

        # 1. Test Deduplication Window (60s)
        msg1 = PushMessage(title="CPU 告警", content="负载 > 90%", profile="alert_dedup")
        r1 = await self.engine.dispatch(msg1)
        self.assertFalse(r1.suppressed_by_dedup)
        self.assertTrue(r1.overall_success)

        self.current_time += timedelta(seconds=15)
        msg2 = PushMessage(title="CPU 告警", content="负载 > 90%", profile="alert_dedup")
        r2 = await self.engine.dispatch(msg2)
        self.assertTrue(r2.suppressed_by_dedup)
        self.assertEqual(r2.dedup_count, 2)
        self.assertEqual(len(r2.results), 0)

        # Advance past 60s window -> message allowed through again
        self.current_time += timedelta(seconds=50)
        msg3 = PushMessage(title="CPU 告警", content="负载 > 90%", profile="alert_dedup")
        r3 = await self.engine.dispatch(msg3)
        self.assertFalse(r3.suppressed_by_dedup)
        self.assertTrue(r3.overall_success)

        # 2. Test Cross-Midnight DND (23:00 ~ 08:00)
        from datetime import time as dt_time

        self.assertTrue(is_in_dnd_window(dt_time(23, 30), "23:00", "08:00"))
        self.assertTrue(is_in_dnd_window(dt_time(2, 15), "23:00", "08:00"))
        self.assertFalse(is_in_dnd_window(dt_time(8, 0), "23:00", "08:00"))
        self.assertFalse(is_in_dnd_window(dt_time(22, 59), "23:00", "08:00"))

        self.engine.configure_dnd(enabled=True, start="23:00", end="08:00")
        # Set clock to 02:15 AM (inside cross-midnight DND)
        self.current_time = datetime(2026, 11, 27, 2, 15, 0, tzinfo=timezone.utc)

        dnd_r1 = await self.engine.dispatch(
            PushMessage(title="夜间日报 #1", content="备份完成", level=MessageLevel.INFO)
        )
        dnd_r2 = await self.engine.dispatch(
            PushMessage(title="夜间告警 #2", content="磁盘 80%", level=MessageLevel.WARNING)
        )
        self.assertTrue(dnd_r1.queued_by_dnd)
        self.assertTrue(dnd_r2.queued_by_dnd)
        self.assertEqual(self.storage.count_dnd_queue(), 2)

        # CRITICAL level MUST penetrate DND immediately at 02:15 AM!
        crit_r = await self.engine.dispatch(
            PushMessage(
                title="核心库宕机",
                content="主从全部失联！",
                level=MessageLevel.CRITICAL,
            )
        )
        self.assertFalse(crit_r.queued_by_dnd)
        self.assertTrue(crit_r.overall_success)
        self.assertIn("ch_toast", crit_r.results)

        # Flush DND queue -> merges the 2 queued notifications into 1 digest and clears queue
        flush_report = await self.engine.flush_dnd_queue()
        self.assertIsNotNone(flush_report)
        assert flush_report is not None
        self.assertTrue(flush_report.overall_success)
        self.assertFalse(flush_report.queued_by_dnd)
        self.assertEqual(self.storage.count_dnd_queue(), 0)
        # Flushing empty queue returns None
        self.assertIsNone(await self.engine.flush_dnd_queue())


@unittest.skipIf(legacy_push is None, "Local-only push.py is excluded from open-source repository")
class TestLegacyPushBackwardCompatibility(unittest.TestCase):
    """5. Verify 100% compatibility of root `push.py` (env vars, 6 legacy methods, new channels, and standalone fallback)."""

    def test_config_and_env_var_priority(self) -> None:
        with patch.dict(
            os.environ,
            {
                "PUSH_BARK_TOKEN": "env_bark_tok",
                "PUSH_DINGDING_TOKEN": "env_ding_tok",
                "PUSH_FEISHU_TOKEN": "env_feishu_tok",
            },
            clear=False,
        ):
            pusher = legacy_push.PUSH(
                config={"bark_token": "dict_bark_tok"},
                title="自定义默认标题",
                dingding_token="kw_ding_tok",
            )
            # kwargs > config dict > PUSH_<KEY> env
            self.assertEqual(pusher.bark_token, "dict_bark_tok")
            self.assertEqual(pusher.dingding_token, "kw_ding_tok")
            self.assertEqual(pusher.feishu_token, "env_feishu_tok")
            self.assertEqual(pusher.title, "自定义默认标题")

    def test_legacy_six_methods_and_send_push_new_channels(self) -> None:
        captured_urls: List[str] = []

        async def mock_send(
            self_client: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
        ) -> httpx.Response:
            url_str = str(request.url)
            captured_urls.append(url_str)
            if "dingtalk.com" in url_str or "qyapi.weixin.qq.com" in url_str:
                return httpx.Response(200, json={"errcode": 0}, request=request)
            if "pushplus.plus" in url_str or "api.day.app" in url_str:
                return httpx.Response(200, json={"code": 200}, request=request)
            if "ftqq.com" in url_str or "ft07.com" in url_str:
                return httpx.Response(200, json={"code": 0}, request=request)
            if "feishu.cn" in url_str:
                body = json.loads(request.content.decode("utf-8"))
                assert "sign" in body and body["msg_type"] == "interactive"
                return httpx.Response(200, json={"code": 0}, request=request)
            if "ntfy.sh" in url_str:
                body = json.loads(request.content.decode("utf-8"))
                assert body["topic"] == "my_ntfy_topic"
                return httpx.Response(200, json={"id": "ok"}, request=request)
            return httpx.Response(200, json={"ok": True}, request=request)

        mock_smtp = MagicMock()
        with patch.object(httpx.AsyncClient, "send", new=mock_send), patch(
            "omnipush.channels.system_custom.smtplib.SMTP_SSL", return_value=mock_smtp
        ):
            pusher = legacy_push.PUSH(
                dingding_token="d_tok",
                dingding_secret="SEC_123",
                pushplus_token="pp_tok",
                ftqq_token="SCT_tok",
                wx_token="wx_tok",
                bark_token="bk_tok",
                smtp_mail_host="smtp.aliyun.com",
                smtp_mail_port=465,
                smtp_mail_user="u@aliyun.com",
                smtp_mail_pass="pass",
                smtp_receivers="r@aliyun.com",
            )
            # Test all 6 individual legacy methods
            self.assertTrue(pusher.ding_push("测试钉钉", "标题"))
            self.assertTrue(pusher.pushplus("测试PP", "标题"))
            self.assertTrue(pusher.ftqq("测试FTQQ", "标题"))
            self.assertTrue(pusher.wx_push("测试企微", "标题"))
            self.assertTrue(pusher.bark("测试Bark", "标题"))
            self.assertTrue(pusher.smtp("测试邮件", "标题"))

            # Test unified .push() channel filtering
            sub_res = pusher.push("指定渠道发送", channels=["bark", "wx"])
            self.assertEqual(sub_res, {"bark": True, "wx": True})

            # Test send_push() unlocking brand-new Stage 1 channels directly via kwargs!
            new_res = legacy_push.send_push(
                "新渠道一键解锁测试",
                title="OmniPush 升级",
                feishu_token="fs_tok_1",
                feishu_secret="fs_sec_1",
                ntfy_topic="my_ntfy_topic",
                sc3_sendkey="sctp888tkey",
            )
            self.assertEqual(
                new_res,
                {"feishu": True, "ntfy": True, "sc3": True},
            )

    def test_standalone_single_file_fallback_without_omnipush(self) -> None:
        """Simulate copying `push.py` alone to a bare directory without `omnipush/`."""
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"errcode": 0, "code": 200}

        def fake_post(url: str, **kwargs: Any) -> MagicMock:
            resp = MagicMock()
            resp.raise_for_status = MagicMock()
            if "ftqq.com" in url:
                resp.json.return_value = {"code": 0}
            elif "pushplus" in url or "day.app" in url:
                resp.json.return_value = {"code": 200}
            else:
                resp.json.return_value = {"errcode": 0}
            return resp

        mock_smtp = MagicMock()
        with patch.object(legacy_push, "_OMNIPUSH_AVAILABLE", False), patch.object(
            legacy_push.requests, "post", side_effect=fake_post
        ), patch.object(legacy_push.smtplib, "SMTP_SSL", return_value=mock_smtp):
            res = legacy_push.send_push(
                "裸文件回退模式测试",
                dingding_token="d1",
                dingding_secret="s1",
                pushplus_token="p1",
                ftqq_token="f1",
                wx_token="w1",
                bark_token="b1",
                smtp_mail_host="smtp.qq.com",
                smtp_mail_user="bot@qq.com",
                smtp_mail_pass="secret",
                smtp_receivers="target@qq.com",
            )
            self.assertEqual(
                res,
                {
                    "dingding": True,
                    "pushplus": True,
                    "bark": True,
                    "smtp": True,
                    "ftqq": True,
                    "wx": True,
                },
            )


if __name__ == "__main__":
    unittest.main()
