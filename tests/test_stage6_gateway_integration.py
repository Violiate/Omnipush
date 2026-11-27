from __future__ import annotations

import unittest
from typing import Any, Dict, List

import httpx

from omnipush.models import ChannelInstance
from omnipush.server.app import create_app
from omnipush.storage import OmniPushStorage


class TestStage6GatewayIntegration(unittest.IsolatedAsyncioTestCase):
    """End-to-end FastAPI Gateway integration tests for all Stage 6 endpoints and UI contracts."""

    async def asyncSetUp(self) -> None:
        self.storage = OmniPushStorage(":memory:")
        self.storage.save_channel(
            ChannelInstance(
                id="toast_dry",
                channel_type="desktop_toast",
                name="测试弹窗",
                enabled=True,
                config={"dry_run": True},
                max_retries=0,
            )
        )
        self.app = create_app(storage=self.storage)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.app.state.remote_bridge.shutdown()
        await self.app.state.watchdog_manager.shutdown()
        self.storage.close()

    async def test_rules_crud_and_live_gateway_filtering_and_escalation(self) -> None:
        # 1. Create a drop rule and an escalation rule via REST
        r1 = await self.client.post(
            "/api/v1/rules",
            json={
                "name": "屏蔽心跳噪声",
                "keywords": ["healthcheck", "测试废话"],
                "action": "drop",
            },
        )
        self.assertEqual(r1.status_code, 200)
        rule1_id = r1.json()["id"]

        r2 = await self.client.post(
            "/api/v1/rules",
            json={
                "name": "磁盘满强制穿透",
                "keywords": ["磁盘已满", "No space left"],
                "action": "upgrade_critical",
            },
        )
        self.assertEqual(r2.status_code, 200)

        # Enable 24h DND so normal INFO messages would be queued
        await self.client.put(
            "/api/v1/settings",
            json={"dnd_enabled": True, "dnd_start": "00:00", "dnd_end": "23:59"},
        )

        # Noisy message -> dropped by rule
        drop_res = await self.client.post(
            "/api/v1/push",
            json={"title": "日常巡检", "content": "这是一条测试废话消息", "level": "info"},
        )
        self.assertEqual(drop_res.status_code, 200)
        self.assertEqual(drop_res.json()["suppressed_by_rule"], "屏蔽心跳噪声")

        # Critical keyword in INFO message -> upgraded to CRITICAL -> penetrates DND!
        esc_res = await self.client.post(
            "/api/v1/push",
            json={"title": "存储巡检", "content": "根目录磁盘已满 99.8%", "level": "info"},
        )
        self.assertEqual(esc_res.status_code, 200)
        self.assertFalse(esc_res.json()["queued_by_dnd"])
        self.assertTrue(esc_res.json()["overall_success"])

        # Delete rule
        del_res = await self.client.delete(f"/api/v1/rules/{rule1_id}")
        self.assertEqual(del_res.status_code, 200)
        listed = (await self.client.get("/api/v1/rules")).json()
        self.assertEqual(len(listed), 1)

    async def test_watchdog_crud_and_public_ping_endpoint(self) -> None:
        create_res = await self.client.post(
            "/api/v1/watchdogs",
            json={
                "name": "每日凌晨数据库备份",
                "slug": "daily-db-backup",
                "interval_seconds": 3600,
                "grace_seconds": 60,
            },
        )
        self.assertEqual(create_res.status_code, 200)
        wd = create_res.json()
        self.assertEqual(wd["status"], "waiting_first_ping")
        self.assertTrue(wd["ping_url"].endswith("/ping/daily-db-backup"))

        # Public GET /ping/{slug} requires zero auth headers even if API key is set!
        await self.client.put(
            "/api/v1/settings",
            json={"api_key": "secret_gateway_pw", "allow_local_no_auth": False},
        )
        ping_res = await self.client.get("/ping/daily-db-backup?note=ok_rows_500")
        self.assertEqual(ping_res.status_code, 200)
        self.assertEqual(ping_res.json()["status"], "healthy")

        # Protected list with body/query token
        list_res = await self.client.get("/api/v1/watchdogs?token=secret_gateway_pw")
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.json()[0]["status"], "healthy")

    async def test_backup_export_import_nested_secret_masking_and_history_resend(self) -> None:
        # Configure a channel with secret + Telegram remote approval bridge with bot_token
        await self.client.post(
            "/api/v1/channels",
            json={
                "id": "bark_main",
                "channel_type": "bark",
                "name": "我的手机",
                "enabled": False,
                "config": {"token": "real_bark_secret_123"},
            },
        )
        tg_res = await self.client.put(
            "/api/v1/remote-bridge/telegram",
            json={
                "enabled": False,
                "bot_token": "888888:SUPER_SECRET_TG_BOT_TOKEN",
                "allowed_chat_ids": ["10001"],
            },
        )
        self.assertEqual(tg_res.status_code, 200)
        self.assertEqual(tg_res.json()["telegram"]["bot_token"], "********")

        # Verify GET /api/v1/settings also masks nested bot_token!
        settings_res = await self.client.get("/api/v1/settings")
        self.assertEqual(
            settings_res.json()["telegram_approval_bridge"]["bot_token"], "********"
        )

        # Export masked backup -> must NOT leak real_bark_secret_123 or SUPER_SECRET_TG_BOT_TOKEN
        masked_export = (
            await self.client.get("/api/v1/backup/export?include_secrets=false")
        ).json()
        raw_str = str(masked_export)
        self.assertNotIn("real_bark_secret_123", raw_str)
        self.assertNotIn("SUPER_SECRET_TG_BOT_TOKEN", raw_str)

        # Re-importing masked backup into same instance preserves real secrets!
        imp_res = await self.client.post(
            "/api/v1/backup/import",
            json={"bundle": masked_export, "mode": "replace"},
        )
        self.assertEqual(imp_res.status_code, 200)
        self.assertEqual(
            self.storage.get_channel("bark_main").config["token"],  # type: ignore[union-attr]
            "real_bark_secret_123",
        )
        self.assertEqual(
            self.storage.get_setting("telegram_approval_bridge")["bot_token"],
            "888888:SUPER_SECRET_TG_BOT_TOKEN",
        )

        # Send a push and test 1-click History Resend even with dedup enabled
        await self.client.put("/api/v1/settings", json={"dedup_window_seconds": 600})
        p1 = (
            await self.client.post(
                "/api/v1/push",
                json={"title": "重要账单", "content": "请查收"},
            )
        ).json()
        msg_id = p1["message_id"]

        resend_res = await self.client.post(f"/api/v1/history/{msg_id}/resend")
        self.assertEqual(resend_res.status_code, 200)
        self.assertFalse(resend_res.json()["suppressed_by_dedup"])
        self.assertTrue(resend_res.json()["overall_success"])

    async def test_web_console_default_light_theme_and_stage6_views(self) -> None:
        html_text = (await self.client.get("/")).text
        self.assertIn('data-theme="light"', html_text)
        self.assertIn('id="view-watchdog"', html_text)
        self.assertIn('id="rules-list-container"', html_text)
        self.assertIn('id="btn-tunnel-start"', html_text)
        self.assertIn('id="btn-export-backup"', html_text)
        self.assertIn('data-mcpclient="codex"', html_text)
        self.assertIn('data-mcpclient="deepseek_harness"', html_text)
        self.assertIn('data-cli-preset="dsh"', html_text)
        self.assertNotIn("push.py", html_text)

    async def test_mcp_config_snippets_include_codex_toml_and_deepseek_harness_yaml(self) -> None:
        res = await self.client.get("/api/v1/mcp/config-snippets")
        self.assertEqual(res.status_code, 200)
        clients = res.json()["clients"]

        self.assertIn("codex", clients)
        self.assertEqual(clients["codex"]["format"], "toml")
        self.assertIn("[mcp_servers.omnipush]", clients["codex"]["stdio_json"])
        self.assertIn("codex mcp add omnipush", clients["codex"]["stdio_json"])
        self.assertIn("/mcp", clients["codex"]["http_json"])

        self.assertIn("deepseek_harness", clients)
        self.assertEqual(clients["deepseek_harness"]["format"], "yaml")
        self.assertIn("@deepseek-ai/dsh-mcp-client", clients["deepseek_harness"]["stdio_json"])
        self.assertIn("transport: streamable-http", clients["deepseek_harness"]["http_json"])


if __name__ == "__main__":
    unittest.main()
