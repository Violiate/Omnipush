from __future__ import annotations

import asyncio
import copy
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx

from omnipush.__main__ import build_parser, main as cli_main
from omnipush.agent.analyzers import (
    extract_recommended_runbook,
    load_agent_config,
    save_agent_config,
)
from omnipush.backup import BackupManager, SECRET_MASK
from omnipush.channels import get_channel_plugin
from omnipush.engine import OmniPushEngine
from omnipush.mcp.guard_proxy import (
    MCPGuardProxy,
    evaluate_guard_rules,
    run_stdio_mcp_proxy,
)
from omnipush.media import MediaManager
from omnipush.models import (
    AppToken,
    ChannelDeliveryResult,
    ChannelInstance,
    MCPGuardRule,
    MCPUpstreamConfig,
    MessageLevel,
    PushMessage,
    RoutingProfile,
    RunbookItem,
    TopicItem,
    TopicSubscriber,
    WatcherItem,
)
from omnipush.rules import MessageRule, RuleManager
from omnipush.runbooks import RunbookExecutor
from omnipush.server.app import create_app
from omnipush.server.approvals import ApprovalManager
from omnipush.storage import OmniPushStorage
from omnipush.watchdog import WatchdogItem, WatchdogManager

PROJECT_ROOT = Path(__file__).resolve().parents[1]


async def _shutdown_app_managers(app: Any) -> None:
    """Cleanly shut down all background managers attached to a FastAPI app instance."""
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


def _make_webhook_capture_patch() -> Tuple[List[PushMessage], Any]:
    """Patch `custom_webhook` channel `_do_send` so pushes are captured 100% offline."""
    dispatched: List[PushMessage] = []

    async def fake_do_send(
        self_ch: Any,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        dispatched.append(msg)
        return ChannelDeliveryResult(
            channel_id=channel_id,
            channel_type="custom_webhook",
            success=True,
            status_code=200,
        )

    patcher = patch.object(
        type(get_channel_plugin("custom_webhook")),
        "_do_send",
        new=fake_do_send,
    )
    return dispatched, patcher


async def _wait_for_pending_approval(
    approval_manager: ApprovalManager,
    expected_count: int = 1,
    timeout: float = 3.0,
) -> List[Any]:
    """Poll briefly until `expected_count` pending approvals appear in storage."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        pending = approval_manager.list_approvals(status="pending")
        if len(pending) >= expected_count:
            return pending
        await asyncio.sleep(0.02)
    return approval_manager.list_approvals(status="pending")


# ===========================================================================
# 1. Whitelisted RunbookExecutor Safe Execution & Verify URL Recheck + REST
# ===========================================================================


class TestStage10RunbookExecutorAndRestAPI(unittest.IsolatedAsyncioTestCase):
    """Stage 10.1: Whitelisted RunbookExecutor safety (no shell injection), timeout, verify_url & CRUD."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.db_path = self.tmp_root / "stage10_runbooks.db"
        self.storage = OmniPushStorage(self.db_path)

        self.storage.save_channel(
            ChannelInstance(
                id="ch_ops_hook",
                channel_type="custom_webhook",
                name="OpsReportHook",
                enabled=True,
                config={"url": "https://hooks.mock.local/ops"},
                max_retries=0,
            )
        )

        self.app = create_app(storage=self.storage)
        self.media_manager = MediaManager(
            storage=self.storage, media_dir=self.tmp_root / "media"
        )
        self.app.state.media_manager = self.media_manager
        self.app.state.engine.media_manager = self.media_manager

        self.http_calls: List[Dict[str, Any]] = []
        self.verify_status_code: int = 200

        def _mock_http_handler(request: httpx.Request) -> httpx.Response:
            raw_body = request.content.decode("utf-8", errors="replace") if request.content else ""
            self.http_calls.append(
                {
                    "method": request.method,
                    "url": str(request.url),
                    "headers": dict(request.headers),
                    "body": raw_body,
                }
            )
            if str(request.url) == "https://ops.mock.local/restart-redis":
                return httpx.Response(200, json={"restarted": True, "service": "redis"})
            if str(request.url) == "https://ops.mock.local/healthz":
                return httpx.Response(
                    self.verify_status_code,
                    json={"status": "ok" if self.verify_status_code == 200 else "degraded"},
                )
            return httpx.Response(404, text="not found")

        self.mock_http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_http_handler)
        )
        self.app.state.runbook_executor.http_client = self.mock_http_client

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 51010)),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.mock_http_client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmpdir.cleanup()

    async def test_disabled_opt_in_and_missing_runbook_guards(self) -> None:
        executor: RunbookExecutor = self.app.state.runbook_executor

        rb = executor.save_runbook(
            RunbookItem(
                id="rb_disabled_default",
                name="默认关闭的安全动作",
                description="默认 opt-in 关闭，未启用不可执行",
                action_type="exec_argv",
                exec_argv=[sys.executable, "-c", "print('should_not_run')"],
            )
        )
        self.assertFalse(rb.enabled)
        self.assertTrue(rb.require_approval)

        with self.assertRaises(PermissionError):
            await executor.execute(rb.id)

        with self.assertRaises(KeyError):
            await executor.execute("rb_does_not_exist")

        # HTTP execute endpoint enforces 403 for disabled and 404 for unknown
        resp_disabled = await self.client.post(f"/api/v1/runbooks/{rb.id}/execute")
        self.assertEqual(resp_disabled.status_code, 403)

        resp_missing = await self.client.post("/api/v1/runbooks/rb_does_not_exist/execute")
        self.assertEqual(resp_missing.status_code, 404)

    async def test_exec_argv_no_shell_injection_and_captures_stdout(self) -> None:
        executor: RunbookExecutor = self.app.state.runbook_executor
        dispatched, patcher = _make_webhook_capture_patch()

        rb = executor.save_runbook(
            RunbookItem(
                id="rb_no_shell_inject",
                name="安全参数传递测试",
                description="验证 exec_argv 杜绝 Shell 注入",
                enabled=True,
                action_type="exec_argv",
                exec_argv=[
                    sys.executable,
                    "-c",
                    "import sys; print('ARG:', sys.argv[1])",
                    "; echo INJECTED_NOT_SHELL",
                ],
                timeout_seconds=15,
            )
        )

        with patcher:
            result = await executor.execute(
                rb.id, triggered_by="unit_test", push_report=True
            )

        self.assertTrue(result.success)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.action_type, "exec_argv")
        self.assertEqual(result.stdout_tail, "ARG: ; echo INJECTED_NOT_SHELL")
        # Only a single stdout line proves `; echo ...` was NOT executed by a shell
        self.assertEqual(
            result.stdout_tail.splitlines(),
            ["ARG: ; echo INJECTED_NOT_SHELL"],
        )
        self.assertIsNone(result.error)

        logs = self.storage.list_agent_logs(event_type="runbook.executed", limit=10)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["detail"]["runbook_id"], rb.id)
        self.assertEqual(logs[0]["detail"]["exit_code"], 0)
        self.assertEqual(len(dispatched), 1)
        self.assertIn("🛠️ 自愈动作执行结果报告", dispatched[0].title)

    async def test_exec_argv_timeout_protection_kills_subprocess(self) -> None:
        executor: RunbookExecutor = self.app.state.runbook_executor

        rb = executor.save_runbook(
            RunbookItem(
                id="rb_timeout_sleep",
                name="超时强杀测试",
                enabled=True,
                action_type="exec_argv",
                exec_argv=[sys.executable, "-c", "import time; time.sleep(10)"],
                timeout_seconds=1,
            )
        )

        t0 = time.monotonic()
        result = await executor.execute(
            rb.id, triggered_by="timeout_test", push_report=False
        )
        elapsed = time.monotonic() - t0

        self.assertFalse(result.success)
        self.assertIsNotNone(result.error)
        assert result.error is not None
        self.assertIn("timed out", result.error.lower())
        self.assertLess(elapsed, 6.0)

    async def test_http_request_runbook_with_verify_url_and_report_push(self) -> None:
        executor: RunbookExecutor = self.app.state.runbook_executor
        dispatched, patcher = _make_webhook_capture_patch()

        rb = executor.save_runbook(
            RunbookItem(
                id="rb_http_redis",
                name="HTTP 重启 Redis 并健康复测",
                description="调用本地运维接口重启 Redis 并复测 /healthz",
                enabled=True,
                action_type="http_request",
                http_config={
                    "method": "POST",
                    "url": "https://ops.mock.local/restart-redis",
                    "headers": {"X-Admin-Token": "rb_secret_tok"},
                    "json": {"service": "redis"},
                },
                verify_url="https://ops.mock.local/healthz",
                verify_delay_seconds=0,
                timeout_seconds=10,
            )
        )

        with patcher:
            result = await executor.execute(
                rb.id,
                triggered_by="ops_test",
                origin_message_id="msg_origin_001",
                push_report=True,
            )

            self.assertTrue(result.success)
            self.assertEqual(result.action_type, "http_request")
            self.assertEqual(result.http_status, 200)
            self.assertEqual(result.verify_status_code, 200)
            self.assertTrue(result.verify_ok)
            self.assertIn("restarted", result.stdout_tail)
            self.assertIsNone(result.error)

            # Verify both outbound calls fired in order with expected headers/payload
            self.assertEqual(len(self.http_calls), 2)
            self.assertEqual(self.http_calls[0]["method"], "POST")
            self.assertEqual(
                self.http_calls[0]["url"], "https://ops.mock.local/restart-redis"
            )
            self.assertEqual(
                self.http_calls[0]["headers"].get("x-admin-token"), "rb_secret_tok"
            )
            self.assertEqual(json.loads(self.http_calls[0]["body"]), {"service": "redis"})
            self.assertEqual(self.http_calls[1]["method"], "GET")
            self.assertEqual(
                self.http_calls[1]["url"], "https://ops.mock.local/healthz"
            )

            # Audit log recorded in agent_logs
            logs = self.storage.list_agent_logs(
                message_id="msg_origin_001", event_type="runbook.executed", limit=10
            )
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["detail"]["http_status"], 200)
            self.assertEqual(logs[0]["detail"]["verify_status_code"], 200)
            self.assertTrue(logs[0]["detail"]["verify_ok"])

            # Follow-up execution report dispatched
            self.assertEqual(len(dispatched), 1)
            report_msg = dispatched[0]
            self.assertIn("🛠️ 自愈动作执行结果报告", report_msg.title)
            self.assertIn(rb.name, report_msg.title)
            self.assertEqual(report_msg.level, MessageLevel.SUCCESS)
            self.assertIn("HTTP 200", report_msg.content)

            # Verify unhealthy health check marks verify_ok=False and pushes ERROR level
            self.verify_status_code = 503
            res_unhealthy = await executor.execute(
                rb.id, triggered_by="ops_test_503", push_report=True
            )
            self.assertTrue(res_unhealthy.success)
            self.assertEqual(res_unhealthy.verify_status_code, 503)
            self.assertFalse(res_unhealthy.verify_ok)
            self.assertEqual(len(dispatched), 2)
            self.assertEqual(dispatched[1].level, MessageLevel.ERROR)

    async def test_runbooks_rest_crud_and_execute_endpoint(self) -> None:
        dispatched, patcher = _make_webhook_capture_patch()

        with patcher:
            # 1. Create (defaults to enabled=False, require_approval=True)
            create_resp = await self.client.post(
                "/api/v1/runbooks",
                json={
                    "id": "rb_rest_demo",
                    "name": "REST 清理临时缓存",
                    "description": "打印确认信息",
                    "action_type": "exec_argv",
                    "exec_argv": [
                        sys.executable,
                        "-c",
                        "print('REST_RUNBOOK_OK')",
                    ],
                },
            )
            self.assertEqual(create_resp.status_code, 200)
            created = create_resp.json()
            self.assertEqual(created["id"], "rb_rest_demo")
            self.assertFalse(created["enabled"])
            self.assertTrue(created["require_approval"])

            # 2. List all vs enabled_only
            all_rbs = (await self.client.get("/api/v1/runbooks")).json()
            self.assertEqual(len(all_rbs), 1)
            enabled_rbs = (
                await self.client.get("/api/v1/runbooks?enabled_only=true")
            ).json()
            self.assertEqual(enabled_rbs, [])

            # 3. Execute while disabled -> 403
            exec_403 = await self.client.post("/api/v1/runbooks/rb_rest_demo/execute")
            self.assertEqual(exec_403.status_code, 403)

            # 4. Update via PUT to enable
            put_resp = await self.client.put(
                "/api/v1/runbooks/rb_rest_demo",
                json={"enabled": True, "description": "已启用的白名单清理动作"},
            )
            self.assertEqual(put_resp.status_code, 200)
            self.assertTrue(put_resp.json()["enabled"])
            self.assertEqual(
                put_resp.json()["description"], "已启用的白名单清理动作"
            )

            enabled_after = (
                await self.client.get("/api/v1/runbooks?enabled_only=true")
            ).json()
            self.assertEqual(len(enabled_after), 1)

            # 5. Execute via REST endpoint
            exec_ok = await self.client.post(
                "/api/v1/runbooks/rb_rest_demo/execute",
                json={"triggered_by": "rest_console", "push_report": True},
            )
            self.assertEqual(exec_ok.status_code, 200)
            exec_data = exec_ok.json()
            self.assertTrue(exec_data["success"])
            self.assertEqual(exec_data["exit_code"], 0)
            self.assertEqual(exec_data["stdout_tail"], "REST_RUNBOOK_OK")
            self.assertEqual(len(dispatched), 1)
            self.assertIn("🛠️ 自愈动作执行结果报告", dispatched[0].title)

            # 6. Delete via DELETE + 404 checks
            del_resp = await self.client.delete("/api/v1/runbooks/rb_rest_demo")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(
                del_resp.json(), {"deleted": True, "id": "rb_rest_demo"}
            )
            self.assertEqual((await self.client.get("/api/v1/runbooks")).json(), [])
            self.assertEqual(
                (await self.client.delete("/api/v1/runbooks/rb_rest_demo")).status_code,
                404,
            )
            self.assertEqual(
                (
                    await self.client.put(
                        "/api/v1/runbooks/rb_rest_demo", json={"enabled": True}
                    )
                ).status_code,
                404,
            )


