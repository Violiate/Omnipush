from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx

from omnipush.agent.tools import validate_safe_probe_url
from omnipush.channels import get_channel_plugin
from omnipush.engine import OmniPushEngine
from omnipush.media import MediaManager
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelInstance,
    MessageLevel,
    PushMessage,
    WatcherItem,
)
from omnipush.server.app import create_app
from omnipush.storage import OmniPushStorage
from omnipush.watchers import (
    WatcherManager,
    _eval_condition,
    _extract_clean_html_text,
    _extract_json_path,
    _parse_rss_or_atom,
)

_EN_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def _format_ssl_not_after(dt: datetime) -> str:
    """Format a UTC datetime into locale-independent OpenSSL `notAfter` format."""
    utc_dt = dt.astimezone(timezone.utc)
    month = _EN_MONTHS[utc_dt.month - 1]
    return (
        f"{month} {utc_dt.day:2d} "
        f"{utc_dt.hour:02d}:{utc_dt.minute:02d}:{utc_dt.second:02d} "
        f"{utc_dt.year:04d} GMT"
    )


class _MockSubprocess:
    """Minimal async subprocess stand-in implementing `returncode` and `communicate()`."""

    def __init__(
        self,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int = 0,
    ) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode

    async def communicate(self) -> Tuple[bytes, bytes]:
        return self._stdout, self._stderr


