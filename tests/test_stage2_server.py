from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from omnipush import (
    ChannelDeliveryResult,
    ChannelInstance,
    MessageLevel,
    OmniPushEngine,
    OmniPushStorage,
    PushMessage,
)
from omnipush.channels.domestic import DingTalkChannel
from omnipush.channels.system_custom import CustomWebhookChannel
from omnipush.server import ApprovalManager, SECRET_MASK, create_app


class _GatewayTestBase(unittest.IsolatedAsyncioTestCase):
    """Shared async test harness creating an isolated SQLite DB, FastAPI app, and mock channels."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "test_stage2.db"
        self.storage = OmniPushStorage(self.db_path)
        self._current_now: Optional[datetime] = None
        self.engine = OmniPushEngine(
            storage=self.storage,
            retry_base_delay=0.0,
            now_fn=lambda: (
                self._current_now
                if self._current_now is not None
                else datetime.now().astimezone()
            ),
        )
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )
        self.app = create_app(
            engine=self.engine,
            storage=self.storage,
            approval_manager=self.approval_manager,
        )

        self.delivered_calls: List[Tuple[str, PushMessage, Dict[str, Any]]] = []

        async def _fake_dingtalk_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.delivered_calls.append((channel_id, msg, dict(config)))
            if config.get("token") == "FAIL_TOKEN":
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type="dingtalk",
                    success=False,
                    status_code=400,
                    error="Simulated DingTalk token error",
                )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="dingtalk",
                success=True,
                status_code=200,
                raw_response={"errcode": 0, "errmsg": "ok"},
            )

        async def _fake_webhook_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.delivered_calls.append((channel_id, msg, dict(config)))
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                raw_response={"ok": True},
            )

        self._p_dingtalk = patch.object(
            DingTalkChannel, "_do_send", side_effect=_fake_dingtalk_send
        )
        self._p_webhook = patch.object(
            CustomWebhookChannel, "_do_send", side_effect=_fake_webhook_send
        )
        self._p_dingtalk.start()
        self._p_webhook.start()

        self.local_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://testserver",
        )
        self.remote_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.10", 50000)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.local_client.aclose()
        await self.remote_client.aclose()
        self._p_dingtalk.stop()
        self._p_webhook.stop()
        self.app.state.sse_hub.shutdown()
        self.approval_manager.shutdown()
        self.storage.close()
        self._tmp_dir.cleanup()

    def _seed_default_channel(self, channel_id: str = "ch_ops_dt") -> ChannelInstance:
        ch = ChannelInstance(
            id=channel_id,
            channel_type="dingtalk",
            name="运维钉钉群",
            enabled=True,
            config={"token": "dt_live_token_123", "secret": "SEC_live_abc"},
        )
        return self.storage.save_channel(ch)


class TestStage2DualModeAuth(_GatewayTestBase):
    """1. Local loopback passwordless access vs remote IP forced API Key auth."""

    async def test_local_bypass_and_remote_api_key_enforcement(self) -> None:
        # 1) Health endpoint is always accessible without auth even from public IP
        self.storage.set_setting("api_key", "omni_super_secret_key")
        self.storage.set_setting("allow_local_no_auth", False)

        health_resp = await self.remote_client.get("/api/v1/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.json()["status"], "ok")
        self.assertTrue(health_resp.json()["version"])

        # 2) With allow_local_no_auth=True, 127.0.0.1 bypasses API Key while 203.0.113.10 is blocked
        self.storage.set_setting("allow_local_no_auth", True)

        local_ok = await self.local_client.get("/api/v1/stats")
        self.assertEqual(local_ok.status_code, 200)

        remote_no_key = await self.remote_client.get("/api/v1/stats")
        self.assertEqual(remote_no_key.status_code, 401)

        # Wrong keys across all 3 channels must return 401
        for bad_req in (
            self.remote_client.get(
                "/api/v1/stats", headers={"Authorization": "Bearer wrong_key"}
            ),
            self.remote_client.get(
                "/api/v1/stats", headers={"X-API-Key": "wrong_key"}
            ),
            self.remote_client.get("/api/v1/stats?api_key=wrong_key"),
        ):
            resp = await bad_req
            self.assertEqual(resp.status_code, 401)

        # Valid keys via Authorization Bearer, X-API-Key, and ?api_key=... all succeed
        resp_bearer = await self.remote_client.get(
            "/api/v1/stats",
            headers={"Authorization": "Bearer omni_super_secret_key"},
        )
        self.assertEqual(resp_bearer.status_code, 200)

        resp_header = await self.remote_client.get(
            "/api/v1/stats",
            headers={"X-API-Key": "omni_super_secret_key"},
        )
        self.assertEqual(resp_header.status_code, 200)

        resp_query = await self.remote_client.get(
            "/api/v1/stats?api_key=omni_super_secret_key"
        )
        self.assertEqual(resp_query.status_code, 200)

        # 3) When allow_local_no_auth=False, even 127.0.0.1 must present API Key
        self.storage.set_setting("allow_local_no_auth", False)
        local_blocked = await self.local_client.get("/api/v1/stats")
        self.assertEqual(local_blocked.status_code, 401)

        local_with_key = await self.local_client.get(
            "/api/v1/stats", headers={"X-API-Key": "omni_super_secret_key"}
        )
        self.assertEqual(local_with_key.status_code, 200)

    async def test_env_api_key_fallback_and_db_priority(self) -> None:
        # No DB api_key + OMNIPUSH_API_KEY env var -> env var is enforced on remote IP
        with patch.dict(os.environ, {"OMNIPUSH_API_KEY": "env_fallback_key_888"}):
            r_unauth = await self.remote_client.get("/api/v1/channel-specs")
            self.assertEqual(r_unauth.status_code, 401)

            r_env_ok = await self.remote_client.get(
                "/api/v1/channel-specs",
                headers={"X-API-Key": "env_fallback_key_888"},
            )
            self.assertEqual(r_env_ok.status_code, 200)
            self.assertEqual(len(r_env_ok.json()), 22)

            # Once DB api_key is set (non-empty), it overrides OMNIPUSH_API_KEY
            self.storage.set_setting("api_key", "db_override_key_999")
            r_old_env = await self.remote_client.get(
                "/api/v1/channel-specs",
                headers={"X-API-Key": "env_fallback_key_888"},
            )
            self.assertEqual(r_old_env.status_code, 401)

            r_new_db = await self.remote_client.get(
                "/api/v1/channel-specs",
                headers={"Authorization": "Bearer db_override_key_999"},
            )
            self.assertEqual(r_new_db.status_code, 200)


class TestStage2CrudMaskingAndDnd(_GatewayTestBase):
    """2. Channel CRUD, password masking & preservation, test-draft, profiles, settings, DND flush."""

    async def test_channel_crud_secret_masking_and_draft_test(self) -> None:
        # Create DingTalk channel (token & secret are password-typed fields)
        create_resp = await self.local_client.post(
            "/api/v1/channels",
            json={
                "id": "ch_dt_main",
                "channel_type": "dingding",  # alias -> normalized to dingtalk
                "name": "主告警群",
                "enabled": True,
                "config": {
                    "token": "real_dt_token_777",
                    "secret": "SEC_real_hmac_secret",
                    "msg_type": "markdown",
                },
            },
        )
        self.assertEqual(create_resp.status_code, 200)
        created = create_resp.json()
        self.assertEqual(created["channel_type"], "dingtalk")
        self.assertEqual(created["config"]["token"], SECRET_MASK)
        self.assertEqual(created["config"]["secret"], SECRET_MASK)
        self.assertEqual(created["config"]["msg_type"], "markdown")

        # GET /api/v1/channels masks secrets by default, reveals when ?reveal_secrets=true
        list_masked = await self.local_client.get("/api/v1/channels")
        self.assertEqual(list_masked.status_code, 200)
        self.assertEqual(list_masked.json()[0]["config"]["secret"], SECRET_MASK)

        list_revealed = await self.local_client.get(
            "/api/v1/channels?reveal_secrets=true"
        )
        self.assertEqual(list_revealed.status_code, 200)
        self.assertEqual(
            list_revealed.json()[0]["config"]["secret"], "SEC_real_hmac_secret"
        )

        # PUT /api/v1/channels/{id} submitting "********" MUST NOT overwrite real secrets in DB
        update_resp = await self.local_client.put(
            "/api/v1/channels/ch_dt_main",
            json={
                "name": "主告警群(已改名)",
                "config": {
                    "token": SECRET_MASK,
                    "secret": SECRET_MASK,
                    "msg_type": "actionCard",
                },
            },
        )
        self.assertEqual(update_resp.status_code, 200)
        self.assertEqual(update_resp.json()["name"], "主告警群(已改名)")
        self.assertEqual(update_resp.json()["config"]["token"], SECRET_MASK)

        db_ch = self.storage.get_channel("ch_dt_main")
        assert db_ch is not None
        self.assertEqual(db_ch.config["token"], "real_dt_token_777")
        self.assertEqual(db_ch.config["secret"], "SEC_real_hmac_secret")
        self.assertEqual(db_ch.config["msg_type"], "actionCard")

        # POST /api/v1/channels/{id}/test uses real unmasked credentials from DB
        test_saved = await self.local_client.post("/api/v1/channels/ch_dt_main/test")
        self.assertEqual(test_saved.status_code, 200)
        self.assertTrue(test_saved.json()["success"])
        _, _, used_cfg = self.delivered_calls[-1]
        self.assertEqual(used_cfg["token"], "real_dt_token_777")
        self.assertEqual(used_cfg["secret"], "SEC_real_hmac_secret")

        # POST /api/v1/channels/test-draft tests unsaved config without persisting to SQLite
        draft_ok = await self.local_client.post(
            "/api/v1/channels/test-draft",
            json={
                "channel_type": "custom_webhook",
                "config": {"url": "https://example.org/hook"},
                "title": "草稿测试标题",
                "content": "草稿测试正文",
            },
        )
        self.assertEqual(draft_ok.status_code, 200)
        self.assertTrue(draft_ok.json()["success"])
        self.assertEqual(len(self.storage.list_channels()), 1)

        draft_fail = await self.local_client.post(
            "/api/v1/channels/test-draft",
            json={
                "channel_type": "dingtalk",
                "config": {"token": "FAIL_TOKEN"},
            },
        )
        self.assertEqual(draft_fail.status_code, 200)
        self.assertFalse(draft_fail.json()["success"])

        # DELETE channel
        del_resp = await self.local_client.delete("/api/v1/channels/ch_dt_main")
        self.assertEqual(del_resp.status_code, 200)
        self.assertTrue(del_resp.json()["deleted"])
        del_again = await self.local_client.delete("/api/v1/channels/ch_dt_main")
        self.assertEqual(del_again.status_code, 404)

    async def test_profiles_settings_masking_and_dnd_flush(self) -> None:
        self._seed_default_channel("ch_dt_1")

        # Routing Profile CRUD
        p_create = await self.local_client.post(
            "/api/v1/profiles",
            json={
                "name": "night_ops",
                "description": "夜间值班路由组",
                "channel_ids": ["ch_dt_1"],
                "dedup_window_seconds": 60,
                "respect_dnd": True,
            },
        )
        self.assertEqual(p_create.status_code, 200)
        self.assertEqual(p_create.json()["name"], "night_ops")

        p_update = await self.local_client.put(
            "/api/v1/profiles/night_ops",
            json={"description": "夜间值班路由组 v2", "dedup_window_seconds": 120},
        )
        self.assertEqual(p_update.status_code, 200)
        self.assertEqual(p_update.json()["dedup_window_seconds"], 120)

        p_list = await self.local_client.get("/api/v1/profiles")
        self.assertEqual(len(p_list.json()), 1)

        # Settings masking & masked preservation
        put_set = await self.local_client.put(
            "/api/v1/settings",
            json={
                "api_key": "gw_key_alpha",
                "agent_api_key": "sk-llm-secret-beta",
                "dnd_enabled": True,
                "dnd_start": "23:00",
                "dnd_end": "08:00",
            },
        )
        self.assertEqual(put_set.status_code, 200)
        self.assertEqual(put_set.json()["api_key"], SECRET_MASK)
        self.assertEqual(put_set.json()["agent_api_key"], SECRET_MASK)

        # Updating other settings while passing "********" preserves real keys
        put_set2 = await self.local_client.put(
            "/api/v1/settings",
            json={
                "api_key": SECRET_MASK,
                "agent_api_key": SECRET_MASK,
                "dnd_start": "22:30",
            },
        )
        self.assertEqual(put_set2.status_code, 200)
        self.assertEqual(self.storage.get_setting("api_key"), "gw_key_alpha")
        self.assertEqual(
            self.storage.get_setting("agent_api_key"), "sk-llm-secret-beta"
        )
        self.assertEqual(self.storage.get_setting("dnd_start"), "22:30")

        # Simulate 02:15 AM inside DND window -> buffer 2 notifications, then flush
        self._current_now = datetime(2026, 11, 26, 2, 15, tzinfo=timezone.utc)
        for i in range(1, 3):
            r = await self.local_client.post(
                "/api/v1/push",
                json={
                    "title": f"夜间备份完成 #{i}",
                    "message": f"分片 #{i} 已上传对象存储",
                    "profile": "night_ops",
                },
            )
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["queued_by_dnd"])

        stats_before = (await self.local_client.get("/api/v1/stats")).json()
        self.assertEqual(stats_before["dnd_queued_count"], 2)
        self.assertEqual(len(self.delivered_calls), 0)

        flush_resp = await self.local_client.post("/api/v1/dnd/flush")
        self.assertEqual(flush_resp.status_code, 200)
        flush_data = flush_resp.json()
        self.assertTrue(flush_data["flushed"])
        self.assertTrue(flush_data["overall_success"])
        self.assertEqual(len(self.delivered_calls), 1)
        self.assertIn("夜间备份完成 #1", self.delivered_calls[0][1].content)
        self.assertIn("夜间备份完成 #2", self.delivered_calls[0][1].content)

        stats_after = (await self.local_client.get("/api/v1/stats")).json()
        self.assertEqual(stats_after["dnd_queued_count"], 0)

        # Delete profile
        p_del = await self.local_client.delete("/api/v1/profiles/night_ops")
        self.assertEqual(p_del.status_code, 200)
        self.assertEqual(
            (await self.local_client.delete("/api/v1/profiles/night_ops")).status_code,
            404,
        )


class TestStage2PushBarkAndStats(_GatewayTestBase):
    """3. Standard POST /api/v1/push, Bark-style Chinese GET URL push, history, agent-logs, and /api/v1/stats."""

    async def test_rest_push_bark_chinese_url_history_and_stats(self) -> None:
        self._seed_default_channel("ch_bark_target")

        # 1) Standard POST /api/v1/push using `message` alias
        r1 = await self.local_client.post(
            "/api/v1/push",
            json={
                "title": "训练任务完成",
                "message": "Epoch 50 loss=0.0124",
                "level": "success",
                "tags": ["ml", "gpu"],
            },
        )
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r1.json()["overall_success"])
        msg1_id = r1.json()["message_id"]

        # 2) Bark-style single-segment GET /push/{message}
        encoded_msg = urllib.parse.quote("磁盘空间剩余不足 10%", safe="")
        r2 = await self.local_client.get(f"/push/{encoded_msg}?level=warning")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["title"], "OmniPush 通知")
        self.assertEqual(self.delivered_calls[-1][1].content, "磁盘空间剩余不足 10%")
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.WARNING)

        # 3) Bark-style two-segment GET /push/{title}/{message} with Chinese + query params
        enc_title = urllib.parse.quote("生产集群告警", safe="")
        enc_body = urllib.parse.quote("核心网关响应超时 > 5000ms", safe="")
        r3 = await self.local_client.get(
            f"/push/{enc_title}/{enc_body}?level=error&channels=ch_bark_target&url=https://status.example.com"
        )
        self.assertEqual(r3.status_code, 200)
        self.assertTrue(r3.json()["overall_success"])
        last_msg = self.delivered_calls[-1][1]
        self.assertEqual(last_msg.title, "生产集群告警")
        self.assertEqual(last_msg.content, "核心网关响应超时 > 5000ms")
        self.assertEqual(last_msg.level, MessageLevel.ERROR)
        self.assertEqual(last_msg.url, "https://status.example.com")

        # 4) History listing, search, and detail lookup
        hist_resp = await self.local_client.get("/api/v1/history?search=核心网关")
        self.assertEqual(hist_resp.status_code, 200)
        self.assertEqual(hist_resp.json()["total"], 1)
        self.assertEqual(hist_resp.json()["items"][0]["title"], "生产集群告警")

        detail_resp = await self.local_client.get(f"/api/v1/history/{msg1_id}")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.json()["source"], "rest_api")

        # 5) Agent logs endpoint
        self.storage.add_agent_log(
            event_type="triage",
            summary="AI 根因诊断完成",
            message_id=msg1_id,
            detail={"confidence": 0.96},
        )
        logs_resp = await self.local_client.get(
            f"/api/v1/agent-logs?message_id={msg1_id}"
        )
        self.assertEqual(logs_resp.status_code, 200)
        self.assertEqual(len(logs_resp.json()), 1)
        self.assertEqual(logs_resp.json()[0]["summary"], "AI 根因诊断完成")

        # 6) Stats verification
        stats = (await self.local_client.get("/api/v1/stats")).json()
        self.assertEqual(stats["total_pushes"], 3)
        self.assertEqual(stats["success_pushes"], 3)
        self.assertEqual(stats["success_rate"], 100.0)
        self.assertEqual(stats["by_level"]["success"], 1)
        self.assertEqual(stats["by_level"]["warning"], 1)
        self.assertEqual(stats["by_level"]["error"], 1)
        self.assertEqual(stats["channels_total"], 1)
        self.assertEqual(stats["channels_enabled"], 1)


class TestStage2InboundWebhooks(_GatewayTestBase):
    """4. Verify all 5 third-party inbound webhook universal adapters."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self._seed_default_channel("ch_wh")

    async def test_github_ping_push_and_workflow_failure(self) -> None:
        # GitHub ping -> SUCCESS
        r_ping = await self.local_client.post(
            "/api/v1/webhooks/github",
            headers={"X-GitHub-Event": "ping"},
            json={
                "zen": "Design for failure.",
                "hook_id": 42,
                "repository": {
                    "full_name": "acme/omnipush",
                    "html_url": "https://github.com/acme/omnipush",
                },
            },
        )
        self.assertEqual(r_ping.status_code, 200)
        msg_ping = self.delivered_calls[-1][1]
        self.assertEqual(msg_ping.title, "[GitHub] Webhook 连通成功")
        self.assertEqual(msg_ping.level, MessageLevel.SUCCESS)
        self.assertEqual(msg_ping.source, "webhook:github")

        # GitHub push -> INFO + first 3 commits + compare URL
        r_push = await self.local_client.post(
            "/api/v1/webhooks/github",
            headers={"X-GitHub-Event": "push"},
            json={
                "ref": "refs/heads/main",
                "compare": "https://github.com/acme/omnipush/compare/a1...b4",
                "pusher": {"name": "linus"},
                "repository": {"full_name": "acme/omnipush"},
                "commits": [
                    {"id": "1111111abcdef", "message": "feat: add engine", "author": {"name": "linus"}},
                    {"id": "2222222abcdef", "message": "feat: add server", "author": {"name": "linus"}},
                    {"id": "3333333abcdef", "message": "test: add suite", "author": {"name": "linus"}},
                    {"id": "4444444abcdef", "message": "docs: update readme", "author": {"name": "linus"}},
                ],
            },
        )
        self.assertEqual(r_push.status_code, 200)
        msg_push = self.delivered_calls[-1][1]
        self.assertEqual(msg_push.level, MessageLevel.INFO)
        self.assertIn("acme/omnipush:main", msg_push.title)
        self.assertIn("1111111", msg_push.content)
        self.assertIn("3333333", msg_push.content)
        self.assertEqual(msg_push.url, "https://github.com/acme/omnipush/compare/a1...b4")

        # GitHub workflow_run failure -> ERROR
        r_wf = await self.local_client.post(
            "/api/v1/webhooks/github",
            headers={"X-GitHub-Event": "workflow_run"},
            json={
                "repository": {"full_name": "acme/omnipush"},
                "workflow_run": {
                    "name": "CIRelease",
                    "conclusion": "failure",
                    "head_branch": "main",
                    "html_url": "https://github.com/acme/omnipush/actions/runs/999",
                    "actor": {"login": "octocat"},
                },
            },
        )
        self.assertEqual(r_wf.status_code, 200)
        msg_wf = self.delivered_calls[-1][1]
        self.assertEqual(msg_wf.level, MessageLevel.ERROR)
        self.assertIn("CIRelease", msg_wf.title)
        self.assertEqual(msg_wf.url, "https://github.com/acme/omnipush/actions/runs/999")

    async def test_gitlab_pipeline_and_merge_request(self) -> None:
        r_pipe = await self.local_client.post(
            "/api/v1/webhooks/gitlab",
            json={
                "object_kind": "pipeline",
                "project": {
                    "path_with_namespace": "infra/core-api",
                    "web_url": "https://gitlab.example.com/infra/core-api",
                },
                "object_attributes": {
                    "id": 808,
                    "ref": "release/v2",
                    "status": "failed",
                    "duration": 94,
                },
                "builds": [{"name": "unit-tests", "status": "failed"}],
            },
        )
        self.assertEqual(r_pipe.status_code, 200)
        msg_pipe = self.delivered_calls[-1][1]
        self.assertEqual(msg_pipe.level, MessageLevel.ERROR)
        self.assertEqual(msg_pipe.source, "webhook:gitlab")
        self.assertIn("unit-tests", msg_pipe.content)

    async def test_grafana_and_alertmanager_firing_critical_and_resolved(self) -> None:
        # Firing with severity=critical -> CRITICAL
        r_crit = await self.local_client.post(
            "/api/v1/webhooks/grafana",
            json={
                "status": "firing",
                "alerts": [
                    {
                        "status": "firing",
                        "labels": {
                            "alertname": "NodeOOMImminent",
                            "severity": "critical",
                            "instance": "db-prod-01:9100",
                        },
                        "annotations": {
                            "summary": "主机可用内存低于 2%",
                            "description": "db-prod-01 即将触发 OOM Killer",
                        },
                    }
                ],
                "externalURL": "https://grafana.example.com/alerting",
            },
        )
        self.assertEqual(r_crit.status_code, 200)
        msg_crit = self.delivered_calls[-1][1]
        self.assertEqual(msg_crit.level, MessageLevel.CRITICAL)
        self.assertIn("NodeOOMImminent", msg_crit.title)
        self.assertIn("db-prod-01:9100", msg_crit.content)

        # Firing with severity=warning -> ERROR
        r_err = await self.local_client.post(
            "/api/v1/webhooks/alertmanager",
            json={
                "status": "firing",
                "alerts": [
                    {
                        "status": "firing",
                        "labels": {
                            "alertname": "HighLatency",
                            "severity": "warning",
                            "instance": "gw-02",
                        },
                        "annotations": {"summary": "P99 延迟升高"},
                    }
                ],
            },
        )
        self.assertEqual(r_err.status_code, 200)
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.ERROR)

        # Resolved -> SUCCESS
        r_res = await self.local_client.post(
            "/api/v1/webhooks/grafana",
            json={
                "status": "resolved",
                "alerts": [
                    {
                        "status": "resolved",
                        "labels": {
                            "alertname": "NodeOOMImminent",
                            "severity": "critical",
                            "instance": "db-prod-01:9100",
                        },
                        "annotations": {"summary": "内存水位已恢复正常"},
                    }
                ],
            },
        )
        self.assertEqual(r_res.status_code, 200)
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.SUCCESS)

    async def test_uptime_kuma_and_qinglong_generic_webhooks(self) -> None:
        # Uptime Kuma DOWN (status=0) -> CRITICAL
        r_down = await self.local_client.post(
            "/api/v1/webhooks/uptime_kuma",
            json={
                "heartbeat": {"status": 0, "ping": None, "time": "2026-11-26 09:00:00"},
                "monitor": {"name": "支付网关 HTTPS", "url": "https://pay.example.com"},
                "msg": "connect ECONNREFUSED 10.0.0.8:443",
            },
        )
        self.assertEqual(r_down.status_code, 200)
        msg_down = self.delivered_calls[-1][1]
        self.assertEqual(msg_down.level, MessageLevel.CRITICAL)
        self.assertEqual(msg_down.url, "https://pay.example.com")
        self.assertIn("connect ECONNREFUSED", msg_down.content)

        # Uptime Kuma UP (status=1) -> SUCCESS
        r_up = await self.local_client.post(
            "/api/v1/webhooks/uptime_kuma",
            json={
                "heartbeat": {"status": 1, "ping": 18},
                "monitor": {"name": "支付网关 HTTPS", "url": "https://pay.example.com"},
                "msg": "200 - OK",
            },
        )
        self.assertEqual(r_up.status_code, 200)
        self.assertEqual(self.delivered_calls[-1][1].level, MessageLevel.SUCCESS)

        # QingLong / Generic payload
        r_ql = await self.local_client.post(
            "/api/v1/webhooks/qinglong",
            json={
                "title": "每日云盘自动备份",
                "desp": "任务执行完毕，耗时 12.4 秒，零错误。",
            },
        )
        self.assertEqual(r_ql.status_code, 200)
        msg_ql = self.delivered_calls[-1][1]
        self.assertEqual(msg_ql.source, "webhook:qinglong")
        self.assertEqual(msg_ql.title, "每日云盘自动备份")
        self.assertIn("耗时 12.4 秒", msg_ql.content)