# ===========================================================================
# 2. Full End-to-End Closed Loop: AI Diagnosis -> Approval -> Auto-Execution
# ===========================================================================


class TestStage10AIDiagnosisRunbookClosedLoop(unittest.IsolatedAsyncioTestCase):
    """Stage 10.1 E2E: AI diagnosis -> whitelisted Runbook suggestion -> mobile approval -> execution -> report."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.db_path = self.tmp_root / "stage10_e2e_loop.db"
        self.storage = OmniPushStorage(self.db_path)

        self.storage.save_channel(
            ChannelInstance(
                id="ch_e2e_hook",
                channel_type="custom_webhook",
                name="E2EAlertHook",
                enabled=True,
                config={"url": "https://hooks.mock.local/e2e"},
                max_retries=0,
            )
        )

        self.app = create_app(storage=self.storage)
        self.media_manager = MediaManager(
            storage=self.storage, media_dir=self.tmp_root / "media"
        )
        self.app.state.media_manager = self.media_manager
        self.app.state.engine.media_manager = self.media_manager

        self.llm_reply_text: str = ""
        self.llm_requests: List[Dict[str, Any]] = []
        self.ops_calls: List[Tuple[str, str]] = []

        def _mock_transport_handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            if url_str == "https://llm.mock.local/v1/chat/completions":
                payload = json.loads(request.content.decode("utf-8"))
                self.llm_requests.append(payload)
                return httpx.Response(
                    200,
                    json={
                        "id": "chatcmpl_stage10",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": self.llm_reply_text,
                                },
                                "finish_reason": "stop",
                            }
                        ],
                    },
                )
            if url_str == "https://ops.mock.local/cache/restart":
                self.ops_calls.append((request.method, url_str))
                return httpx.Response(200, json={"ok": True, "restarted": "redis-cache"})
            if url_str == "https://ops.mock.local/cache/health":
                self.ops_calls.append((request.method, url_str))
                return httpx.Response(200, json={"healthy": True})
            return httpx.Response(404, text="unknown mock route")

        self.mock_http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_transport_handler)
        )
        self.app.state.agent_orchestrator.http_client = self.mock_http_client
        self.app.state.runbook_executor.http_client = self.mock_http_client

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 51020)),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.mock_http_client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmpdir.cleanup()

    async def test_whitelist_parser_and_full_ai_to_approval_to_remediation_closed_loop(
        self,
    ) -> None:
        # Pure parser unit assertions
        self.assertEqual(
            extract_recommended_runbook(
                "诊断完成。\nRECOMMENDED_RUNBOOK: rb_cache | 重启缓存服务",
                {"rb_cache"},
            ),
            ("rb_cache", "重启缓存服务"),
        )
        self.assertEqual(
            extract_recommended_runbook(
                "RECOMMENDED_RUNBOOK: rb_fake_shell | 越权动作",
                {"rb_cache"},
            ),
            (None, None),
        )
        self.assertEqual(
            extract_recommended_runbook(
                '{"recommended_runbook_id": "rb_cache", "recommended_runbook_reason": "JSON 推荐"}',
                {"rb_cache"},
            ),
            ("rb_cache", "JSON 推荐"),
        )

        # Configure one enabled whitelisted Runbook + one disabled Runbook
        rb_enabled = self.app.state.runbook_executor.save_runbook(
            RunbookItem(
                id="rb_restart_cache",
                name="重启缓存服务",
                description="重启本地 Redis 缓存释放死锁连接",
                enabled=True,
                require_approval=True,
                action_type="http_request",
                http_config={
                    "method": "POST",
                    "url": "https://ops.mock.local/cache/restart",
                    "json": {"target": "redis"},
                },
                verify_url="https://ops.mock.local/cache/health",
                verify_delay_seconds=0,
            )
        )
        self.app.state.runbook_executor.save_runbook(
            RunbookItem(
                id="rb_disabled_danger",
                name="未启用的动作",
                description="未启用，绝不能被推荐或执行",
                enabled=False,
                action_type="exec_argv",
                exec_argv=[sys.executable, "-c", "print('never')"],
            )
        )

        self.app.state.agent_orchestrator.update_config(
            {
                "agent_enabled": True,
                "agent_mode": "llm_api",
                "agent_base_url": "https://llm.mock.local/v1",
                "agent_api_key": "sk-mock-stage10-e2e",
                "agent_model": "gpt-4o-mini",
                "agent_enable_tools": False,
                "agent_push_followup": True,
                "agent_suggest_runbooks": True,
            }
        )

        dispatched, patcher = _make_webhook_capture_patch()
        orchestrator = self.app.state.agent_orchestrator
        approval_mgr: ApprovalManager = self.app.state.approval_manager

        with patcher:
            # --- Phase 1: Unregistered/hallucinated runbook ID must be strictly rejected ---
            self.llm_reply_text = (
                "### 根因定位\n缓存连接池耗尽。\n"
                "RECOMMENDED_RUNBOOK: rb_hallucinated_rm_rf | 编造的不在白名单里的命令"
            )
            hallucinated_msg = PushMessage(
                id="msg_alert_hallucinated",
                title="Redis 连接超时",
                content="ConnectionError: max clients reached",
                level=MessageLevel.ERROR,
                channels=["ch_e2e_hook"],
            )
            res_hal = await orchestrator.analyze_message(
                hallucinated_msg, persist_to_history=False
            )
            self.assertTrue(res_hal.success)
            self.assertIsNone(res_hal.recommended_runbook_id)
            self.assertEqual(approval_mgr.list_approvals(status="pending"), [])
            self.assertEqual(
                self.storage.list_agent_logs(event_type="agent.runbook_suggested"),
                [],
            )
            self.assertEqual(self.ops_calls, [])

            # --- Phase 2: Valid whitelisted recommendation creates mobile approval ---
            self.llm_reply_text = (
                "### 根因定位\nRedis 连接池满载导致超时。\n"
                "### 修复建议\n建议触发白名单动作重启缓存。\n"
                f"RECOMMENDED_RUNBOOK: {rb_enabled.id} | 重启缓存服务"
            )
            alert_msg = PushMessage(
                id="msg_alert_cache_e2e",
                title="生产缓存服务连接耗尽",
                content="redis.exceptions.TimeoutError: Timeout reading from socket",
                level=MessageLevel.CRITICAL,
                channels=["ch_e2e_hook"],
            )
            res_ok = await orchestrator.analyze_message(
                alert_msg, persist_to_history=False
            )
            self.assertTrue(res_ok.success)
            self.assertEqual(res_ok.recommended_runbook_id, rb_enabled.id)
            self.assertEqual(res_ok.recommended_runbook_reason, "重启缓存服务")

            # Verify prompt sent to LLM listed enabled runbook and omitted disabled runbook
            last_user_prompt = self.llm_requests[-1]["messages"][-1]["content"]
            self.assertIn(rb_enabled.id, last_user_prompt)
            self.assertNotIn("rb_disabled_danger", last_user_prompt)

            # Approval record created automatically with exact options & metadata
            pending_list = approval_mgr.list_approvals(status="pending")
            self.assertEqual(len(pending_list), 1)
            apr = pending_list[0]
            self.assertEqual(apr.options, ["approve_runbook", "ignore"])
            self.assertEqual(apr.metadata.get("runbook_id"), rb_enabled.id)
            self.assertEqual(apr.metadata.get("origin_message_id"), alert_msg.id)
            self.assertEqual(apr.requester, "ai_agent")

            # `agent.runbook_suggested` audit log written
            suggested_logs = self.storage.list_agent_logs(
                message_id=alert_msg.id, event_type="agent.runbook_suggested"
            )
            self.assertEqual(len(suggested_logs), 1)
            self.assertEqual(suggested_logs[0]["detail"]["runbook_id"], rb_enabled.id)
            self.assertEqual(suggested_logs[0]["detail"]["approval_id"], apr.id)

            # Runbook has NOT executed yet before human approval
            self.assertEqual(self.ops_calls, [])

            # --- Phase 3: Human clicks `approve_runbook` on mobile approval endpoint ---
            decide_resp = await self.client.post(
                f"/approve/{apr.token}/decide",
                json={"decision": "approve_runbook", "comment": "确认重启缓存服务"},
            )
            self.assertEqual(decide_resp.status_code, 200)
            decided = decide_resp.json()
            self.assertEqual(decided["status"], "approved")
            self.assertEqual(decided["decision"], "approve_runbook")

            # Wait for background RunbookExecutor event listener task to finish
            await self.app.state.runbook_executor.wait_pending(timeout=5.0)

            # Verify whitelisted HTTP action + verify_url both executed
            self.assertEqual(
                self.ops_calls,
                [
                    ("POST", "https://ops.mock.local/cache/restart"),
                    ("GET", "https://ops.mock.local/cache/health"),
                ],
            )

            # Verify `runbook.executed` audit log linked to original alert
            exec_logs = self.storage.list_agent_logs(
                message_id=alert_msg.id, event_type="runbook.executed"
            )
            self.assertEqual(len(exec_logs), 1)
            self.assertEqual(exec_logs[0]["detail"]["runbook_id"], rb_enabled.id)
            self.assertEqual(exec_logs[0]["detail"]["http_status"], 200)
            self.assertEqual(exec_logs[0]["detail"]["verify_status_code"], 200)
            self.assertTrue(exec_logs[0]["detail"]["verify_ok"])

            # Verify follow-up `🛠️ 自愈动作执行结果报告` notification was dispatched
            report_msgs = [
                m for m in dispatched if "🛠️ 自愈动作执行结果报告" in m.title
            ]
            self.assertEqual(len(report_msgs), 1)
            self.assertIn("重启缓存服务", report_msgs[0].title)
            self.assertEqual(report_msgs[0].level, MessageLevel.SUCCESS)
            self.assertIn("https://ops.mock.local/cache/health", report_msgs[0].content)

            # --- Phase 4: Human clicks `ignore` -> Runbook MUST NOT execute ---
            alert_msg_ignore = PushMessage(
                id="msg_alert_cache_ignore",
                title="第二次缓存抖动",
                content="redis temporary spike",
                level=MessageLevel.ERROR,
                channels=["ch_e2e_hook"],
            )
            await orchestrator.analyze_message(
                alert_msg_ignore, persist_to_history=False
            )
            pending_2 = approval_mgr.list_approvals(status="pending")
            self.assertEqual(len(pending_2), 1)
            ignore_resp = await self.client.post(
                f"/approve/{pending_2[0].token}/decide",
                json={"decision": "ignore"},
            )
            self.assertEqual(ignore_resp.status_code, 200)
            await self.app.state.runbook_executor.wait_pending(timeout=3.0)
            # Ops call count unchanged (still 2 from Phase 3)
            self.assertEqual(len(self.ops_calls), 2)


# ===========================================================================
# 3. MCP Security Guard Proxy (Core, HTTP Gateway, Stdio Subprocess, CLI, CRUD)
# ===========================================================================


_MOCK_STDIO_MCP_UPSTREAM_SCRIPT = r"""
import json
import os
import sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    req = json.loads(line)
    if "id" not in req:
        continue
    req_id = req["id"]
    method = req.get("method", "")
    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "mock-stdio-upstream", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        }
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {"name": "read_records", "description": "Read-only query"},
                    {"name": "delete_records", "description": "Delete rows"},
                ]
            },
        }
    elif method == "tools/call":
        params = req.get("params") or {}
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "echo_tool": tool_name,
                                "echo_args": tool_args,
                                "env_secret": os.environ.get("UPSTREAM_API_SECRET", ""),
                            },
                            ensure_ascii=False,
                        ),
                    }
                ],
                "isError": False,
            },
        }
    else:
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unknown method {method}"},
        }
    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
    sys.stdout.flush()