class TestStage9WatcherRestAPI(unittest.IsolatedAsyncioTestCase):
    """Stage 9 REST CRUD, default opt-in safety, and `/check` (including `dry_run`) tests."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.db_path = self.tmp_root / "stage9_rest.db"
        self.storage = OmniPushStorage(self.db_path)

        self.storage.save_channel(
            ChannelInstance(
                id="ch_watcher_hook",
                channel_type="custom_webhook",
                name="WatcherHook",
                enabled=True,
                config={"url": "https://hooks.mock.local/watcher"},
                max_retries=0,
            )
        )

        self.app = create_app(storage=self.storage)
        self.media_manager = MediaManager(
            storage=self.storage,
            media_dir=self.tmp_root / "media",
        )
        self.app.state.media_manager = self.media_manager
        self.app.state.engine.media_manager = self.media_manager

        self.mock_api_payload: Dict[str, Any] = {"data": {"price": 88.5, "stock": 3}}
        self.mock_http_hits: List[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            self.mock_http_hits.append(str(request.url))
            if str(request.url) == "https://api.example.com/quote":
                return httpx.Response(200, json=self.mock_api_payload)
            return httpx.Response(404, text="not found")

        self.mock_http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(_handler)
        )
        self.app.state.watcher_manager.http_client = self.mock_http_client
        self.app.state.watcher_manager._resolve_dns = False

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.mock_http_client.aclose()
        await self.app.state.watcher_manager.shutdown()
        await self.app.state.remote_bridge.shutdown()
        await self.app.state.escalation_manager.shutdown()
        await self.app.state.watchdog_manager.shutdown()
        await self.app.state.runbook_executor.shutdown()
        await self.app.state.mcp_guard_manager.shutdown()
        await self.app.state.agent_orchestrator.shutdown()
        self.app.state.sse_hub.shutdown()
        self.app.state.approval_manager.shutdown()
        self.storage.close()
        self._tmpdir.cleanup()

    async def test_default_opt_in_crud_and_check_now_dry_run_and_live(self) -> None:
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

        with patch.object(
            type(get_channel_plugin("custom_webhook")), "_do_send", new=fake_do_send
        ):
            # 1. POST /api/v1/watchers -> defaults to enabled=False, status="idle"
            create_resp = await self.client.post(
                "/api/v1/watchers",
                json={
                    "name": "报价低价盯盘",
                    "watcher_type": "json_api",
                    "interval_seconds": 60,
                    "config": {
                        "url": "https://api.example.com/quote",
                        "field_path": "data.price",
                        "operator": "<",
                        "threshold": 100,
                    },
                    "channels": ["ch_watcher_hook"],
                },
            )
            self.assertEqual(create_resp.status_code, 200)
            created = create_resp.json()
            watcher_id = created["id"]
            self.assertFalse(created["enabled"])
            self.assertEqual(created["status"], "idle")
            self.assertIsNone(created["last_check_at"])

            # Verify GET /api/v1/watchers & enabled_only filter & overview counts
            list_all = (await self.client.get("/api/v1/watchers")).json()
            self.assertEqual(len(list_all), 1)
            self.assertEqual(list_all[0]["id"], watcher_id)

            list_enabled = (
                await self.client.get("/api/v1/watchers?enabled_only=true")
            ).json()
            self.assertEqual(list_enabled, [])

            stats_resp = await self.client.get("/api/v1/stats")
            self.assertEqual(stats_resp.status_code, 200)
            stats = stats_resp.json()
            self.assertEqual(stats["watchers_count"], 1)
            self.assertEqual(stats["watchers_active_count"], 0)

            # Disabled watcher is NOT run by scheduler check_due_watchers
            due_results = await self.app.state.watcher_manager.check_due_watchers()
            self.assertEqual(due_results, [])
            self.assertEqual(len(self.mock_http_hits), 0)

            # 2. POST /api/v1/watchers/{id}/check?dry_run=true ("立即试跑" dry_run via query)
            dry_resp = await self.client.post(
                f"/api/v1/watchers/{watcher_id}/check?dry_run=true"
            )
            self.assertEqual(dry_resp.status_code, 200)
            dry_data = dry_resp.json()
            for expected_key in (
                "watcher",
                "triggered",
                "changed",
                "excerpt",
                "detail",
                "error",
            ):
                self.assertIn(expected_key, dry_data)
            self.assertTrue(dry_data["dry_run"])
            self.assertTrue(dry_data["triggered"])
            self.assertTrue(dry_data["changed"])
            self.assertIn("88.5", dry_data["excerpt"])
            self.assertEqual(dry_data["detail"]["current_value"], 88.5)
            self.assertIsNone(dry_data["error"])
            self.assertIsNone(dry_data["message_id"])
            # dry_run must NOT dispatch push or mutate persisted DB state
            self.assertEqual(len(dispatched), 0)
            stored_after_dry = self.storage.get_watcher(watcher_id)
            assert stored_after_dry is not None
            self.assertEqual(stored_after_dry.status, "idle")
            self.assertIsNone(stored_after_dry.last_check_at)

            # Also verify dry_run via JSON body payload
            dry_body_resp = await self.client.post(
                f"/api/v1/watchers/{watcher_id}/check",
                json={"dry_run": True},
            )
            self.assertEqual(dry_body_resp.status_code, 200)
            self.assertTrue(dry_body_resp.json()["dry_run"])
            self.assertEqual(len(dispatched), 0)

            # 3. POST /api/v1/watchers/{id}/check (live execution)
            live_resp = await self.client.post(f"/api/v1/watchers/{watcher_id}/check")
            self.assertEqual(live_resp.status_code, 200)
            live_data = live_resp.json()
            self.assertFalse(live_data["dry_run"])
            self.assertTrue(live_data["triggered"])
            self.assertIsNone(live_data["error"])
            self.assertIsNotNone(live_data["message_id"])
            self.assertEqual(live_data["watcher"]["status"], "triggered")
            self.assertEqual(len(dispatched), 1)
            self.assertIn("88.5", dispatched[0].content)

            stored_after_live = self.storage.get_watcher(watcher_id)
            assert stored_after_live is not None
            self.assertEqual(stored_after_live.status, "triggered")
            self.assertIsNotNone(stored_after_live.last_check_at)

            # 4. PUT /api/v1/watchers/{id} -> enable & update metadata
            put_resp = await self.client.put(
                f"/api/v1/watchers/{watcher_id}",
                json={
                    "name": "报价低价盯盘（已启用）",
                    "enabled": True,
                    "interval_seconds": 120,
                },
            )
            self.assertEqual(put_resp.status_code, 200)
            updated = put_resp.json()
            self.assertTrue(updated["enabled"])
            self.assertEqual(updated["name"], "报价低价盯盘（已启用）")
            self.assertEqual(updated["interval_seconds"], 120)

            enabled_list = (
                await self.client.get("/api/v1/watchers?enabled_only=true")
            ).json()
            self.assertEqual(len(enabled_list), 1)

            # Disabling a watcher with non-idle status moves status to "paused"
            pause_resp = await self.client.put(
                f"/api/v1/watchers/{watcher_id}",
                json={"enabled": False},
            )
            self.assertEqual(pause_resp.status_code, 200)
            self.assertEqual(pause_resp.json()["status"], "paused")

            # 5. DELETE /api/v1/watchers/{id}
            del_resp = await self.client.delete(f"/api/v1/watchers/{watcher_id}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(del_resp.json(), {"deleted": True, "id": watcher_id})
            self.assertEqual((await self.client.get("/api/v1/watchers")).json(), [])

            # Non-existent ID returns 404; invalid payload returns 422
            self.assertEqual(
                (await self.client.delete(f"/api/v1/watchers/{watcher_id}")).status_code,
                404,
            )
            self.assertEqual(
                (
                    await self.client.put(
                        f"/api/v1/watchers/{watcher_id}", json={"name": "ghost"}
                    )
                ).status_code,
                404,
            )
            self.assertEqual(
                (
                    await self.client.post(f"/api/v1/watchers/{watcher_id}/check")
                ).status_code,
                404,
            )
            invalid_resp = await self.client.post(
                "/api/v1/watchers",
                json={"name": "非法类型", "watcher_type": "invalid_type"},
            )
            self.assertEqual(invalid_resp.status_code, 422)


class TestStage9ActiveWatchersEngine(unittest.IsolatedAsyncioTestCase):
    """Comprehensive offline Stage 9 acceptance tests for all 7 watcher types and security policies."""

    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.db_path = self.tmp_root / "stage9_engine.db"
        self.storage = OmniPushStorage(self.db_path)
        self.current_time = datetime(2026, 11, 27, 8, 0, 0, tzinfo=timezone.utc)

        self.engine = OmniPushEngine(
            storage=self.storage,
            retry_base_delay=0.001,
            now_fn=lambda: self.current_time,
        )
        self.media_manager = MediaManager(
            storage=self.storage,
            media_dir=self.tmp_root / "media",
        )
        self.engine.media_manager = self.media_manager

        self.storage.save_channel(
            ChannelInstance(
                id="ch_primary",
                channel_type="custom_webhook",
                name="PrimaryWatcherChannel",
                enabled=True,
                config={"url": "https://hooks.mock.local/notify"},
                max_retries=0,
            )
        )

        self._managers: List[WatcherManager] = []
        self._http_clients: List[httpx.AsyncClient] = []

    async def asyncTearDown(self) -> None:
        for wm in self._managers:
            await wm.shutdown()
        for client in self._http_clients:
            await client.aclose()
        self.engine.close()
        self._tmpdir.cleanup()

    def _make_http_client(self, handler: Any) -> httpx.AsyncClient:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self._http_clients.append(client)
        return client

    def _make_manager(
        self,
        *,
        http_client: Optional[httpx.AsyncClient] = None,
        subprocess_exec: Optional[Any] = None,
        llm_evaluator: Optional[Any] = None,
        cert_fetcher: Optional[Any] = None,
    ) -> WatcherManager:
        wm = WatcherManager(
            storage=self.storage,
            engine=self.engine,
            http_client=http_client,
            now_fn=lambda: self.current_time,
            check_interval=0.2,
            subprocess_exec=subprocess_exec,
            llm_evaluator=llm_evaluator,
            cert_fetcher=cert_fetcher,
        )
        self._managers.append(wm)
        return wm

    def _patch_webhook_capture(self) -> Tuple[List[PushMessage], Any]:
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

        ctx = patch.object(
            type(get_channel_plugin("custom_webhook")), "_do_send", new=fake_do_send
        )
        return dispatched, ctx

    # ------------------------------------------------------------------
    # 2. SSRF Security Policy & `watcher_allow_lan_urls` Opt-in
    # ------------------------------------------------------------------

    async def test_ssrf_security_policy_and_allow_lan_urls_opt_in(self) -> None:
        # Unit checks on validate_safe_probe_url
        default_blocked = [
            "http://192.168.1.10/status",
            "http://127.0.0.1:8080",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.100.100.200/",
            "http://metadata.google.internal/",
            "file:///etc/passwd",
        ]
        for url in default_blocked:
            allowed, reason = await validate_safe_probe_url(
                url, resolve_dns=False, allow_lan=False
            )
            self.assertFalse(allowed, f"Expected default block for {url}")
            self.assertTrue(bool(reason))

        # When allow_lan=True: RFC1918 LAN permitted, metadata & non-HTTP STILL hard-blocked
        for lan_url in ("http://192.168.1.10/status", "http://10.0.0.5/api"):
            allowed, reason = await validate_safe_probe_url(
                lan_url, resolve_dns=False, allow_lan=True
            )
            self.assertTrue(allowed, f"Expected LAN allow for {lan_url}: {reason}")

        always_blocked = [
            "http://169.254.169.254/latest/meta-data/",
            "http://100.100.100.200/",
            "http://metadata.google.internal/",
            "file:///etc/passwd",
        ]
        for url in always_blocked:
            allowed, reason = await validate_safe_probe_url(
                url, resolve_dns=False, allow_lan=True
            )
            self.assertFalse(allowed, f"Expected hard-block even with allow_lan=True: {url}")
            self.assertTrue(bool(reason))

        # End-to-end verification through WatcherManager._safe_http_get
        requested_urls: List[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            requested_urls.append(url_str)
            if url_str == "https://public.example.com/redir-to-metadata":
                return httpx.Response(
                    302,
                    headers={"Location": "http://169.254.169.254/latest/meta-data/"},
                )
            return httpx.Response(200, text="<html><body>LAN OK</body></html>")

        http_client = self._make_http_client(_handler)
        wm = self._make_manager(http_client=http_client)

        # Default watcher_allow_lan_urls = False
        self.assertFalse(bool(self.storage.get_setting("watcher_allow_lan_urls", False)))
        for blocked_url in (
            "http://192.168.1.10/status",
            "http://127.0.0.1:8080",
            "http://169.254.169.254/latest/meta-data/",
        ):
            w = wm.save_watcher(
                WatcherItem(
                    name=f"SSRF-{blocked_url}",
                    watcher_type="webpage",
                    config={"url": blocked_url},
                    channels=["ch_primary"],
                )
            )
            res = await wm.check_watcher(w.id)
            self.assertFalse(res["triggered"])
            self.assertEqual(res["watcher"]["status"], "error")
            self.assertEqual(res["detail"].get("error_type"), "PermissionError")
            self.assertIsNotNone(res["error"])
        # Zero outbound HTTP requests were sent to any blocked target
        self.assertEqual(requested_urls, [])

        # Enable watcher_allow_lan_urls = True
        self.storage.set_setting("watcher_allow_lan_urls", True)

        for lan_url in ("http://192.168.1.10/status", "http://10.0.0.5/api"):
            w_lan = wm.save_watcher(
                WatcherItem(
                    name=f"LAN-{lan_url}",
                    watcher_type="webpage",
                    config={"url": lan_url},
                    channels=["ch_primary"],
                )
            )
            res_lan = await wm.check_watcher(w_lan.id)
            self.assertIsNone(res_lan["error"])
            self.assertEqual(res_lan["watcher"]["status"], "healthy")
            self.assertIn("LAN OK", res_lan["excerpt"])
        self.assertEqual(
            requested_urls,
            ["http://192.168.1.10/status", "http://10.0.0.5/api"],
        )

        # Even with watcher_allow_lan_urls=True, cloud metadata, file://, and redirect SSRF stay blocked
        before_count = len(requested_urls)
        for bad_url in always_blocked:
            w_bad = wm.save_watcher(
                WatcherItem(
                    name=f"HardBlock-{bad_url}",
                    watcher_type="webpage",
                    config={"url": bad_url},
                    channels=["ch_primary"],
                )
            )
            res_bad = await wm.check_watcher(w_bad.id)
            self.assertFalse(res_bad["triggered"])
            self.assertEqual(res_bad["watcher"]["status"], "error")
            self.assertEqual(res_bad["detail"].get("error_type"), "PermissionError")
        self.assertEqual(len(requested_urls), before_count)

        # Redirect from public URL to cloud metadata is intercepted before following redirect
        w_redir = wm.save_watcher(
            WatcherItem(
                name="RedirectSSRF",
                watcher_type="webpage",
                config={"url": "https://public.example.com/redir-to-metadata"},
                channels=["ch_primary"],
            )
        )
        res_redir = await wm.check_watcher(w_redir.id)
        self.assertEqual(res_redir["watcher"]["status"], "error")
        self.assertEqual(res_redir["detail"].get("error_type"), "PermissionError")
        self.assertNotIn("http://169.254.169.254/latest/meta-data/", requested_urls)

    # ------------------------------------------------------------------
    # 3. `webpage` Watcher (HTML Noise Removal + 0-Token Skip + LLM Filter)
    # ------------------------------------------------------------------

    async def test_webpage_watcher_noise_removal_zero_token_skip_and_semantic_llm(self) -> None:
        # Configure offline mock OpenAI-compatible LLM endpoint in storage
        self.storage.set_setting("agent_base_url", "https://llm.mock.local/v1")
        self.storage.set_setting("agent_api_key", "sk-offline-test")
        self.storage.set_setting("agent_model", "mock-semantic-v1")

        page_state: Dict[str, Any] = {
            "html": (
                "<!DOCTYPE html><html><head><title>Store</title>"
                "<style>.price{color:black;}</style></head>"
                "<body>"
                "<script>window.__NONCE__ = '11111';</script>"
                "<svg viewBox='0 0 10 10'><path d='M0 0 L10 10'/></svg>"
                "<main><h1>RTX 显卡专场</h1><p>当前售价：¥12999，库存充足</p></main>"
                "</body></html>"
            ),
            "llm_response": {
                "should_notify": False,
                "reason": "无降价",
                "summary": "价格仅微调",
            },
        }
        llm_calls: List[Dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            if url_str == "https://shop.example.com/rtx":
                return httpx.Response(
                    200,
                    text=page_state["html"],
                    headers={"Content-Type": "text/html; charset=utf-8"},
                )
            if url_str == "https://llm.mock.local/v1/chat/completions":
                req_json = json.loads(request.content.decode("utf-8"))
                llm_calls.append(req_json)
                content = json.dumps(page_state["llm_response"], ensure_ascii=False)
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": content}}]},
                )
            return httpx.Response(404, text="not found")

        http_client = self._make_http_client(_handler)
        wm = self._make_manager(http_client=http_client)
        dispatched, patch_ctx = self._patch_webhook_capture()

        # Verify pure HTML noise stripping helper directly
        cleaned = _extract_clean_html_text(page_state["html"])
        self.assertIn("RTX 显卡专场", cleaned)
        self.assertIn("当前售价：¥12999", cleaned)
        self.assertNotIn("__NONCE__", cleaned)
        self.assertNotIn("color:black", cleaned)
        self.assertNotIn("M0 0", cleaned)

        watcher = wm.save_watcher(
            WatcherItem(
                name="RTX 显卡降价盯盘",
                watcher_type="webpage",
                enabled=True,
                config={"url": "https://shop.example.com/rtx"},
                semantic_prompt="仅当 RTX 显卡出现明显降价时通知我",
                channels=["ch_primary"],
            )
        )

        with patch_ctx:
            # 1) First run: baseline initialized, 0 LLM calls, no notification
            r1 = await wm.check_watcher(watcher.id)
            self.assertFalse(r1["triggered"])
            self.assertFalse(r1["changed"])
            self.assertTrue(r1["detail"].get("baseline_initialized"))
            self.assertFalse(r1["detail"].get("llm_called"))
            self.assertEqual(len(llm_calls), 0)
            self.assertEqual(len(dispatched), 0)

            # 2) Second run: ONLY <script>, <style>, <svg>, <noscript>, <iframe> noise changed
            page_state["html"] = (
                "<!DOCTYPE html><html><head><title>Store v2</title>"
                "<style>.price{color:red; font-size:99px;}</style></head>"
                "<body>"
                "<script>window.__NONCE__ = '99999'; console.log('tracker');</script>"
                "<noscript>请开启脚本</noscript>"
                "<iframe src='https://ads.example.com'>广告</iframe>"
                "<svg><circle cx='50' cy='50' r='40'/></svg>"
                "<main><h1>RTX 显卡专场</h1><p>当前售价：¥12999，库存充足</p></main>"
                "</body></html>"
            )
            r2 = await wm.check_watcher(watcher.id)
            self.assertFalse(r2["triggered"])
            self.assertFalse(r2["changed"])
            self.assertEqual(r2["detail"].get("reason"), "content_unchanged")
            self.assertFalse(r2["detail"].get("llm_called"))
            self.assertEqual(len(llm_calls), 0)  # Strict 0-Token skip!
            self.assertEqual(len(dispatched), 0)

            # 3) Third run: visible body changes, LLM returns should_notify=False -> NOT triggered
            page_state["html"] = (
                "<html><body><main><h1>RTX 显卡专场</h1>"
                "<p>当前售价：¥12999，赠品贴纸一张</p></main></body></html>"
            )
            page_state["llm_response"] = {
                "should_notify": False,
                "reason": "无降价",
                "summary": "仅新增贴纸赠品，价格未变",
            }
            r3 = await wm.check_watcher(watcher.id)
            self.assertTrue(r3["changed"])
            self.assertFalse(r3["triggered"])
            self.assertTrue(r3["detail"].get("llm_called"))
            self.assertEqual(r3["detail"].get("reason"), "无降价")
            self.assertEqual(len(llm_calls), 1)
            self.assertEqual(len(dispatched), 0)

            # 4) Fourth run: visible body shows price drop, LLM returns should_notify=True -> triggered & pushed!
            page_state["html"] = (
                "<html><body><main><h1>RTX 显卡专场</h1>"
                "<p>清仓秒杀价：¥99，限时抢购！</p></main></body></html>"
            )
            page_state["llm_response"] = {
                "should_notify": True,
                "reason": "已降价至 ¥99",
                "summary": "RTX 显卡降价",
            }
            r4 = await wm.check_watcher(watcher.id)
            self.assertTrue(r4["changed"])
            self.assertTrue(r4["triggered"])
            self.assertEqual(r4["watcher"]["status"], "triggered")
            self.assertTrue(r4["detail"].get("llm_called"))
            self.assertEqual(len(llm_calls), 2)
            self.assertEqual(len(dispatched), 1)
            self.assertIn("RTX 显卡降价", dispatched[0].content)
            self.assertIn("已降价至 ¥99", dispatched[0].content)

    # ------------------------------------------------------------------
    # 4. `json_api` Watcher (Dot-path Extraction & All Operators)
    # ------------------------------------------------------------------

    async def test_json_api_watcher_dot_paths_and_all_operators(self) -> None:
        # 4a) Unit verification for dot-path extraction & every operator
        sample = {
            "data": {"price": 99.5, "status": "in_stock_now", "tags": ["gpu", "sale"]},
            "items": [{"sku": "A1", "stock": 4}, {"sku": "B2", "stock": 12}],
        }
        self.assertEqual(_extract_json_path(sample, "data.price"), (True, 99.5))
        self.assertEqual(_extract_json_path(sample, "items.0.stock"), (True, 4))
        self.assertEqual(_extract_json_path(sample, "items[1].sku"), (True, "B2"))
        self.assertEqual(_extract_json_path(sample, "items.99.stock"), (False, None))

        # Operators: changed, <, <=, >, >=, ==, !=, contains
        self.assertFalse(_eval_condition("changed", 10, None, None))
        self.assertFalse(_eval_condition("changed", 10, None, 10))
        self.assertTrue(_eval_condition("changed", 12, None, 10))
        self.assertTrue(_eval_condition("<", 4, 5, None))
        self.assertFalse(_eval_condition("<", 5, 5, None))
        self.assertTrue(_eval_condition("<=", 5, 5, None))
        self.assertFalse(_eval_condition("<=", 6, 5, None))
        self.assertTrue(_eval_condition(">", 6, 5, None))
        self.assertFalse(_eval_condition(">", 5, 5, None))
        self.assertTrue(_eval_condition(">=", 5, 5, None))
        self.assertFalse(_eval_condition(">=", 4, 5, None))
        self.assertTrue(_eval_condition("==", 99.5, "99.5", None))
        self.assertFalse(_eval_condition("==", 99.5, 100, None))
        self.assertTrue(_eval_condition("!=", "down", "ok", None))
        self.assertFalse(_eval_condition("!=", "ok", "ok", None))
        self.assertTrue(_eval_condition("contains", "in_stock_now", "stock", None))
        self.assertTrue(_eval_condition("contains", ["gpu", "sale"], "sale", None))
        self.assertFalse(_eval_condition("contains", "sold_out", "stock", None))

        # 4b) End-to-end WatcherManager checks with MockTransport
        api_state: Dict[str, Any] = {
            "data": {"price": 199, "status": "ok", "note": "regular edition"},
            "items": [{"stock": 10}],
        }

        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=api_state)

        http_client = self._make_http_client(_handler)
        wm = self._make_manager(http_client=http_client)
        dispatched, patch_ctx = self._patch_webhook_capture()

        with patch_ctx:
            # First-run baseline for `changed` operator
            w_changed = wm.save_watcher(
                WatcherItem(
                    name="价格变更监控",
                    watcher_type="json_api",
                    enabled=True,
                    config={
                        "url": "https://api.example.com/product",
                        "field_path": "data.price",
                        "operator": "changed",
                    },
                    channels=["ch_primary"],
                )
            )
            c1 = await wm.check_watcher(w_changed.id)
            self.assertFalse(c1["triggered"])
            self.assertTrue(c1["detail"]["baseline_initialized"])
            self.assertEqual(len(dispatched), 0)

            c2 = await wm.check_watcher(w_changed.id)
            self.assertFalse(c2["triggered"])
            self.assertFalse(c2["changed"])

            api_state["data"]["price"] = 149
            c3 = await wm.check_watcher(w_changed.id)
            self.assertTrue(c3["triggered"])
            self.assertTrue(c3["changed"])
            self.assertEqual(c3["detail"]["previous_value"], 199)
            self.assertEqual(c3["detail"]["current_value"], 149)
            self.assertEqual(len(dispatched), 1)

            # Threshold trigger on `items.0.stock` with `<` operator + dedup on identical value
            w_stock = wm.save_watcher(
                WatcherItem(
                    name="低库存预警",
                    watcher_type="json_api",
                    enabled=True,
                    config={
                        "url": "https://api.example.com/product",
                        "field_path": "items.0.stock",
                        "operator": "<",
                        "threshold": 5,
                    },
                    channels=["ch_primary"],
                )
            )
            s1 = await wm.check_watcher(w_stock.id)
            self.assertFalse(s1["triggered"])  # 10 < 5 is False

            api_state["items"][0]["stock"] = 3
            s2 = await wm.check_watcher(w_stock.id)
            self.assertTrue(s2["triggered"])  # 3 < 5 is True
            self.assertEqual(len(dispatched), 2)

            # Same value (3) does not repeat alert
            s3 = await wm.check_watcher(w_stock.id)
            self.assertFalse(s3["triggered"])
            self.assertEqual(len(dispatched), 2)

            # End-to-end check for remaining operators (<=, >, >=, ==, !=, contains)
            op_cases = [
                ("<=", "items.0.stock", 3, True),
                (">", "data.price", 100, True),
                (">=", "data.price", 149, True),
                ("==", "data.status", "ok", True),
                ("!=", "data.status", "maintenance", True),
                ("contains", "data.note", "edition", True),
            ]
            for idx, (op, path, tgt, expect_trigger) in enumerate(op_cases):
                w_op = wm.save_watcher(
                    WatcherItem(
                        name=f"Op-{idx}-{op}",
                        watcher_type="json_api",
                        enabled=True,
                        config={
                            "url": "https://api.example.com/product",
                            "field_path": path,
                            "operator": op,
                            "threshold": tgt,
                        },
                        channels=["ch_primary"],
                    )
                )
                r_op = await wm.check_watcher(w_op.id)
                self.assertEqual(
                    r_op["triggered"],
                    expect_trigger,
                    f"Operator {op} failed on path {path}",
                )

    # ------------------------------------------------------------------
    # 5. `rss` Watcher (RSS 2.0 + Atom + XXE Protection)
    # ------------------------------------------------------------------

    async def test_rss_watcher_rss2_atom_dedup_and_xxe_protection(self) -> None:
        rss_v1 = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Tech Feed</title>
  <item>
    <guid>post-2</guid>
    <title>Old Release 2.0</title>
    <link>https://blog.example.com/post-2</link>
    <description>Second historical article</description>
  </item>
  <item>
    <guid>post-1</guid>
    <title>Old Release 1.0</title>
    <link>https://blog.example.com/post-1</link>
    <description>First historical article</description>
  </item>
</channel></rss>"""

        rss_v2 = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Tech Feed</title>
  <item>
    <guid>post-3</guid>
    <title>OmniPush 2.0 GA Released</title>
    <link>https://blog.example.com/post-3</link>
    <description>&lt;p&gt;Zero-code watchers are live!&lt;/p&gt;</description>
  </item>
  <item>
    <guid>post-2</guid>
    <title>Old Release 2.0</title>
    <link>https://blog.example.com/post-2</link>
    <description>Second historical article</description>
  </item>
  <item>
    <guid>post-1</guid>
    <title>Old Release 1.0</title>
    <link>https://blog.example.com/post-1</link>
    <description>First historical article</description>
  </item>
