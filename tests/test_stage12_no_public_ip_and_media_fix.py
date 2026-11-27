"""Stage 12 tests: 127.0.0.1 media dead-link fix, native image channels, cloud relay, cloud mailbox, IMAP inbox & Tailscale Funnel."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from email.header import Header
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from unittest.mock import patch

import httpx

import omnipush.engine as engine_module
from omnipush.backup import BackupManager
from omnipush.engine import OmniPushEngine
from omnipush.inboxes import (
    CLOUD_MAILBOX_SETTING_KEY,
    IMAP_INBOX_SETTING_KEY,
    CloudMailboxReceiver,
    ImapEmailReceiver,
)
from omnipush.media import MediaManager
from omnipush.models import (
    ChannelInstance,
    MediaAttachment,
    PushDispatchReport,
    PushMessage,
    TopicItem,
    TopicSubscriber,
)
from omnipush.net_utils import is_loopback_url, resolve_external_base_url
from omnipush.server.app import create_app
from omnipush.server.remote_bridge import TailscaleFunnelManager
from omnipush.storage import OmniPushStorage

WEB_STATIC_DIR = Path(__file__).resolve().parent.parent / "omnipush" / "web" / "static"

# Minimal valid 1x1 PNG image
_TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_TINY_PNG_B64 = base64.b64encode(_TINY_PNG_BYTES).decode("ascii")
_REAL_ASYNC_CLIENT = httpx.AsyncClient


@contextmanager
def _patch_engine_http(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Iterator[None]:
    """Intercept all httpx.AsyncClient instances created inside omnipush.engine."""
    transport = httpx.MockTransport(handler)

    def _client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.pop("verify", None)
        kwargs["transport"] = transport
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    with patch.object(engine_module.httpx, "AsyncClient", side_effect=_client_factory):
        yield


async def _shutdown_app_managers(app: Any) -> None:
    """Cleanly stop all background managers attached to a FastAPI app."""
    for attr in (
        "inbox_manager",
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
    eng = getattr(app.state, "engine", None)
    if eng is not None and hasattr(eng, "aclose"):
        try:
            await eng.aclose()
        except Exception:
            pass


class _MockImapConnection:
    """Deterministic in-memory mock for `imaplib.IMAP4_SSL`."""

    def __init__(
        self,
        host: str,
        port: int,
        mailbox_messages: Dict[int, bytes],
        command_log: List[Tuple[str, Any]],
    ) -> None:
        self.host = host
        self.port = port
        self.mailbox_messages = mailbox_messages
        self.command_log = command_log
        self.logged_in = False
        self.selected_folder: Optional[str] = None
        self.id_sent = False

    def login(self, user: str, password: str) -> Tuple[str, List[bytes]]:
        self.command_log.append(("LOGIN", (user, password)))
        self.logged_in = True
        return "OK", [b"LOGIN completed"]

    def _simple_command(self, name: str, *args: Any) -> Tuple[str, List[bytes]]:
        cmd = str(name).upper()
        self.command_log.append((cmd, args))
        if cmd == "ID":
            self.id_sent = True
        return "OK", [b"ID completed"]

    def xatom(self, name: str, *args: Any) -> Tuple[str, List[bytes]]:
        return self._simple_command(name, *args)

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> Tuple[str, List[bytes]]:
        self.command_log.append(("SELECT", (mailbox, readonly)))
        if "163.com" in self.host.lower() and not self.id_sent:
            raise RuntimeError("NO EXAMINE Unsafe Login. Please contact kefu@188.com")
        self.selected_folder = mailbox
        return "OK", [str(len(self.mailbox_messages)).encode("ascii")]

    def uid(self, command: str, *args: Any) -> Tuple[str, List[Any]]:
        cmd = str(command).upper()
        self.command_log.append((f"UID {cmd}", args))
        if cmd == "SEARCH":
            sorted_uids = sorted(self.mailbox_messages.keys())
            joined = " ".join(str(u) for u in sorted_uids).encode("ascii")
            return "OK", [joined]
        if cmd == "FETCH":
            uid_num = int(str(args[0]).strip())
            raw = self.mailbox_messages.get(uid_num)
            if raw is None:
                return "NO", [None]
            return "OK", [(f"{uid_num} (RFC822 {{{len(raw)}}})".encode("ascii"), raw)]
        return "NO", []

    def logout(self) -> Tuple[str, List[bytes]]:
        self.command_log.append(("LOGOUT", ()))
        return "BYE", [b"LOGOUT"]

    def close(self) -> Tuple[str, List[bytes]]:
        self.command_log.append(("CLOSE", ()))
        return "OK", [b"CLOSE"]


def _build_gbk_chinese_mime_email(
    subject_text: str,
    from_display: str,
    from_addr: str,
    html_body: str,
    png_bytes: Optional[bytes] = None,
) -> bytes:
    """Build a realistic GBK-encoded Chinese MIME email with optional PNG attachment."""
    msg = MIMEMultipart()
    msg["Subject"] = str(Header(subject_text, "gbk"))
    msg["From"] = f"{Header(from_display, 'gbk').encode()} <{from_addr}>"
    msg["To"] = "inbox@163.com"
    msg.attach(MIMEText(html_body, "html", "gbk"))
    if png_bytes:
        img = MIMEImage(png_bytes, _subtype="png")
        img.add_header("Content-Disposition", "attachment", filename="bill_chart.png")
        msg.attach(img)
    return msg.as_bytes()


class TestStage12NoPublicIPAndMediaFix(unittest.IsolatedAsyncioTestCase):
    """Comprehensive offline Stage 12 acceptance suite."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.storage = OmniPushStorage(self.tmp_root / "stage12.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)
        self.media_manager = MediaManager(
            storage=self.storage, media_dir=self.tmp_root / "media"
        )
        self.app.state.media_manager = self.media_manager
        self.engine.media_manager = self.media_manager

        self.client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 51200)),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmpdir.cleanup()

    # -----------------------------------------------------------------------
    # 1. Fix 127.0.0.1 Media & Link Priority Bug + Dead-Link Guard
    # -----------------------------------------------------------------------

    async def test_fix_127_0_0_1_media_and_link_bug_priority_and_deadlink_guard(
        self,
    ) -> None:
        # Unit checks on net_utils
        self.assertTrue(is_loopback_url("http://127.0.0.1:8765"))
        self.assertTrue(is_loopback_url("http://localhost:8765"))
        self.assertTrue(is_loopback_url("http://[::1]:8765"))
        self.assertTrue(is_loopback_url("http://127.0.1.1:8000"))
        self.assertFalse(is_loopback_url("https://my-pc.tail99.ts.net"))
        self.assertFalse(is_loopback_url("http://testserver"))

        # Seed Bark, Feishu, DingTalk channels + Topic + Subscriber
        self.storage.save_channel(
            ChannelInstance(
                id="ch_bark",
                channel_type="bark",
                name="我的 iPhone",
                enabled=True,
                config={"token": "BARK_KEY_12", "server": "https://bark.mock.local"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_feishu",
                channel_type="feishu",
                name="飞书提醒群",
                enabled=True,
                config={"token": "https://feishu.mock.local/open-apis/bot/v2/hook/abc"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_ding",
                channel_type="dingtalk",
                name="钉钉通知群",
                enabled=True,
                config={"token": "https://ding.mock.local/robot/send?access_token=xyz"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_backup_voice",
                channel_type="custom_webhook",
                name="备用强提醒",
                enabled=True,
                config={"url": "https://voice.mock.local/call", "method": "POST"},
            )
        )
        self.app.state.topic_manager.save_topic(
            TopicItem(slug="lab-gpu", title="实验室显卡提醒", description="显卡空闲提醒")
        )
        sub = self.app.state.topic_manager.subscribe(
            slug="lab-gpu",
            subscriber_name="同学甲",
            channel_type="custom_webhook",
            config={"url": "https://sub.mock.local/hook", "method": "POST"},
        )

        # ---- Scenario A: public_base_url configured, request arrives from 127.0.0.1:8765 ----
        public_domain = "https://my-pc.tail99.ts.net"
        self.storage.set_setting("public_base_url", public_domain)
        self.storage.set_setting("escalation_enabled", True)
        self.storage.set_setting("escalation_ack_timeout_seconds", 120)
        self.storage.set_setting("escalation_channel_ids", ["ch_backup_voice"])

        self.assertEqual(
            resolve_external_base_url(self.storage, "http://127.0.0.1:8765"),
            public_domain,
        )

        captured_a: Dict[str, Any] = {}

        def _handler_a(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            body = json.loads(request.content.decode("utf-8"))
            if "bark.mock.local" in u:
                captured_a["bark"] = body
                return httpx.Response(200, json={"code": 200, "message": "ok"})
            if "feishu.mock.local" in u:
                captured_a["feishu"] = body
                return httpx.Response(200, json={"code": 0, "msg": "ok"})
            if "ding.mock.local" in u:
                captured_a["ding"] = body
                return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
            if "sub.mock.local" in u:
                captured_a["topic_sub"] = body
                return httpx.Response(200, json={"ok": True})
            return httpx.Response(404, json={"error": f"unexpected {u}"})

        with _patch_engine_http(_handler_a):
            resp_a = await self.client.post(
                "/api/v1/push",
                json={
                    "title": "显卡跑完截图",
                    "content": "训练已结束，请查看结果图",
                    "channels": ["ch_bark", "ch_feishu", "ch_ding"],
                    "require_ack": True,
                    "topic": "lab-gpu",
                    "attachments": [
                        {
                            "kind": "image",
                            "filename": "loss_curve.png",
                            "mime_type": "image/png",
                            "base64_data": _TINY_PNG_B64,
                        }
                    ],
                },
            )
        self.assertEqual(resp_a.status_code, 200, resp_a.text)
        body_a = resp_a.json()
        self.assertTrue(body_a["overall_success"])

        # Ack URL MUST use public_base_url, NEVER 127.0.0.1
        self.assertTrue(
            str(body_a.get("ack_url") or "").startswith(f"{public_domain}/ack/"),
            f"Expected Tailscale ack_url, got {body_a.get('ack_url')}",
        )

        # Bark, Feishu, DingTalk media & ack links MUST use public_base_url, ZERO 127.0.0.1
        bark_text = json.dumps(captured_a["bark"], ensure_ascii=False)
        feishu_text = json.dumps(captured_a["feishu"], ensure_ascii=False)
        ding_text = json.dumps(captured_a["ding"], ensure_ascii=False)
        sub_text = json.dumps(captured_a["topic_sub"], ensure_ascii=False)

        for label, payload_str in (
            ("bark", bark_text),
            ("feishu", feishu_text),
            ("dingtalk", ding_text),
        ):
            self.assertNotIn("127.0.0.1", payload_str, f"Loopback leaked into {label}!")
            self.assertIn(f"{public_domain}/media/", payload_str, f"Missing public media link in {label}!")
            self.assertIn(f"{public_domain}/ack/", payload_str, f"Missing public ack link in {label}!")

        # Bark auto-binds click URL to image when msg.url is empty
        self.assertTrue(
            str(captured_a["bark"].get("url") or "").startswith(f"{public_domain}/media/")
        )
        # Topic subscriber unsubscribe link MUST use public_base_url
        self.assertIn(f"{public_domain}/unsubscribe/{sub.unsubscribe_token}", sub_text)
        self.assertNotIn("127.0.0.1", sub_text)

        # ---- Scenario B: NO public_base_url AND media_cloud_relay_enabled=False ----
        self.storage.set_setting("public_base_url", "")
        self.storage.set_setting("escalation_enabled", False)
        self.storage.set_setting("media_cloud_relay_enabled", False)

        captured_b: Dict[str, Any] = {}

        def _handler_b(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            body = json.loads(request.content.decode("utf-8"))
            if "bark.mock.local" in u:
                captured_b["bark"] = body
                return httpx.Response(200, json={"code": 200, "message": "ok"})
            if "feishu.mock.local" in u:
                captured_b["feishu"] = body
                return httpx.Response(200, json={"code": 0, "msg": "ok"})
            if "ding.mock.local" in u:
                captured_b["ding"] = body
                return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
            return httpx.Response(404, json={"error": f"unexpected {u}"})

        with _patch_engine_http(_handler_b):
            resp_b = await self.client.post(
                "/api/v1/push",
                json={
                    "title": "无公网发图死链拦截验证",
                    "content": "这是正文内容",
                    "channels": ["ch_bark", "ch_feishu", "ch_ding"],
                    "attachments": [
                        {
                            "kind": "image",
                            "filename": "chart.png",
                            "mime_type": "image/png",
                            "base64_data": _TINY_PNG_B64,
                        }
                    ],
                },
            )
        self.assertEqual(resp_b.status_code, 200, resp_b.text)
        self.assertTrue(resp_b.json()["overall_success"])

        for label in ("bark", "feishu", "ding"):
            payload_str = json.dumps(captured_b[label], ensure_ascii=False)
            self.assertNotIn("127.0.0.1", payload_str, f"127.0.0.1 leaked into {label}!")
            self.assertNotIn("localhost", payload_str, f"localhost leaked into {label}!")
            self.assertNotIn("/media/", payload_str, f"Dead relative /media/ leaked into {label}!")
            self.assertIn("附带了图片/文件", payload_str, f"Missing friendly guide in {label}!")
            self.assertIn("没公网IP收发设置", payload_str, f"Missing UI guide in {label}!")

    # -----------------------------------------------------------------------
    # 2. Native Image Channels & Ephemeral Cloud Relay Delivery
    # -----------------------------------------------------------------------

    async def test_native_image_channels_and_ephemeral_cloud_relay_delivery(
        self,
    ) -> None:
        # Ensure NO public_base_url and relay initially OFF for native channel checks
        self.storage.set_setting("public_base_url", "")
        self.storage.set_setting("media_cloud_relay_enabled", False)

        self.storage.save_channel(
            ChannelInstance(
                id="ch_ntfy",
                channel_type="ntfy",
                name="ntfy 原图",
                enabled=True,
                config={"server": "https://ntfy.mock.local", "topic": "my-alerts"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_wecom_app",
                channel_type="wecom_app",
                name="企微自建应用",
                enabled=True,
                config={
                    "corpid": "ww_corp_1",
                    "corpsecret": "ww_sec_1",
                    "agentid": "1000002",
                    "touser": "@all",
                    "base_url": "https://qyapi.mock.local",
                },
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_pushplus",
                channel_type="pushplus",
                name="PushPlus 小图内嵌",
                enabled=True,
                config={"token": "PP_TOK_1"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_wxpusher",
                channel_type="wxpusher",
                name="WxPusher 小图内嵌",
                enabled=True,
                config={"app_token": "AT_WXP_1", "uids": "UID_1"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_feishu_app",
                channel_type="feishu",
                name="飞书原图卡片",
                enabled=True,
                config={
                    "token": "https://feishu.mock.local/open-apis/bot/v2/hook/imgcard",
                    "app_id": "cli_img_test",
                    "app_secret": "sec_img_test",
                },
            )
        )

        requests_seen: List[Dict[str, Any]] = []

        def _native_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            rec: Dict[str, Any] = {
                "method": request.method,
                "url": u,
                "headers": dict(request.headers),
                "content": request.content,
            }
            requests_seen.append(rec)

            if "ntfy.mock.local" in u:
                return httpx.Response(200, json={"id": "ntfy_1"})
            if "qyapi.mock.local/cgi-bin/gettoken" in u:
                return httpx.Response(
                    200, json={"errcode": 0, "access_token": "WC_ACCESS_TOK", "expires_in": 7200}
                )
            if "qyapi.mock.local/cgi-bin/media/upload" in u:
                return httpx.Response(
                    200, json={"errcode": 0, "type": "image", "media_id": "MEDIA_ID_WC_99"}
                )
            if "qyapi.mock.local/cgi-bin/message/send" in u:
                return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
            if "pushplus.plus" in u:
                return httpx.Response(200, json={"code": 200, "msg": "ok"})
            if "wxpusher.zjiecode.com" in u:
                return httpx.Response(200, json={"code": 1000, "success": True})
            if "open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal" in u:
                return httpx.Response(
                    200, json={"code": 0, "tenant_access_token": "t-feishu-tok", "expire": 7200}
                )
            if "open.feishu.cn/open-apis/im/v1/images" in u:
                return httpx.Response(
                    200, json={"code": 0, "data": {"image_key": "img_v3_native_key"}}
                )
            if "feishu.mock.local/open-apis/bot/v2/hook/imgcard" in u:
                return httpx.Response(200, json={"code": 0, "msg": "ok"})
            return httpx.Response(404, json={"error": f"unexpected {u}"})

        with _patch_engine_http(_native_handler):
            rep1 = await self.engine.dispatch(
                PushMessage(
                    title="中文标题测试图",
                    content="请查看附带的原图",
                    channels=[
                        "ch_ntfy",
                        "ch_wecom_app",
                        "ch_pushplus",
                        "ch_wxpusher",
                        "ch_feishu_app",
                    ],
                    attachments=[
                        MediaAttachment(
                            kind="image",
                            filename="result.png",
                            mime_type="image/png",
                            base64_data=_TINY_PNG_B64,
                        )
                    ],
                )
            )

        self.assertTrue(rep1.overall_success, f"Native image dispatch failed: {rep1.results}")

        # (1) ntfy native binary PUT with raw PNG bytes and URL-encoded Chinese title
        ntfy_puts = [
            r for r in requests_seen if "ntfy.mock.local" in r["url"] and r["method"] == "PUT"
        ]
        self.assertEqual(len(ntfy_puts), 1)
        self.assertEqual(ntfy_puts[0]["content"], _TINY_PNG_BYTES)
        self.assertIn("title=", ntfy_puts[0]["url"])
        self.assertEqual(ntfy_puts[0]["headers"].get("filename"), "result.png")

        # (2) wecom_app uploads image and sends msgtype="image" with media_id
        wc_uploads = [r for r in requests_seen if "/cgi-bin/media/upload" in r["url"]]
        self.assertEqual(len(wc_uploads), 1)
        wc_sends = [
            json.loads(r["content"].decode("utf-8"))
            for r in requests_seen
            if "/cgi-bin/message/send" in r["url"]
        ]
        wc_img_msgs = [m for m in wc_sends if m.get("msgtype") == "image"]
        self.assertEqual(len(wc_img_msgs), 1)
        self.assertEqual(wc_img_msgs[0]["image"]["media_id"], "MEDIA_ID_WC_99")

        # (3) pushplus & wxpusher inline base64 HTML data-URI for small image (<=120KB)
        pp_reqs = [
            json.loads(r["content"].decode("utf-8"))
            for r in requests_seen
            if "pushplus.plus" in r["url"]
        ]
        self.assertEqual(len(pp_reqs), 1)
        self.assertEqual(pp_reqs[0]["template"], "html")
        self.assertIn(f"data:image/png;base64,{_TINY_PNG_B64}", pp_reqs[0]["content"])

        wxp_reqs = [
            json.loads(r["content"].decode("utf-8"))
            for r in requests_seen
            if "wxpusher.zjiecode.com" in r["url"]
        ]
        self.assertEqual(len(wxp_reqs), 1)
        self.assertEqual(wxp_reqs[0]["contentType"], 2)
        self.assertIn(f"data:image/png;base64,{_TINY_PNG_B64}", wxp_reqs[0]["content"])

        # (4) feishu uploads image and inserts native {"tag": "img", "img_key": ...} into card elements
        fs_cards = [
            json.loads(r["content"].decode("utf-8"))
            for r in requests_seen
            if "feishu.mock.local/open-apis/bot/v2/hook/imgcard" in r["url"]
        ]
        self.assertEqual(len(fs_cards), 1)
        card_elements = fs_cards[0]["card"]["elements"]
        img_nodes = [el for el in card_elements if el.get("tag") == "img"]
        self.assertEqual(len(img_nodes), 1)
        self.assertEqual(img_nodes[0]["img_key"], "img_v3_native_key")

        # ---- (5) Ephemeral Cloud Relay Enabled -> DingTalk / ServerChan inline ![...]() & Bark url ----
        self.storage.set_setting("media_cloud_relay_enabled", True)
        self.storage.set_setting("media_cloud_relay_provider", "ntfy_temp")
        self.storage.set_setting("media_cloud_relay_server", "https://relay.mock.local")

        self.storage.save_channel(
            ChannelInstance(
                id="ch_ding_relay",
                channel_type="dingtalk",
                name="钉钉看图",
                enabled=True,
                config={"token": "https://ding.mock.local/robot/send?access_token=relay1"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_sc_relay",
                channel_type="serverchan_turbo",
                name="方糖看图",
                enabled=True,
                config={"sendkey": "SCT_RELAY_1"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_bark_relay",
                channel_type="bark",
                name="Bark 看图",
                enabled=True,
                config={"token": "BARK_RELAY_1", "server": "https://bark.mock.local"},
            )
        )

        relay_captured: Dict[str, Any] = {}
        relay_file_url = "https://relay.mock.local/file/abc123.png"

        def _relay_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "relay.mock.local/op_media_" in u and request.method == "PUT":
                relay_captured["relay_put_bytes"] = request.content
                return httpx.Response(
                    200,
                    json={
                        "id": "rel_1",
                        "attachment": {"name": "gpu.png", "url": relay_file_url},
                    },
                )
            if "ding.mock.local" in u:
                relay_captured["ding"] = json.loads(request.content.decode("utf-8"))
                return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
            if "sctapi.ftqq.com" in u:
                relay_captured["serverchan"] = json.loads(request.content.decode("utf-8"))
                return httpx.Response(200, json={"code": 0, "message": "ok"})
            if "bark.mock.local" in u:
                relay_captured["bark"] = json.loads(request.content.decode("utf-8"))
                return httpx.Response(200, json={"code": 200, "message": "ok"})
            return httpx.Response(404, json={"error": f"unexpected {u}"})

        with _patch_engine_http(_relay_handler):
            rep2 = await self.engine.dispatch(
                PushMessage(
                    title="免公网云图床看大图",
                    content="显卡监控截图",
                    channels=["ch_ding_relay", "ch_sc_relay", "ch_bark_relay"],
                    attachments=[
                        MediaAttachment(
                            kind="image",
                            filename="gpu.png",
                            mime_type="image/png",
                            base64_data=_TINY_PNG_B64,
                        )
                    ],
                )
            )
        self.assertTrue(rep2.overall_success, f"Relay dispatch failed: {rep2.results}")
        self.assertEqual(relay_captured["relay_put_bytes"], _TINY_PNG_BYTES)

        ding_md = relay_captured["ding"]["markdown"]["text"]
        self.assertIn(f"![gpu.png]({relay_file_url})", ding_md)
        sc_desp = relay_captured["serverchan"]["desp"]
        self.assertIn(f"![gpu.png]({relay_file_url})", sc_desp)
        self.assertEqual(relay_captured["bark"].get("url"), relay_file_url)

    # -----------------------------------------------------------------------
    # 3. Cloud Mailbox Receiver (Generate, Stream Catchup, Dedup, PIN, Webhooks)
    # -----------------------------------------------------------------------

    async def test_cloud_mailbox_receiver_generate_stream_dedup_pin_and_webhooks(
        self,
    ) -> None:
        dispatched: List[PushMessage] = []

        async def _fake_dispatch(msg: PushMessage, *args: Any, **kwargs: Any) -> Any:
            dispatched.append(msg)
            return PushDispatchReport(
                message_id=f"mock_{len(dispatched)}",
                title=msg.title,
                overall_success=True,
            )

        # 1) Generate permanent inbox code via REST API
        gen_resp = await self.client.post("/api/v1/inboxes/cloud-mailbox/generate")
        self.assertEqual(gen_resp.status_code, 200, gen_resp.text)
        gen_data = gen_resp.json()
        self.assertTrue(gen_data["inbox_code"].startswith("op_box_"))
        self.assertIn(gen_data["inbox_code"], gen_data["inbox_url"])

        # Configure secret_pin (keep enabled=False so no live network loop starts)
        upd_resp = await self.client.put(
            "/api/v1/inboxes/cloud-mailbox",
            json={
                "enabled": False,
                "server_url": "https://ntfy.mock.local",
                "secret_pin": "MY_SECRET_PIN_88",
            },
        )
        self.assertEqual(upd_resp.status_code, 200)
        self.assertEqual(upd_resp.json()["secret_pin"], "********")

        cm: CloudMailboxReceiver = self.app.state.inbox_manager.cloud_mailbox

        afdian_payload = json.dumps(
            {
                "ec": 200,
                "pin": "MY_SECRET_PIN_88",
                "data": {
                    "type": "order",
                    "order": {
                        "out_trade_no": "20261127001",
                        "plan_title": "开源赞助月卡",
                        "total_amount": "19.90",
                        "remark": "感谢开发！",
                    },
                },
            },
            ensure_ascii=False,
        )
        github_payload = json.dumps(
            {
                "pin": "MY_SECRET_PIN_88",
                "ref": "refs/heads/main",
                "repository": {"full_name": "alice/omnipush-demo"},
                "pusher": {"name": "alice"},
                "commits": [{"id": "abc1234", "message": "fix: stage 12"}],
            },
            ensure_ascii=False,
        )

        ndjson_lines = [
            # Keepalive event -> ignored
            json.dumps({"id": "ka_1", "event": "open"}),
            # Unauthorized message (missing PIN) -> blocked!
            json.dumps(
                {
                    "id": "msg_unauth_1",
                    "event": "message",
                    "title": "垃圾广告",
                    "message": "没有口令的消息",
                }
            ),
            # Valid plain text + attachment + PIN
            json.dumps(
                {
                    "id": "msg_ok_1",
                    "event": "message",
                    "title": "云服务器提醒",
                    "message": "MY_SECRET_PIN_88 夜间备份已完成",
                    "attachment": {
                        "name": "backup.png",
                        "type": "image/png",
                        "url": "https://ntfy.mock.local/file/backup.png",
                    },
                }
            ),
            # Duplicate of msg_ok_1 -> idempotently skipped!
            json.dumps(
                {
                    "id": "msg_ok_1",
                    "event": "message",
                    "title": "云服务器提醒",
                    "message": "MY_SECRET_PIN_88 夜间备份已完成",
                }
            ),
            # Afdian JSON webhook inside cloud mailbox
            json.dumps(
                {
                    "id": "msg_afdian_2",
                    "event": "message",
                    "message": afdian_payload,
                }
            ),
            # GitHub JSON webhook inside cloud mailbox
            json.dumps(
                {
                    "id": "msg_github_3",
                    "event": "message",
                    "message": github_payload,
                }
            ),
        ]
        stream_body = ("\n".join(ndjson_lines) + "\n").encode("utf-8")

        mock_stream_client = _REAL_ASYNC_CLIENT(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=stream_body)
            )
        )
        self.addAsyncCleanup(mock_stream_client.aclose)

        with patch.object(self.engine, "dispatch", side_effect=_fake_dispatch):
            count = await cm.poll_stream_once(client=mock_stream_client)

        self.assertEqual(count, 3)
        self.assertEqual(len(dispatched), 3)

        # Verify msg 1: plain text + image attachment
        self.assertEqual(dispatched[0].title, "云服务器提醒")
        self.assertIn("夜间备份已完成", dispatched[0].content)
        self.assertEqual(len(dispatched[0].attachments), 1)
        self.assertEqual(
            dispatched[0].attachments[0].preview_url,
            "https://ntfy.mock.local/file/backup.png",
        )

        # Verify msg 2: Afdian webhook auto-normalized
        self.assertIn("爱发电", dispatched[1].title)
        self.assertIn("19.90", dispatched[1].content + dispatched[1].title)

        # Verify msg 3: GitHub webhook auto-normalized
        self.assertIn("GitHub", dispatched[2].title)
        self.assertIn("alice/omnipush-demo", dispatched[2].title + dispatched[2].content)

        # Re-streaming the exact same NDJSON (simulating PC reboot catchup) MUST dispatch 0 duplicates
        with patch.object(self.engine, "dispatch", side_effect=_fake_dispatch):
            count_again = await cm.poll_stream_once(client=mock_stream_client)
        self.assertEqual(count_again, 0)
        self.assertEqual(len(dispatched), 3)

    # -----------------------------------------------------------------------
    # 4. IMAP Email Receiver (163 ID Handshake, UID Baseline, GBK+Image, Test & Backup Masking)
    # -----------------------------------------------------------------------

    async def test_imap_email_receiver_163_id_handshake_baseline_no_spam_and_parse(
        self,
    ) -> None:
        mailbox: Dict[int, bytes] = {
            10: _build_gbk_chinese_mime_email(
                "历史旧邮件一", "旧发件人", "old1@example.com", "<p>旧内容1</p>"
            ),
            20: _build_gbk_chinese_mime_email(
                "历史旧邮件二", "旧发件人", "old2@example.com", "<p>旧内容2</p>"
            ),
        }
        command_log: List[Tuple[str, Any]] = []

        def _imap_factory(host: str, port: int) -> _MockImapConnection:
            return _MockImapConnection(host, port, mailbox, command_log)

        imap_rx: ImapEmailReceiver = self.app.state.inbox_manager.imap_email
        imap_rx._imap_factory = _imap_factory

        # Save 163 mailbox config (enabled=False so background task doesn't race poll_once)
        save_resp = await self.client.put(
            "/api/v1/inboxes/imap",
            json={
                "enabled": False,
                "imap_host": "imap.163.com",
                "imap_port": 993,
                "use_ssl": True,
                "email_address": "mybox@163.com",
                "email_password": "AUTH_CODE_163_SECRET",
                "extract_images": True,
            },
        )
        self.assertEqual(save_resp.status_code, 200, save_resp.text)
        self.assertEqual(save_resp.json()["email_password"], "********")

        dispatched: List[PushMessage] = []

        async def _fake_dispatch(msg: PushMessage, *args: Any, **kwargs: Any) -> Any:
            dispatched.append(msg)
            return PushDispatchReport(
                message_id=f"mock_{len(dispatched)}",
                title=msg.title,
                overall_success=True,
            )

        # (1) First poll: establishes UID baseline (max_uid=20), MUST send IMAP ID for 163, 0 old emails pushed!
        with patch.object(self.engine, "dispatch", side_effect=_fake_dispatch):
            res1 = await imap_rx.poll_once()

        self.assertEqual(res1, [])
        self.assertEqual(len(dispatched), 0)
        self.assertEqual(imap_rx.get_config()["last_seen_uid"], 20)

        # Verify IMAP ID command was sent BEFORE SELECT
        cmd_names = [c[0] for c in command_log]
        self.assertIn("ID", cmd_names)
        self.assertLess(cmd_names.index("ID"), cmd_names.index("SELECT"))

        # (2) New email arrives (UID 25) with GBK Chinese header, HTML noise, and PNG image
        mailbox[25] = _build_gbk_chinese_mime_email(
            "招商银行消费提醒",
            "招商银行信用卡",
            "bank@cmb.example.com",
            "<html><head><style>.hide{display:none;}</style><script>bad();</script></head>"
            "<body><h2>消费通知</h2><p>您尾号 8888 消费人民币 68.50 元。</p></body></html>",
            png_bytes=_TINY_PNG_BYTES,
        )

        with patch.object(self.engine, "dispatch", side_effect=_fake_dispatch):
            await imap_rx.poll_once()

        self.assertEqual(len(dispatched), 1)
        self.assertEqual(imap_rx.get_config()["last_seen_uid"], 25)
        pushed_mail = dispatched[0]
        self.assertIn("招商银行消费提醒", pushed_mail.title)
        self.assertIn("消费人民币 68.50 元", pushed_mail.content)
        self.assertNotIn("bad();", pushed_mail.content)
        self.assertEqual(len(pushed_mail.attachments), 1)
        self.assertEqual(pushed_mail.attachments[0].filename, "bill_chart.png")

        # (3) Test endpoint POST /api/v1/inboxes/imap/test (preserving saved masked password!)
        test_resp = await self.client.post(
            "/api/v1/inboxes/imap/test",
            json={
                "imap_host": "imap.163.com",
                "imap_port": 993,
                "email_address": "mybox@163.com",
                "email_password": "********",
            },
        )
        self.assertEqual(test_resp.status_code, 200, test_resp.text)
        t_data = test_resp.json()
        self.assertTrue(t_data["ok"])
        self.assertEqual(t_data["total_messages"], 3)
        self.assertIn("招商银行消费提醒", t_data["latest_subject"])

        # (4) Backup secret masking & non-destructive import restore
        self.storage.set_setting(
            CLOUD_MAILBOX_SETTING_KEY,
            {
                "enabled": False,
                "server_url": "https://ntfy.sh",
                "inbox_code": "op_box_backup_demo",
                "secret_pin": "REAL_PIN_999",
            },
        )
        self.storage.set_setting("media_cloud_relay_token", "REAL_RELAY_TOK_999")

        bm = BackupManager(self.storage, self.engine)
        masked_bundle = bm.export_backup(include_secrets=False)
        s_out = masked_bundle["settings"]
        self.assertEqual(s_out[IMAP_INBOX_SETTING_KEY]["email_password"], "********")
        self.assertEqual(s_out[CLOUD_MAILBOX_SETTING_KEY]["secret_pin"], "********")
        self.assertEqual(s_out["media_cloud_relay_token"], "********")
        self.assertNotIn("AUTH_CODE_163_SECRET", json.dumps(masked_bundle))
        self.assertNotIn("REAL_PIN_999", json.dumps(masked_bundle))
        self.assertNotIn("REAL_RELAY_TOK_999", json.dumps(masked_bundle))

        # Re-importing masked bundle onto existing storage MUST preserve real secrets!
        bm.import_backup(masked_bundle, mode="merge")
        self.assertEqual(
            self.storage.get_setting(IMAP_INBOX_SETTING_KEY)["email_password"],
            "AUTH_CODE_163_SECRET",
        )
        self.assertEqual(
            self.storage.get_setting(CLOUD_MAILBOX_SETTING_KEY)["secret_pin"],
            "REAL_PIN_999",
        )
        self.assertEqual(
            self.storage.get_setting("media_cloud_relay_token"),
            "REAL_RELAY_TOK_999",
        )

    # -----------------------------------------------------------------------
    # 5. Tailscale Funnel Manager & Zero-Jargon Regression Check
    # -----------------------------------------------------------------------

    async def test_tailscale_funnel_manager_and_zero_jargon_regression(self) -> None:
        calls: List[List[str]] = []

        async def _mock_runner(argv: List[str], timeout: float = 5.0) -> Tuple[int, str, str]:
            calls.append(list(argv))
            if "status" in argv and "--json" in argv:
                payload = {
                    "BackendState": "Running",
                    "Self": {"DNSName": "my-home-pc.tail88a1.ts.net."},
                }
                return 0, json.dumps(payload), ""
            if "funnel" in argv and "--bg" in argv:
                return 0, "Available on the internet: https://my-home-pc.tail88a1.ts.net/", ""
            if "funnel" in argv and "off" in argv:
                return 0, "Funnel stopped", ""
            return 1, "", "unknown command"

        ts_mgr = TailscaleFunnelManager(
            storage=self.storage,
            detect_fn=lambda _custom="": "/usr/bin/tailscale",
            subprocess_runner=_mock_runner,
        )
        self.app.state.remote_bridge.tailscale_manager = ts_mgr

        # Pre-existing public_base_url to verify clean restore on stop
        self.storage.set_setting("public_base_url", "https://old-custom.example.com")

        # 1) GET /api/v1/bridges/status includes tailscale status
        st_resp = await self.client.get("/api/v1/bridges/status")
        self.assertEqual(st_resp.status_code, 200)
        ts_st = st_resp.json()["tailscale"]
        self.assertTrue(ts_st["installed"])
        self.assertTrue(ts_st["logged_in"])
        self.assertEqual(ts_st["dns_name"], "my-home-pc.tail88a1.ts.net")

        # 2) POST /api/v1/bridges/tailscale/start enables funnel & writes permanent URL
        start_resp = await self.client.post(
            "/api/v1/bridges/tailscale/start", json={"port": 8765}
        )
        self.assertEqual(start_resp.status_code, 200, start_resp.text)
        start_data = start_resp.json()
        self.assertTrue(start_data["ok"])
        self.assertEqual(start_data["public_base_url"], "https://my-home-pc.tail88a1.ts.net")
        self.assertEqual(
            self.storage.get_setting("public_base_url"),
            "https://my-home-pc.tail88a1.ts.net",
        )
        self.assertTrue(
            any("funnel" in c and "--bg" in c and "8765" in c for c in calls)
        )

        # 3) POST /api/v1/bridges/tailscale/stop turns funnel off & restores previous public_base_url
        stop_resp = await self.client.post("/api/v1/bridges/tailscale/stop")
        self.assertEqual(stop_resp.status_code, 200, stop_resp.text)
        self.assertEqual(
            self.storage.get_setting("public_base_url"),
            "https://old-custom.example.com",
        )
        self.assertTrue(any("funnel" in c and "off" in c for c in calls))

        # 4) If user manually edits public_base_url while Tailscale is running, stop keeps user's URL
        await self.client.post("/api/v1/bridges/tailscale/start", json={"port": 8765})
        self.storage.set_setting("public_base_url", "https://my-own-new-domain.example.com")
        await self.client.post("/api/v1/bridges/tailscale/stop")
        self.assertEqual(
            self.storage.get_setting("public_base_url"),
            "https://my-own-new-domain.example.com",
        )

        # 5) Zero-jargon & DOM integrity check on Stage 12 UI additions
        html_resp = await self.client.get("/")
        self.assertEqual(html_resp.status_code, 200)
        html_text = html_resp.text
        app_js = (WEB_STATIC_DIR / "app.js").read_text(encoding="utf-8")

        stage12_banned_words = (
            "IMAP IDLE",
            "UID 基线",
            "Loopback",
            "回环地址",
            "SSE 流",
            "Ephemeral",
            "Pub/Sub",
        )
        for word in stage12_banned_words:
            self.assertNotIn(word, html_text, f"Stage 12 banned jargon '{word}' found in index.html!")
            self.assertNotIn(word, app_js, f"Stage 12 banned jargon '{word}' found in app.js!")

        # Verify key Stage 12 DOM elements exist with zero duplicate IDs
        for dom_id in (
            "pg-pane-noip",
            "pg-media-relay-hint",
            "btn-pg-enable-media-relay",
            "btn-noip-cm-generate",
            "btn-noip-imap-test",
            "noip-relay-enabled",
            "noip-relay-body",
            "btn-ts-start",
            "btn-ts-stop",
            "ts-url-display",
        ):
            self.assertIn(f'id="{dom_id}"', html_text)

        all_ids = re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", html_text)
        self.assertEqual(len(all_ids), len(set(all_ids)), "Duplicate HTML IDs detected!")


if __name__ == "__main__":
    unittest.main()