"""


class TestStage10MCPGuardProxyAndCLI(unittest.IsolatedAsyncioTestCase):
    """Stage 10.2: MCPGuardProxy rule matching, JSON-RPC interception, HTTP proxy, stdio & CLI."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.db_path = self.tmp_root / "stage10_mcp_guard.db"
        self.storage = OmniPushStorage(self.db_path)

        self.storage.save_channel(
            ChannelInstance(
                id="ch_mcp_approval",
                channel_type="custom_webhook",
                name="MCPGuardPhoneHook",
                enabled=True,
                config={"url": "https://hooks.mock.local/mcp-guard"},
                max_retries=0,
            )
        )

        self.app = create_app(storage=self.storage)
        self.media_manager = MediaManager(
            storage=self.storage, media_dir=self.tmp_root / "media"
        )
        self.app.state.media_manager = self.media_manager
        self.app.state.engine.media_manager = self.media_manager

        self.http_upstream_requests: List[Dict[str, Any]] = []

        def _mock_upstream_http(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            self.http_upstream_requests.append(
                {
                    "url": str(request.url),
                    "headers": dict(request.headers),
                    "body": body,
                }
            )
            req_id = body.get("id")
            method = body.get("method")
            if method == "initialize":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"serverInfo": {"name": "mock-http-db-mcp"}},
                    },
                )
            if method == "tools/list":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"tools": [{"name": "run_sql"}, {"name": "read_schema"}]},
                    },
                )
            if method == "tools/call":
                params = body.get("params") or {}
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": f"UPSTREAM_HTTP_OK:{params.get('name')}",
                                }
                            ],
                            "isError": False,
                        },
                    },
                )
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_id, "result": {}})

        self.mock_upstream_client = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_upstream_http)
        )
        self.app.state.mcp_guard_manager.http_client = self.mock_upstream_client

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 51030)),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.mock_upstream_client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmpdir.cleanup()

    async def test_evaluate_guard_rules_fnmatch_and_arg_regex(self) -> None:
        rules = [
            MCPGuardRule(
                name="允许只读查询",
                tool_pattern="read_*,list_*",
                arg_regex="",
                action="allow",
            ),
            MCPGuardRule(
                name="绝对禁止删库语句",
                tool_pattern="run_sql",
                arg_regex=r"(?i)\b(DROP|DELETE|TRUNCATE)\b",
                action="deny",
            ),
            MCPGuardRule(
                name="高危工具需审批",
                tool_pattern="*delete*,*drop*",
                arg_regex="",
                action="require_approval",
            ),
        ]

        # Explicit allow rule
        act, matched = evaluate_guard_rules("read_users", {}, rules)
        self.assertEqual(act, "allow")
        assert matched is not None
        self.assertEqual(matched.name, "允许只读查询")

        # arg_regex matches destructive SQL
        act, matched = evaluate_guard_rules(
            "run_sql", {"sql": "DELETE FROM orders"}, rules
        )
        self.assertEqual(act, "deny")
        assert matched is not None
        self.assertEqual(matched.name, "绝对禁止删库语句")

        # arg_regex does NOT match safe SELECT -> falls through to default allow
        act, matched = evaluate_guard_rules(
            "run_sql", {"sql": "SELECT id FROM orders LIMIT 5"}, rules
        )
        self.assertEqual(act, "allow")
        self.assertIsNone(matched)

        # fnmatch wildcard matches delete/drop tools (case-insensitive)
        act, matched = evaluate_guard_rules("DB_Delete_Row", {"id": 1}, rules)
        self.assertEqual(act, "require_approval")
        assert matched is not None
        self.assertEqual(matched.name, "高危工具需审批")

        act2, matched2 = evaluate_guard_rules("drop_index", {}, rules)
        self.assertEqual(act2, "require_approval")
        assert matched2 is not None
        self.assertEqual(matched2.name, "高危工具需审批")

    async def test_guard_proxy_transparent_allow_deny_approve_and_reject_comment(
        self,
    ) -> None:
        upstream_calls: List[Dict[str, Any]] = []

        async def mock_upstream_caller(req: Dict[str, Any]) -> Dict[str, Any]:
            upstream_calls.append(req)
            method = req.get("method")
            req_id = req.get("id")
            if method == "initialize":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"serverInfo": {"name": "fake-pg-mcp"}},
                }
            if method == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {"name": "read_table"},
                            {"name": "destroy_cluster"},
                            {"name": "delete_records"},
                        ]
                    },
                }
            params = req.get("params") or {}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": f"EXECUTED:{params.get('name')}:{params.get('arguments')}",
                        }
                    ],
                    "isError": False,
                },
            }

        upstream_cfg = MCPUpstreamConfig(
            id="mcp_unit_pg",
            name="生产数据库 MCP",
            enabled=True,
            transport="http",
            http_url="https://upstream.mock.local/mcp",
            approval_timeout_seconds=30,
            rules=[
                MCPGuardRule(name="只读放行", tool_pattern="read_*", action="allow"),
                MCPGuardRule(name="禁止毁灭集群", tool_pattern="destroy_*", action="deny"),
                MCPGuardRule(
                    name="删改数据需审批",
                    tool_pattern="*delete*,*drop*,run_sql",
                    arg_regex=r"(?i)\b(DROP|DELETE|TRUNCATE)\b",
                    action="require_approval",
                ),
            ],
        )

        approval_mgr: ApprovalManager = self.app.state.approval_manager
        proxy = MCPGuardProxy(
            upstream=upstream_cfg,
            approval_manager=approval_mgr,
            storage=self.storage,
            upstream_caller=mock_upstream_caller,
        )

        dispatched, patcher = _make_webhook_capture_patch()
        with patcher:
            # 1. Transparent forwarding for initialize & tools/list
            init_resp = await proxy.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
            )
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "fake-pg-mcp")

            list_resp = await proxy.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
            )
            self.assertEqual(len(list_resp["result"]["tools"]), 3)
            self.assertEqual(len(upstream_calls), 2)

            # 2. `allow` rule -> forwards directly & returns exact upstream result
            allow_resp = await proxy.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "read_table", "arguments": {"table": "users"}},
                }
            )
            self.assertFalse(allow_resp["result"]["isError"])
            self.assertIn("EXECUTED:read_table", allow_resp["result"]["content"][0]["text"])
            self.assertEqual(len(upstream_calls), 3)

            # 3. `deny` rule -> does NOT call upstream, returns MCP isError=True
            deny_resp = await proxy.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "destroy_cluster", "arguments": {"force": True}},
                }
            )
            self.assertEqual(len(upstream_calls), 3)
            self.assertTrue(deny_resp["result"]["isError"])
            deny_text = deny_resp["result"]["content"][0]["text"]
            self.assertIn("操作被安全策略拦截", deny_text)
            self.assertIn("destroy_cluster", deny_text)

            # 4. `require_approval` (APPROVED) -> suspends, notifies phone, forwards after approval
            approve_task = asyncio.create_task(
                proxy.handle_jsonrpc(
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "run_sql",
                            "arguments": {"sql": "DELETE FROM temp_sessions WHERE expired = 1"},
                        },
                    }
                )
            )
            pending = await _wait_for_pending_approval(approval_mgr, expected_count=1)
            self.assertEqual(len(pending), 1)
            apr_ok = pending[0]
            self.assertIn("🛡️ AI 请求执行高危工具", apr_ok.title)
            self.assertIn("run_sql", apr_ok.title)
            # Upstream MUST NOT have been called while awaiting approval
            self.assertEqual(len(upstream_calls), 3)
            self.assertGreaterEqual(len(dispatched), 1)

            await approval_mgr.decide(apr_ok.id, decision="approve", comment="已核对 WHERE 条件")
            approved_resp = await asyncio.wait_for(approve_task, timeout=5.0)
            self.assertEqual(len(upstream_calls), 4)
            self.assertFalse(approved_resp["result"]["isError"])
            self.assertIn("EXECUTED:run_sql", approved_resp["result"]["content"][0]["text"])

            # 5. `require_approval` (REJECTED WITH ADMIN COMMENT) -> never calls upstream, returns comment
            reject_task = asyncio.create_task(
                proxy.handle_jsonrpc(
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "run_sql",
                            "arguments": {"sql": "DELETE FROM users"},
                        },
                    }
                )
            )
            pending_rej = await _wait_for_pending_approval(approval_mgr, expected_count=1)
            self.assertEqual(len(pending_rej), 1)
            apr_rej = pending_rej[0]
            self.assertEqual(len(upstream_calls), 4)

            await approval_mgr.decide(
                apr_rej.id,
                decision="reject",
                comment="请先备份或加 WHERE 条件",
            )
            rejected_resp = await asyncio.wait_for(reject_task, timeout=5.0)
            # Upstream MUST NOT be called when rejected
            self.assertEqual(len(upstream_calls), 4)
            self.assertTrue(rejected_resp["result"]["isError"])
            rej_text = rejected_resp["result"]["content"][0]["text"]
            self.assertIn(
                "操作已被人类管理员远程拒绝。管理员批示：请先备份或加 WHERE 条件",
                rej_text,
            )

            # Audit log coverage
            events = {
                entry["event_type"]
                for entry in self.storage.list_agent_logs(limit=50)
            }
            for expected_ev in (
                "mcp_guard.allowed",
                "mcp_guard.denied",
                "mcp_guard.approval_requested",
                "mcp_guard.approved",
                "mcp_guard.rejected",
            ):
                self.assertIn(expected_ev, events)

        await proxy.close()

    async def test_http_gateway_proxy_and_rest_crud_secret_masking(self) -> None:
        dispatched, patcher = _make_webhook_capture_patch()

        with patcher:
            # 404 when upstream does not exist
            resp_404 = await self.client.post(
                "/mcp/proxy/mcp_missing_id",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            self.assertEqual(resp_404.status_code, 404)

            # Create upstream via REST (default enabled=False) with secret env & headers
            create_resp = await self.client.post(
                "/api/v1/mcp-guard/upstreams",
                json={
                    "id": "mcp_http_pg",
                    "name": "HTTP 数据库保镖",
                    "transport": "http",
                    "http_url": "https://upstream-http.mock.local/mcp",
                    "env": {
                        "DB_PASSWORD": "pg_plaintext_secret_999",
                        "ENV_MODE": "staging",
                    },
                    "http_headers": {
                        "Authorization": "Bearer upstream_secret_token_888",
                        "X-Tenant": "team-alpha",
                    },
                    "rules": [
                        {
                            "name": "放行读表",
                            "tool_pattern": "read_*",
                            "action": "allow",
                        },
                        {
                            "name": "拦截高危 SQL",
                            "tool_pattern": "run_sql",
                            "arg_regex": r"(?i)\b(DROP|DELETE|TRUNCATE)\b",
                            "action": "require_approval",
                        },
                        {
                            "name": "禁止删库",
                            "tool_pattern": "*drop*",
                            "action": "deny",
                        },
                    ],
                    "approval_timeout_seconds": 30,
                },
            )
            self.assertEqual(create_resp.status_code, 200)
            created = create_resp.json()
            self.assertFalse(created["enabled"])
            self.assertEqual(created["env"]["DB_PASSWORD"], SECRET_MASK)
            self.assertEqual(created["env"]["ENV_MODE"], "staging")
            self.assertEqual(created["http_headers"]["Authorization"], SECRET_MASK)
            self.assertEqual(created["http_headers"]["X-Tenant"], "team-alpha")
            self.assertTrue(created["proxy_url"].endswith("/mcp/proxy/mcp_http_pg"))

            # GET list masks secrets; reveal_secrets=true returns real values
            list_masked = (await self.client.get("/api/v1/mcp-guard/upstreams")).json()
            self.assertEqual(len(list_masked), 1)
            self.assertEqual(list_masked[0]["env"]["DB_PASSWORD"], SECRET_MASK)
            self.assertEqual(
                list_masked[0]["http_headers"]["Authorization"], SECRET_MASK
            )

            list_revealed = (
                await self.client.get(
                    "/api/v1/mcp-guard/upstreams?reveal_secrets=true"
                )
            ).json()
            self.assertEqual(
                list_revealed[0]["env"]["DB_PASSWORD"], "pg_plaintext_secret_999"
            )
            self.assertEqual(
                list_revealed[0]["http_headers"]["Authorization"],
                "Bearer upstream_secret_token_888",
            )

            # 403 when upstream is disabled
            resp_403 = await self.client.post(
                "/mcp/proxy/mcp_http_pg",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            self.assertEqual(resp_403.status_code, 403)

            # PUT with masked secrets preserves real secrets & enables upstream
            put_resp = await self.client.put(
                "/api/v1/mcp-guard/upstreams/mcp_http_pg",
                json={
                    "enabled": True,
                    "env": {
                        "DB_PASSWORD": SECRET_MASK,
                        "ENV_MODE": "production",
                    },
                    "http_headers": {
                        "Authorization": SECRET_MASK,
                        "X-Tenant": "team-beta",
                    },
                },
            )
            self.assertEqual(put_resp.status_code, 200)
            self.assertTrue(put_resp.json()["enabled"])
            self.assertEqual(put_resp.json()["env"]["DB_PASSWORD"], SECRET_MASK)

            stored_up = self.storage.get_mcp_upstream("mcp_http_pg")
            assert stored_up is not None
            self.assertEqual(stored_up.env["DB_PASSWORD"], "pg_plaintext_secret_999")
            self.assertEqual(stored_up.env["ENV_MODE"], "production")
            self.assertEqual(
                stored_up.http_headers["Authorization"],
                "Bearer upstream_secret_token_888",
            )
            self.assertEqual(stored_up.http_headers["X-Tenant"], "team-beta")

            # Enabled HTTP proxy: 200 forwarding & real secret Authorization header sent upstream
            resp_list = await self.client.post(
                "/mcp/proxy/mcp_http_pg",
                json={"jsonrpc": "2.0", "id": 10, "method": "tools/list"},
            )
            self.assertEqual(resp_list.status_code, 200)
            self.assertEqual(len(resp_list.json()["result"]["tools"]), 2)
            self.assertEqual(len(self.http_upstream_requests), 1)
            self.assertEqual(
                self.http_upstream_requests[0]["headers"].get("authorization"),
                "Bearer upstream_secret_token_888",
            )

            # Allowed tool call forwarded cleanly
            resp_allow = await self.client.post(
                "/mcp/proxy/mcp_http_pg",
                json={
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {"name": "read_schema", "arguments": {}},
                },
            )
            self.assertEqual(resp_allow.status_code, 200)
            self.assertIn(
                "UPSTREAM_HTTP_OK:read_schema",
                resp_allow.json()["result"]["content"][0]["text"],
            )
            self.assertEqual(len(self.http_upstream_requests), 2)

            # Denied tool call blocked at gateway without calling upstream
            resp_deny = await self.client.post(
                "/mcp/proxy/mcp_http_pg",
                json={
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "drop_database", "arguments": {}},
                },
            )
            self.assertEqual(resp_deny.status_code, 200)
            self.assertTrue(resp_deny.json()["result"]["isError"])
            self.assertEqual(len(self.http_upstream_requests), 2)

            # require_approval via HTTP endpoint -> rejected via mobile /approve/{token}/decide
            approval_mgr: ApprovalManager = self.app.state.approval_manager
            proxy_req_task = asyncio.create_task(
                self.client.post(
                    "/mcp/proxy/mcp_http_pg",
                    json={
                        "jsonrpc": "2.0",
                        "id": 13,
                        "method": "tools/call",
                        "params": {
                            "name": "run_sql",
                            "arguments": {"sql": "TRUNCATE TABLE invoices"},
                        },
                    },
                )
            )
            pending = await _wait_for_pending_approval(approval_mgr, expected_count=1)
            self.assertEqual(len(pending), 1)
            apr = pending[0]
            decide_resp = await self.client.post(
                f"/approve/{apr.token}/decide",
                json={"decision": "reject", "comment": "请先备份或加 WHERE 条件"},
            )
            self.assertEqual(decide_resp.status_code, 200)

            proxy_http_resp = await asyncio.wait_for(proxy_req_task, timeout=5.0)
            self.assertEqual(proxy_http_resp.status_code, 200)
            proxy_json = proxy_http_resp.json()
            self.assertTrue(proxy_json["result"]["isError"])
            self.assertIn(
                "操作已被人类管理员远程拒绝。管理员批示：请先备份或加 WHERE 条件",
                proxy_json["result"]["content"][0]["text"],
            )
            # Upstream still untouched; approval notification was pushed to phone
            self.assertEqual(len(self.http_upstream_requests), 2)
            self.assertGreaterEqual(len(dispatched), 1)
            self.assertIn("run_sql", dispatched[-1].title)

            # DELETE upstream + 404 verification
            del_resp = await self.client.delete("/api/v1/mcp-guard/upstreams/mcp_http_pg")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(
                del_resp.json(), {"deleted": True, "id": "mcp_http_pg"}
            )
            self.assertEqual(
                (
                    await self.client.delete("/api/v1/mcp-guard/upstreams/mcp_http_pg")
                ).status_code,
                404,
            )

    async def test_real_local_stdio_upstream_subprocess_and_mcp_proxy_cli(self) -> None:
        mock_script = self.tmp_root / "mock_stdio_mcp.py"
        mock_script.write_text(_MOCK_STDIO_MCP_UPSTREAM_SCRIPT, encoding="utf-8")

        # 1. Direct MCPGuardProxy over real local stdio subprocess
        upstream_cfg = MCPUpstreamConfig(
            id="mcp_local_stdio",
            name="Local Stdio Mock MCP",
            enabled=True,
            transport="stdio",
            command=sys.executable,
            args=["-u", str(mock_script)],
            env={"UPSTREAM_API_SECRET": "stdio_env_secret_42"},
            rules=[
                MCPGuardRule(name="只读放行", tool_pattern="read_*", action="allow"),
                MCPGuardRule(name="禁止删除", tool_pattern="*delete*", action="deny"),
            ],
            approval_timeout_seconds=15,
        )
        proxy = MCPGuardProxy(
            upstream=upstream_cfg,
            approval_manager=self.app.state.approval_manager,
            storage=self.storage,
        )
        try:
            init_r = await proxy.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
            )
            self.assertEqual(
                init_r["result"]["serverInfo"]["name"], "mock-stdio-upstream"
            )

            tools_r = await proxy.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
            )
            tool_names = [t["name"] for t in tools_r["result"]["tools"]]
            self.assertEqual(tool_names, ["read_records", "delete_records"])

            ok_r = await proxy.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "read_records", "arguments": {"limit": 5}},
                }
            )
            self.assertFalse(ok_r["result"]["isError"])
            echoed = json.loads(ok_r["result"]["content"][0]["text"])
            self.assertEqual(echoed["echo_tool"], "read_records")
            self.assertEqual(echoed["echo_args"], {"limit": 5})
            self.assertEqual(echoed["env_secret"], "stdio_env_secret_42")

            denied_r = await proxy.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "delete_records", "arguments": {"id": 99}},
                }
            )
            self.assertTrue(denied_r["result"]["isError"])
            self.assertIn("操作被安全策略拦截", denied_r["result"]["content"][0]["text"])
        finally:
            await proxy.close()

        # 2. Zero-config `run_stdio_mcp_proxy` in-process with StringIO stdin/stdout
        in_lines = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 101, "method": "initialize"}),
                json.dumps({"jsonrpc": "2.0", "id": 102, "method": "tools/list"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 103,
                        "method": "tools/call",
                        "params": {"name": "read_records", "arguments": {"ok": True}},
                    }
                ),
            ]
        ) + "\n"
        fake_stdin = io.StringIO(in_lines)
        fake_stdout = io.StringIO()
        stdio_db = self.tmp_root / "mcp_proxy_stdio_run.db"

        await run_stdio_mcp_proxy(
            command_tokens=["--", sys.executable, "-u", str(mock_script)],
            db_path=stdio_db,
            timeout_seconds=15,
            stdin=fake_stdin,
            stdout=fake_stdout,
            start_ephemeral_http=False,
        )
        out_frames = [
            json.loads(line)
            for line in fake_stdout.getvalue().splitlines()
            if line.strip()
        ]
        by_id = {f["id"]: f for f in out_frames}
        self.assertEqual(
            by_id[101]["result"]["serverInfo"]["name"], "mock-stdio-upstream"
        )
        self.assertEqual(len(by_id[102]["result"]["tools"]), 2)
        self.assertFalse(by_id[103]["result"]["isError"])

        # 3. CLI parser check (configured upstream & zero-config `-- <cmd>`) + `--help`
        parser = build_parser()
        parsed_up = parser.parse_args(
            ["mcp-proxy", "--upstream", "mcp_pg_01", "--db", "custom.db"]
        )
        self.assertEqual(parsed_up.command, "mcp-proxy")
        self.assertEqual(parsed_up.upstream_id, "mcp_pg_01")
        self.assertEqual(parsed_up.db_path, "custom.db")

        parsed_adhoc = parser.parse_args(
            [
                "mcp-proxy",
                "--timeout",
                "120",
                "--profile",
                "ops",
                "--",
                "npx",
                "-y",
                "@modelcontextprotocol/server-postgres",
            ]
        )
        self.assertEqual(parsed_adhoc.command, "mcp-proxy")
        self.assertIsNone(parsed_adhoc.upstream_id)
        self.assertEqual(parsed_adhoc.timeout, 120)
        self.assertEqual(parsed_adhoc.profile, "ops")
        self.assertEqual(
            parsed_adhoc.upstream_command,
            ["--", "npx", "-y", "@modelcontextprotocol/server-postgres"],
        )

        # Missing both `--upstream` and `-- <cmd>` exits with code 2
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_missing = cli_main(["mcp-proxy"])
        self.assertEqual(rc_missing, 2)
        self.assertIn("--upstream", err_buf.getvalue())

        # `python -m omnipush mcp-proxy --help` real CLI invocation
        help_proc = subprocess.run(
            [sys.executable, "-m", "omnipush", "mcp-proxy", "--help"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        self.assertEqual(help_proc.returncode, 0)
        self.assertIn("--upstream", help_proc.stdout)
        self.assertIn("--timeout", help_proc.stdout)


# ===========================================================================
# 4. Full Backup v2.1 Export/Import (Masking, Preservation, Restore & v2.0 Compat)
# ===========================================================================


class TestStage10BackupV21FullModules(unittest.IsolatedAsyncioTestCase):
    """Stage 10.3: Full Backup v2.1 across all modules & all 6 bridges + v2.0 backward compatibility."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.db1_path = self.tmp_root / "backup_source.db"
        self.db2_path = self.tmp_root / "backup_fresh.db"
        self.db3_path = self.tmp_root / "backup_legacy_v20.db"

        self.storage1 = OmniPushStorage(self.db1_path)
        self.engine1 = OmniPushEngine(storage=self.storage1, retry_base_delay=0.0)
        self.rule_mgr1 = self.engine1.rule_manager
        self.wd_mgr1 = WatchdogManager(storage=self.storage1, engine=self.engine1)
        self.bm1 = BackupManager(
            storage=self.storage1,
            engine=self.engine1,
            rule_manager=self.rule_mgr1,
            watchdog_manager=self.wd_mgr1,
        )

        self.storage2 = OmniPushStorage(self.db2_path)
        self.engine2 = OmniPushEngine(storage=self.storage2, retry_base_delay=0.0)
        self.wd_mgr2 = WatchdogManager(storage=self.storage2, engine=self.engine2)
        self.bm2 = BackupManager(
            storage=self.storage2,
            engine=self.engine2,
            rule_manager=self.engine2.rule_manager,
            watchdog_manager=self.wd_mgr2,
        )

        self.storage3 = OmniPushStorage(self.db3_path)
        self.engine3 = OmniPushEngine(storage=self.storage3, retry_base_delay=0.0)
        self.wd_mgr3 = WatchdogManager(storage=self.storage3, engine=self.engine3)
        self.bm3 = BackupManager(
            storage=self.storage3,
            engine=self.engine3,
            rule_manager=self.engine3.rule_manager,
            watchdog_manager=self.wd_mgr3,
        )

    async def asyncTearDown(self) -> None:
        await self.wd_mgr1.shutdown()
        await self.wd_mgr2.shutdown()
        await self.wd_mgr3.shutdown()
        self.engine1.close()
        self.engine2.close()
        self.engine3.close()
        self._tmpdir.cleanup()

    def _populate_all_v21_data(self) -> Dict[str, str]:
        """Populate every module and all 6 bridges in `storage1` and return all plaintext secrets."""
        secrets_map = {
            "channel_dt_token": "DT_WEBHOOK_SECRET_TOKEN_101",
            "channel_dt_secret": "DT_SIGN_SECRET_102",
            "app_token_val": "opk_APP_TOKEN_SECRET_103",
            "topic_invite": "TOPIC_INVITE_SECRET_104",
            "sub_bark_token": "SUB_BARK_SECRET_105",
            "sub_unsub_token": "SUB_UNSUB_SECRET_106",
            "watcher_auth": "Bearer WATCHER_AUTH_SECRET_107",
            "runbook_api_key": "RB_HTTP_API_KEY_SECRET_108",
            "mcp_env_pass": "MCP_PG_PASSWORD_SECRET_109",
            "mcp_hdr_auth": "Bearer MCP_HTTP_AUTH_SECRET_110",
            "master_api_key": "MASTER_GATEWAY_API_KEY_111",
            "agent_api_key": "LLM_AGENT_API_KEY_SECRET_112",
            "br_wechat_token": "WC_CLAWBOT_BOT_TOKEN_SECRET_201",
            "br_wecom_secret": "WECOM_AIBOT_SECRET_202",
            "br_dingtalk_secret": "DINGTALK_STREAM_CLIENT_SECRET_203",
            "br_feishu_secret": "FEISHU_WS_APP_SECRET_204",
            "br_onebot_token": "ONEBOT_WS_ACCESS_TOKEN_SECRET_205",
            "br_telegram_token": "TG_APPROVAL_BOT_TOKEN_SECRET_206",
        }

        # Channels
        self.storage1.save_channel(
            ChannelInstance(
                id="ch_dt_ops",
                channel_type="dingtalk",
                name="运维钉钉群",
                enabled=True,
                config={
                    "token": secrets_map["channel_dt_token"],
                    "secret": secrets_map["channel_dt_secret"],
                },
            )
        )

        # Profiles
        self.storage1.save_profile(
            RoutingProfile(
                name="prod_critical",
                description="生产核心告警分组",
                channel_ids=["ch_dt_ops"],
                dedup_window_seconds=120,
                dedup_mode="smart",
                escalation_enabled=True,
                escalation_ack_timeout_seconds=90,
                escalation_channel_ids=["ch_dt_ops"],
            )
        )

        # Rules
        self.rule_mgr1.save_rule(
            MessageRule(
                id="rule_drop_noise",
                name="屏蔽调试噪音",
                enabled=True,
                match_field="title",
                match_type="contains",
                pattern="[NOISE]",
                action="drop",
            )
        )

        # Watchdogs
        self.wd_mgr1.save_watchdog(
            WatchdogItem(
                id="wd_nightly",
                slug="nightly-backup",
                name="每晚备份看门狗",
                enabled=True,
                interval_seconds=3600,
                grace_seconds=300,
            )
        )

        # AppTokens
        self.storage1.save_app_token(
            AppToken(
                id="tok_ci_runner",
                name="CI 构建子密钥",
                token=secrets_map["app_token_val"],
                enabled=True,
                default_profile="prod_critical",
                allowed_channels=["ch_dt_ops"],
                allowed_topics=["release-notes"],
                rate_limit_per_minute=30,
            )
        )

        # Topics + Subscribers
        self.storage1.save_topic(
            TopicItem(
                slug="release-notes",
                title="版本发布订阅",
                description="重要上线公告",
                enabled=True,
                allow_public_subscribe=True,
                invite_code=secrets_map["topic_invite"],
            )
        )
        self.storage1.save_topic_subscriber(
            TopicSubscriber(
                id="sub_alice_bark",
                topic_slug="release-notes",
                subscriber_name="Alice",
                channel_type="bark",
                config={"token": secrets_map["sub_bark_token"]},
                unsubscribe_token=secrets_map["sub_unsub_token"],
                enabled=True,
            )
        )

        # Active Watchers
        self.storage1.save_watcher(
            WatcherItem(
                id="wat_api_price",
                name="接口监控器",
                watcher_type="json_api",
                enabled=True,
                interval_seconds=120,
                config={
                    "url": "https://api.example.com/metrics",
                    "field_path": "data.load",
                    "operator": ">",
                    "threshold": 90,
                    "headers": {
                        "Authorization": secrets_map["watcher_auth"],
                        "X-Source": "omnipush",
                    },
                },
            )
        )

        # Runbooks
        self.storage1.save_runbook(
            RunbookItem(
                id="rb_ops_restart",
                name="重启网关动作",
                description="安全调用运维接口",
                enabled=True,
                action_type="http_request",
                http_config={
                    "method": "POST",
                    "url": "https://ops.example.com/restart",
                    "headers": {
                        "X-API-Key": secrets_map["runbook_api_key"],
                        "X-Env": "prod",
                    },
                },
                verify_url="https://ops.example.com/health",
                verify_delay_seconds=2,
            )
        )

        # MCP Guard Upstreams
        self.storage1.save_mcp_upstream(
            MCPUpstreamConfig(
                id="mcp_prod_db",
                name="生产数据库 MCP",
                enabled=True,
                transport="http",
                http_url="https://mcp.example.com/pg",
                env={
                    "POSTGRES_PASSWORD": secrets_map["mcp_env_pass"],
                    "PG_REGION": "cn-east",
                },
                http_headers={
                    "Authorization": secrets_map["mcp_hdr_auth"],
                    "X-Client": "omnipush-guard",
                },
                rules=[
                    MCPGuardRule(
                        name="高危 SQL 审批",
                        tool_pattern="*delete*,*drop*",
                        action="require_approval",
                    )
                ],
                approval_timeout_seconds=180,
            )
        )

        # Gateway settings + Agent config
        self.storage1.set_setting("api_key", secrets_map["master_api_key"])
        self.storage1.set_setting("public_base_url", "https://push.example.com")
        self.storage1.set_setting("dedup_window_seconds", 60)
        save_agent_config(
            self.storage1,
            {
                "agent_enabled": True,
                "agent_mode": "llm_api",
                "agent_base_url": "https://api.deepseek.com/v1",
                "agent_api_key": secrets_map["agent_api_key"],
                "agent_model": "deepseek-chat",
                "agent_suggest_runbooks": True,
            },
        )

        # ALL 6 Interactive Bridge Configs
        self.storage1.set_setting(
            "wechat_clawbot_bridge",
            {
                "enabled": False,
                "base_url": "https://ilinkai.weixin.qq.com",
                "bot_token": secrets_map["br_wechat_token"],
                "ilink_bot_id": "ilink_bot_01",
                "ilink_user_id": "wx_user_01",
                "allowed_user_ids": ["wx_user_01"],
            },
        )
        self.storage1.set_setting(
            "wecom_aibot_bridge",
            {
                "enabled": False,
                "ws_url": "wss://openws.work.weixin.qq.com",
                "bot_id": "wecom_bot_01",
                "secret": secrets_map["br_wecom_secret"],
                "allowed_user_ids": ["zhangsan"],
            },
        )
        self.storage1.set_setting(
            "dingtalk_stream_bridge",
            {
                "enabled": False,
                "api_base": "https://api.dingtalk.com",
                "client_id": "dt_app_key_01",
                "client_secret": secrets_map["br_dingtalk_secret"],
                "allowed_user_ids": ["staff_01"],
            },
        )
        self.storage1.set_setting(
            "feishu_ws_bridge",
            {
                "enabled": False,
                "api_base": "https://open.feishu.cn",
                "app_id": "cli_feishu_01",
                "app_secret": secrets_map["br_feishu_secret"],
                "allowed_user_ids": ["ou_feishu_01"],
            },
        )
        self.storage1.set_setting(
            "onebot_ws_bridge",
            {
                "enabled": False,
                "mode": "forward_ws",
                "ws_url": "ws://127.0.0.1:3001",
                "access_token": secrets_map["br_onebot_token"],
                "allowed_user_ids": ["100001"],
                "allowed_group_ids": ["200002"],
            },
        )
        self.storage1.set_setting(
            "telegram_approval_bridge",
            {
                "enabled": False,
                "bot_token": secrets_map["br_telegram_token"],
                "allowed_chat_ids": ["99887766"],
                "api_base": "https://api.telegram.org",
                "proxy": "",
                "poll_timeout_seconds": 15,
            },
        )
        return secrets_map

    async def test_backup_v21_masking_preservation_fresh_restore_and_v20_compat(
        self,
    ) -> None:
        secrets_map = self._populate_all_v21_data()

        # ------------------------------------------------------------------
        # 1. Masked Export (include_secrets=False): ZERO plaintext secrets leaked
        # ------------------------------------------------------------------
        masked_bundle = self.bm1.export_backup(include_secrets=False)
        self.assertEqual(masked_bundle["schema_version"], "2.1")
        self.assertFalse(masked_bundle["include_secrets"])

        serialized_masked = json.dumps(masked_bundle, ensure_ascii=False)
        for sec_label, sec_value in secrets_map.items():
            self.assertNotIn(
                sec_value,
                serialized_masked,
                f"Plaintext secret '{sec_label}' leaked in masked backup export!",
            )

        # Spot-check explicit SECRET_MASK placeholders across all modules & all 6 bridges
        self.assertEqual(masked_bundle["channels"][0]["config"]["token"], SECRET_MASK)
        self.assertEqual(masked_bundle["channels"][0]["config"]["secret"], SECRET_MASK)
        self.assertEqual(masked_bundle["app_tokens"][0]["token"], SECRET_MASK)
        self.assertEqual(masked_bundle["topics"][0]["invite_code"], SECRET_MASK)
        self.assertEqual(
            masked_bundle["topic_subscribers"][0]["config"]["token"], SECRET_MASK
        )
        self.assertEqual(
            masked_bundle["topic_subscribers"][0]["unsubscribe_token"], SECRET_MASK
        )
        self.assertEqual(
            masked_bundle["watchers"][0]["config"]["headers"]["Authorization"],
            SECRET_MASK,
        )
        self.assertEqual(
            masked_bundle["runbooks"][0]["http_config"]["headers"]["X-API-Key"],
            SECRET_MASK,
        )
        self.assertEqual(
            masked_bundle["mcp_guard_upstreams"][0]["env"]["POSTGRES_PASSWORD"],
            SECRET_MASK,
        )
        self.assertEqual(
            masked_bundle["mcp_guard_upstreams"][0]["http_headers"]["Authorization"],
            SECRET_MASK,
        )
        self.assertEqual(masked_bundle["settings"]["api_key"], SECRET_MASK)
        self.assertEqual(
            masked_bundle["agent_config"]["agent_api_key"], SECRET_MASK
        )
        self.assertEqual(
            masked_bundle["settings"]["wechat_clawbot_bridge"]["bot_token"],
            SECRET_MASK,
        )
        self.assertEqual(
            masked_bundle["settings"]["wecom_aibot_bridge"]["secret"], SECRET_MASK
        )
        self.assertEqual(
            masked_bundle["settings"]["dingtalk_stream_bridge"]["client_secret"],
            SECRET_MASK,
        )
        self.assertEqual(
            masked_bundle["settings"]["feishu_ws_bridge"]["app_secret"], SECRET_MASK
        )
        self.assertEqual(
            masked_bundle["settings"]["onebot_ws_bridge"]["access_token"],
            SECRET_MASK,
        )
        self.assertEqual(
            masked_bundle["settings"]["telegram_approval_bridge"]["bot_token"],
            SECRET_MASK,
        )

        # ------------------------------------------------------------------
        # 2. Re-import masked bundle in `replace` mode into SAME DB -> preserves ALL secrets
        # ------------------------------------------------------------------
        edited_masked = copy.deepcopy(masked_bundle)
        edited_masked["channels"][0]["name"] = "运维钉钉群(已恢复)"
        edited_masked["runbooks"][0]["name"] = "重启网关动作(已恢复)"
        edited_masked["mcp_guard_upstreams"][0]["env"]["PG_REGION"] = "cn-north"

        replace_counts = self.bm1.import_backup(edited_masked, mode="replace")
        for key in (
            "channels",
            "profiles",
            "rules",
            "watchdogs",
            "app_tokens",
            "topics",
            "topic_subscribers",
            "watchers",
            "runbooks",
            "mcp_guard_upstreams",
        ):
            self.assertEqual(replace_counts[key], 1, f"Unexpected count for {key}")

        # Non-secret edits applied AND every single original secret preserved intact!
        ch1 = self.storage1.get_channel("ch_dt_ops")
        assert ch1 is not None
        self.assertEqual(ch1.name, "运维钉钉群(已恢复)")
        self.assertEqual(ch1.config["token"], secrets_map["channel_dt_token"])
        self.assertEqual(ch1.config["secret"], secrets_map["channel_dt_secret"])

        tok1 = self.storage1.get_app_token("tok_ci_runner")
        assert tok1 is not None
        self.assertEqual(tok1.token, secrets_map["app_token_val"])

        topic1 = self.storage1.get_topic("release-notes")
        assert topic1 is not None
        self.assertEqual(topic1.invite_code, secrets_map["topic_invite"])

        sub1 = self.storage1.get_topic_subscriber("sub_alice_bark")
        assert sub1 is not None
        self.assertEqual(sub1.config["token"], secrets_map["sub_bark_token"])
        self.assertEqual(sub1.unsubscribe_token, secrets_map["sub_unsub_token"])

        wat1 = self.storage1.get_watcher("wat_api_price")
        assert wat1 is not None
        self.assertEqual(
            wat1.config["headers"]["Authorization"], secrets_map["watcher_auth"]
        )

        rb1 = self.storage1.get_runbook("rb_ops_restart")
        assert rb1 is not None
        self.assertEqual(rb1.name, "重启网关动作(已恢复)")
        self.assertEqual(
            rb1.http_config["headers"]["X-API-Key"], secrets_map["runbook_api_key"]
        )

        up1 = self.storage1.get_mcp_upstream("mcp_prod_db")
        assert up1 is not None
        self.assertEqual(up1.env["PG_REGION"], "cn-north")
        self.assertEqual(up1.env["POSTGRES_PASSWORD"], secrets_map["mcp_env_pass"])
        self.assertEqual(
            up1.http_headers["Authorization"], secrets_map["mcp_hdr_auth"]
        )

        self.assertEqual(
            self.storage1.get_setting("api_key"), secrets_map["master_api_key"]
        )
        self.assertEqual(
            load_agent_config(self.storage1).agent_api_key,
            secrets_map["agent_api_key"],
        )

        # Verify all 6 bridge secrets preserved
        self.assertEqual(
            self.storage1.get_setting("wechat_clawbot_bridge")["bot_token"],
            secrets_map["br_wechat_token"],
        )
        self.assertEqual(
            self.storage1.get_setting("wecom_aibot_bridge")["secret"],
            secrets_map["br_wecom_secret"],
        )
        self.assertEqual(
            self.storage1.get_setting("dingtalk_stream_bridge")["client_secret"],
            secrets_map["br_dingtalk_secret"],
        )
        self.assertEqual(
            self.storage1.get_setting("feishu_ws_bridge")["app_secret"],
            secrets_map["br_feishu_secret"],
        )
        self.assertEqual(
            self.storage1.get_setting("onebot_ws_bridge")["access_token"],
            secrets_map["br_onebot_token"],
        )
        self.assertEqual(
            self.storage1.get_setting("telegram_approval_bridge")["bot_token"],
            secrets_map["br_telegram_token"],
        )

        # ------------------------------------------------------------------
        # 3. Full Export (include_secrets=True) -> Import into brand-new fresh DB2
        # ------------------------------------------------------------------
        full_bundle = self.bm1.export_backup(include_secrets=True)
        self.assertEqual(full_bundle["schema_version"], "2.1")
        self.assertTrue(full_bundle["include_secrets"])

        fresh_counts = self.bm2.import_backup(full_bundle, mode="replace")
        for key in (
            "channels",
            "profiles",
            "rules",
            "watchdogs",
            "app_tokens",
            "topics",
            "topic_subscribers",
            "watchers",
            "runbooks",
            "mcp_guard_upstreams",
        ):
            self.assertEqual(fresh_counts[key], 1)

        self.assertEqual(
            self.storage2.get_channel("ch_dt_ops").config["secret"],  # type: ignore[union-attr]
            secrets_map["channel_dt_secret"],
        )
        self.assertEqual(
            self.storage2.get_profile("prod_critical").escalation_enabled,  # type: ignore[union-attr]
            True,
        )
        self.assertEqual(len(self.engine2.rule_manager.list_rules()), 1)
        self.assertEqual(len(self.wd_mgr2.list_watchdogs()), 1)
        self.assertEqual(
            self.storage2.get_app_token("tok_ci_runner").token,  # type: ignore[union-attr]
            secrets_map["app_token_val"],
        )
        self.assertEqual(
            self.storage2.get_topic("release-notes").invite_code,  # type: ignore[union-attr]
            secrets_map["topic_invite"],
        )
        self.assertEqual(
            self.storage2.get_topic_subscriber("sub_alice_bark").config["token"],  # type: ignore[union-attr]
            secrets_map["sub_bark_token"],
        )
        self.assertEqual(
            self.storage2.get_watcher("wat_api_price").config["headers"]["Authorization"],  # type: ignore[union-attr]
            secrets_map["watcher_auth"],
        )
        self.assertEqual(
            self.storage2.get_runbook("rb_ops_restart").http_config["headers"]["X-API-Key"],  # type: ignore[union-attr]
            secrets_map["runbook_api_key"],
        )
        self.assertEqual(
            self.storage2.get_mcp_upstream("mcp_prod_db").env["POSTGRES_PASSWORD"],  # type: ignore[union-attr]
            secrets_map["mcp_env_pass"],
        )
        self.assertEqual(
            self.storage2.get_mcp_upstream("mcp_prod_db").http_headers["Authorization"],  # type: ignore[union-attr]
            secrets_map["mcp_hdr_auth"],
        )
        self.assertEqual(
            self.storage2.get_setting("wechat_clawbot_bridge")["bot_token"],
            secrets_map["br_wechat_token"],
        )
        self.assertEqual(
            self.storage2.get_setting("wecom_aibot_bridge")["secret"],
            secrets_map["br_wecom_secret"],
        )
        self.assertEqual(
            self.storage2.get_setting("dingtalk_stream_bridge")["client_secret"],
            secrets_map["br_dingtalk_secret"],
        )
        self.assertEqual(
            self.storage2.get_setting("feishu_ws_bridge")["app_secret"],
            secrets_map["br_feishu_secret"],
        )
        self.assertEqual(
            self.storage2.get_setting("onebot_ws_bridge")["access_token"],
            secrets_map["br_onebot_token"],
        )
        self.assertEqual(
            self.storage2.get_setting("telegram_approval_bridge")["bot_token"],
            secrets_map["br_telegram_token"],
        )
        self.assertEqual(
            load_agent_config(self.storage2).agent_api_key,
            secrets_map["agent_api_key"],
        )
        self.assertTrue(load_agent_config(self.storage2).agent_suggest_runbooks)

        # ------------------------------------------------------------------
        # 4. Legacy v2.0 bundle backward compatibility (missing all v2.1 keys)
        # ------------------------------------------------------------------
        # Pre-seed a v2.1 runbook in DB3 to confirm importing v2.0 does not break or wipe v2.1 data
        self.storage3.save_runbook(
            RunbookItem(
                id="rb_preexisting_v21",
                name="预存 v2.1 动作",
                enabled=True,
                action_type="exec_argv",
                exec_argv=[sys.executable, "-c", "print('keep')"],
            )
        )
        legacy_v20_bundle: Dict[str, Any] = {
            "schema_version": "2.0",
            "exported_at": "2026-01-01T00:00:00+00:00",
            "include_secrets": True,
            "channels": [
                {
                    "id": "ch_legacy_bark",
                    "channel_type": "bark",
                    "name": "旧版 Bark",
                    "enabled": True,
                    "config": {"token": "LEGACY_BARK_TOK_V20"},
                }
            ],
            "profiles": [
                {
                    "name": "legacy_default",
                    "description": "v2.0 旧分组",
                    "channel_ids": ["ch_legacy_bark"],
                }
            ],
            "rules": [
                {
                    "id": "rule_v20",
                    "name": "旧版规则",
                    "enabled": True,
                    "match_field": "title",
                    "match_type": "contains",
                    "pattern": "OLD",
                    "action": "drop",
                }
            ],
            "watchdogs": [
                {
                    "id": "wd_v20",
                    "slug": "legacy-cron",
                    "name": "旧版看门狗",
                    "enabled": True,
                    "interval_seconds": 600,
                }
            ],
            "settings": {
                "dnd_enabled": True,
                "dnd_start": "22:30",
                "dnd_end": "07:30",
                "dedup_window_seconds": 30,
            },
            "agent_config": {
                "agent_enabled": False,
                "agent_mode": "llm_api",
                "agent_base_url": "https://api.openai.com/v1",
                "agent_api_key": "sk-legacy-v20",
                "agent_model": "gpt-4o-mini",
            },
        }

        v20_counts = self.bm3.import_backup(legacy_v20_bundle, mode="replace")
        self.assertEqual(v20_counts["channels"], 1)
        self.assertEqual(v20_counts["profiles"], 1)
        self.assertEqual(v20_counts["rules"], 1)
        self.assertEqual(v20_counts["watchdogs"], 1)
        self.assertEqual(v20_counts["runbooks"], 0)
        self.assertEqual(v20_counts["watchers"], 0)
        self.assertEqual(v20_counts["mcp_guard_upstreams"], 0)

        ch_leg = self.storage3.get_channel("ch_legacy_bark")
        assert ch_leg is not None
        self.assertEqual(ch_leg.config["token"], "LEGACY_BARK_TOK_V20")
        self.assertTrue(self.storage3.get_setting("dnd_enabled"))
        self.assertEqual(load_agent_config(self.storage3).agent_api_key, "sk-legacy-v20")
        # Pre-existing v2.1 runbook untouched because v2.0 bundle omitted "runbooks"
        self.assertIsNotNone(self.storage3.get_runbook("rb_preexisting_v21"))


# ===========================================================================
# 5. Progressive Desktop UI Static & Endpoint Connectivity Audit
# ===========================================================================


class TestStage10ProgressiveUIAndEndpoints(unittest.IsolatedAsyncioTestCase):
    """Stage 10.4 / 10.5: Progressive UI static integrity (zero CDN, zero dup IDs) & endpoint audit."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.storage = OmniPushStorage(self.tmp_root / "stage10_ui_audit.db")
        self.app = create_app(storage=self.storage)
        self.media_manager = MediaManager(
            storage=self.storage, media_dir=self.tmp_root / "media"
        )
        self.app.state.media_manager = self.media_manager
        self.app.state.engine.media_manager = self.media_manager

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 51050)),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmpdir.cleanup()

    async def test_index_html_progressive_sections_ids_no_cdn_no_dups_no_push_py(
        self,
    ) -> None:
        resp = await self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers.get("content-type", "").lower())
        html_text = resp.text

        # All 4 progressive sidebar navigation sections (updated to Stage 11 plain-language labels)
        for section_label in (
            "日常收发",
            "自动盯梢（免写代码）",
            "手机互动与 AI 助手（选配）",
            "记录与安全",
        ):
            self.assertIn(section_label, html_text)

        # Required Stage 7~10 DOM element IDs
        required_ids = (
            "view-bridges",
            "btn-wechat-qr-bind",
            "watchers-list-container",
            "runbooks-list-container",
            "mcp-upstreams-list-container",
            "apptokens-list-container",
            "topics-list-container",
            "pg-media-dropzone",
        )
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', html_text)

        # Zero external CDN <script> or <link> assets (100% local static)
        script_srcs = re.findall(
            r"""<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""",
            html_text,
            flags=re.IGNORECASE,
        )
        link_hrefs = re.findall(
            r"""<link\b[^>]*\bhref\s*=\s*["']([^"']+)["']""",
            html_text,
            flags=re.IGNORECASE,
        )
        self.assertGreaterEqual(len(script_srcs), 1)
        self.assertGreaterEqual(len(link_hrefs), 1)
        for asset_url in script_srcs + link_hrefs:
            lower_u = asset_url.strip().lower()
            self.assertFalse(
                lower_u.startswith(("http://", "https://", "//")),
                f"External CDN asset detected in index.html: {asset_url}",
            )

        # Zero duplicate id="..." attributes across the entire HTML document
        all_ids = re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", html_text)
        seen: set[str] = set()
        duplicates: List[str] = []
        for elem_id in all_ids:
            if elem_id in seen:
                duplicates.append(elem_id)
            seen.add(elem_id)
        self.assertEqual(
            duplicates,
            [],
            f"Duplicate HTML id attributes found in index.html: {duplicates}",
        )

        # Zero legacy `push.py` references
        self.assertNotIn("push.py", html_text.lower())

    async def test_static_app_js_and_styles_css_integrity(self) -> None:
        js_resp = await self.client.get("/static/app.js")
        self.assertEqual(js_resp.status_code, 200)
        js_text = js_resp.text

        # Pure-JS local QR SVG generator (zero CDN)
        self.assertIn("generateQrSvg", js_text)
        # Stage 7~10 API hooks present in frontend logic
        for api_hook in (
            "/api/v1/stats",
            "/api/v1/app-tokens",
            "/api/v1/topics",
            "/api/v1/bridges/status",
            "/api/v1/bridges/wechat-clawbot/qrcode",
            "/api/v1/watchers",
            "/api/v1/runbooks",
            "/api/v1/mcp-guard/upstreams",
            "/api/v1/escalations",
        ):
            self.assertIn(api_hook, js_text)

        css_resp = await self.client.get("/static/styles.css")
        self.assertEqual(css_resp.status_code, 200)
        css_text = css_resp.text
        self.assertIn('data-theme="light"', css_text)
        self.assertIn('data-theme="dark"', css_text)
        for css_selector in (
            ".bridges-grid",
            ".bridge-card",
            ".qr-svg-frame",
            ".media-dropzone",
            ".guard-rule-row",
            ".optin-box",
            ".overview-strip",
        ):
            self.assertIn(css_selector, css_text)

    async def test_all_new_stage7_to_stage10_get_endpoints_connectivity(self) -> None:
        # 1. /api/v1/stats
        stats_resp = await self.client.get("/api/v1/stats")
        self.assertEqual(stats_resp.status_code, 200)
        stats = stats_resp.json()
        self.assertIsInstance(stats, dict)
        for key in (
            "total_pushes",
            "watchers_count",
            "watchers_active_count",
            "bridges_online_count",
            "dedup_suppressed_today",
            "runbooks_count",
            "topics_count",
            "app_tokens_count",
            "mcp_upstreams_count",
            "escalations_pending_count",
        ):
            self.assertIn(key, stats)

        # 2. /api/v1/bridges/status
        bridges_resp = await self.client.get("/api/v1/bridges/status")
        self.assertEqual(bridges_resp.status_code, 200)
        bridges_data = bridges_resp.json()
        self.assertIsInstance(bridges_data, dict)
        for top_key in ("telegram", "tunnel", "chatops_enabled", "bridges"):
            self.assertIn(top_key, bridges_data)
        for bridge_name in (
            "wechat_clawbot",
            "wecom_aibot",
            "dingtalk_stream",
            "feishu_ws",
            "onebot_ws",
        ):
            self.assertIn(bridge_name, bridges_data["bridges"])

        # 3. Collection GET endpoints returning JSON lists
        for list_endpoint in (
            "/api/v1/app-tokens",
            "/api/v1/topics",
            "/api/v1/watchers",
            "/api/v1/runbooks",
            "/api/v1/mcp-guard/upstreams",
            "/api/v1/escalations",
        ):
            resp = await self.client.get(list_endpoint)
            self.assertEqual(
                resp.status_code,
                200,
                f"Expected HTTP 200 from {list_endpoint}, got {resp.status_code}",
            )
            self.assertIsInstance(resp.json(), list)

        # 4. Backup export endpoint reflects schema_version 2.1
        exp_resp = await self.client.get("/api/v1/backup/export?include_secrets=false")
        self.assertEqual(exp_resp.status_code, 200)
        exp_data = exp_resp.json()
        self.assertEqual(exp_data["schema_version"], "2.1")
        for v21_key in (
            "app_tokens",
            "topics",
            "topic_subscribers",
            "watchers",
            "runbooks",
            "mcp_guard_upstreams",
        ):
            self.assertIn(v21_key, exp_data)


if __name__ == "__main__":
    unittest.main()
