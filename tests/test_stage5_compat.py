from __future__ import annotations

import tempfile
import unittest
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx

from omnipush import (
    ChannelDeliveryResult,
    ChannelInstance,
    MessageFormat,
    MessageLevel,
    OmniPushEngine,
    OmniPushStorage,
    PushMessage,
    RoutingProfile,
)
from omnipush.channels.domestic import DingTalkChannel, FeishuChannel
from omnipush.channels.system_custom import CustomWebhookChannel
from omnipush.server import create_app, parse_token_and_target
from omnipush.web import WEB_STATIC_DIR


class _Stage5TestBase(unittest.IsolatedAsyncioTestCase):
    """Isolated async test harness for Stage 5 header-less auth & legacy protocol compatibility."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "test_stage5.db"
        self.storage = OmniPushStorage(self.db_path)
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)

        self.delivered_calls: List[Tuple[str, PushMessage, Dict[str, Any]]] = []

        async def _make_fake_send(channel_type: str):
            async def _fake_send(
                msg: PushMessage,
                config: Dict[str, Any],
                client: Optional[httpx.AsyncClient],
                channel_id: str,
            ) -> ChannelDeliveryResult:
                self.delivered_calls.append((channel_id, msg, dict(config)))
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=channel_type,
                    success=True,
                    status_code=200,
                    raw_response={"ok": True},
                )

            return _fake_send

        self._p_dt = patch.object(
            DingTalkChannel, "_do_send", side_effect=await _make_fake_send("dingtalk")
        )
        self._p_fs = patch.object(
            FeishuChannel, "_do_send", side_effect=await _make_fake_send("feishu")
        )
        self._p_wh = patch.object(
            CustomWebhookChannel,
            "_do_send",
            side_effect=await _make_fake_send("custom_webhook"),
        )
        self._p_dt.start()
        self._p_fs.start()
        self._p_wh.start()

        # Seed two distinct channels + one "ops" RoutingProfile
        self.storage.save_channel(
            ChannelInstance(
                id="ch_general",
                channel_type="custom_webhook",
                name="日常通用通道",
                enabled=True,
                config={"url": "https://example.org/general"},
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_ops_fs",
                channel_type="feishu",
                name="运维飞书专群",
                enabled=True,
                config={"token": "fs_mock_token"},
            )
        )
        self.storage.save_profile(
            RoutingProfile(
                name="ops",
                description="核心运维告警组",
                channel_ids=["ch_ops_fs"],
            )
        )

        self.storage.set_setting("api_key", "secret123")
        self.storage.set_setting("allow_local_no_auth", True)

        self.local_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://127.0.0.1:8765",
        )
        self.remote_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.10", 51000)),
            base_url="http://push.example.com",
        )

    async def asyncTearDown(self) -> None:
        await self.local_client.aclose()
        await self.remote_client.aclose()
        self._p_dt.stop()
        self._p_fs.stop()
        self._p_wh.stop()
        await self.app.state.agent_orchestrator.shutdown(cancel_running=True)
        self.app.state.sse_hub.shutdown()
        self.app.state.approval_manager.shutdown()
        self.storage.close()
        self._tmp_dir.cleanup()


class TestStage5HeaderlessTokenAuth(_Stage5TestBase):
    """1. Verify Body/Form/Query `token` authentication without Authorization headers."""

    async def test_remote_post_json_form_and_query_token_auth(self) -> None:
        # 1) Remote POST /api/v1/push with NO Auth Header, only `"token": "secret123"` in JSON body
        r_json = await self.remote_client.post(
            "/api/v1/push",
            json={
                "token": "secret123",
                "title": "免 Header JSON 推送",
                "content": "直接在 -d JSON 里传 token 成功！",
                "level": "success",
            },
        )
        self.assertEqual(r_json.status_code, 200)
        self.assertTrue(r_json.json()["overall_success"])
        self.assertEqual(self.delivered_calls[-1][1].title, "免 Header JSON 推送")
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.SUCCESS)

        # 2) Wrong token or missing token from remote IP -> 401
        r_wrong_json = await self.remote_client.post(
            "/api/v1/push",
            json={"token": "wrong_secret", "title": "拦截", "content": "失败"},
        )
        self.assertEqual(r_wrong_json.status_code, 401)

        r_missing = await self.remote_client.post(
            "/api/v1/push",
            json={"title": "无密钥", "content": "必须返回401"},
        )
        self.assertEqual(r_missing.status_code, 401)

        # 3) curl `-d '{"token": "secret123", ...}'` without `-H Content-Type` (defaults to x-www-form-urlencoded)
        r_curl_raw = await self.remote_client.post(
            "/api/v1/push",
            content='{"token": "secret123", "title": "裸curl测试", "content": "未传Content-Type也能解析"}',
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(r_curl_raw.status_code, 200)
        self.assertEqual(self.delivered_calls[-1][1].title, "裸curl测试")

        # 4) Standard URL-encoded form submission (`data={...}`) with `token`
        r_form_ok = await self.remote_client.post(
            "/api/v1/push",
            data={
                "token": "secret123",
                "title": "表单免Header推送",
                "content": "x-www-form-urlencoded 直接传 token",
            },
        )
        self.assertEqual(r_form_ok.status_code, 200)
        self.assertEqual(self.delivered_calls[-1][1].title, "表单免Header推送")

        r_form_bad = await self.remote_client.post(
            "/api/v1/push",
            data={"token": "bad_token", "title": "x", "content": "y"},
        )
        self.assertEqual(r_form_bad.status_code, 401)

        # 5) Query `?token=secret123` and Header `X-Gotify-Key: secret123`
        r_query = await self.remote_client.post(
            "/api/v1/push?token=secret123",
            json={"title": "Query Token 推送", "content": "URL ?token= 验证通过"},
        )
        self.assertEqual(r_query.status_code, 200)
        self.assertEqual(self.delivered_calls[-1][1].title, "Query Token 推送")

        r_gotify_hdr = await self.remote_client.get(
            "/api/v1/stats",
            headers={"X-Gotify-Key": "secret123"},
        )
        self.assertEqual(r_gotify_hdr.status_code, 200)


class TestStage5ServerChanPushPlusAndBarkCompat(_Stage5TestBase):
    """2~4. Verify Server酱 (Turbo/SC3), PushPlus, and Bark V1/V2 protocol disguise layers."""

    async def test_serverchan_turbo_classic_and_sc3_compat(self) -> None:
        # 1) Remote GET /{sendkey}.send
        r_get = await self.remote_client.get(
            "/secret123.send?title=方糖GET标题&desp=方糖Markdown正文&tags=nas|backup"
        )
        self.assertEqual(r_get.status_code, 200)
        body_get = r_get.json()
        self.assertEqual(body_get["code"], 0)
        self.assertEqual(body_get["data"]["errno"], 0)
        self.assertTrue(body_get["data"]["pushid"].startswith("msg_"))

        hist_1 = self.storage.get_history(body_get["data"]["pushid"])
        self.assertIsNotNone(hist_1)
        assert hist_1 is not None
        self.assertEqual(hist_1["title"], "方糖GET标题")
        self.assertEqual(hist_1["content"], "方糖Markdown正文")
        self.assertEqual(hist_1["tags"], ["nas", "backup"])
        self.assertEqual(hist_1["source"], "compat:serverchan")

        # 2) Remote POST form & JSON on Server酱³ `/send/{sendkey}.send` and `/compat/serverchan/{sendkey}.send`
        r_sc3 = await self.remote_client.post(
            "/send/secret123.send",
            data={"text": "SC3经典text字段标题", "desp": "SC3表单内容"},
        )
        self.assertEqual(r_sc3.status_code, 200)
        self.assertEqual(r_sc3.json()["code"], 0)
        self.assertEqual(self.delivered_calls[-1][1].title, "SC3经典text字段标题")
        self.assertEqual(self.delivered_calls[-1][1].content, "SC3表单内容")

        r_explicit = await self.local_client.post(
            "/compat/serverchan/SCT_OLD_DUMMY_KEY.send",
            json={"title": "仅标题无正文"},
        )
        self.assertEqual(r_explicit.status_code, 200)
        self.assertEqual(r_explicit.json()["code"], 0)
        self.assertEqual(self.delivered_calls[-1][1].content, "仅标题无正文")

        # Wrong sendkey from remote IP -> 401
        r_bad = await self.remote_client.post(
            "/SCT_WRONG_KEY.send", data={"title": "非法"}
        )
        self.assertEqual(r_bad.status_code, 401)

    async def test_pushplus_compat_template_and_topic_mapping(self) -> None:
        # POST /send with template="html" and topic="ops" -> maps to HTML & profile="ops"
        self.delivered_calls.clear()
        r_pp = await self.remote_client.post(
            "/send",
            json={
                "token": "secret123",
                "title": "PushPlus 账单通知",
                "content": "<h1>今日营收 ¥1,024</h1>",
                "template": "html",
                "topic": "ops",
            },
        )
        self.assertEqual(r_pp.status_code, 200)
        pp_json = r_pp.json()
        self.assertEqual(pp_json["code"], 200)
        self.assertEqual(pp_json["msg"], "请求成功")
        self.assertTrue(pp_json["data"].startswith("msg_"))

        # Because topic="ops" matched RoutingProfile "ops", ONLY ch_ops_fs was invoked!
        self.assertEqual(len(self.delivered_calls), 1)
        ch_id, msg, _ = self.delivered_calls[0]
        self.assertEqual(ch_id, "ch_ops_fs")
        self.assertEqual(msg.format, MessageFormat.HTML)
        self.assertEqual(msg.profile, "ops")

        # template="txt" -> MessageFormat.TEXT via /compat/pushplus/send
        r_txt = await self.remote_client.get(
            "/compat/pushplus/send?token=secret123&title=纯文本&content=Hello&template=txt"
        )
        self.assertEqual(r_txt.status_code, 200)
        self.assertEqual(r_txt.json()["code"], 200)
        self.assertEqual(self.delivered_calls[-1][1].format, MessageFormat.TEXT)

        # Wrong token -> 401
        r_unauth = await self.remote_client.post(
            "/send", json={"token": "invalid", "content": "no"}
        )
        self.assertEqual(r_unauth.status_code, 401)

    async def test_bark_v2_json_subpath_and_root_3segment_without_shadowing(self) -> None:
        # 1) Bark V2 POST /bark/push with level="critical" & group="ops"
        self.delivered_calls.clear()
        r_v2 = await self.remote_client.post(
            "/bark/push",
            json={
                "device_key": "secret123",
                "title": "Bark V2 紧急告警",
                "body": "UPS 市电中断，已切换电池供电",
                "level": "critical",
                "group": "ops",
                "url": "https://ups.example.com",
            },
        )
        self.assertEqual(r_v2.status_code, 200)
        v2_data = r_v2.json()
        self.assertEqual(v2_data["code"], 200)
        self.assertEqual(v2_data["message"], "success")
        self.assertIsInstance(v2_data["timestamp"], int)
        self.assertEqual(len(self.delivered_calls), 1)
        self.assertEqual(self.delivered_calls[0][0], "ch_ops_fs")
        self.assertEqual(self.delivered_calls[0][1].level, MessageLevel.CRITICAL)
        self.assertEqual(self.delivered_calls[0][1].url, "https://ups.example.com")

        # 2) GET /bark/{key}/{title}/{body}?level=timeSensitive
        enc_t = urllib.parse.quote("容器重启预警", safe="")
        enc_b = urllib.parse.quote("api-worker 内存占用 88%", safe="")
        r_sub = await self.remote_client.get(
            f"/bark/secret123/{enc_t}/{enc_b}?level=timeSensitive"
        )
        self.assertEqual(r_sub.status_code, 200)
        self.assertEqual(r_sub.json()["code"], 200)
        self.assertEqual(self.delivered_calls[-1][1].title, "容器重启预警")
        self.assertEqual(self.delivered_calls[-1][1].content, "api-worker 内存占用 88%")
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.WARNING)

        # 3) Root 3-segment Bark: GET /{key}/{title}/{body}
        r_root = await self.remote_client.get(
            f"/secret123/{urllib.parse.quote('根路径Bark', safe='')}/{urllib.parse.quote('三段式直连成功', safe='')}"
        )
        self.assertEqual(r_root.status_code, 200)
        self.assertEqual(r_root.json()["code"], 200)
        self.assertEqual(self.delivered_calls[-1][1].title, "根路径Bark")
        self.assertEqual(self.delivered_calls[-1][1].content, "三段式直连成功")

        # 4) Ensure reserved prefixes (/api/..., /push/..., /static/...) are NEVER hijacked as Bark!
        r_unknown_api = await self.local_client.get("/api/v1/nonexistent_route")
        self.assertEqual(r_unknown_api.status_code, 404)

        r_native_push = await self.local_client.get("/push/原生推送标题/原生推送正文")
        self.assertEqual(r_native_push.status_code, 200)
        self.assertIn("overall_success", r_native_push.json())


class TestStage5DingTalkWeComFeishuTelegramGotifyCompat(_Stage5TestBase):
    """5. Verify DingTalk, WeCom, Feishu, Telegram Bot API, and Gotify protocol disguise layers."""

    async def test_dingtalk_wecom_and_feishu_robot_webhooks(self) -> None:
        # 1) DingTalk markdown & actionCard
        r_dt_md = await self.remote_client.post(
            "/robot/send?access_token=secret123",
            json={
                "msgtype": "markdown",
                "markdown": {
                    "title": "1Panel 面板告警",
                    "text": "### SSL 证书即将到期\n- 剩余天数: 7 天",
                },
            },
        )
        self.assertEqual(r_dt_md.status_code, 200)
        self.assertEqual(r_dt_md.json(), {"errcode": 0, "errmsg": "ok"})
        self.assertEqual(self.delivered_calls[-1][1].title, "1Panel 面板告警")
        self.assertIn("剩余天数: 7 天", self.delivered_calls[-1][1].content)

        r_dt_ac = await self.remote_client.post(
            "/compat/dingtalk/robot/send?access_token=secret123",
            json={
                "msgtype": "actionCard",
                "actionCard": {
                    "title": "群晖 NAS 硬盘健康报告",
                    "text": "盘位 1 S.M.A.R.T 检测正常",
                    "singleURL": "https://nas.example.com",
                },
            },
        )
        self.assertEqual(r_dt_ac.status_code, 200)
        self.assertEqual(r_dt_ac.json()["errcode"], 0)
        self.assertEqual(self.delivered_calls[-1][1].url, "https://nas.example.com")

        # 2) WeCom text, markdown & news.articles
        r_wc = await self.remote_client.post(
            "/cgi-bin/webhook/send?key=secret123",
            json={
                "msgtype": "news",
                "news": {
                    "articles": [
                        {
                            "title": "飞牛 fnOS 相册备份完成",
                            "description": "新增同步照片 142 张",
                            "url": "https://fnos.example.com/photos",
                        }
                    ]
                },
            },
        )
        self.assertEqual(r_wc.status_code, 200)
        self.assertEqual(r_wc.json(), {"errcode": 0, "errmsg": "ok"})
        self.assertEqual(self.delivered_calls[-1][1].title, "飞牛 fnOS 相册备份完成")
        self.assertIn("新增同步照片 142 张", self.delivered_calls[-1][1].content)
        self.assertEqual(self.delivered_calls[-1][1].url, "https://fnos.example.com/photos")

        # 3) Feishu text, post & interactive card
        r_fs_post = await self.remote_client.post(
            "/open-apis/bot/v2/hook/secret123",
            json={
                "msg_type": "post",
                "content": {
                    "post": {
                        "zh_cn": {
                            "title": "飞书富文本构建通知",
                            "content": [
                                [
                                    {"tag": "text", "text": "流水线构建成功："},
                                    {"tag": "a", "text": "查看详情", "href": "https://ci.example.com/1"},
                                ]
                            ],
                        }
                    }
                },
            },
        )
        self.assertEqual(r_fs_post.status_code, 200)
        fs_data = r_fs_post.json()
        self.assertEqual(fs_data["code"], 0)
        self.assertEqual(fs_data["StatusCode"], 0)
        self.assertEqual(self.delivered_calls[-1][1].title, "飞书富文本构建通知")
        self.assertIn("[查看详情](https://ci.example.com/1)", self.delivered_calls[-1][1].content)

        r_fs_card = await self.remote_client.post(
            "/compat/feishu/hook/secret123",
            json={
                "msg_type": "interactive",
                "card": {
                    "header": {"title": {"tag": "plain_text", "content": "飞书交互卡片告警"}},
                    "elements": [
                        {"tag": "markdown", "content": "**服务名**: `payment-core`"}
                    ],
                },
            },
        )
        self.assertEqual(r_fs_card.status_code, 200)
        self.assertEqual(r_fs_card.json()["code"], 0)
        self.assertEqual(self.delivered_calls[-1][1].title, "飞书交互卡片告警")
        self.assertIn("`payment-core`", self.delivered_calls[-1][1].content)

    async def test_telegram_reverse_proxy_and_gotify_compat(self) -> None:
        # 1) Telegram `/bot{token}/sendMessage` (supports both raw key and `<bot_id>:<key>` format)
        r_tg = await self.remote_client.post(
            "/botsecret123/sendMessage",
            json={"chat_id": -100987654, "text": "Radarr 电影下载已完成！"},
        )
        self.assertEqual(r_tg.status_code, 200)
        tg_json = r_tg.json()
        self.assertTrue(tg_json["ok"])
        self.assertEqual(tg_json["result"]["chat"]["id"], -100987654)
        self.assertEqual(tg_json["result"]["text"], "Radarr 电影下载已完成！")
        self.assertEqual(self.delivered_calls[-1][1].content, "Radarr 电影下载已完成！")

        r_tg_botid = await self.remote_client.get(
            "/bot123456789:secret123/sendMessage?chat_id=42&text=GET模式TG通知"
        )
        self.assertEqual(r_tg_botid.status_code, 200)
        self.assertTrue(r_tg_botid.json()["ok"])
        self.assertEqual(r_tg_botid.json()["result"]["chat"]["id"], 42)

        # 2) Gotify `POST /message?token=...` & `X-Gotify-Key` priority mapping
        r_gotify_crit = await self.remote_client.post(
            "/message?token=secret123",
            json={
                "title": "Proxmox VE 节点断联",
                "message": "pve-node-02 心跳丢失",
                "priority": 9,
            },
        )
        self.assertEqual(r_gotify_crit.status_code, 200)
        g_json = r_gotify_crit.json()
        self.assertEqual(g_json["id"], 1)
        self.assertEqual(g_json["appid"], 1)
        self.assertEqual(g_json["priority"], 9)
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.CRITICAL)

        r_gotify_warn = await self.remote_client.post(
            "/compat/gotify/message",
            headers={"X-Gotify-Key": "secret123"},
            json={"title": "Watchtower 容器更新", "message": "已更新 3 个镜像", "priority": 5},
        )
        self.assertEqual(r_gotify_warn.status_code, 200)
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.WARNING)


class TestStage5TokenTargetRoutingAndAtSymbolPassword(_Stage5TestBase):
    """6. Verify `key@profile_or_channel` routing and passwords literally containing `@`."""

    async def test_token_at_profile_and_channel_selector_routing(self) -> None:
        # 1) Remote `secret123@ops` on Server酱 -> routes strictly to `ops` profile (`ch_ops_fs` only)
        self.delivered_calls.clear()
        r_remote_prof = await self.remote_client.post(
            "/secret123@ops.send",
            data={"title": "定向路由测试", "desp": "只发运维组"},
        )
        self.assertEqual(r_remote_prof.status_code, 200)
        self.assertEqual(len(self.delivered_calls), 1)
        self.assertEqual(self.delivered_calls[0][0], "ch_ops_fs")
        self.assertEqual(self.delivered_calls[0][1].profile, "ops")

        # 2) Remote `secret123@ch_general` (channel selector when not a profile) on PushPlus
        self.delivered_calls.clear()
        r_remote_ch = await self.remote_client.post(
            "/send",
            json={"token": "secret123@ch_general", "title": "指定单渠道", "content": "只走日常通道"},
        )
        self.assertEqual(r_remote_ch.status_code, 200)
        self.assertEqual(len(self.delivered_calls), 1)
        self.assertEqual(self.delivered_calls[0][0], "ch_general")

        # 3) Local passwordless `@ops` and `local@ops` on `/api/v1/push` and DingTalk Webhook
        self.delivered_calls.clear()
        r_local_at = await self.local_client.post(
            "/api/v1/push",
            json={"token": "@ops", "title": "本机免密@ops", "content": "简洁分流"},
        )
        self.assertEqual(r_local_at.status_code, 200)
        self.assertEqual(len(self.delivered_calls), 1)
        self.assertEqual(self.delivered_calls[0][0], "ch_ops_fs")

        self.delivered_calls.clear()
        r_local_dt = await self.local_client.post(
            "/robot/send?access_token=local@ops",
            json={"msgtype": "text", "text": {"content": "本机钉钉分流至ops"}},
        )
        self.assertEqual(r_local_dt.status_code, 200)
        self.assertEqual(len(self.delivered_calls), 1)
        self.assertEqual(self.delivered_calls[0][0], "ch_ops_fs")

    async def test_real_password_containing_at_symbol_never_mis_splits(self) -> None:
        # Configure gateway API key that itself contains `@`!
        self.storage.set_setting("api_key", "p@ssword")

        # Unit-level checks on `parse_token_and_target`
        self.assertEqual(parse_token_and_target("p@ssword", "p@ssword"), (True, None))
        self.assertEqual(parse_token_and_target("p@ssword@ops", "p@ssword"), (True, "ops"))
        self.assertEqual(parse_token_and_target("p@wrong", "p@ssword"), (False, None))
        self.assertEqual(parse_token_and_target("wrong@ops", "p@ssword"), (False, None))

        # 1) Remote request with `token="p@ssword"` must deliver to ALL enabled channels (2 channels),
        #    NOT mis-parse `"ssword"` as a nonexistent channel!
        self.delivered_calls.clear()
        r_exact = await self.remote_client.post(
            "/api/v1/push",
            json={"token": "p@ssword", "title": "含@密码测试", "content": "全渠道正常送达"},
        )
        self.assertEqual(r_exact.status_code, 200)
        self.assertTrue(r_exact.json()["overall_success"])
        self.assertEqual(len(self.delivered_calls), 2)

        # 2) Remote request with `token="p@ssword@ops"` splits on LAST `@` -> authenticates AND routes to `ops`!
        self.delivered_calls.clear()
        r_combo = await self.remote_client.post(
            "/send",
            json={"token": "p@ssword@ops", "title": "含@密码叠加路由组", "content": "精准命中ops"},
        )
        self.assertEqual(r_combo.status_code, 200)
        self.assertEqual(len(self.delivered_calls), 1)
        self.assertEqual(self.delivered_calls[0][0], "ch_ops_fs")

        # 3) Wrong password with `@` -> 401
        r_bad = await self.remote_client.post(
            "/api/v1/push",
            json={"token": "p@ssword_wrong", "title": "x", "content": "y"},
        )
        self.assertEqual(r_bad.status_code, 401)

    async def test_web_console_stage5_compat_cards_present(self) -> None:
        html = (await self.local_client.get("/")).text
        self.assertIn('id="compat-protocol-tabs"', html)
        self.assertIn('id="compat-url-display"', html)
        self.assertIn("老项目零改代码兼容接入", html)

        app_js = (WEB_STATIC_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn("payloadWithToken", app_js)
        self.assertIn("updateCompatGuide", app_js)


if __name__ == "__main__":
    unittest.main()