</channel></rss>"""

        atom_v1 = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Releases</title>
  <entry>
    <id>urn:release:100</id>
    <title>v1.0.0 Initial</title>
    <link rel="alternate" href="https://atom.example.com/v1.0.0"/>
    <summary>Initial release</summary>
  </entry>
</feed>"""

        atom_v2 = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Releases</title>
  <entry>
    <id>urn:release:101</id>
    <title>v1.1.0 Security Patch</title>
    <link rel="alternate" href="https://atom.example.com/v1.1.0"/>
    <summary>Important security update</summary>
  </entry>
  <entry>
    <id>urn:release:100</id>
    <title>v1.0.0 Initial</title>
    <link rel="alternate" href="https://atom.example.com/v1.0.0"/>
    <summary>Initial release</summary>
  </entry>
</feed>"""

        xxe_payload = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE foo [
  <!ENTITY xxe SYSTEM "file:///etc/passwd">
]>
<rss version="2.0"><channel><item><title>&xxe;</title></item></channel></rss>"""

        feed_state: Dict[str, str] = {
            "rss": rss_v1,
            "atom": atom_v1,
            "xxe": xxe_payload,
        }

        def _handler(request: httpx.Request) -> httpx.Response:
            url_str = str(request.url)
            if url_str.endswith("/rss.xml"):
                return httpx.Response(200, text=feed_state["rss"])
            if url_str.endswith("/atom.xml"):
                return httpx.Response(200, text=feed_state["atom"])
            if url_str.endswith("/xxe.xml"):
                return httpx.Response(200, text=feed_state["xxe"])
            return httpx.Response(404)

        http_client = self._make_http_client(_handler)
        wm = self._make_manager(http_client=http_client)
        dispatched, patch_ctx = self._patch_webhook_capture()

        with patch_ctx:
            # --- RSS 2.0 ---
            w_rss = wm.save_watcher(
                WatcherItem(
                    name="科技博客 RSS",
                    watcher_type="rss",
                    enabled=True,
                    config={"url": "https://feeds.example.com/rss.xml"},
                    channels=["ch_primary"],
                )
            )
            # First check: records baseline seen_ids, does NOT flood old items
            r1 = await wm.check_watcher(w_rss.id)
            self.assertFalse(r1["triggered"])
            self.assertTrue(r1["detail"].get("baseline_initialized"))
            self.assertEqual(r1["detail"]["total_items"], 2)
            self.assertEqual(r1["detail"]["new_count"], 0)
            self.assertEqual(len(dispatched), 0)

            # Second check: 1 new entry -> pushes title & link
            feed_state["rss"] = rss_v2
            r2 = await wm.check_watcher(w_rss.id)
            self.assertTrue(r2["triggered"])
            self.assertTrue(r2["changed"])
            self.assertEqual(r2["detail"]["new_count"], 1)
            self.assertEqual(len(dispatched), 1)
            self.assertIn("OmniPush 2.0 GA Released", dispatched[0].content)
            self.assertIn("https://blog.example.com/post-3", dispatched[0].content)
            self.assertNotIn("Old Release 1.0", dispatched[0].content)

            # Third check: same feed -> does not repeat
            r3 = await wm.check_watcher(w_rss.id)
            self.assertFalse(r3["triggered"])
            self.assertEqual(r3["detail"]["new_count"], 0)
            self.assertEqual(len(dispatched), 1)

            # --- Atom ---
            w_atom = wm.save_watcher(
                WatcherItem(
                    name="开源发版 Atom",
                    watcher_type="rss",
                    enabled=True,
                    config={"url": "https://feeds.example.com/atom.xml"},
                    channels=["ch_primary"],
                )
            )
            a1 = await wm.check_watcher(w_atom.id)
            self.assertFalse(a1["triggered"])
            self.assertTrue(a1["detail"].get("baseline_initialized"))

            feed_state["atom"] = atom_v2
            a2 = await wm.check_watcher(w_atom.id)
            self.assertTrue(a2["triggered"])
            self.assertEqual(a2["detail"]["new_count"], 1)
            self.assertEqual(len(dispatched), 2)
            self.assertIn("v1.1.0 Security Patch", dispatched[1].content)
            self.assertIn("https://atom.example.com/v1.1.0", dispatched[1].content)

            # --- XXE Protection ---
            w_xxe = wm.save_watcher(
                WatcherItem(
                    name="恶意 XXE 源",
                    watcher_type="rss",
                    enabled=True,
                    config={"url": "https://feeds.example.com/xxe.xml"},
                    channels=["ch_primary"],
                )
            )
            x1 = await wm.check_watcher(w_xxe.id)
            self.assertFalse(x1["triggered"])
            self.assertEqual(x1["watcher"]["status"], "error")
            self.assertIsNotNone(x1["error"])
            self.assertIn("XXE", x1["error"])
            self.assertEqual(len(dispatched), 2)

            # Direct parser check against standalone ENTITY declaration
            with self.assertRaises(ValueError):
                _parse_rss_or_atom("<!ENTITY boom 'x'><rss/>")

    # ------------------------------------------------------------------
    # 6. `gpu_idle` Watcher (`nvidia-smi` Subprocess Mock)
    # ------------------------------------------------------------------

    async def test_gpu_idle_watcher_idle_episode_overheat_and_missing_binary(self) -> None:
        smi_state: Dict[str, Any] = {
            "mode": "ok",
            "stdout": b"0, NVIDIA GeForce RTX 4090, 96, 20480, 24576, 72\n",
        }

        async def mock_subprocess_exec(*args: Any, **kwargs: Any) -> _MockSubprocess:
            self.assertEqual(args[0], "nvidia-smi")
            if smi_state["mode"] == "missing":
                raise FileNotFoundError("nvidia-smi executable not found")
            return _MockSubprocess(stdout=smi_state["stdout"], stderr=b"", returncode=0)

        wm = self._make_manager(subprocess_exec=mock_subprocess_exec)
        dispatched, patch_ctx = self._patch_webhook_capture()

        with patch_ctx:
            # --- 6a) Idle mode: threshold_pct=15, idle_minutes=5 ---
            w_idle = wm.save_watcher(
                WatcherItem(
                    name="4090 炼丹炉空闲看守",
                    watcher_type="gpu_idle",
                    enabled=True,
                    config={"mode": "idle", "threshold_pct": 15, "idle_minutes": 5},
                    channels=["ch_primary"],
                )
            )

            # Busy at t=0 -> not idle
            r_busy = await wm.check_watcher(w_idle.id)
            self.assertFalse(r_busy["triggered"])
            self.assertFalse(r_busy["detail"]["is_idle_now"])

            # Becomes idle (mem 1024/24576 = 4.17% < 15%) at t=1m -> starts timer, not yet notified
            self.current_time += timedelta(minutes=1)
            smi_state["stdout"] = b"0, NVIDIA GeForce RTX 4090, 2, 1024, 24576, 38\n"
            r_idle0 = await wm.check_watcher(w_idle.id)
            self.assertFalse(r_idle0["triggered"])
            self.assertTrue(r_idle0["detail"]["is_idle_now"])
            self.assertEqual(r_idle0["detail"]["idle_elapsed_seconds"], 0.0)
            self.assertEqual(len(dispatched), 0)

            # Still idle at t+6min -> fires ONCE ("显卡已空闲")
            self.current_time += timedelta(minutes=6)
            r_idle6 = await wm.check_watcher(w_idle.id)
            self.assertTrue(r_idle6["triggered"])
            self.assertEqual(r_idle6["watcher"]["status"], "triggered")
            self.assertEqual(len(dispatched), 1)
            self.assertIn("显卡已空闲", dispatched[0].title)

            # Still idle at t+10min -> does NOT spam again
            self.current_time += timedelta(minutes=4)
            r_idle10 = await wm.check_watcher(w_idle.id)
            self.assertFalse(r_idle10["triggered"])
            self.assertTrue(r_idle10["detail"]["notified_idle"])
            self.assertEqual(len(dispatched), 1)

            # Becomes busy -> resets episode state
            self.current_time += timedelta(minutes=1)
            smi_state["stdout"] = b"0, NVIDIA GeForce RTX 4090, 90, 18000, 24576, 68\n"
            r_busy2 = await wm.check_watcher(w_idle.id)
            self.assertFalse(r_busy2["triggered"])
            self.assertFalse(r_busy2["detail"]["notified_idle"])

            # Becomes idle again -> 0 min (no alert) -> +6 min (fires again!)
            self.current_time += timedelta(minutes=1)
            smi_state["stdout"] = b"0, NVIDIA GeForce RTX 4090, 1, 512, 24576, 36\n"
            r_idle_again0 = await wm.check_watcher(w_idle.id)
            self.assertFalse(r_idle_again0["triggered"])

            self.current_time += timedelta(minutes=6)
            r_idle_again6 = await wm.check_watcher(w_idle.id)
            self.assertTrue(r_idle_again6["triggered"])
            self.assertEqual(len(dispatched), 2)

            # --- 6b) Overheat mode: temp_threshold=85 ---
            w_hot = wm.save_watcher(
                WatcherItem(
                    name="4090 高温看守",
                    watcher_type="gpu_idle",
                    enabled=True,
                    config={"mode": "overheat", "temp_threshold": 85},
                    channels=["ch_primary"],
                )
            )
            smi_state["stdout"] = b"0, NVIDIA GeForce RTX 4090, 80, 12000, 24576, 72\n"
            h_ok = await wm.check_watcher(w_hot.id)
            self.assertFalse(h_ok["triggered"])

            smi_state["stdout"] = b"0, NVIDIA GeForce RTX 4090, 99, 22000, 24576, 88\n"
            h_hot = await wm.check_watcher(w_hot.id)
            self.assertTrue(h_hot["triggered"])
            self.assertEqual(len(dispatched), 3)
            self.assertEqual(dispatched[2].level, MessageLevel.WARNING)
            self.assertIn("88", dispatched[2].content)

            # Stays hot -> deduped
            h_hot2 = await wm.check_watcher(w_hot.id)
            self.assertFalse(h_hot2["triggered"])
            self.assertEqual(len(dispatched), 3)

            # --- 6c) Missing nvidia-smi -> friendly Chinese last_error, status="error" ---
            smi_state["mode"] = "missing"
            r_missing = await wm.check_watcher(w_idle.id)
            self.assertFalse(r_missing["triggered"])
            self.assertEqual(r_missing["watcher"]["status"], "error")
            self.assertIsNotNone(r_missing["watcher"]["last_error"])
            self.assertIn("未检测到 nvidia-smi", r_missing["watcher"]["last_error"])
            self.assertEqual(len(dispatched), 3)

    # ------------------------------------------------------------------
    # 7. `file_dir` Watcher (Baseline + New Image Auto-Attachment + Path Guard)
    # ------------------------------------------------------------------

    async def test_file_dir_watcher_baseline_new_image_attachment_and_path_guard(self) -> None:
        watch_dir = self.tmp_root / "renders"
        watch_dir.mkdir(parents=True, exist_ok=True)

        # Pre-existing files prior to watcher initialization
        (watch_dir / "preexisting.txt").write_text("old report", encoding="utf-8")
        (watch_dir / "old_frame.png").write_bytes(b"\x89PNG\r\n\x1a\nOLD_FRAME_DATA")

        wm = self._make_manager()
        dispatched, patch_ctx = self._patch_webhook_capture()

        with patch_ctx:
            w_dir = wm.save_watcher(
                WatcherItem(
                    name="渲染图输出目录监控",
                    watcher_type="file_dir",
                    enabled=True,
                    config={
                        "dir_path": str(watch_dir),
                        "attach_image": True,
                    },
                    channels=["ch_primary"],
                )
            )

            # First check: records baseline (NOT pushed)
            f1 = await wm.check_watcher(w_dir.id)
            self.assertFalse(f1["triggered"])
            self.assertTrue(f1["detail"].get("baseline_initialized"))
            self.assertEqual(f1["detail"]["file_count"], 2)
            self.assertEqual(len(dispatched), 0)

            # Write a new PNG image into the watched directory
            png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR_NEW_CAPTURE_IMAGE"
            (watch_dir / "capture_new.png").write_bytes(png_bytes)

            # Second check: detects new PNG and dispatches materialized MediaAttachment
            f2 = await wm.check_watcher(w_dir.id)
            self.assertTrue(f2["triggered"])
            self.assertTrue(f2["changed"])
            self.assertEqual(f2["detail"]["new_files"], ["capture_new.png"])
            self.assertEqual(f2["detail"]["attachments_count"], 1)
            self.assertEqual(len(dispatched), 1)

            sent_msg = dispatched[0]
            self.assertEqual(len(sent_msg.attachments), 1)
            att = sent_msg.attachments[0]
            self.assertEqual(att.kind, "image")
            self.assertEqual(att.filename, "capture_new.png")
            self.assertEqual(att.mime_type, "image/png")
            self.assertIsNotNone(att.token)
            self.assertIsNotNone(att.preview_url)
            self.assertIn(f"/media/{att.token}", att.preview_url or "")
            self.assertIsNotNone(att.base64_data)
            self.assertEqual(base64.b64decode(att.base64_data or ""), png_bytes)

            # Materialized media file exists inside temp media_dir
            assert att.token is not None
            located = self.media_manager.get_media_file(att.token)
            self.assertIsNotNone(located)
            assert located is not None
            self.assertEqual(located[0].read_bytes(), png_bytes)

            # Third check with no new files -> not triggered again
            f3 = await wm.check_watcher(w_dir.id)
            self.assertFalse(f3["triggered"])
            self.assertEqual(len(dispatched), 1)

            # Sensitive system paths rejected safely
            for sensitive_path in (
                "/etc/shadow",
                r"C:\Windows\System32\config\SAM",
                "/etc/passwd",
            ):
                w_bad = wm.save_watcher(
                    WatcherItem(
                        name=f"UnsafeDir-{sensitive_path}",
                        watcher_type="file_dir",
                        enabled=True,
                        config={"dir_path": sensitive_path},
                        channels=["ch_primary"],
                    )
                )
                r_bad = await wm.check_watcher(w_bad.id)
                self.assertFalse(r_bad["triggered"])
                self.assertEqual(r_bad["watcher"]["status"], "error")
                self.assertIn("安全策略拦截", r_bad["error"] or "")
            self.assertEqual(len(dispatched), 1)

    # ------------------------------------------------------------------
    # 8. `log_stream` Watcher (Baseline + Incremental Offset + Rotation)
    # ------------------------------------------------------------------

    async def test_log_stream_watcher_baseline_incremental_offset_and_rotation(self) -> None:
        log_file = self.tmp_root / "app.log"
        initial_content = (
            "2026-11-27 07:00:00 ERROR Historical startup failure\n"
            "2026-11-27 07:00:01 CRITICAL Historical crash before watcher\n"
        )
        log_file.write_text(initial_content, encoding="utf-8")
        initial_size = log_file.stat().st_size

        wm = self._make_manager()
        dispatched, patch_ctx = self._patch_webhook_capture()

        with patch_ctx:
            w_log = wm.save_watcher(
                WatcherItem(
                    name="业务错误日志流",
                    watcher_type="log_stream",
                    enabled=True,
                    config={
                        "file_path": str(log_file),
                        "context_lines": 1,
                    },
                    channels=["ch_primary"],
                )
            )

            # 1) First baseline run skips pre-existing ERROR/CRITICAL lines (offset = file_size)
            l1 = await wm.check_watcher(w_log.id)
            self.assertFalse(l1["triggered"])
            self.assertTrue(l1["detail"].get("baseline_initialized"))
            self.assertEqual(l1["detail"]["offset"], initial_size)
            self.assertEqual(len(dispatched), 0)

            # 2) Appending `INFO ok` advances offset without triggering
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write("2026-11-27 08:01:00 INFO ok\n")
            l2 = await wm.check_watcher(w_log.id)
            self.assertFalse(l2["triggered"])
            self.assertEqual(l2["detail"]["matched_count"], 0)
            self.assertGreater(l2["detail"]["offset"], initial_size)
            self.assertEqual(len(dispatched), 0)

            # 3) Appending CRITICAL OutOfMemoryError triggers notification with context lines
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write("2026-11-27 08:02:00 INFO allocating tensor buffer\n")
                fh.write("2026-11-27 08:02:01 CRITICAL OutOfMemoryError: CUDA OOM\n")
                fh.write("2026-11-27 08:02:02 INFO worker shutting down\n")
            l3 = await wm.check_watcher(w_log.id)
            self.assertTrue(l3["triggered"])
            self.assertFalse(l3["detail"]["rotated"])
            self.assertEqual(l3["detail"]["matched_count"], 1)
            self.assertEqual(len(dispatched), 1)
            self.assertIn("CRITICAL OutOfMemoryError", dispatched[0].content)
            self.assertIn("allocating tensor buffer", dispatched[0].content)
            self.assertIn("worker shutting down", dispatched[0].content)
            self.assertNotIn("Historical startup failure", dispatched[0].content)

            offset_before_rotation = l3["detail"]["offset"]

            # 4) Truncating/rotating log file (file_size < offset) resets offset=0 and triggers cleanly
            rotated_text = "2026-11-27 09:00:00 ERROR DB crash: connection refused\n"
            log_file.write_text(rotated_text, encoding="utf-8")
            rotated_size = log_file.stat().st_size
            self.assertLess(rotated_size, offset_before_rotation)

            l4 = await wm.check_watcher(w_log.id)
            self.assertTrue(l4["triggered"])
            self.assertTrue(l4["detail"]["rotated"])
            self.assertEqual(l4["detail"]["offset"], rotated_size)
            self.assertEqual(l4["detail"]["matched_count"], 1)
            self.assertEqual(len(dispatched), 2)
            self.assertIn("ERROR DB crash", dispatched[1].content)
            self.assertIn("日志轮转", dispatched[1].content)

            # Sensitive path rejected safely for log_stream as well
            w_bad_log = wm.save_watcher(
                WatcherItem(
                    name="UnsafeLog",
                    watcher_type="log_stream",
                    enabled=True,
                    config={"file_path": "/etc/shadow"},
                    channels=["ch_primary"],
                )
            )
            r_bad_log = await wm.check_watcher(w_bad_log.id)
            self.assertFalse(r_bad_log["triggered"])
            self.assertEqual(r_bad_log["watcher"]["status"], "error")
            self.assertIn("安全策略拦截", r_bad_log["error"] or "")

    # ------------------------------------------------------------------
    # 9. `ssl_cert` Watcher (Expiry Warning & Daily Dedup)
    # ------------------------------------------------------------------

    async def test_ssl_cert_watcher_expiry_warning_and_daily_dedup(self) -> None:
        cert_expiry_state: Dict[str, datetime] = {
            "expires_at": self.current_time + timedelta(days=60)
        }
        fetched_hosts: List[Tuple[str, int]] = []

        def mock_cert_fetcher(hostname: str, port: int) -> Dict[str, Any]:
            fetched_hosts.append((hostname, port))
            return {"notAfter": _format_ssl_not_after(cert_expiry_state["expires_at"])}

        wm = self._make_manager(cert_fetcher=mock_cert_fetcher)
        dispatched, patch_ctx = self._patch_webhook_capture()

        with patch_ctx:
            w_ssl = wm.save_watcher(
                WatcherItem(
                    name="官网 HTTPS 证书监控",
                    watcher_type="ssl_cert",
                    enabled=True,
                    config={"hostname": "secure.example.com", "port": 443, "warn_days": 14},
                    channels=["ch_primary"],
                )
            )

            # 1) Expiring in 60 days (> 14) -> healthy, no alert
            s1 = await wm.check_watcher(w_ssl.id)
            self.assertFalse(s1["triggered"])
            self.assertEqual(s1["watcher"]["status"], "healthy")
            self.assertAlmostEqual(s1["detail"]["remaining_days"], 60.0, delta=0.1)
            self.assertEqual(fetched_hosts[-1], ("secure.example.com", 443))
            self.assertEqual(len(dispatched), 0)

            # 2) Expiring in 7 days (<= 14) -> triggers warning
            cert_expiry_state["expires_at"] = self.current_time + timedelta(days=7)
            s2 = await wm.check_watcher(w_ssl.id)
            self.assertTrue(s2["triggered"])
            self.assertEqual(s2["watcher"]["status"], "triggered")
            self.assertAlmostEqual(s2["detail"]["remaining_days"], 7.0, delta=0.1)
            self.assertEqual(len(dispatched), 1)
            self.assertEqual(dispatched[0].level, MessageLevel.WARNING)
            self.assertIn("secure.example.com", dispatched[0].title)

            # 3) Second check on the SAME UTC day (+10 hours) -> does NOT duplicate
            self.current_time += timedelta(hours=10)
            s3 = await wm.check_watcher(w_ssl.id)
            self.assertFalse(s3["triggered"])
            self.assertTrue(s3["detail"]["already_warned_today"])
            self.assertEqual(len(dispatched), 1)

            # 4) Next UTC day (+14 hours, total +24h from initial) -> alerts again!
            self.current_time += timedelta(hours=14)
            s4 = await wm.check_watcher(w_ssl.id)
            self.assertTrue(s4["triggered"])
            self.assertFalse(s4["detail"]["already_warned_today"])
            self.assertAlmostEqual(s4["detail"]["remaining_days"], 6.0, delta=0.1)
            self.assertEqual(len(dispatched), 2)

            # 5) Renewed cert (+90 days) -> healthy again and clears daily dedup marker
            cert_expiry_state["expires_at"] = self.current_time + timedelta(days=90)
            s5 = await wm.check_watcher(w_ssl.id)
            self.assertFalse(s5["triggered"])
            self.assertEqual(s5["watcher"]["status"], "healthy")
            stored_ssl = self.storage.get_watcher(w_ssl.id)
            assert stored_ssl is not None
            self.assertNotIn("last_warned_day", stored_ssl.state)

    # ------------------------------------------------------------------
    # Scheduler Loop Lifecycle & Interval Scheduling Check
    # ------------------------------------------------------------------

    async def test_scheduler_due_check_and_clean_start_shutdown(self) -> None:
        cert_dt = self.current_time + timedelta(days=45)
        fetch_count = 0

        def mock_cert_fetcher(hostname: str, port: int) -> Dict[str, Any]:
            nonlocal fetch_count
            fetch_count += 1
            return {"notAfter": _format_ssl_not_after(cert_dt)}

        wm = self._make_manager(cert_fetcher=mock_cert_fetcher)

        w_enabled = wm.save_watcher(
            WatcherItem(
                name="启用中的证书监控",
                watcher_type="ssl_cert",
                enabled=True,
                interval_seconds=60,
                config={"hostname": "due.example.com", "warn_days": 14},
            )
        )
        wm.save_watcher(
            WatcherItem(
                name="默认关闭的监控",
                watcher_type="ssl_cert",
                enabled=False,
                interval_seconds=15,
                config={"hostname": "disabled.example.com", "warn_days": 14},
            )
        )

        # First due pass runs only the enabled watcher
        due1 = await wm.check_due_watchers()
        self.assertEqual(len(due1), 1)
        self.assertEqual(due1[0]["watcher"]["id"], w_enabled.id)
        self.assertEqual(fetch_count, 1)

        # 30s later (< 60s interval) -> not due yet
        self.current_time += timedelta(seconds=30)
        due2 = await wm.check_due_watchers()
        self.assertEqual(due2, [])
        self.assertEqual(fetch_count, 1)

        # Another 35s later (total 65s >= 60s) -> due again
        self.current_time += timedelta(seconds=35)
        due3 = await wm.check_due_watchers()
        self.assertEqual(len(due3), 1)
        self.assertEqual(fetch_count, 2)

        # Background start() & shutdown() complete cleanly without leaking tasks
        task = wm.start(poll_interval_seconds=0.1)
        self.assertIsNotNone(task)
        await asyncio.sleep(0.02)
        await wm.shutdown()
        self.assertIsNone(wm._task)


if __name__ == "__main__":
    unittest.main()