class TestStage2RemoteHumanApproval(_GatewayTestBase):
    """5. End-to-end human-in-the-loop approval closed loop, mobile HTML, wakeup, and 409 anti-replay."""

    async def test_wait_true_async_wakeup_mobile_token_auth_and_anti_replay(self) -> None:
        self._seed_default_channel("ch_apr")
        # Enable strict gateway auth even on local client to prove mobile /approve/{token} needs NO API Key
        self.storage.set_setting("api_key", "strict_admin_key_2026")
        self.storage.set_setting("allow_local_no_auth", False)
        self.storage.set_setting("public_base_url", "https://push.mycorp.example")

        admin_headers = {"Authorization": "Bearer strict_admin_key_2026"}

        # 1) Launch `wait=True` approval request in background coroutine
        wait_task = asyncio.create_task(
            self.local_client.post(
                "/api/v1/approvals",
                headers=admin_headers,
                json={
                    "title": "生产数据库迁移 v2.4",
                    "description": "即将执行 **`ALTER TABLE orders`**，预计锁表 `< 50ms`。",
                    "options": ["approve", "reject"],
                    "requester": "ci-deploy-agent",
                    "expires_in_seconds": 600,
                    "wait": True,
                    "wait_timeout": 10.0,
                },
            )
        )

        # Wait briefly so push notification is dispatched and coroutine suspends on asyncio.Event
        for _ in range(30):
            if len(self.delivered_calls) >= 1:
                break
            await asyncio.sleep(0.01)

        self.assertFalse(wait_task.done(), "wait=True coroutine must remain suspended while pending")
        self.assertEqual(len(self.delivered_calls), 1)
        apr_push = self.delivered_calls[0][1]
        self.assertEqual(apr_push.level, MessageLevel.WARNING)
        self.assertIn("【待审批】生产数据库迁移 v2.4", apr_push.title)
        assert apr_push.url is not None
        self.assertTrue(apr_push.url.startswith("https://push.mycorp.example/approve/"))
        token = apr_push.url.rsplit("/", 1)[-1]

        # Other concurrent requests are NOT blocked while wait_task is suspended!
        stats_mid = await self.local_client.get("/api/v1/stats", headers=admin_headers)
        self.assertEqual(stats_mid.status_code, 200)
        self.assertEqual(stats_mid.json()["pending_approvals_count"], 1)

        # 2) Mobile user opens GET /approve/{token} from public IP WITHOUT any API Key
        page_resp = await self.remote_client.get(f"/approve/{token}")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("text/html", page_resp.headers["content-type"])
        html_body = page_resp.text
        self.assertIn("生产数据库迁移 v2.4", html_body)
        self.assertIn("ci-deploy-agent", html_body)
        self.assertIn("ALTER TABLE orders", html_body)
        self.assertIn('data-decision="approve"', html_body)
        self.assertIn('data-decision="reject"', html_body)

        # 3) Mobile user submits decision WITHOUT API Key -> wakes suspended coroutine in milliseconds!
        t0 = time.perf_counter()
        decide_resp = await self.remote_client.post(
            f"/approve/{token}/decide",
            json={"decision": "approve", "comment": "备份已就绪，同意上线"},
        )
        self.assertEqual(decide_resp.status_code, 200)
        self.assertEqual(decide_resp.json()["status"], "approved")

        wait_resp = await asyncio.wait_for(wait_task, timeout=1.0)
        wakeup_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(wakeup_ms, 500.0)
        self.assertEqual(wait_resp.status_code, 200)
        final_data = wait_resp.json()
        self.assertEqual(final_data["status"], "approved")
        self.assertEqual(final_data["decision"], "approve")
        self.assertEqual(final_data["comment"], "备份已就绪，同意上线")

        # 4) Visiting GET /approve/{token} again renders read-only result badge (no form)
        readonly_page = await self.remote_client.get(f"/approve/{token}")
        self.assertEqual(readonly_page.status_code, 200)
        self.assertIn("已批准通过", readonly_page.text)
        self.assertNotIn('id="approval-form"', readonly_page.text)

        # 5) Duplicate submission returns 409 Conflict (replay attack prevented!)
        replay_resp = await self.remote_client.post(
            f"/approve/{token}/decide",
            json={"decision": "reject", "comment": "试图篡改"},
        )
        self.assertEqual(replay_resp.status_code, 409)

    async def test_reject_mapping_form_post_and_lazy_expiration(self) -> None:
        self._seed_default_channel("ch_apr2")

        # Test Chinese "拒绝" via form-urlencoded submission -> status="rejected"
        r_create = await self.local_client.post(
            "/api/v1/approvals",
            json={
                "title": "清空生产缓存",
                "options": ["批准", "拒绝"],
                "wait": False,
            },
        )
        self.assertEqual(r_create.status_code, 200)
        tok = r_create.json()["token"]

        r_form = await self.remote_client.post(
            f"/approve/{tok}/decide",
            data={"decision": "拒绝", "comment": "高峰期禁止清空"},
        )
        self.assertEqual(r_form.status_code, 200)
        self.assertEqual(r_form.json()["status"], "rejected")
        self.assertEqual(r_form.json()["comment"], "高峰期禁止清空")

        # Test lazy expiration when expires_at is in the past
        r_exp = await self.local_client.post(
            "/api/v1/approvals",
            json={"title": "短期审批单", "expires_in_seconds": 5, "wait": False},
        )
        apr_id = r_exp.json()["id"]
        exp_tok = r_exp.json()["token"]
        past_iso = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
        with self.storage._lock:
            self.storage._require_conn().execute(
                "UPDATE approvals SET expires_at = ? WHERE id = ?",
                (past_iso, apr_id),
            )
            self.storage._require_conn().commit()

        detail = await self.local_client.get(f"/api/v1/approvals/{apr_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["status"], "expired")

        late_decide = await self.remote_client.post(
            f"/approve/{exp_tok}/decide",
            json={"decision": "approve"},
        )
        self.assertEqual(late_decide.status_code, 409)


class TestStage2SSEAndLifespan(_GatewayTestBase):
    """6. Verify SSE real-time event streaming, keepalive heartbeats, queue cleanup, and ASGI lifespan."""

    async def test_sse_stream_broadcast_keepalive_and_cleanup(self) -> None:
        self._seed_default_channel("ch_sse")

        # Observe ASGI body chunks so we deterministically wait until at least one
        # `: keepalive` comment is emitted before triggering events (avoids CI timing races).
        keepalive_seen = asyncio.Event()

        async def _observing_app(scope: Any, receive: Any, send: Any) -> None:
            async def _spy_send(message: Any) -> None:
                if (
                    message.get("type") == "http.response.body"
                    and b": keepalive" in message.get("body", b"")
                ):
                    keepalive_seen.set()
                await send(message)

            await self.app(scope, receive, _spy_send)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=_observing_app, client=("127.0.0.1", 54321)
            ),
            base_url="http://testserver",
        ) as sse_client:
            # Subscribe to 3 real events with a fast 0.04s keepalive heartbeat
            sse_task = asyncio.create_task(
                sse_client.get(
                    "/api/v1/events?max_events=3&heartbeat_seconds=0.04"
                )
            )
            try:
                await asyncio.wait_for(keepalive_seen.wait(), timeout=2.0)
                self.assertEqual(self.app.state.sse_hub.active_connections, 1)

                # Trigger 1) approval.created + 2) message.dispatched (from approval notification)
                apr_resp = await self.local_client.post(
                    "/api/v1/approvals",
                    json={"title": "SSE 实时联动测试", "wait": False},
                )
                self.assertEqual(apr_resp.status_code, 200)
                token = apr_resp.json()["token"]

                # Trigger 3) approval.decided
                dec_resp = await self.remote_client.post(
                    f"/approve/{token}/decide",
                    json={"decision": "approve", "comment": "SSE OK"},
                )
                self.assertEqual(dec_resp.status_code, 200)

                sse_resp = await asyncio.wait_for(sse_task, timeout=2.0)
            finally:
                if not sse_task.done():
                    sse_task.cancel()
                    try:
                        await sse_task
                    except asyncio.CancelledError:
                        pass

        self.assertEqual(sse_resp.status_code, 200)
        self.assertIn("text/event-stream", sse_resp.headers["content-type"])

        raw_stream = sse_resp.text
        self.assertIn(": connected", raw_stream)
        self.assertIn(": keepalive", raw_stream)
        self.assertIn("event: approval.created", raw_stream)
        self.assertIn("event: message.dispatched", raw_stream)
        self.assertIn("event: approval.decided", raw_stream)

        # Parse JSON `data:` lines to ensure Pydantic models were cleanly serialized
        parsed_events: List[Dict[str, Any]] = []
        for line in raw_stream.splitlines():
            if line.startswith("data: "):
                parsed_events.append(json.loads(line[6:]))

        self.assertEqual(len(parsed_events), 3)
        event_names = [e["event"] for e in parsed_events]
        self.assertEqual(
            event_names,
            ["approval.created", "message.dispatched", "approval.decided"],
        )
        self.assertEqual(parsed_events[2]["approval"]["status"], "approved")

        # Queue must be automatically cleaned up upon stream completion (zero memory leak)
        self.assertEqual(self.app.state.sse_hub.active_connections, 0)

    def test_fastapi_lifespan_context_manager_clean_startup_shutdown(self) -> None:
        app_mem = create_app(":memory:")
        with TestClient(app_mem) as tc:
            resp = tc.get("/api/v1/health")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["status"], "ok")


if __name__ == "__main__":
    unittest.main()
