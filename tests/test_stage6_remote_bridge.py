from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from omnipush import OmniPushEngine, OmniPushStorage
from omnipush.server.approvals import ApprovalManager
from omnipush.server.auth import SECRET_MASK
from omnipush.server.remote_bridge import (
    CALLBACK_PREFIX,
    TELEGRAM_BRIDGE_SETTING_KEY,
    CloudflaredTunnelManager,
    RemoteAccessBridge,
    TelegramApprovalPoller,
    detect_cloudflared,
)


class _FakeAsyncStream:
    """In-memory async line stream simulating subprocess stdout/stderr."""

    def __init__(self, lines: List[str], keep_open_until: Optional[asyncio.Event] = None) -> None:
        self._lines = [
            (line if line.endswith("\n") else f"{line}\n").encode("utf-8")
            for line in lines
        ]
        self._idx = 0
        self._keep_open_until = keep_open_until

    async def readline(self) -> bytes:
        if self._idx < len(self._lines):
            out = self._lines[self._idx]
            self._idx += 1
            await asyncio.sleep(0)
            return out
        if self._keep_open_until is not None:
            await self._keep_open_until.wait()
        return b""


class _FakeCloudflaredProcess:
    """Simulated `cloudflared` subprocess for deterministic offline testing."""

    def __init__(self, cmd: List[str], stderr_lines: List[str]) -> None:
        self.cmd = cmd
        self.returncode: Optional[int] = None
        self._stop_ev = asyncio.Event()
        self.stdout = _FakeAsyncStream([], keep_open_until=self._stop_ev)
        self.stderr = _FakeAsyncStream(stderr_lines, keep_open_until=self._stop_ev)
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0
        self._stop_ev.set()

    def kill(self) -> None:
        self.terminated = True
        self.returncode = -9
        self._stop_ev.set()

    async def wait(self) -> int:
        await self._stop_ev.wait()
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class TestStage6RemoteBridge(unittest.IsolatedAsyncioTestCase):
    """Comprehensive unit tests for NAT-free Telegram approval bridge & Cloudflared tunnel."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "test_stage6.db"
        self.storage = OmniPushStorage(self.db_path)
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.approval_manager = ApprovalManager(
            storage=self.storage, engine=self.engine
        )

        self.tg_requests: List[Dict[str, Any]] = []
        self.queued_updates: List[Dict[str, Any]] = []

        def _mock_tg_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            method_name = path.rsplit("/", 1)[-1]
            body_json: Any = None
            if request.content:
                try:
                    body_json = json.loads(request.content.decode("utf-8"))
                except Exception:
                    body_json = request.content.decode("utf-8", errors="replace")

            self.tg_requests.append(
                {
                    "http_method": request.method,
                    "url": str(request.url),
                    "path": path,
                    "tg_method": method_name,
                    "params": dict(request.url.params),
                    "json": body_json,
                }
            )

            if method_name == "getUpdates":
                req_offset = int(request.url.params.get("offset", "0"))
                batch = [
                    u
                    for u in self.queued_updates
                    if int(u.get("update_id", 0)) >= req_offset
                ]
                return httpx.Response(200, json={"ok": True, "result": batch})

            if method_name == "sendMessage":
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "result": {
                            "message_id": 801,
                            "chat": {"id": (body_json or {}).get("chat_id")},
                        },
                    },
                )

            return httpx.Response(200, json={"ok": True, "result": True})

        self.mock_http = httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_tg_handler)
        )
        self.spawned_processes: List[_FakeCloudflaredProcess] = []

        def _fake_proc_factory(cmd: List[str]) -> _FakeCloudflaredProcess:
            proc = _FakeCloudflaredProcess(
                cmd=cmd,
                stderr_lines=[
                    "2026-11-27T03:00:00Z INF Thank you for trying Cloudflare Tunnel.",
                    "2026-11-27T03:00:01Z INF +--------------------------------------------------------------------------------------------+",
                    "2026-11-27T03:00:01Z INF |  https://bright-panda-42.trycloudflare.com                                                 |",
                    "2026-11-27T03:00:01Z INF +--------------------------------------------------------------------------------------------+",
                ],
            )
            self.spawned_processes.append(proc)
            return proc

        self.bridge = RemoteAccessBridge(
            storage=self.storage,
            engine=self.engine,
            approval_manager=self.approval_manager,
            http_client=self.mock_http,
            process_factory=_fake_proc_factory,
        )

    async def asyncTearDown(self) -> None:
        await self.bridge.shutdown()
        self.approval_manager.shutdown()
        await self.mock_http.aclose()
        self.engine.close()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_1_approval_created_pushes_inline_keyboard_under_64_bytes(self) -> None:
        """1. `approval.created` sends Telegram inline-keyboard message with < 64B `callback_data`."""
        self.storage.set_setting(
            TELEGRAM_BRIDGE_SETTING_KEY,
            {
                "enabled": True,
                "bot_token": "123456:ABC-DEF_TEST_TOKEN",
                "allowed_chat_ids": ["10001", "10002"],
            },
        )

        record, _, _ = await self.approval_manager.create_approval(
            title="生产库索引重建确认",
            description="预计耗时 **15 秒**，是否允许执行？",
            options=["approve", "reject", "delay_1h"],
            requester="db-migrator",
            wait=False,
        )

        send_calls = [
            r for r in self.tg_requests if r["tg_method"] == "sendMessage"
        ]
        self.assertEqual(len(send_calls), 2)
        self.assertEqual(
            [c["json"]["chat_id"] for c in send_calls], ["10001", "10002"]
        )

        first_payload = send_calls[0]["json"]
        self.assertEqual(first_payload["parse_mode"], "HTML")
        self.assertIn(record.id, first_payload["text"])
        self.assertIn(f"/approve {record.id}", first_payload["text"])
        self.assertIn(f"/reject {record.id}", first_payload["text"])

        keyboard = first_payload["reply_markup"]["inline_keyboard"]
        flat_buttons = [btn for row in keyboard for btn in row]
        self.assertEqual(len(flat_buttons), 3)

        for idx, btn in enumerate(flat_buttons):
            cb = btn["callback_data"]
            self.assertEqual(cb, f"{CALLBACK_PREFIX}{record.id}:{idx}")
            self.assertLess(
                len(cb.encode("utf-8")),
                64,
                f"callback_data must be strictly < 64 bytes, got {len(cb.encode('utf-8'))}B",
            )

        self.assertIn("同意", flat_buttons[0]["text"])
        self.assertIn("拒绝", flat_buttons[1]["text"])

    async def test_2_stranger_chat_id_inline_button_is_blocked(self) -> None:
        """2. Stranger `chat_id` clicking inline button is blocked; approval stays `pending`."""
        self.storage.set_setting(
            TELEGRAM_BRIDGE_SETTING_KEY,
            {
                "enabled": True,
                "bot_token": "123456:BOT_SECRET",
                "allowed_chat_ids": ["888888"],
            },
        )

        record, _, _ = await self.approval_manager.create_approval(
            title="清理历史快照",
            options=["approve", "reject"],
            wait=False,
        )

        # Stranger user 999999 in chat 999999 tries to tap approve (idx 0)
        self.queued_updates.append(
            {
                "update_id": 5001,
                "callback_query": {
                    "id": "cq_stranger_1",
                    "from": {"id": 999999, "first_name": "Attacker"},
                    "message": {
                        "message_id": 801,
                        "chat": {"id": 999999},
                        "text": "待审批卡片",
                    },
                    "data": f"op_apr:{record.id}:0",
                },
            }
        )

        count = await self.bridge.telegram_poller.poll_once()
        self.assertEqual(count, 1)
        self.assertEqual(self.bridge.telegram_poller.offset, 5002)

        # Approval MUST still be pending!
        latest = self.approval_manager.get_approval(record.id)
        assert latest is not None
        self.assertEqual(latest.status, "pending")
        self.assertIsNone(latest.decision)

        # Verify alert callback answer was sent
        ans_calls = [
            r for r in self.tg_requests if r["tg_method"] == "answerCallbackQuery"
        ]
        self.assertEqual(len(ans_calls), 1)
        self.assertTrue(ans_calls[0]["json"]["show_alert"])
        self.assertIn("无权操作", ans_calls[0]["json"]["text"])

        # Also test empty allowed_chat_ids security block
        self.storage.set_setting(
            TELEGRAM_BRIDGE_SETTING_KEY,
            {
                "enabled": True,
                "bot_token": "123456:BOT_SECRET",
                "allowed_chat_ids": [],
            },
        )
        self.queued_updates.append(
            {
                "update_id": 5002,
                "callback_query": {
                    "id": "cq_empty_acl",
                    "from": {"id": 888888},
                    "message": {"message_id": 801, "chat": {"id": 888888}},
                    "data": f"op_apr:{record.id}:0",
                },
            }
        )
        await self.bridge.telegram_poller.poll_once()
        still_pending = self.approval_manager.get_approval(record.id)
        assert still_pending is not None
        self.assertEqual(still_pending.status, "pending")
        self.assertIn("allowed_chat_ids", self.tg_requests[-1]["json"]["text"])

    async def test_3_authorized_inline_button_wakes_wait_true_and_edits_message(self) -> None:
        """3. Authorized `chat_id` clicking inline button resolves `wait=True` immediately & edits msg."""
        self.storage.set_setting(
            TELEGRAM_BRIDGE_SETTING_KEY,
            {
                "enabled": True,
                "bot_token": "123456:BOT_SECRET",
                "allowed_chat_ids": ["777001"],
                "poll_timeout_seconds": 5,
            },
        )

        async def _simulate_mobile_tap() -> None:
            # Wait until outbound approval card sendMessage has fired
            for _ in range(50):
                send_calls = [
                    r for r in self.tg_requests if r["tg_method"] == "sendMessage"
                ]
                if send_calls:
                    break
                await asyncio.sleep(0.01)

            pending_list = self.approval_manager.list_approvals(status="pending")
            self.assertEqual(len(pending_list), 1)
            apr_id = pending_list[0].id

            self.queued_updates.append(
                {
                    "update_id": 6001,
                    "callback_query": {
                        "id": "cq_auth_ok",
                        "from": {"id": 777001, "first_name": "Owner"},
                        "message": {
                            "message_id": 801,
                            "chat": {"id": 777001},
                            "text": "待审批",
                        },
                        "data": f"op_apr:{apr_id}:0",
                    },
                }
            )
            await self.bridge.telegram_poller.poll_once()

        tap_task = asyncio.create_task(_simulate_mobile_tap())
        resolved_rec, _, _ = await self.approval_manager.create_approval(
            title="发布 v2.4.0 镜像",
            options=["approve", "reject"],
            wait=True,
            wait_timeout=10.0,
        )
        await tap_task

        self.assertEqual(resolved_rec.status, "approved")
        self.assertEqual(resolved_rec.decision, "approve")
        self.assertEqual(resolved_rec.comment, "通过 Telegram 手机端按钮批复")

        ans_calls = [
            r for r in self.tg_requests if r["tg_method"] == "answerCallbackQuery"
        ]
        self.assertEqual(len(ans_calls), 1)
        self.assertIn("批复已生效：approve", ans_calls[0]["json"]["text"])

        edit_calls = [
            r for r in self.tg_requests if r["tg_method"] == "editMessageText"
        ]
        self.assertEqual(len(edit_calls), 1)
        self.assertIn("✅ 已处理：approve", edit_calls[0]["json"]["text"])
        self.assertEqual(
            edit_calls[0]["json"]["reply_markup"], {"inline_keyboard": []}
        )

        # Clicking again handles ApprovalConflictError gracefully without crashing
        self.queued_updates.append(
            {
                "update_id": 6002,
                "callback_query": {
                    "id": "cq_duplicate",
                    "from": {"id": 777001},
                    "message": {"message_id": 801, "chat": {"id": 777001}},
                    "data": f"op_apr:{resolved_rec.id}:1",
                },
            }
        )
        await self.bridge.telegram_poller.poll_once()
        after_dup = self.approval_manager.get_approval(resolved_rec.id)
        assert after_dup is not None
        self.assertEqual(after_dup.status, "approved")

    async def test_4_authorized_reject_command_with_exact_comment(self) -> None:
        """4. Authorized `/reject apr_xxx 风险太高先备份` rejects approval with exact comment."""
        self.storage.set_setting(
            TELEGRAM_BRIDGE_SETTING_KEY,
            {
                "enabled": True,
                "bot_token": "123456:BOT_SECRET",
                "allowed_chat_ids": ["555666"],
            },
        )

        record, _, _ = await self.approval_manager.create_approval(
            title="DROP 旧归档分表",
            options=["approve", "reject"],
            wait=False,
        )

        self.queued_updates.append(
            {
                "update_id": 7001,
                "message": {
                    "message_id": 910,
                    "from": {"id": 555666, "first_name": "Admin"},
                    "chat": {"id": 555666, "type": "private"},
                    "text": f"/reject {record.id} 风险太高先备份",
                },
            }
        )

        processed = await self.bridge.telegram_poller.poll_once()
        self.assertEqual(processed, 1)

        updated = self.approval_manager.get_approval(record.id)
        assert updated is not None
        self.assertEqual(updated.status, "rejected")
        self.assertEqual(updated.decision, "reject")
        self.assertEqual(updated.comment, "风险太高先备份")

        # Confirmation reply was sent back to chat 555666
        send_calls = [
            r for r in self.tg_requests if r["tg_method"] == "sendMessage"
        ]
        # 1st sendMessage was approval.created card, 2nd is command confirmation
        self.assertGreaterEqual(len(send_calls), 2)
        confirm_msg = send_calls[-1]["json"]
        self.assertEqual(confirm_msg["chat_id"], "555666")
        self.assertIn(record.id, confirm_msg["text"])
        self.assertIn("风险太高先备份", confirm_msg["text"])

    async def test_5_secret_masking_and_preservation_in_bridge_config(self) -> None:
        """5. Secret masking (`********`) in `update_telegram_config` / `get_status` & poller lifecycle."""
        initial = self.bridge.get_status()
        self.assertEqual(initial["telegram"]["bot_token"], "")
        self.assertFalse(initial["telegram"]["has_bot_token"])
        self.assertFalse(initial["telegram"]["running"])

        # Configure real token with enabled=False first (no background loop yet)
        res1 = self.bridge.update_telegram_config(
            {
                "enabled": False,
                "bot_token": "999888:SUPER_SECRET_TG_TOKEN",
                "allowed_chat_ids": "111222, 333444",
                "api_base": "https://tg-proxy.example.com/",
                "poll_timeout_seconds": 20,
            }
        )
        self.assertEqual(res1["telegram"]["bot_token"], SECRET_MASK)
        self.assertTrue(res1["telegram"]["has_bot_token"])
        self.assertEqual(res1["telegram"]["allowed_chat_ids"], ["111222", "333444"])
        self.assertEqual(res1["telegram"]["api_base"], "https://tg-proxy.example.com")
        self.assertFalse(res1["telegram"]["running"])

        # Updating with "********" MUST preserve the real token in SQLite and start poller when enabled=True
        res2 = self.bridge.update_telegram_config(
            {
                "enabled": True,
                "bot_token": SECRET_MASK,
                "allowed_chat_ids": ["111222"],
            }
        )
        self.assertEqual(res2["telegram"]["bot_token"], SECRET_MASK)
        self.assertTrue(res2["telegram"]["running"])

        status_now = self.bridge.get_status()
        self.assertEqual(status_now["telegram"]["bot_token"], SECRET_MASK)
        self.assertTrue(status_now["telegram"]["running"])

        raw_saved = self.storage.get_setting(TELEGRAM_BRIDGE_SETTING_KEY)
        self.assertEqual(raw_saved["bot_token"], "999888:SUPER_SECRET_TG_TOKEN")
        self.assertEqual(raw_saved["allowed_chat_ids"], ["111222"])

        # Disabling stops the background poller immediately
        res3 = self.bridge.update_telegram_config({"enabled": False})
        self.assertFalse(res3["telegram"]["running"])
        self.assertEqual(res3["telegram"]["bot_token"], SECRET_MASK)

    async def test_6_cloudflared_tunnel_lifecycle_and_public_base_url_restore(self) -> None:
        """6. `CloudflaredTunnelManager` extracts TryCloudflare URL, updates & restores `public_base_url`."""
        self.storage.set_setting("public_base_url", "http://192.168.1.50:8765")
        self.assertEqual(
            self.approval_manager.build_approval_url("tok_before"),
            "http://192.168.1.50:8765/approve/tok_before",
        )

        # Start simulated Quick Tunnel
        tunnel_status = await self.bridge.start_tunnel(
            local_url="http://127.0.0.1:8765", timeout=5.0
        )
        self.assertTrue(tunnel_status["running"])
        self.assertEqual(
            tunnel_status["public_url"],
            "https://bright-panda-42.trycloudflare.com",
        )
        self.assertIsNone(tunnel_status["error"])
        self.assertEqual(len(self.spawned_processes), 1)
        self.assertEqual(
            self.spawned_processes[0].cmd[1:],
            ["tunnel", "--url", "http://127.0.0.1:8765", "--no-autoupdate"],
        )

        # Storage and ApprovalManager immediately reflect the temporary public HTTPS URL
        self.assertEqual(
            self.storage.get_setting("public_base_url"),
            "https://bright-panda-42.trycloudflare.com",
        )
        self.assertEqual(
            self.approval_manager.build_approval_url("tok_live"),
            "https://bright-panda-42.trycloudflare.com/approve/tok_live",
        )
        self.assertEqual(
            self.bridge.get_status()["tunnel"]["public_url"],
            "https://bright-panda-42.trycloudflare.com",
        )

        # Stop tunnel -> terminates process and restores prior public_base_url
        stopped_status = await self.bridge.stop_tunnel()
        self.assertFalse(stopped_status["running"])
        self.assertIsNone(stopped_status["public_url"])
        self.assertTrue(self.spawned_processes[0].terminated)
        self.assertEqual(
            self.storage.get_setting("public_base_url"),
            "http://192.168.1.50:8765",
        )
        self.assertEqual(
            self.approval_manager.build_approval_url("tok_after"),
            "http://192.168.1.50:8765/approve/tok_after",
        )

        # Verify custom_bin detection helper with a real temp file
        fake_exe = Path(self._tmp_dir.name) / "cloudflared_custom.exe"
        fake_exe.write_bytes(b"MZ")
        self.assertEqual(detect_cloudflared(str(fake_exe)), str(fake_exe))
        self.assertIsNone(
            detect_cloudflared(str(Path(self._tmp_dir.name) / "nonexistent_bin.exe"))
        )

    async def test_7_background_poller_loop_and_manual_url_override_safety(self) -> None:
        """7. Background `bridge.start()` auto-polls `/approve` command & preserves manual URL override."""
        self.storage.set_setting(
            TELEGRAM_BRIDGE_SETTING_KEY,
            {
                "enabled": True,
                "bot_token": "123456:BG_TOKEN",
                "allowed_chat_ids": ["321321"],
            },
        )
        self.assertTrue(self.bridge.start())
        self.assertTrue(self.bridge.telegram_poller.is_running)

        async def _enqueue_approve_command() -> None:
            for _ in range(50):
                pending = self.approval_manager.list_approvals(status="pending")
                if pending:
                    apr_id = pending[0].id
                    # Stranger command first -> must be ignored/rejected
                    self.queued_updates.append(
                        {
                            "update_id": 9001,
                            "message": {
                                "message_id": 11,
                                "from": {"id": 999000},
                                "chat": {"id": 999000},
                                "text": f"/approve {apr_id} 非法越权通过",
                            },
                        }
                    )
                    # Authorized /approve command with bot username suffix
                    self.queued_updates.append(
                        {
                            "update_id": 9002,
                            "message": {
                                "message_id": 12,
                                "from": {"id": 321321},
                                "chat": {"id": 321321},
                                "text": f"/approve@OmniPushBot {apr_id} 已备份，准许上线",
                            },
                        }
                    )
                    return
                await asyncio.sleep(0.01)

        bg_feeder = asyncio.create_task(_enqueue_approve_command())
        rec, _, _ = await self.approval_manager.create_approval(
            title="全量灰度切换",
            wait=True,
            wait_timeout=5.0,
        )
        await bg_feeder

        self.assertEqual(rec.status, "approved")
        self.assertEqual(rec.decision, "approve")
        self.assertEqual(rec.comment, "已备份，准许上线")

        # If user manually changed public_base_url while tunnel was running, stop_tunnel() keeps user's URL
        await self.bridge.start_tunnel()
        self.storage.set_setting("public_base_url", "https://my-own-domain.example.com")
        await self.bridge.stop_tunnel()
        self.assertEqual(
            self.storage.get_setting("public_base_url"),
            "https://my-own-domain.example.com",
        )


if __name__ == "__main__":
    unittest.main()
