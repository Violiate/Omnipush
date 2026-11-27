from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import httpx

from omnipush.agent.analyzers import load_agent_config, save_agent_config
from omnipush.backup import SECRET_MASK, BackupManager
from omnipush.channels import get_channel_plugin
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelInstance,
    MessageLevel,
    PushMessage,
    RoutingProfile,
)
from omnipush.rules import MessageRule, RuleManager
from omnipush.storage import OmniPushStorage
from omnipush.watchdog import WatchdogItem, WatchdogManager


class TestStage6RulesWatchdogBackup(unittest.IsolatedAsyncioTestCase):
    """Comprehensive Stage 6 tests for Rules, Watchdog, Backup Export/Import, and History Resend."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "stage6_test.db"
        self.storage = OmniPushStorage(self.db_path)
        self.current_time = datetime(2026, 11, 27, 2, 30, 0, tzinfo=timezone.utc)
        self.engine = OmniPushEngine(
            storage=self.storage,
            retry_base_delay=0.001,
            now_fn=lambda: self.current_time,
        )

    def tearDown(self) -> None:
        self.engine.close()
        self._tmpdir.cleanup()

    async def test_drop_rule_blocks_noisy_messages_zero_http_calls(self) -> None:
        ch = self.storage.save_channel(
            ChannelInstance(
                id="ch_hook_1",
                channel_type="custom_webhook",
                name="PrimaryWebhook",
                config={"url": "https://hooks.mock.local/notify"},
                max_retries=0,
            )
        )

        # Save a substring drop rule and a regex drop rule
        drop_rule = self.engine.rule_manager.save_rule(
            MessageRule(
                name="拦截促销垃圾通知",
                keywords=["双十一特惠", r"regex:healthcheck\s+ok"],
                match_field="any",
                action="drop",
            )
        )
        self.assertEqual(len(self.engine.rule_manager.list_rules()), 1)
        self.assertIsNotNone(self.engine.rule_manager.get_rule(drop_rule.id))

        http_calls: List[PushMessage] = []
        events: List[Dict[str, Any]] = []
        self.engine.subscribe(lambda evt: events.append(evt))

        async def fake_do_send(
            self_ch: Any,
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            http_calls.append(msg)
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
            )

        with patch.object(
            type(get_channel_plugin("custom_webhook")), "_do_send", new=fake_do_send
        ):
            # 1. Substring match -> dropped, zero HTTP calls
            r1 = await self.engine.dispatch(
                PushMessage(
                    title="系统推广：双十一特惠活动",
                    content="点击领取优惠券",
                    channels=[ch.id],
                )
            )
            self.assertEqual(r1.suppressed_by_rule, "拦截促销垃圾通知")
            self.assertTrue(r1.overall_success)
            self.assertEqual(len(r1.results), 0)
            self.assertEqual(len(http_calls), 0)

            # 2. Case-insensitive regex match -> dropped, zero HTTP calls
            r2 = await self.engine.dispatch(
                PushMessage(
                    title="Cron Probe",
                    content="Service HEALTHCHECK   OK (2ms)",
                    channels=[ch.id],
                )
            )
            self.assertEqual(r2.suppressed_by_rule, "拦截促销垃圾通知")
            self.assertEqual(len(http_calls), 0)

            # 3. Internal message with bypass_rules=True passes right through
            r3 = await self.engine.dispatch(
                PushMessage(
                    title="内部审计：双十一特惠配置变更",
                    content="系统审批通知",
                    channels=[ch.id],
                    extra={"bypass_rules": True},
                )
            )
            self.assertIsNone(r3.suppressed_by_rule)
            self.assertTrue(r3.overall_success)
            self.assertEqual(len(http_calls), 1)

        self.assertTrue(any(e["event"] == "message.filtered" for e in events))
        self.assertTrue(self.engine.rule_manager.delete_rule(drop_rule.id))
        self.assertEqual(len(self.engine.rule_manager.list_rules()), 0)

    async def test_upgrade_critical_rule_penetrates_nighttime_dnd(self) -> None:
        ch_main = self.storage.save_channel(
            ChannelInstance(
                id="ch_main",
                channel_type="desktop_toast",
                name="MainToast",
                config={"dry_run": True},
                max_retries=0,
            )
        )
        ch_urgent = self.storage.save_channel(
            ChannelInstance(
                id="ch_urgent",
                channel_type="desktop_toast",
                name="UrgentToast",
                config={"dry_run": True},
                max_retries=0,
            )
        )

        # Enable nighttime Do-Not-Disturb (23:00 ~ 08:00); current_time is 02:30 AM!
        self.engine.configure_dnd(enabled=True, start="23:00", end="08:00")

        self.engine.rule_manager.save_rule(
            MessageRule(
                name="致命资源耗尽提权穿透免打扰",
                keywords=["磁盘已满", r"regex:out\s+of\s+memory"],
                match_field="content",
                action="upgrade_critical",
                extra_channels=[ch_urgent.id],
                force_analyze=True,
            )
        )

        # Ordinary INFO message at 02:30 AM is queued by DND
        normal_report = await self.engine.dispatch(
            PushMessage(
                title="普通夜间巡检",
                content="CPU 使用率 22%，运行平稳",
                level=MessageLevel.INFO,
                channels=[ch_main.id],
            )
        )
        self.assertTrue(normal_report.queued_by_dnd)
        self.assertEqual(len(normal_report.results), 0)
        self.assertEqual(self.storage.count_dnd_queue(), 1)

        # INFO message containing "磁盘已满" is upgraded to CRITICAL BEFORE DND check,
        # penetrating nighttime DND immediately and merging extra_channels!
        escalated_report = await self.engine.dispatch(
            PushMessage(
                title="存储节点巡检汇报",
                content="警告：生产节点 /data 分区磁盘已满 (使用率 100%)",
                level=MessageLevel.INFO,
                channels=[ch_main.id],
            )
        )
        self.assertFalse(escalated_report.queued_by_dnd)
        self.assertIsNone(escalated_report.suppressed_by_rule)
        self.assertTrue(escalated_report.overall_success)
        self.assertIn("ch_main", escalated_report.results)
        self.assertIn("ch_urgent", escalated_report.results)
        # DND queue still only has the 1 ordinary message
        self.assertEqual(self.storage.count_dnd_queue(), 1)

        # Verify persisted history reflects CRITICAL level
        saved_hist = self.storage.get_history(escalated_report.message_id)
        assert saved_hist is not None
        self.assertEqual(saved_hist["level"], MessageLevel.CRITICAL.value)

    async def test_watchdog_lifecycle_overdue_dedup_and_recovery(self) -> None:
        self.storage.save_channel(
            ChannelInstance(
                id="ch_ops",
                channel_type="custom_webhook",
                name="OpsAlertHook",
                config={"url": "https://ops.mock.local/watchdog"},
                max_retries=0,
            )
        )
        # Enable nighttime DND (02:30 AM) AND a drop rule matching everything to prove
        # watchdog alerts both penetrate DND (CRITICAL) and bypass user filter rules!
        self.engine.configure_dnd(enabled=True, start="23:00", end="08:00")
        self.engine.rule_manager.save_rule(
            MessageRule(
                name="DropBackupKeyword",
                keywords=["备份"],
                action="drop",
            )
        )

        dispatched_messages: List[PushMessage] = []

        async def fake_do_send(
            self_ch: Any,
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            dispatched_messages.append(msg)
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
            )

        wd_mgr = WatchdogManager(
            storage=self.storage,
            engine=self.engine,
            now_fn=lambda: self.current_time,
        )

        with patch.object(
            type(get_channel_plugin("custom_webhook")), "_do_send", new=fake_do_send
        ):
            # 1. Create watchdog -> waiting_first_ping
            wd = wd_mgr.save_watchdog(
                WatchdogItem(
                    name="每日数据库备份",
                    interval_seconds=60,
                    grace_seconds=30,
                )
            )
            self.assertEqual(wd.status, "waiting_first_ping")
            self.assertTrue(len(wd.slug) >= 4)

            # Before first ping, check_overdue should NOT alert
            self.current_time += timedelta(seconds=300)
            self.assertEqual(await wd_mgr.check_overdue(), [])
            self.assertEqual(len(dispatched_messages), 0)

            # 2. First ping -> healthy
            t0 = self.current_time
            pinged = await wd_mgr.record_ping(wd.slug, note="dump 512MB ok")
            self.assertEqual(pinged.status, "healthy")
            self.assertEqual(pinged.last_ping_note, "dump 512MB ok")
            self.assertEqual(len(dispatched_messages), 0)

            # 3. Advance 80s (<= 60 + 30 = 90s) -> still healthy, no alert
            self.current_time = t0 + timedelta(seconds=80)
            self.assertEqual(await wd_mgr.check_overdue(), [])
            self.assertEqual(len(dispatched_messages), 0)

            # 4. Advance to 125s (> 90s) -> fires CRITICAL alert penetrating DND!
            self.current_time = t0 + timedelta(seconds=125)
            overdue_items = await wd_mgr.check_overdue()
            self.assertEqual(len(overdue_items), 1)
            self.assertEqual(overdue_items[0].status, "overdue")
            self.assertIsNotNone(overdue_items[0].last_alert_at)
            self.assertEqual(len(dispatched_messages), 1)
            alert_msg = dispatched_messages[0]
            self.assertEqual(alert_msg.level, MessageLevel.CRITICAL)
            self.assertEqual(alert_msg.source, "watchdog")
            self.assertIn("每日数据库备份", alert_msg.title)
            self.assertIn("2 分钟 5 秒", alert_msg.content)

            # 5. Next tick at 140s -> must NOT spam duplicate alerts!
            self.current_time = t0 + timedelta(seconds=140)
            self.assertEqual(await wd_mgr.check_overdue(), [])
            self.assertEqual(len(dispatched_messages), 1)

            # 6. Recovery ping -> status returns to healthy & fires SUCCESS recovery notification
            # Note: disable DND or advance past 08:00 so SUCCESS recovery dispatches immediately
            self.current_time = datetime(2026, 11, 27, 8, 30, 0, tzinfo=timezone.utc)
            recovered = await wd_mgr.record_ping(wd.id, note="cron worker restarted")
            self.assertEqual(recovered.status, "healthy")
            self.assertEqual(len(dispatched_messages), 2)
            rec_msg = dispatched_messages[1]
            self.assertEqual(rec_msg.level, MessageLevel.SUCCESS)
            self.assertEqual(rec_msg.title, "已恢复正常：每日数据库备份")
            self.assertIn("cron worker restarted", rec_msg.content)

            # 7. Verify background asyncio loop start/shutdown lifecycle
            task = wd_mgr.start(poll_interval_seconds=0.05)
            self.assertIsNotNone(task)
            await asyncio.sleep(0.08)
            await wd_mgr.shutdown()
            assert task is not None
            self.assertTrue(task.done())

    async def test_backup_export_import_secret_preservation_and_resend(self) -> None:
        # 1. Populate source DB with rich configuration + secrets
        self.storage.save_channel(
            ChannelInstance(
                id="ch_ding_prod",
                channel_type="dingtalk",
                name="ProdDingTalk",
                config={
                    "token": "REAL_DING_TOKEN_123",
                    "secret": "SEC_REAL_HMAC_456",
                    "at_all": True,
                },
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_toast_local",
                channel_type="desktop_toast",
                name="LocalToast",
                config={"dry_run": True},
            )
        )
        self.storage.save_profile(
            RoutingProfile(
                name="prod_routing",
                description="核心生产路由",
                channel_ids=["ch_toast_local"],
                dedup_window_seconds=300,
            )
        )
        self.engine.rule_manager.save_rule(
            MessageRule(
                id="rule_oom",
                name="OOM 紧急提权",
                keywords=["Out of memory"],
                action="upgrade_critical",
            )
        )
        wd_mgr = WatchdogManager(storage=self.storage, engine=self.engine)
        wd_mgr.save_watchdog(
            WatchdogItem(
                id="wd_nightly",
                name="夜间同步任务",
                slug="nightly-sync",
                interval_seconds=3600,
                grace_seconds=300,
            )
        )
        self.storage.set_setting("api_key", "GATEWAY_SUPER_SECRET_KEY")
        self.storage.set_setting("public_base_url", "https://push.corp.example.com")
        self.storage.set_setting("dedup_window_seconds", 120)
        self.engine.configure_dnd(enabled=True, start="23:30", end="07:30")
        save_agent_config(
            self.storage,
            {
                "agent_enabled": True,
                "agent_model": "gpt-4o",
                "agent_api_key": "sk-live-secret-999",
            },
        )

        backup_mgr = BackupManager(
            storage=self.storage,
            engine=self.engine,
            rule_manager=self.engine.rule_manager,
            watchdog_manager=wd_mgr,
        )

        # 2. Verify masked export (include_secrets=False) vs full export (include_secrets=True)
        masked_bundle = backup_mgr.export_backup(include_secrets=False)
        self.assertEqual(masked_bundle["schema_version"], "2.1")
        self.assertFalse(masked_bundle["include_secrets"])
        ding_masked = next(
            c for c in masked_bundle["channels"] if c["id"] == "ch_ding_prod"
        )
        self.assertEqual(ding_masked["config"]["token"], SECRET_MASK)
        self.assertEqual(ding_masked["config"]["secret"], SECRET_MASK)
        self.assertTrue(ding_masked["config"]["at_all"])
        self.assertEqual(masked_bundle["settings"]["api_key"], SECRET_MASK)
        self.assertEqual(masked_bundle["agent_config"]["llm_api_key"], SECRET_MASK)
        self.assertEqual(masked_bundle["agent_config"]["agent_api_key"], SECRET_MASK)

        full_bundle = backup_mgr.export_backup(include_secrets=True)
        self.assertTrue(full_bundle["include_secrets"])
        ding_full = next(
            c for c in full_bundle["channels"] if c["id"] == "ch_ding_prod"
        )
        self.assertEqual(ding_full["config"]["token"], "REAL_DING_TOKEN_123")
        self.assertEqual(ding_full["config"]["secret"], "SEC_REAL_HMAC_456")
        self.assertEqual(full_bundle["settings"]["api_key"], "GATEWAY_SUPER_SECRET_KEY")
        self.assertEqual(full_bundle["agent_config"]["llm_api_key"], "sk-live-secret-999")

        # 3. Import full backup into a brand-new fresh DB
        fresh_db_path = Path(self._tmpdir.name) / "fresh_restored.db"
        with OmniPushStorage(fresh_db_path) as fresh_storage:
            fresh_engine = OmniPushEngine(storage=fresh_storage)
            fresh_wd_mgr = WatchdogManager(storage=fresh_storage, engine=fresh_engine)
            fresh_backup_mgr = BackupManager(
                storage=fresh_storage,
                engine=fresh_engine,
                rule_manager=fresh_engine.rule_manager,
                watchdog_manager=fresh_wd_mgr,
            )
            counts = fresh_backup_mgr.import_backup(full_bundle, mode="replace")
            self.assertEqual(counts["channels"], 2)
            self.assertEqual(counts["profiles"], 1)
            self.assertEqual(counts["rules"], 1)
            self.assertEqual(counts["watchdogs"], 1)
            restored_ding = fresh_storage.get_channel("ch_ding_prod")
            assert restored_ding is not None
            self.assertEqual(restored_ding.config["token"], "REAL_DING_TOKEN_123")
            self.assertEqual(restored_ding.config["secret"], "SEC_REAL_HMAC_456")
            self.assertEqual(
                fresh_storage.get_setting("api_key"), "GATEWAY_SUPER_SECRET_KEY"
            )
            self.assertEqual(
                load_agent_config(fresh_storage).agent_api_key, "sk-live-secret-999"
            )

            # 4. Re-import MASKED backup (modifying non-secret fields) in replace mode ->
            # existing secrets MUST be preserved without being overwritten by "********"!
            masked_modified = dict(masked_bundle)
            masked_modified["settings"] = {
                **masked_bundle["settings"],
                "public_base_url": "https://new-gateway.example.com",
            }
            fresh_backup_mgr.import_backup(masked_modified, mode="replace")

            after_masked_ding = fresh_storage.get_channel("ch_ding_prod")
            assert after_masked_ding is not None
            self.assertEqual(after_masked_ding.config["token"], "REAL_DING_TOKEN_123")
            self.assertEqual(after_masked_ding.config["secret"], "SEC_REAL_HMAC_456")
            self.assertEqual(
                fresh_storage.get_setting("api_key"), "GATEWAY_SUPER_SECRET_KEY"
            )
            self.assertEqual(
                fresh_storage.get_setting("public_base_url"),
                "https://new-gateway.example.com",
            )
            self.assertEqual(
                load_agent_config(fresh_storage).agent_api_key, "sk-live-secret-999"
            )

        # 5. Verify resend_message bypasses active deduplication window!
        self.engine.configure_dnd(enabled=False)
        orig_report = await self.engine.dispatch(
            PushMessage(
                title="订单支付网关告警",
                content="上游回调连续超时 3 次",
                level=MessageLevel.ERROR,
                profile="prod_routing",
                tags=["payment", "prod"],
            )
        )
        self.assertTrue(orig_report.overall_success)
        self.assertFalse(orig_report.suppressed_by_dedup)

        # Normal duplicate dispatch within 300s window is suppressed
        dup_report = await self.engine.dispatch(
            PushMessage(
                title="订单支付网关告警",
                content="上游回调连续超时 3 次",
                level=MessageLevel.ERROR,
                profile="prod_routing",
                tags=["payment", "prod"],
            )
        )
        self.assertTrue(dup_report.suppressed_by_dedup)

        # resend_message MUST bypass dedup and re-deliver cleanly!
        resent_report = await backup_mgr.resend_message(orig_report.message_id)
        self.assertFalse(resent_report.suppressed_by_dedup)
        self.assertTrue(resent_report.overall_success)
        self.assertIn("ch_toast_local", resent_report.results)

        resent_hist = self.storage.get_history(resent_report.message_id)
        assert resent_hist is not None
        self.assertEqual(resent_hist["source"], "resend")
        self.assertEqual(resent_hist["extra"]["resent_from"], orig_report.message_id)

        with self.assertRaises(KeyError):
            await backup_mgr.resend_message("msg_non_existent_id")


if __name__ == "__main__":
    unittest.main()
