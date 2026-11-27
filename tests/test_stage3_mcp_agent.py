from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx

from omnipush import (
    ChannelDeliveryResult,
    ChannelInstance,
    MessageLevel,
    OmniPushEngine,
    OmniPushStorage,
    PushMessage,
)
from omnipush.agent import (
    AgentConfig,
    AgentOrchestrator,
    DiagnosticToolkit,
    LLMApiAnalyzer,
)
from omnipush.channels.domestic import DingTalkChannel
from omnipush.mcp import OmniPushMCPServer
from omnipush.server import ApprovalManager, SECRET_MASK, create_app


class _Stage3TestBase(unittest.IsolatedAsyncioTestCase):
    """Shared async test fixture with isolated SQLite DB, temp log dir, mock DingTalk channel, and FastAPI app."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp_dir.name)
        self.db_path = self.tmp_path / "test_stage3.db"
        self.allowed_log_dir = self.tmp_path / "safe_logs"
        self.allowed_log_dir.mkdir(parents=True, exist_ok=True)
        self.outside_dir = self.tmp_path / "outside_secrets"
        self.outside_dir.mkdir(parents=True, exist_ok=True)

        self.storage = OmniPushStorage(self.db_path)
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )

        self.llm_requests: List[Dict[str, Any]] = []
        self._llm_handler = self._default_llm_mock_handler
        self.mock_http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(self._dispatch_mock_http)
        )

        self.agent_orchestrator = AgentOrchestrator(
            storage=self.storage,
            engine=self.engine,
            http_client=self.mock_http_client,
        )
        self.mcp_server = OmniPushMCPServer(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            agent_orchestrator=self.agent_orchestrator,
            standalone_stdio=False,
        )
        self.app = create_app(
            engine=self.engine,
            storage=self.storage,
            approval_manager=self.approval_manager,
            agent_orchestrator=self.agent_orchestrator,
            mcp_server=self.mcp_server,
        )

        self.delivered_messages: List[Tuple[str, PushMessage]] = []

        async def _fake_dingtalk_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.delivered_messages.append((channel_id, msg))
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="dingtalk",
                success=True,
                status_code=200,
                raw_response={"errcode": 0, "errmsg": "ok"},
            )

        self._p_dingtalk = patch.object(
            DingTalkChannel, "_do_send", side_effect=_fake_dingtalk_send
        )
        self._p_dingtalk.start()

        self.storage.save_channel(
            ChannelInstance(
                id="ch_dt_main",
                channel_type="dingtalk",
                name="主告警钉钉群",
                enabled=True,
                config={"token": "dt_tok_stage3", "secret": "dt_sec_stage3"},
            )
        )

        self.local_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 55123)),
            base_url="http://testserver",
        )
        self.remote_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("198.51.100.42", 55124)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.agent_orchestrator.shutdown(cancel_running=True)
        self.app.state.mcp_sse_hub.shutdown()
        self.app.state.sse_hub.shutdown()
        self.approval_manager.shutdown()
        await self.local_client.aclose()
        await self.remote_client.aclose()
        await self.mock_http_client.aclose()
        self._p_dingtalk.stop()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def _dispatch_mock_http(self, request: httpx.Request) -> httpx.Response:
        return await self._llm_handler(request)

    async def _default_llm_mock_handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            self.llm_requests.append(
                {
                    "url": str(request.url),
                    "headers": dict(request.headers),
                    "body": body,
                }
            )
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-default",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "### 1. 根因定位\n数据库连接池耗尽。\n\n"
                                    "### 2. 影响等级与范围\nP1 核心交易受阻。\n\n"
                                    "### 3. 排查与修复建议\n扩容连接池并排查慢 SQL。"
                                ),
                            },
                        }
                    ],
                },
            )
        if str(request.url) == "https://status.example.com/health":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json", "Server": "nginx"},
                json={"status": "healthy"},
            )
        return httpx.Response(404, json={"error": "not found"})


class TestStage3LLMApiAndSandbox(_Stage3TestBase):
    """1 & 2. LLM API ReAct tool-calling loop, 400 fallback, and sandbox security boundaries."""

    async def test_llm_react_tool_calling_loop_and_persistence(self) -> None:
        # Seed historical alert so `search_similar_alerts` finds real context
        past_msg = PushMessage(
            id="msg_hist_redis_01",
            title="Redis OOM maxmemory reached",
            content="ERR command not allowed when used memory > 'maxmemory'",
            level=MessageLevel.ERROR,
        )
        past_rep = await self.engine.dispatch(past_msg)
        self.assertTrue(past_rep.overall_success)
        self.storage.update_agent_analysis(
            past_msg.id, "历史结论：大 Key 缓存未设置 TTL 导致内存打满。"
        )

        # Create a log file inside the whitelisted log directory
        app_log = self.allowed_log_dir / "order_service.log"
        app_log.write_text(
            "\n".join(
                [
                    "2026-11-26 09:00:01 INFO Starting worker...",
                    "2026-11-26 09:05:11 WARN Redis latency spike 180ms",
                    "2026-11-26 09:05:12 ERROR OOM command not allowed on key session:bulk_dump",
                ]
            ),
            encoding="utf-8",
        )

        call_counter = 0

        async def _react_llm_handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_counter
            body = json.loads(request.content.decode("utf-8"))
            self.llm_requests.append(body)
            call_counter += 1

            if call_counter == 1:
                # Round 1: LLM requests `read_log_tail` + `search_similar_alerts` + `get_system_snapshot`
                self.assertIn("tools", body)
                return httpx.Response(
                    200,
                    json={
                        "id": "chatcmpl-round-1",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "call_log_1",
                                            "type": "function",
                                            "function": {
                                                "name": "read_log_tail",
                                                "arguments": json.dumps(
                                                    {
                                                        "file_path": str(app_log),
                                                        "max_lines": 10,
                                                    }
                                                ),
                                            },
                                        },
                                        {
                                            "id": "call_hist_2",
                                            "type": "function",
                                            "function": {
                                                "name": "search_similar_alerts",
                                                "arguments": json.dumps(
                                                    {"query": "maxmemory", "limit": 3}
                                                ),
                                            },
                                        },
                                        {
                                            "id": "call_sys_3",
                                            "type": "function",
                                            "function": {
                                                "name": "get_system_snapshot",
                                                "arguments": "{}",
                                            },
                                        },
                                    ],
                                },
                            }
                        ],
                    },
                )

            # Round 2: Verify tool outputs were fed back into `messages`, return final Markdown diagnosis
            roles = [m["role"] for m in body["messages"]]
            self.assertEqual(roles.count("tool"), 3)
            tool_payloads = [
                json.loads(m["content"])
                for m in body["messages"]
                if m["role"] == "tool"
            ]
            self.assertTrue(tool_payloads[0]["ok"])
            self.assertIn("session:bulk_dump", tool_payloads[0]["content"])
            self.assertEqual(tool_payloads[1]["count"], 1)
            self.assertIn("大 Key", tool_payloads[1]["matches"][0]["agent_analysis"])
            self.assertIn("python_version", tool_payloads[2])

            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-round-2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "### 1. 根因定位\n`session:bulk_dump` 触发 Redis OOM。\n\n"
                                    "### 2. 影响等级与范围\n高危，订单写入受阻。\n\n"
                                    "### 3. 排查与修复建议\n清理 `session:bulk_dump` 并补充过期策略。"
                                ),
                            },
                        }
                    ],
                },
            )

        self._llm_handler = _react_llm_handler

        self.agent_orchestrator.update_config(
            {
                "agent_enabled": True,
                "agent_mode": "llm_api",
                "agent_api_key": "sk-test-react-key",
                "agent_base_url": "https://llm.mock.local/v1",
                "agent_model": "deepseek-chat",
                "agent_allowed_log_dirs": [str(self.allowed_log_dir)],
                "agent_push_followup": False,
            }
        )

        incoming = PushMessage(
            id="msg_live_redis_02",
            title="生产 Redis 写入失败告警",
            content="OOM command not allowed when used memory > maxmemory",
            level=MessageLevel.ERROR,
        )
        await self.engine.dispatch(incoming)
        await self.agent_orchestrator.wait_pending()

        hist = self.storage.get_history("msg_live_redis_02")
        self.assertIsNotNone(hist)
        assert hist is not None
        self.assertIn("session:bulk_dump", hist["agent_analysis"])

        logs = self.storage.list_agent_logs(message_id="msg_live_redis_02")
        event_types = [entry["event_type"] for entry in logs]
        self.assertIn("agent.started", event_types)
        self.assertEqual(event_types.count("agent.tool_call"), 3)
        self.assertIn("agent.completed", event_types)

    async def test_llm_400_no_tools_support_graceful_fallback_and_ollama_keyless(self) -> None:
        attempts = 0

        async def _no_tools_ollama_handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            body = json.loads(request.content.decode("utf-8"))
            # Keyless local Ollama URL must automatically populate Bearer "ollama"
            self.assertEqual(request.headers.get("authorization"), "Bearer ollama")
            if "tools" in body:
                return httpx.Response(
                    400,
                    json={"error": {"message": "model does not support tools"}},
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "### 根因定位\n纯 Prompt 降级推理成功（本地 Ollama）。",
                            }
                        }
                    ]
                },
            )

        self._llm_handler = _no_tools_ollama_handler

        cfg = AgentConfig(
            agent_mode="auto",
            agent_base_url="http://127.0.0.1:11434/v1",
            agent_api_key="",
            agent_model="qwen2.5:7b",
            agent_enable_tools=True,
        )
        analyzer = LLMApiAnalyzer(
            storage=self.storage, http_client=self.mock_http_client
        )
        msg = PushMessage(id="msg_ollama_fallback", title="CPU 飙升", content="Load > 16")
        res = await analyzer.analyze(msg, cfg)

        self.assertEqual(attempts, 2)
        self.assertTrue(res.success)
        self.assertIn("纯 Prompt 降级推理成功", res.analysis)
        fallback_logs = self.storage.list_agent_logs(
            message_id="msg_ollama_fallback", event_type="agent.tools_fallback"
        )
        self.assertEqual(len(fallback_logs), 1)

    async def test_sandbox_security_boundaries_path_traversal_and_ssrf(self) -> None:
        secret_file = self.outside_dir / "credentials.env"
        secret_file.write_text("AWS_SECRET=SUPER_CONFIDENTIAL", encoding="utf-8")
        safe_file = self.allowed_log_dir / "app.log"
        safe_file.write_text("INFO healthy line", encoding="utf-8")

        # 1) Empty whitelist denies everything (even safe_file)
        tk_empty = DiagnosticToolkit(
            storage=self.storage,
            allowed_log_dirs=[],
            http_client=self.mock_http_client,
        )
        denied_empty = tk_empty.read_log_tail(str(safe_file))
        self.assertFalse(denied_empty["ok"])

        # 2) Whitelisted toolkit blocks direct outside path AND `../` path traversal
        tk = DiagnosticToolkit(
            storage=self.storage,
            allowed_log_dirs=[str(self.allowed_log_dir)],
            http_client=self.mock_http_client,
        )
        denied_outside = tk.read_log_tail(str(secret_file))
        self.assertFalse(denied_outside["ok"])

        traversal_path = str(self.allowed_log_dir / ".." / "outside_secrets" / "credentials.env")
        denied_traversal = tk.read_log_tail(traversal_path)
        self.assertFalse(denied_traversal["ok"])
        self.assertNotIn("SUPER_CONFIDENTIAL", json.dumps(denied_traversal))

        allowed_ok = tk.read_log_tail(str(safe_file))
        self.assertTrue(allowed_ok["ok"])
        self.assertIn("INFO healthy line", allowed_ok["content"])

        # 3) SSRF & Cloud Metadata interception on `probe_http_endpoint`
        blocked_urls = [
            "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
            "http://100.100.100.200/latest/meta-data/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://127.0.0.1:8765/api/v1/settings",
            "http://localhost:8000/admin",
            "http://192.168.1.10/internal",
            "http://10.0.0.5/secret",
            "file:///etc/passwd",
        ]
        for bad_url in blocked_urls:
            probe_res = await tk.probe_http_endpoint(bad_url)
            self.assertFalse(probe_res["ok"], f"Expected {bad_url} to be blocked!")
            self.assertTrue(probe_res.get("blocked"), f"Expected blocked=True for {bad_url}")

        # Safe public HTTPS endpoint succeeds via mock client
        good_probe = await tk.probe_http_endpoint("https://status.example.com/health")
        self.assertTrue(good_probe["ok"])
        self.assertEqual(good_probe["status_code"], 200)


class TestStage3CLIAgentAndDispatchStrategies(_Stage3TestBase):
    """3 & 4. CLI Agent subprocess safety/timeout, async_followup anti-loop, and inline_enrich."""

    async def test_cli_agent_subprocess_args_stdin_env_injection_safety_and_timeout(self) -> None:
        # Real Python one-liner reading both stdin JSON and OMNIPUSH_ALERT_JSON + CLI arg placeholders
        py_script = (
            "import json, os, sys; "
            "stdin_data = json.loads(sys.stdin.read()); "
            "env_data = json.loads(os.environ['OMNIPUSH_ALERT_JSON']); "
            "assert stdin_data['message_id'] == env_data['message_id']; "
            "print('### CLI 诊断成功\\n' + f\"ID={sys.argv[1]} | LVL={sys.argv[2]} | TITLE={ stdin_data['title'] }\")"
        )
        self.agent_orchestrator.update_config(
            {
                "agent_enabled": False,  # Global disabled, verify manual/analyze=True still works!
                "agent_mode": "cli",
                "agent_cli_command": [
                    sys.executable,
                    "-c",
                    py_script,
                    "{message_id}",
                    "{level}",
                ],
                "agent_cli_timeout": 10.0,
            }
        )

        # Include dangerous shell metacharacters and curly braces in title & content
        dangerous_msg = PushMessage(
            id="msg_cli_inj_01",
            title='Alert "; echo PWNED && calc.exe | $(whoami) {unmatched_brace}',
            content="Body with `backticks` & $ENV_VAR ; rm -rf / {dict_key: 1}",
            level=MessageLevel.CRITICAL,
        )
        res = await self.agent_orchestrator.analyze_message(
            dangerous_msg, push_followup=False
        )
        self.assertTrue(res.success, f"CLI analysis failed: {res.error}")
        self.assertEqual(res.engine, "cli")
        self.assertIn("ID=msg_cli_inj_01 | LVL=critical", res.analysis)
        self.assertIn("echo PWNED && calc.exe", res.analysis)

        # Also verify string command parsing via `shlex.split` on Windows/POSIX
        quoted_exec = f'"{sys.executable}" -c "import sys, json; d=json.loads(sys.stdin.read()); print(\'SHLEX_OK:\' + d[\'level\'])"'
        self.agent_orchestrator.update_config({"agent_cli_command": quoted_exec})
        res_str_cmd = await self.agent_orchestrator.analyze_message(
            dangerous_msg, push_followup=False
        )
        self.assertTrue(res_str_cmd.success, f"String CLI command failed: {res_str_cmd.error}")
        self.assertIn("SHLEX_OK:critical", res_str_cmd.analysis)

        # Verify slow CLI script triggers strict timeout kill & cleanup without hanging
        self.agent_orchestrator.update_config(
            {
                "agent_cli_command": [
                    sys.executable,
                    "-c",
                    "import time; time.sleep(15)",
                ],
                "agent_cli_timeout": 0.2,
            }
        )
        timeout_msg = PushMessage(
            id="msg_cli_timeout_01",
            title="Slow CLI Test",
            content="Should timeout cleanly",
            level=MessageLevel.ERROR,
        )
        res_timeout = await self.agent_orchestrator.analyze_message(
            timeout_msg, push_followup=False
        )
        self.assertFalse(res_timeout.success)
        self.assertIn("timed out", (res_timeout.error or "").lower())
        timeout_logs = self.storage.list_agent_logs(
            message_id="msg_cli_timeout_01", event_type="agent.timeout"
        )
        self.assertEqual(len(timeout_logs), 1)

    async def test_async_followup_auto_trigger_and_anti_infinite_loop(self) -> None:
        self.agent_orchestrator.update_config(
            {
                "agent_enabled": True,
                "agent_mode": "llm_api",
                "agent_api_key": "sk-followup-test",
                "agent_base_url": "https://llm.mock.local/v1",
                "agent_dispatch_strategy": "async_followup",
                "agent_push_followup": True,
            }
        )

        # 1) Normal INFO message does NOT trigger AI Agent
        info_rep = await self.engine.dispatch(
            PushMessage(title="日常巡检正常", content="All green", level=MessageLevel.INFO)
        )
        await self.agent_orchestrator.wait_pending()
        self.assertTrue(info_rep.overall_success)
        self.assertEqual(len(self.llm_requests), 0)
        self.assertEqual(len(self.delivered_messages), 1)

        # 2) ERROR message triggers background AI Agent -> updates DB -> pushes `🤖 [AI 诊断]` follow-up
        #    AND follow-up MUST NOT trigger a second recursive Agent run!
        self.delivered_messages.clear()
        err_msg = PushMessage(
            id="msg_err_loop_guard",
            title="核心支付网关 502 Bad Gateway",
            content="upstream prematurely closed connection while reading response header",
            level=MessageLevel.ERROR,
        )
        err_rep = await self.engine.dispatch(err_msg)
        self.assertTrue(err_rep.overall_success)

        await self.agent_orchestrator.wait_pending()
        # Give event loop a tick to confirm zero secondary tasks were scheduled
        await asyncio.sleep(0.03)
        await self.agent_orchestrator.wait_pending()

        self.assertEqual(
            len(self.llm_requests),
            1,
            "LLM must be invoked exactly ONCE (no follow-up recursion)!",
        )
        self.assertEqual(
            len(self.delivered_messages),
            2,
            "Expected original alert + exactly 1 AI diagnosis follow-up push!",
        )

        orig_pushed = self.delivered_messages[0][1]
        followup_pushed = self.delivered_messages[1][1]
        self.assertEqual(orig_pushed.id, "msg_err_loop_guard")
        self.assertEqual(followup_pushed.title, "🤖 [AI 诊断] 核心支付网关 502 Bad Gateway")
        self.assertEqual(followup_pushed.source, "agent_followup")
        self.assertFalse(followup_pushed.analyze)
        self.assertTrue(followup_pushed.extra.get("skip_agent"))

        saved_hist = self.storage.get_history("msg_err_loop_guard")
        self.assertIsNotNone(saved_hist)
        assert saved_hist is not None
        self.assertIn("数据库连接池耗尽", saved_hist["agent_analysis"])

    async def test_inline_enrich_strategy_and_failure_non_blocking_safety(self) -> None:
        self.agent_orchestrator.update_config(
            {
                "agent_enabled": True,
                "agent_mode": "llm_api",
                "agent_api_key": "sk-inline-test",
                "agent_base_url": "https://llm.mock.local/v1",
                "agent_dispatch_strategy": "inline_enrich",
                "agent_push_followup": True,
            }
        )

        msg = PushMessage(
            id="msg_inline_01",
            title="Kubernetes Pod CrashLoopBackOff",
            content="Back-off restarting failed container api-server",
            level=MessageLevel.CRITICAL,
        )
        rep = await self.engine.dispatch(msg)
        await self.agent_orchestrator.wait_pending()

        self.assertTrue(rep.overall_success)
        self.assertIsNotNone(rep.agent_analysis)
        self.assertIn("根因定位", rep.agent_analysis or "")
        # Delivered single enriched notification (no separate follow-up push)
        self.assertEqual(len(self.delivered_messages), 1)
        delivered_body = self.delivered_messages[0][1].content
        self.assertIn("AI 智能诊断摘要", delivered_body)
        self.assertIn("数据库连接池耗尽", delivered_body)

        # Now simulate LLM HTTP 500 error: original push MUST still succeed unblocked!
        async def _broken_llm(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="Upstream LLM outage")

        self._llm_handler = _broken_llm
        self.delivered_messages.clear()

        msg2 = PushMessage(
            id="msg_inline_resilient_02",
            title="磁盘空间不足告警",
            content="/dev/sda1 96% used",
            level=MessageLevel.ERROR,
        )
        rep2 = await self.engine.dispatch(msg2)
        self.assertTrue(rep2.overall_success)
        self.assertIsNone(rep2.agent_analysis)
        self.assertEqual(len(self.delivered_messages), 1)
        self.assertEqual(self.delivered_messages[0][1].content, "/dev/sda1 96% used")


class TestStage3MCPTransportsAndHumanApproval(_Stage3TestBase):
    """5 & 6. MCP Streamable HTTP, HTTP+SSE, Bidirectional ask_human_decision, and real stdio subprocess."""

    async def test_mcp_streamable_http_full_protocol_and_ask_human_decision_loop(self) -> None:
        # Configure AI Agent so `trigger_agent_diagnosis` tool also works end-to-end
        self.agent_orchestrator.update_config(
            {
                "agent_mode": "llm_api",
                "agent_api_key": "sk-mcp-diag",
                "agent_base_url": "https://llm.mock.local/v1",
            }
        )

        # 1) initialize (both 2024-11-05 and 2025-03-26)
        init_resp = await self.local_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "clientInfo": {"name": "test-ide", "version": "1.0"},
                },
            },
        )
        self.assertEqual(init_resp.status_code, 200)
        init_body = init_resp.json()
        self.assertEqual(init_body["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init_body["result"]["serverInfo"]["name"], "omnipush-mcp")
        self.assertIn("tools", init_body["result"]["capabilities"])

        # 2) notifications/initialized (no `id` -> 202 Accepted)
        notif_resp = await self.local_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        self.assertEqual(notif_resp.status_code, 202)

        # 3) tools/list -> all 7 tools present (Stage 3 6 tools + Stage 8 ask_human_input)
        tools_resp = await self.local_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        tool_names = {t["name"] for t in tools_resp.json()["result"]["tools"]}
        self.assertEqual(
            tool_names,
            {
                "send_notification",
                "ask_human_decision",
                "ask_human_input",
                "list_push_channels",
                "get_recent_notifications",
                "flush_dnd_digest",
                "trigger_agent_diagnosis",
            },
        )

        # 4) send_notification + get_recent_notifications + list_push_channels (masked!)
        send_call = await self.local_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "send_notification",
                    "arguments": {
                        "title": "MCP 部署完成",
                        "content": "v2.0.0 已成功发布到预发环境",
                        "level": "success",
                    },
                },
            },
        )
        send_result = json.loads(send_call.json()["result"]["content"][0]["text"])
        self.assertTrue(send_result["overall_success"])
        sent_msg_id = send_result["message_id"]

        ch_call = await self.local_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "list_push_channels", "arguments": {}},
            },
        )
        ch_data = json.loads(ch_call.json()["result"]["content"][0]["text"])
        self.assertEqual(ch_data["channels"][0]["config"]["token"], SECRET_MASK)

        # 5) resources/read & prompts/get
        for uri in (
            "omnipush://stats",
            "omnipush://channels",
            "omnipush://history/recent",
            "omnipush://approvals/pending",
        ):
            r_resp = await self.local_client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": f"res-{uri}",
                    "method": "resources/read",
                    "params": {"uri": uri},
                },
            )
            self.assertEqual(r_resp.status_code, 200)
            contents = r_resp.json()["result"]["contents"]
            self.assertEqual(contents[0]["uri"], uri)
            parsed_res_json = json.loads(contents[0]["text"])
            self.assertIsNotNone(parsed_res_json)

        prompt_resp = await self.local_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 5,
                "method": "prompts/get",
                "params": {
                    "name": "alert_triage_summary",
                    "arguments": {"title": "DB 死锁", "content": "Deadlock found", "level": "error"},
                },
            },
        )
        self.assertIn(
            "DB 死锁",
            prompt_resp.json()["result"]["messages"][0]["content"]["text"],
        )

        # 6) trigger_agent_diagnosis on sent_msg_id
        diag_call = await self.local_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "trigger_agent_diagnosis",
                    "arguments": {"message_id": sent_msg_id},
                },
            },
        )
        diag_data = json.loads(diag_call.json()["result"]["content"][0]["text"])
        self.assertTrue(diag_data["success"])

        # 7) Crown Jewel: `ask_human_decision` suspends until mobile `/approve/{token}/decide` is clicked!
        self.delivered_messages.clear()
        ask_task = asyncio.create_task(
            self.local_client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "tools/call",
                    "params": {
                        "name": "ask_human_decision",
                        "arguments": {
                            "title": "生产数据库迁移审批",
                            "description": "即将执行 `ALTER TABLE orders` 变更，请确认。",
                            "options": ["approve", "reject"],
                            "requester": "claude-code-agent",
                            "timeout_seconds": 15,
                        },
                    },
                },
            )
        )

        # Wait until the approval push notification is dispatched
        for _ in range(50):
            if self.delivered_messages:
                break
            await asyncio.sleep(0.02)

        self.assertEqual(len(self.delivered_messages), 1)
        approval_push = self.delivered_messages[0][1]
        self.assertIsNotNone(approval_push.url)
        match = re.search(r"/approve/([^/?#]+)", approval_push.url or "")
        self.assertIsNotNone(match)
        assert match is not None
        token = match.group(1)

        # Task must still be suspended waiting for human action
        self.assertFalse(ask_task.done())

        # Mobile user opens `/approve/{token}` (no API key required on public mobile link)
        page_resp = await self.remote_client.get(f"/approve/{token}")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("生产数据库迁移审批", page_resp.text)

        # Mobile user clicks Approve with remark
        decide_resp = await self.remote_client.post(
            f"/approve/{token}/decide",
            json={"decision": "approve", "comment": "窗口期核验无误，准许执行"},
        )
        self.assertEqual(decide_resp.status_code, 200)

        # `ask_human_decision` wakes up immediately and returns human decision + comment!
        mcp_ask_resp = await asyncio.wait_for(ask_task, timeout=2.0)
        self.assertEqual(mcp_ask_resp.status_code, 200)
        ask_payload = json.loads(
            mcp_ask_resp.json()["result"]["content"][0]["text"]
        )
        self.assertTrue(ask_payload["approved"])
        self.assertEqual(ask_payload["status"], "approved")
        self.assertEqual(ask_payload["decision"], "approve")
        self.assertEqual(ask_payload["comment"], "窗口期核验无误，准许执行")
        self.assertFalse(ask_payload["timed_out"])

    async def test_standalone_stdio_gateway_delegation_and_ephemeral_fallback(self) -> None:
        # Branch A: Gateway offline -> spins up temporary local HTTP approval listener (`127.0.0.1:<port>`)
        standalone_offline = OmniPushMCPServer(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            agent_orchestrator=self.agent_orchestrator,
            standalone_stdio=True,
            http_client=self.mock_http_client,  # Mock probe returns 404 -> offline immediately
        )
        self.delivered_messages.clear()

        with patch.dict(
            os.environ, {"OMNIPUSH_SERVER_URL": "http://gateway.offline.local"}, clear=False
        ):
            call_task = asyncio.create_task(
                standalone_offline.handle_raw_payload(
                    {
                        "jsonrpc": "2.0",
                        "id": "ephem-1",
                        "method": "tools/call",
                        "params": {
                            "name": "ask_human_decision",
                            "arguments": {
                                "title": "独立 stdio 临时审批监听验证",
                                "timeout_seconds": 10,
                            },
                        },
                    }
                )
            )

            for _ in range(80):
                if self.delivered_messages:
                    break
                await asyncio.sleep(0.01)

            self.assertEqual(len(self.delivered_messages), 1)
            ephemeral_url = self.delivered_messages[0][1].url or ""
            self.assertTrue(ephemeral_url.startswith("http://127.0.0.1:"))

            from omnipush.channels.base import get_shared_ssl_context

            async with httpx.AsyncClient(
                timeout=5.0, verify=get_shared_ssl_context()
            ) as real_http:
                html_res = await real_http.get(ephemeral_url)
                self.assertEqual(html_res.status_code, 200)
                self.assertIn("独立 stdio 临时审批监听验证", html_res.text)

                dec_res = await real_http.post(
                    f"{ephemeral_url}/decide",
                    json={"decision": "approve", "comment": "临时端口审批通过"},
                )
                self.assertEqual(dec_res.status_code, 200)

            rpc_out = await asyncio.wait_for(call_task, timeout=3.0)
            assert isinstance(rpc_out, dict)
            parsed = json.loads(rpc_out["result"]["content"][0]["text"])
            self.assertTrue(parsed["approved"])
            self.assertEqual(parsed["comment"], "临时端口审批通过")
            self.assertEqual(parsed["via"], "ephemeral_local_http")

        # Branch B: Gateway online -> delegates `/api/v1/approvals` directly to live gateway
        standalone_online = OmniPushMCPServer(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            agent_orchestrator=self.agent_orchestrator,
            standalone_stdio=True,
            http_client=self.local_client,
        )
        self.delivered_messages.clear()

        with patch.dict(
            os.environ, {"OMNIPUSH_SERVER_URL": "http://testserver"}, clear=False
        ):
            gw_task = asyncio.create_task(
                standalone_online.handle_raw_payload(
                    {
                        "jsonrpc": "2.0",
                        "id": "gw-1",
                        "method": "tools/call",
                        "params": {
                            "name": "ask_human_decision",
                            "arguments": {
                                "title": "常驻网关代理审批验证",
                                "timeout_seconds": 10,
                            },
                        },
                    }
                )
            )
            for _ in range(80):
                if self.delivered_messages:
                    break
                await asyncio.sleep(0.01)

            gw_approval_url = self.delivered_messages[0][1].url or ""
            self.assertTrue(gw_approval_url.startswith("http://testserver/approve/"))
            gw_token = gw_approval_url.rsplit("/", 1)[-1]

            await self.remote_client.post(
                f"/approve/{gw_token}/decide",
                json={"decision": "reject", "comment": "风险过高暂缓"},
            )
            gw_out = await asyncio.wait_for(gw_task, timeout=3.0)
            assert isinstance(gw_out, dict)
            gw_parsed = json.loads(gw_out["result"]["content"][0]["text"])
            self.assertFalse(gw_parsed["approved"])
            self.assertEqual(gw_parsed["status"], "rejected")
            self.assertEqual(gw_parsed["comment"], "风险过高暂缓")
            self.assertEqual(gw_parsed["via"], "gateway")

    async def test_mcp_sse_transport_session_and_api_key_forwarding(self) -> None:
        self.storage.set_setting("api_key", "mcp_remote_secret_888")

        # Remote client without key must be rejected on `/mcp/sse`
        unauth_sse = await self.remote_client.get("/mcp/sse")
        self.assertEqual(unauth_sse.status_code, 401)

        # Connect remote client with `?api_key=...` and `max_messages=2`
        sse_task = asyncio.create_task(
            self.remote_client.get(
                "/mcp/sse?session_id=sid_stage3_test&max_messages=2&api_key=mcp_remote_secret_888"
            )
        )

        for _ in range(50):
            if "sid_stage3_test" in self.app.state.mcp_sse_hub.list_session_ids():
                break
            await asyncio.sleep(0.01)

        # Post `initialize` and `ping` to `/mcp/messages?session_id=sid_stage3_test`
        post_init = await self.remote_client.post(
            "/mcp/messages?session_id=sid_stage3_test&api_key=mcp_remote_secret_888",
            json={
                "jsonrpc": "2.0",
                "id": 101,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            },
        )
        self.assertEqual(post_init.status_code, 202)

        post_ping = await self.remote_client.post(
            "/mcp/messages?session_id=sid_stage3_test&api_key=mcp_remote_secret_888",
            json={"jsonrpc": "2.0", "id": 102, "method": "ping"},
        )
        self.assertEqual(post_ping.status_code, 202)

        sse_resp = await asyncio.wait_for(sse_task, timeout=3.0)
        self.assertEqual(sse_resp.status_code, 200)
        raw_sse = sse_resp.text

        # First event MUST be `endpoint` preserving `session_id` and `api_key`
        self.assertIn(
            "event: endpoint\ndata: /mcp/messages?session_id=sid_stage3_test&api_key=mcp_remote_secret_888",
            raw_sse,
        )

        msg_frames: List[Dict[str, Any]] = []
        blocks = [b.strip() for b in raw_sse.split("\n\n") if b.strip()]
        for blk in blocks:
            if blk.startswith("event: message\ndata: "):
                json_part = blk.split("data: ", 1)[1]
                msg_frames.append(json.loads(json_part))

        self.assertEqual(len(msg_frames), 2)
        ids = {frame["id"] for frame in msg_frames}
        self.assertEqual(ids, {101, 102})
        self.assertEqual(self.app.state.mcp_sse_hub.active_sessions, 0)

    async def test_mcp_stdio_real_subprocess_zero_stdout_pollution(self) -> None:
        project_root = str(Path(__file__).resolve().parents[1])
        child_env = os.environ.copy()
        child_env["PYTHONPATH"] = project_root
        child_env["PYTHONIOENCODING"] = "utf-8"

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "omnipush.mcp",
            "--db",
            str(self.db_path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=project_root,
            env=child_env,
        )

        requests_lines = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05"},
                }
            ),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "list_push_channels", "arguments": {}},
                }
            ),
        ]
        stdin_bytes = ("\n".join(requests_lines) + "\n").encode("utf-8")

        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(input=stdin_bytes),
            timeout=15.0,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"omnipush.mcp exited with {proc.returncode}, stderr={stderr_bytes.decode('utf-8', 'replace')}",
        )

        stdout_text = stdout_bytes.decode("utf-8")
        lines = [ln for ln in stdout_text.splitlines() if ln.strip()]
        # Notifications produce NO frame -> exactly 3 JSON-RPC response lines
        self.assertEqual(len(lines), 3, f"Unexpected stdout lines: {lines}")

        parsed_by_id: Dict[int, Dict[str, Any]] = {}
        for ln in lines:
            obj = json.loads(ln)  # Must be 100% pure JSON with zero log prefix/suffix
            self.assertEqual(obj["jsonrpc"], "2.0")
            parsed_by_id[int(obj["id"])] = obj

        self.assertEqual(
            parsed_by_id[1]["result"]["serverInfo"]["name"], "omnipush-mcp"
        )
        self.assertEqual(len(parsed_by_id[2]["result"]["tools"]), 7)
        ch_tool_out = json.loads(parsed_by_id[3]["result"]["content"][0]["text"])
        self.assertEqual(ch_tool_out["channels_count"], 1)
        self.assertEqual(ch_tool_out["channels"][0]["config"]["secret"], SECRET_MASK)


class TestStage3RestAgentAndSnippetEndpoints(_Stage3TestBase):
    """7. REST `/api/v1/agent/config`, `/api/v1/agent/analyze`, and `/api/v1/mcp/config-snippets`."""

    async def test_agent_config_secret_masking_manual_analyze_and_mcp_snippets(self) -> None:
        # 1) Save Agent config via PUT `/api/v1/agent/config` and verify secret masking
        put_resp = await self.local_client.put(
            "/api/v1/agent/config",
            json={
                "agent_enabled": False,
                "agent_mode": "llm_api",
                "agent_base_url": "https://llm.mock.local/v1",
                "agent_api_key": "sk-prod-top-secret-777",
                "agent_model": "gpt-4o-mini",
            },
        )
        self.assertEqual(put_resp.status_code, 200)
        self.assertEqual(put_resp.json()["agent_api_key"], SECRET_MASK)

        # Updating another field while sending `"********"` preserves the real secret key!
        put_masked = await self.local_client.put(
            "/api/v1/agent/config",
            json={
                "agent_api_key": SECRET_MASK,
                "agent_model": "deepseek-reasoner",
            },
        )
        self.assertEqual(put_masked.status_code, 200)
        self.assertEqual(put_masked.json()["agent_model"], "deepseek-reasoner")
        self.assertEqual(put_masked.json()["agent_api_key"], SECRET_MASK)

        get_revealed = await self.local_client.get(
            "/api/v1/agent/config?reveal_secrets=true"
        )
        self.assertEqual(get_revealed.status_code, 200)
        self.assertEqual(get_revealed.json()["agent_api_key"], "sk-prod-top-secret-777")

        # 2) POST `/api/v1/agent/analyze` (both ad-hoc payload and existing `message_id`)
        adhoc_resp = await self.local_client.post(
            "/api/v1/agent/analyze",
            json={
                "title": "Nginx 504 Gateway Timeout",
                "content": "upstream timed out (110: Connection timed out)",
                "level": "error",
                "push_followup": False,
            },
        )
        self.assertEqual(adhoc_resp.status_code, 200)
        adhoc_data = adhoc_resp.json()
        self.assertTrue(adhoc_data["success"])
        self.assertIn("根因定位", adhoc_data["analysis"])
        self.assertTrue(len(adhoc_data["logs"]) >= 2)

        # Analyze by stored `message_id`
        push_resp = await self.local_client.post(
            "/api/v1/push",
            json={
                "title": "MySQL 主从延迟超阈值",
                "content": "Seconds_Behind_Master = 420",
                "level": "warning",
            },
        )
        msg_id = push_resp.json()["message_id"]

        by_id_resp = await self.local_client.post(
            "/api/v1/agent/analyze",
            json={"message_id": msg_id, "push_followup": False},
        )
        self.assertEqual(by_id_resp.status_code, 200)
        self.assertTrue(by_id_resp.json()["success"])
        hist_detail = await self.local_client.get(f"/api/v1/history/{msg_id}")
        self.assertIn("根因定位", hist_detail.json()["agent_analysis"])

        # 3) GET `/api/v1/mcp/config-snippets`
        snippets_resp = await self.local_client.get("/api/v1/mcp/config-snippets")
        self.assertEqual(snippets_resp.status_code, 200)
        snips = snippets_resp.json()
        self.assertEqual(snips["python_executable"], sys.executable)

        # Validate all client JSON strings parse cleanly as standard `mcpServers` objects
        for client_key in (
            "claude_desktop",
            "claude_code",
            "cursor",
            "windsurf",
            "antigravity",
        ):
            self.assertIn(client_key, snips["clients"])

        parsed_stdio = json.loads(snips["stdio"]["json"])
        self.assertEqual(
            parsed_stdio["mcpServers"]["omnipush"]["args"], ["-m", "omnipush.mcp"]
        )
        parsed_http = json.loads(snips["http"]["json"])
        self.assertTrue(
            parsed_http["mcpServers"]["omnipush"]["url"].endswith("/mcp")
        )
        parsed_sse = json.loads(snips["sse"]["json"])
        self.assertTrue(
            parsed_sse["mcpServers"]["omnipush"]["url"].endswith("/mcp/sse")
        )


if __name__ == "__main__":
    unittest.main()
