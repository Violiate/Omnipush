from __future__ import annotations

import base64
import email
from email import policy as email_policy
from email.parser import BytesParser
import hashlib
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

import httpx

from omnipush.channels import get_channel_plugin, resolve_channel_type
from omnipush.channels.domestic import FeishuChannel, OneBotChannel, WeComWebhookChannel
from omnipush.channels.international import BarkChannel, DiscordChannel, TelegramChannel
from omnipush.channels.system_custom import (
    CustomWebhookChannel,
    SmtpChannel,
    VoiceSmsWebhookChannel,
)
from omnipush.engine import OmniPushEngine, normalize_for_smart_dedup
from omnipush.escalation import EscalationManager
from omnipush.media import MediaManager
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelInstance,
    MediaAttachment,
    MessageFormat,
    MessageLevel,
    PushMessage,
    RoutingProfile,
)
from omnipush.server.app import create_app
from omnipush.server.auth import reset_app_token_rate_limiter
from omnipush.storage import OmniPushStorage

_REAL_ASYNC_CLIENT = httpx.AsyncClient

# Valid 1x1 transparent PNG
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII="
)
_TINY_PNG_BYTES = base64.b64decode(_TINY_PNG_B64)
_SAMPLE_PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"
_SAMPLE_PDF_B64 = base64.b64encode(_SAMPLE_PDF_BYTES).decode("ascii")


def _make_mock_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> httpx.AsyncClient:
    """Create an offline httpx.AsyncClient backed by MockTransport."""
    return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler))


def _patch_engine_http(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Any:
    """Patch `omnipush.engine.httpx.AsyncClient` so all engine deliveries stay 100% offline."""
    return patch(
        "omnipush.engine.httpx.AsyncClient",
        side_effect=lambda *args, **kwargs: _make_mock_client(handler),
    )


def _parse_multipart_request(request: httpx.Request) -> Dict[str, Dict[str, Any]]:
    """Parse an outgoing multipart/form-data httpx.Request into a field map."""
    content_type = request.headers.get("content-type", "")
    raw_mime = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        + request.content
    )
    parsed = BytesParser(policy=email_policy.default).parsebytes(raw_mime)
    parts: Dict[str, Dict[str, Any]] = {}
    for part in parsed.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        parts[str(name)] = {
            "filename": part.get_filename(),
            "content_type": part.get_content_type(),
            "bytes": payload,
            "text": payload.decode("utf-8", errors="replace"),
        }
    return parts


async def _shutdown_app_managers(app: Any) -> None:
    """Gracefully shut down all managers attached to a FastAPI app instance."""
    for attr in (
        "remote_bridge",
        "watcher_manager",
        "escalation_manager",
        "watchdog_manager",
        "runbook_executor",
        "mcp_guard_manager",
        "agent_orchestrator",
    ):
        mgr = getattr(app.state, attr, None)
        if mgr is not None and hasattr(mgr, "shutdown"):
            await mgr.shutdown()
    for attr in ("mcp_sse_hub", "sse_hub", "approval_manager"):
        mgr = getattr(app.state, attr, None)
        if mgr is not None and hasattr(mgr, "shutdown"):
            mgr.shutdown()


# ===========================================================================
# 1. Database Idempotent Migration (Stage 6 -> Stage 7/8)
# ===========================================================================


class TestStage7DatabaseMigration(unittest.TestCase):
    """Verify idempotent `_ensure_column` migration from a legacy Stage 6 SQLite DB."""

    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "legacy_stage6.db"
        self._storages: List[OmniPushStorage] = []

    def tearDown(self) -> None:
        for st in self._storages:
            st.close()
        self._storages.clear()
        self._tmp_dir.cleanup()

    def test_legacy_stage6_db_migrates_seamlessly_and_preserves_existing_rows(self) -> None:
        # Build a genuine Stage 6 SQLite database WITHOUT Stage 7/8 columns or tables
        raw_conn = sqlite3.connect(str(self.db_path))
        try:
            raw_conn.executescript(
                """
                CREATE TABLE profiles (
                    name TEXT PRIMARY KEY,
                    description TEXT NOT NULL DEFAULT '',
                    channel_ids_json TEXT NOT NULL DEFAULT '[]',
                    failover_channel_ids_json TEXT NOT NULL DEFAULT '[]',
                    dedup_window_seconds INTEGER NOT NULL DEFAULT 0,
                    respect_dnd INTEGER NOT NULL DEFAULT 1,
                    trigger_agent_on_levels_json TEXT NOT NULL DEFAULT '["error","critical"]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE push_history (
                    message_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    format TEXT NOT NULL,
                    level TEXT NOT NULL,
                    url TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    profile TEXT,
                    source TEXT NOT NULL DEFAULT 'sdk',
                    suppressed_by_dedup INTEGER NOT NULL DEFAULT 0,
                    dedup_count INTEGER NOT NULL DEFAULT 0,
                    queued_by_dnd INTEGER NOT NULL DEFAULT 0,
                    overall_success INTEGER NOT NULL DEFAULT 0,
                    results_json TEXT NOT NULL DEFAULT '{}',
                    agent_analysis TEXT,
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE approvals (
                    id TEXT PRIMARY KEY,
                    token TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    options_json TEXT NOT NULL DEFAULT '["approve","reject"]',
                    status TEXT NOT NULL DEFAULT 'pending',
                    decision TEXT,
                    comment TEXT,
                    requester TEXT NOT NULL DEFAULT 'system',
                    created_at TEXT NOT NULL,
                    expires_at TEXT,
                    decided_at TEXT
                );
                """
            )
            now_iso = "2026-10-01T08:00:00+00:00"
            raw_conn.execute(
                """
                INSERT INTO profiles (
                    name, description, channel_ids_json, failover_channel_ids_json,
                    dedup_window_seconds, respect_dnd, trigger_agent_on_levels_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "legacy_ops",
                    "Stage 6 ops profile",
                    '["ch_legacy_1"]',
                    '["ch_legacy_fb"]',
                    120,
                    1,
                    '["error","critical"]',
                    now_iso,
                    now_iso,
                ),
            )
            raw_conn.execute(
                """
                INSERT INTO push_history (
                    message_id, title, content, format, level, url, tags_json,
                    profile, source, suppressed_by_dedup, dedup_count, queued_by_dnd,
                    overall_success, results_json, agent_analysis, extra_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "msg_legacy_001",
                    "Legacy Alert",
                    "Disk usage 92%",
                    "markdown",
                    "warning",
                    "https://monitor.example.com/1",
                    '["ops"]',
                    "legacy_ops",
                    "rest_api",
                    0,
                    0,
                    0,
                    1,
                    "{}",
                    None,
                    '{"env":"prod"}',
                    now_iso,
                ),
            )
            raw_conn.execute(
                """
                INSERT INTO approvals (
                    id, token, title, description, options_json, status,
                    decision, comment, requester, created_at, expires_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "apr_legacy_001",
                    "legacy_tok_1234567890",
                    "Deploy v1.9",
                    "Approve legacy deployment",
                    '["approve","reject"]',
                    "pending",
                    None,
                    None,
                    "ci_bot",
                    now_iso,
                    None,
                    None,
                ),
            )
            raw_conn.commit()
        finally:
            raw_conn.close()

        # First open triggers idempotent migrations
        storage = OmniPushStorage(self.db_path)
        self._storages.append(storage)

        conn = storage._require_conn()
        profile_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()
        }
        self.assertTrue(
            {
                "dedup_mode",
                "escalation_enabled",
                "escalation_ack_timeout_seconds",
                "escalation_channel_ids_json",
            }.issubset(profile_cols)
        )

        history_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(push_history)").fetchall()
        }
        self.assertTrue({"attachments_json", "topic", "ack_status"}.issubset(history_cols))

        approval_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(approvals)").fetchall()
        }
        self.assertTrue(
            {
                "input_fields_json",
                "input_values_json",
                "attachment_tokens_json",
                "metadata_json",
            }.issubset(approval_cols)
        )

        tables = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        self.assertTrue(
            {
                "media_blobs",
                "escalations",
                "app_tokens",
                "topics",
                "topic_subscribers",
            }.issubset(tables)
        )

        # Verify legacy rows remain intact and readable with expected defaults
        prof = storage.get_profile("legacy_ops")
        self.assertIsNotNone(prof)
        assert prof is not None
        self.assertEqual(prof.description, "Stage 6 ops profile")
        self.assertEqual(prof.channel_ids, ["ch_legacy_1"])
        self.assertEqual(prof.dedup_window_seconds, 120)
        self.assertEqual(prof.dedup_mode, "smart")
        self.assertFalse(prof.escalation_enabled)
        self.assertEqual(prof.escalation_ack_timeout_seconds, 180)
        self.assertEqual(prof.escalation_channel_ids, [])

        hist = storage.get_history("msg_legacy_001")
        self.assertIsNotNone(hist)
        assert hist is not None
        self.assertEqual(hist["title"], "Legacy Alert")
        self.assertEqual(hist["content"], "Disk usage 92%")
        self.assertEqual(hist["attachments"], [])
        self.assertIsNone(hist["topic"])
        self.assertIsNone(hist["ack_status"])

        apr = storage.get_approval("apr_legacy_001")
        self.assertIsNotNone(apr)
        assert apr is not None
        self.assertEqual(apr.title, "Deploy v1.9")
        self.assertEqual(apr.requester, "ci_bot")
        self.assertEqual(apr.input_fields, [])
        self.assertEqual(apr.input_values, {})
        self.assertEqual(apr.attachment_tokens, [])
        self.assertEqual(apr.metadata, {})

        # Close and re-open to verify full idempotency
        storage.close()
        self._storages.remove(storage)

        storage_reopen = OmniPushStorage(self.db_path)
        self._storages.append(storage_reopen)
        self.assertIsNotNone(storage_reopen.get_profile("legacy_ops"))
        self.assertIsNotNone(storage_reopen.get_history("msg_legacy_001"))
        self.assertIsNotNone(storage_reopen.get_approval("apr_legacy_001"))


# ===========================================================================
# 2. Smart Normalized Dedup & Sliding-Window Alert Storm Guard
# ===========================================================================


class TestStage7SmartDedupAndStormGuard(unittest.IsolatedAsyncioTestCase):
    """Verify smart dedup token masking vs exact dedup, plus opt-in storm guard."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "dedup_storm.db")
        self._clock = datetime(2026, 11, 27, 15, 0, 0, tzinfo=timezone.utc)
        self.engine = OmniPushEngine(
            storage=self.storage,
            retry_base_delay=0.0,
            now_fn=lambda: self._clock,
        )
        self.delivered: List[PushMessage] = []

        self.storage.save_channel(
            ChannelInstance(
                id="ch_hook",
                channel_type="custom_webhook",
                name="Test Hook",
                enabled=True,
                config={"url": "https://hook.local.test/alert"},
                max_retries=0,
            )
        )

        async def _fake_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.delivered.append(msg)
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                raw_response={"ok": True},
            )

        self._p_send = patch.object(
            CustomWebhookChannel, "_do_send", side_effect=_fake_send
        )
        self._p_send.start()

    async def asyncTearDown(self) -> None:
        self._p_send.stop()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_smart_dedup_suppresses_dynamic_tokens_while_exact_does_not(self) -> None:
        text_a = (
            "[2026-11-27T15:00:01Z] req=550e8400-e29b-41d4-a716-446655440000 "
            "upstream=10.0.1.12:8080 ptr=0x7ffe1234 timeout after 523ms"
        )
        text_b = (
            "[2026-11-27T15:00:05Z] req=6ba7b810-9dad-11d1-80b4-00c04fd430c8 "
            "upstream=10.0.1.99:9090 ptr=0x7ffeabcd timeout after 891ms"
        )

        norm_a = normalize_for_smart_dedup(text_a)
        norm_b = normalize_for_smart_dedup(text_b)
        self.assertEqual(norm_a, norm_b)
        for placeholder in ("<TS>", "<UUID>", "<IP>", "<HEX>", "<NUM>"):
            self.assertIn(placeholder, norm_a)

        # Profile 1: smart dedup mode
        self.storage.save_profile(
            RoutingProfile(
                name="smart_dedup_prof",
                channel_ids=["ch_hook"],
                dedup_window_seconds=60,
                dedup_mode="smart",
            )
        )
        r1 = await self.engine.dispatch(
            PushMessage(
                title="Upstream Timeout @ 2026-11-27T15:00:01Z",
                content=text_a,
                level=MessageLevel.ERROR,
                profile="smart_dedup_prof",
            )
        )
        self.assertFalse(r1.suppressed_by_dedup)
        self.assertTrue(r1.overall_success)
        self.assertEqual(len(self.delivered), 1)

        self._clock += timedelta(seconds=4)
        r2 = await self.engine.dispatch(
            PushMessage(
                title="Upstream Timeout @ 2026-11-27T15:00:05Z",
                content=text_b,
                level=MessageLevel.ERROR,
                profile="smart_dedup_prof",
            )
        )
        self.assertTrue(r2.suppressed_by_dedup)
        self.assertEqual(r2.dedup_count, 2)
        self.assertEqual(len(self.delivered), 1)

        # Profile 2: exact dedup mode -> differing dynamic tokens must NOT be suppressed
        self.storage.save_profile(
            RoutingProfile(
                name="exact_dedup_prof",
                channel_ids=["ch_hook"],
                dedup_window_seconds=60,
                dedup_mode="exact",
            )
        )
        self.delivered.clear()

        e1 = await self.engine.dispatch(
            PushMessage(
                title="Upstream Timeout @ 2026-11-27T15:00:01Z",
                content=text_a,
                level=MessageLevel.ERROR,
                profile="exact_dedup_prof",
            )
        )
        self.assertFalse(e1.suppressed_by_dedup)

        e2 = await self.engine.dispatch(
            PushMessage(
                title="Upstream Timeout @ 2026-11-27T15:00:05Z",
                content=text_b,
                level=MessageLevel.ERROR,
                profile="exact_dedup_prof",
            )
        )
        self.assertFalse(e2.suppressed_by_dedup)
        self.assertEqual(len(self.delivered), 2)

        # Exact identical repeat IS suppressed
        e3 = await self.engine.dispatch(
            PushMessage(
                title="Upstream Timeout @ 2026-11-27T15:00:05Z",
                content=text_b,
                level=MessageLevel.ERROR,
                profile="exact_dedup_prof",
            )
        )
        self.assertTrue(e3.suppressed_by_dedup)
        self.assertEqual(e3.dedup_count, 2)
        self.assertEqual(len(self.delivered), 2)

    async def test_storm_guard_default_false_and_sliding_window_buffering_and_flush(self) -> None:
        # 1. Verify default storm_guard_enabled is False
        enabled_default, _, _ = self.engine._storm_settings()
        self.assertFalse(enabled_default)

        for idx in range(1, 5):
            rep = await self.engine.dispatch(
                PushMessage(
                    title=f"Baseline Error #{idx}",
                    content=f"Distinct issue alpha-{idx}",
                    level=MessageLevel.ERROR,
                    source="ci_runner",
                )
            )
            self.assertFalse(rep.storm_buffered)
            self.assertTrue(rep.overall_success)
        self.assertEqual(len(self.delivered), 4)

        # 2. Enable storm guard: threshold=3, window=60s
        self.delivered.clear()
        self.engine.set_setting("storm_guard_enabled", True)
        self.engine.set_setting("storm_threshold", 3)
        self.engine.set_setting("storm_window_seconds", 60)

        # Messages 1-3 dispatch normally
        for idx in range(1, 4):
            self._clock += timedelta(seconds=1)
            rep = await self.engine.dispatch(
                PushMessage(
                    title=f"Service Crash #{idx}",
                    content=f"Worker pod-{idx} exited unexpectedly",
                    level=MessageLevel.ERROR,
                    source="k8s_monitor",
                )
            )
            self.assertFalse(rep.storm_buffered, f"Message {idx} should not be buffered")
            self.assertTrue(rep.overall_success)
        self.assertEqual(len(self.delivered), 3)
        self.assertEqual(self.engine.get_storm_buffered_count(), 0)

        # Messages 4-6 enter storm buffer
        for idx in range(4, 7):
            self._clock += timedelta(seconds=1)
            rep = await self.engine.dispatch(
                PushMessage(
                    title=f"Service Crash #{idx}",
                    content=f"Worker pod-{idx} exited unexpectedly",
                    level=MessageLevel.ERROR,
                    source="k8s_monitor",
                )
            )
            self.assertTrue(rep.storm_buffered, f"Message {idx} should be storm buffered")
            self.assertTrue(rep.overall_success)
        self.assertEqual(len(self.delivered), 3)
        self.assertEqual(self.engine.get_storm_buffered_count(), 3)

        # Flush storm buffer -> 1 consolidated summary alert
        flush_report = await self.engine.flush_storm_buffer()
        self.assertIsNotNone(flush_report)
        assert flush_report is not None
        self.assertTrue(flush_report.overall_success)
        self.assertIn("🌪️ 告警风暴汇总", flush_report.title)
        self.assertIn("3 条", flush_report.title)
        self.assertEqual(self.engine.get_storm_buffered_count(), 0)
        self.assertEqual(len(self.delivered), 4)

        summary_msg = self.delivered[-1]
        self.assertIn("🌪️ 告警风暴汇总", summary_msg.title)
        for idx in range(4, 7):
            self.assertIn(f"Service Crash #{idx}", summary_msg.content)

        # Second flush on empty buffer returns None
        self.assertIsNone(await self.engine.flush_storm_buffer())


# ===========================================================================
# 3. Multimodal Media Warehouse & Native / Fallback Channel Delivery
# ===========================================================================


class TestStage7MediaWarehouseAndMultimodalChannels(unittest.IsolatedAsyncioTestCase):
    """Verify MediaManager security/TTL/serving and native/fallback channel delivery."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self._tmp_dir.name)
        self.media_dir = self.base_dir / "media_store"
        self.storage = OmniPushStorage(self.base_dir / "media.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.media_manager = MediaManager(
            storage=self.storage,
            media_dir=self.media_dir,
            max_file_bytes=10 * 1024 * 1024,
            default_ttl_hours=72,
        )
        self.app = create_app(engine=self.engine, storage=self.storage)
        self.app.state.media_manager = self.media_manager
        self.engine.media_manager = self.media_manager

        self.local_client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://testserver",
        )
        self.remote_client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.20", 51000)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.local_client.aclose()
        await self.remote_client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_media_warehouse_serving_security_size_limit_and_ttl_cleanup(self) -> None:
        # 1. Base64 PNG upload (with data-URI prefix) -> persisted in media_dir & served via GET /media/{token}
        png_meta = self.media_manager.save_base64(
            f"data:image/png;base64,{_TINY_PNG_B64}",
            filename="gpu_plot.png",
        )
        token_png = png_meta["token"]
        self.assertTrue(Path(png_meta["file_path"]).is_file())
        self.assertEqual(png_meta["mime_type"], "image/png")

        resp_png = await self.local_client.get(f"/media/{token_png}")
        self.assertEqual(resp_png.status_code, 200)
        self.assertEqual(resp_png.content, _TINY_PNG_BYTES)
        self.assertTrue(resp_png.headers["content-type"].startswith("image/png"))

        # 2. Trusted local file ingestion succeeds; untrusted fails unless in media_allowed_dirs
        trusted_dir = self.base_dir / "trusted_exports"
        trusted_dir.mkdir(parents=True, exist_ok=True)
        local_sample = trusted_dir / "summary.txt"
        local_sample.write_bytes(b"OmniPush local report bytes")

        local_meta = self.media_manager.save_local_file(
            local_sample, trusted_local=True
        )
        resp_local = await self.local_client.get(f"/media/{local_meta['token']}")
        self.assertEqual(resp_local.status_code, 200)
        self.assertEqual(resp_local.content, b"OmniPush local report bytes")

        with self.assertRaises(PermissionError):
            self.media_manager.save_local_file(local_sample, trusted_local=False)

        # 3. Path traversal tokens rejected directly and over HTTP
        for bad_tok in ("../secret", "foo/bar", "..\\secret", "abc..def", ""):
            self.assertIsNone(self.media_manager.get_media_file(bad_tok))

        for bad_url in (
            "/media/..%2Fsecret",
            "/media/foo%2Fbar",
            "/media/nonexistent_token_9999",
        ):
            r_bad = await self.local_client.get(bad_url)
            self.assertEqual(r_bad.status_code, 404)

        # 4. Untrusted remote local_path via REST POST /api/v1/push -> HTTP 403
        #    (even if caller tries to spoof source="sdk")
        self.storage.set_setting("api_key", "media_master_key")
        secret_file = self.base_dir / "private_secret.env"
        secret_file.write_text("TOP_SECRET=1", encoding="utf-8")

        resp_403 = await self.remote_client.post(
            "/api/v1/push",
            headers={"Authorization": "Bearer media_master_key"},
            json={
                "title": "Exfil attempt",
                "content": "Trying to read local file over REST",
                "source": "sdk",
                "attachments": [
                    {
                        "kind": "file",
                        "filename": "private_secret.env",
                        "local_path": str(secret_file),
                    }
                ],
            },
        )
        self.assertEqual(resp_403.status_code, 403)
        self.assertIn("media_allowed_dirs", resp_403.json()["detail"])

        # 5. Enforce max size limit
        small_mm = MediaManager(
            storage=self.storage,
            media_dir=self.media_dir,
            max_file_bytes=32,
        )
        with self.assertRaises(ValueError):
            small_mm.save_bytes(b"X" * 33, filename="oversize.bin")
        with self.assertRaises(ValueError):
            small_mm.save_base64(
                base64.b64encode(b"Y" * 64).decode("ascii"),
                filename="oversize_b64.bin",
            )

        # Also test REST upload endpoint enforces configured media_max_bytes
        self.storage.set_setting("media_max_bytes", 32)
        resp_oversize = await self.local_client.post(
            "/api/v1/media/upload",
            json={
                "filename": "too_big.png",
                "base64_data": base64.b64encode(b"Z" * 40).decode("ascii"),
            },
        )
        self.assertEqual(resp_oversize.status_code, 422)
        self.storage.delete_setting("media_max_bytes")

        # 6. cleanup_expired() removes expired blobs from disk & DB while preserving active blobs
        expired_meta = self.media_manager.save_bytes(
            b"stale blob content", filename="stale.txt", mime_type="text/plain"
        )
        expired_token = expired_meta["token"]
        expired_path = Path(expired_meta["file_path"])
        self.assertTrue(expired_path.is_file())

        past_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        conn = self.storage._require_conn()
        conn.execute(
            "UPDATE media_blobs SET expires_at = ? WHERE token = ?",
            (past_iso, expired_token),
        )
        conn.commit()

        # Expired blob is refused immediately before cleanup
        self.assertIsNone(self.media_manager.get_media_file(expired_token))
        self.assertEqual(
            (await self.local_client.get(f"/media/{expired_token}")).status_code, 404
        )

        removed = self.media_manager.cleanup_expired()
        self.assertEqual(removed, 1)
        self.assertFalse(expired_path.exists())
        self.assertIsNone(self.storage.get_media_blob(expired_token))

        # Active PNG blob remains intact
        self.assertIsNotNone(self.media_manager.get_media_file(token_png))
        self.assertTrue(Path(png_meta["file_path"]).is_file())

    async def test_telegram_native_send_photo_and_send_document(self) -> None:
        captured: List[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 101}})

        tg = TelegramChannel()
        config = {"bot_token": "123456:FAKE_TOKEN", "chat_id": "-100999999"}

        async with _make_mock_client(handler) as client:
            # Image -> sendPhoto with HTML caption
            img_msg = PushMessage(
                title="GPU 监控截图",
                content="当前显存 **98%** 告警",
                format=MessageFormat.MARKDOWN,
                attachments=[
                    MediaAttachment(
                        kind="image",
                        filename="gpu.png",
                        mime_type="image/png",
                        base64_data=_TINY_PNG_B64,
                    )
                ],
            )
            res_img = await tg.send(img_msg, config, client, channel_id="ch_tg")
            self.assertTrue(res_img.success)

            # File -> sendDocument with HTML caption
            file_msg = PushMessage(
                title="月度账单报表",
                content="请查阅附带 `PDF` 文档",
                format=MessageFormat.MARKDOWN,
                attachments=[
                    MediaAttachment(
                        kind="file",
                        filename="invoice.pdf",
                        mime_type="application/pdf",
                        base64_data=_SAMPLE_PDF_B64,
                    )
                ],
            )
            res_file = await tg.send(file_msg, config, client, channel_id="ch_tg")
            self.assertTrue(res_file.success)

        self.assertEqual(len(captured), 2)

        req_photo = captured[0]
        self.assertTrue(str(req_photo.url).endswith("/bot123456:FAKE_TOKEN/sendPhoto"))
        self.assertIn("multipart/form-data", req_photo.headers["content-type"])
        photo_parts = _parse_multipart_request(req_photo)
        self.assertEqual(photo_parts["chat_id"]["text"], "-100999999")
        self.assertEqual(photo_parts["parse_mode"]["text"], "HTML")
        self.assertIn("<b>GPU 监控截图</b>", photo_parts["caption"]["text"])
        self.assertIn("<b>98%</b>", photo_parts["caption"]["text"])
        self.assertEqual(photo_parts["photo"]["filename"], "gpu.png")
        self.assertEqual(photo_parts["photo"]["bytes"], _TINY_PNG_BYTES)

        req_doc = captured[1]
        self.assertTrue(str(req_doc.url).endswith("/bot123456:FAKE_TOKEN/sendDocument"))
        doc_parts = _parse_multipart_request(req_doc)
        self.assertEqual(doc_parts["parse_mode"]["text"], "HTML")
        self.assertIn("<code>PDF</code>", doc_parts["caption"]["text"])
        self.assertEqual(doc_parts["document"]["filename"], "invoice.pdf")
        self.assertEqual(doc_parts["document"]["bytes"], _SAMPLE_PDF_BYTES)

    async def test_discord_native_multipart_payload_json_and_files(self) -> None:
        captured: List[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={"id": "msg_discord_1"})

        dc = DiscordChannel()
        config = {
            "webhook_url": "https://discord.com/api/webhooks/111/fake_hook",
            "username": "OmniPush Bot",
        }
        msg = PushMessage(
            title="构建产物截图",
            content="UI 回归测试完成",
            level=MessageLevel.SUCCESS,
            attachments=[
                MediaAttachment(
                    kind="image",
                    filename="diff.png",
                    mime_type="image/png",
                    base64_data=_TINY_PNG_B64,
                )
            ],
        )

        async with _make_mock_client(handler) as client:
            res = await dc.send(msg, config, client, channel_id="ch_dc")
            self.assertTrue(res.success)

        self.assertEqual(len(captured), 1)
        req = captured[0]
        self.assertIn("multipart/form-data", req.headers["content-type"])
        parts = _parse_multipart_request(req)
        self.assertIn("payload_json", parts)
        self.assertIn("files[0]", parts)

        payload_json = json.loads(parts["payload_json"]["text"])
        self.assertEqual(payload_json["username"], "OmniPush Bot")
        self.assertEqual(payload_json["embeds"][0]["title"], "构建产物截图")
        self.assertEqual(parts["files[0]"]["filename"], "diff.png")
        self.assertEqual(parts["files[0]"]["bytes"], _TINY_PNG_BYTES)

    async def test_wecom_webhook_markdown_and_secondary_image_base64_md5(self) -> None:
        captured_payloads: List[Dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

        wecom = WeComWebhookChannel()
        config = {"token": "wecom_fake_key_123", "msg_type": "markdown"}
        msg = PushMessage(
            title="集群监控快照",
            content="节点 CPU 负载趋势图如下",
            attachments=[
                MediaAttachment(
                    kind="image",
                    filename="cpu.png",
                    mime_type="image/png",
                    base64_data=_TINY_PNG_B64,
                )
            ],
        )

        async with _make_mock_client(handler) as client:
            res = await wecom.send(msg, config, client, channel_id="ch_wecom")
            self.assertTrue(res.success)

        self.assertEqual(len(captured_payloads), 2)
        self.assertEqual(captured_payloads[0]["msgtype"], "markdown")
        self.assertIn("集群监控快照", captured_payloads[0]["markdown"]["content"])

        self.assertEqual(captured_payloads[1]["msgtype"], "image")
        self.assertEqual(captured_payloads[1]["image"]["base64"], _TINY_PNG_B64)
        self.assertEqual(
            captured_payloads[1]["image"]["md5"],
            hashlib.md5(_TINY_PNG_BYTES).hexdigest(),
        )

    async def test_onebot_cq_image_base64_appended(self) -> None:
        captured_payloads: List[Dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"status": "ok", "retcode": 0})

        ob = OneBotChannel()
        config = {"base_url": "http://127.0.0.1:3000", "group_id": "888888"}
        msg = PushMessage(
            title="QQ 抓拍通知",
            content="检测到异常画面",
            attachments=[
                MediaAttachment(
                    kind="image",
                    filename="cam.png",
                    mime_type="image/png",
                    base64_data=_TINY_PNG_B64,
                )
            ],
        )

        async with _make_mock_client(handler) as client:
            res = await ob.send(msg, config, client, channel_id="ch_qq")
            self.assertTrue(res.success)

        self.assertEqual(len(captured_payloads), 1)
        sent_text = captured_payloads[0]["message"]
        self.assertIn("QQ 抓拍通知", sent_text)
        self.assertIn(f"[CQ:image,file=base64://{_TINY_PNG_B64}]", sent_text)

    async def test_smtp_cid_embedded_image_and_file_attachment(self) -> None:
        sent_raw_emails: List[str] = []

        mock_smtp_instance = MagicMock()
        mock_smtp_instance.sendmail.side_effect = (
            lambda sender, receivers, raw_mime: sent_raw_emails.append(raw_mime)
        )

        smtp_channel = SmtpChannel()
        config = {
            "host": "smtp.example.test",
            "port": 465,
            "use_ssl": True,
            "user": "bot@example.test",
            "password": "secret_password",
            "receivers": "ops@example.test",
        }

        with patch(
            "omnipush.channels.system_custom.smtplib.SMTP_SSL",
            return_value=mock_smtp_instance,
        ) as mock_ssl_cls:
            # Case A: Image only -> multipart/related with cid: inline image
            msg_img = PushMessage(
                title="日报图表",
                content="请查看内嵌图片",
                attachments=[
                    MediaAttachment(
                        id="img01",
                        kind="image",
                        filename="chart.png",
                        mime_type="image/png",
                        base64_data=_TINY_PNG_B64,
                    )
                ],
            )
            res_a = await smtp_channel.send(msg_img, config, None, channel_id="ch_smtp")
            self.assertTrue(res_a.success)

            # Case B: Image + File -> multipart/mixed containing multipart/related + attachment
            msg_both = PushMessage(
                title="日报图表与数据",
                content="含内嵌图与附件",
                attachments=[
                    MediaAttachment(
                        id="img02",
                        kind="image",
                        filename="chart.png",
                        mime_type="image/png",
                        base64_data=_TINY_PNG_B64,
                    ),
                    MediaAttachment(
                        id="doc01",
                        kind="file",
                        filename="metrics.pdf",
                        mime_type="application/pdf",
                        base64_data=_SAMPLE_PDF_B64,
                    ),
                ],
            )
            res_b = await smtp_channel.send(msg_both, config, None, channel_id="ch_smtp")
            self.assertTrue(res_b.success)
            self.assertEqual(mock_ssl_cls.call_count, 2)

        self.assertEqual(len(sent_raw_emails), 2)

        # Inspect Email A (multipart/related)
        parsed_a = email.message_from_string(sent_raw_emails[0])
        self.assertEqual(parsed_a.get_content_type(), "multipart/related")
        html_a = ""
        cid_a = ""
        img_bytes_a = b""
        for part in parsed_a.walk():
            if part.get_content_type() == "text/html":
                html_a = (part.get_payload(decode=True) or b"").decode("utf-8")
            elif part.get_content_type() == "image/png":
                cid_a = str(part.get("Content-ID") or "").strip("<>")
                img_bytes_a = part.get_payload(decode=True) or b""
        self.assertTrue(cid_a)
        self.assertIn(f'src="cid:{cid_a}"', html_a)
        self.assertEqual(img_bytes_a, _TINY_PNG_BYTES)

        # Inspect Email B (multipart/mixed with multipart/related + file attachment)
        parsed_b = email.message_from_string(sent_raw_emails[1])
        self.assertEqual(parsed_b.get_content_type(), "multipart/mixed")
        subtypes_b = [p.get_content_type() for p in parsed_b.walk()]
        self.assertIn("multipart/related", subtypes_b)
        found_cid_img = False
        found_pdf_att = False
        for part in parsed_b.walk():
            disp = str(part.get("Content-Disposition") or "")
            if part.get_content_type() == "image/png" and "inline" in disp:
                self.assertEqual(part.get_payload(decode=True), _TINY_PNG_BYTES)
                found_cid_img = True
            elif part.get_content_type() == "application/pdf" and "attachment" in disp:
                self.assertEqual(part.get_filename(), "metrics.pdf")
                self.assertEqual(part.get_payload(decode=True), _SAMPLE_PDF_BYTES)
                found_pdf_att = True
        self.assertTrue(found_cid_img)
        self.assertTrue(found_pdf_att)

    async def test_fallback_link_channels_bark_and_feishu_append_media_url(self) -> None:
        self.storage.save_channel(
            ChannelInstance(
                id="ch_bark",
                channel_type="bark",
                name="My Bark",
                enabled=True,
                config={"token": "bark_dev_key", "server": "https://bark.example.test"},
                max_retries=0,
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_feishu",
                channel_type="feishu",
                name="My Feishu",
                enabled=True,
                config={"token": "https://feishu.example.test/hook/abc"},
                max_retries=0,
            )
        )

        captured: Dict[str, Dict[str, Any]] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            if "bark.example.test" in str(request.url):
                captured["bark"] = body
                return httpx.Response(200, json={"code": 200, "message": "success"})
            if "feishu.example.test" in str(request.url):
                captured["feishu"] = body
                return httpx.Response(200, json={"code": 0, "msg": "success"})
            return httpx.Response(404, json={"error": "unexpected url"})

        with _patch_engine_http(handler):
            report = await self.engine.dispatch(
                PushMessage(
                    title="多模态链接兜底测试",
                    content="监控图已生成",
                    channels=["ch_bark", "ch_feishu"],
                    extra={"_base_url": "https://push.example.com"},
                    attachments=[
                        MediaAttachment(
                            kind="image",
                            filename="snapshot.png",
                            mime_type="image/png",
                            base64_data=_TINY_PNG_B64,
                        )
                    ],
                )
            )

        self.assertTrue(report.overall_success)
        self.assertIn("bark", captured)
        self.assertIn("feishu", captured)

        # Verify persisted history recorded the materialized token/preview_url
        hist = self.storage.get_history(report.message_id)
        self.assertIsNotNone(hist)
        assert hist is not None
        token = hist["attachments"][0]["token"]
        expected_url = f"https://push.example.com/media/{token}"

        self.assertIn(expected_url, captured["bark"]["body"])
        self.assertIn("snapshot.png", captured["bark"]["body"])

        feishu_md = captured["feishu"]["card"]["elements"][0]["content"]
        self.assertIn(f"[snapshot.png]({expected_url})", feishu_md)


# ===========================================================================
# 4. Opt-in Ack & Escalation + voice_sms_webhook (21st Channel)
# ===========================================================================


class TestStage7AckEscalationAndVoiceSms(unittest.IsolatedAsyncioTestCase):
    """Verify opt-in escalation default-off, timeout escalation, /ack cancellation, and voice_sms_webhook."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "escalation.db")
        # 02:00 UTC (inside nighttime DND window 23:00 ~ 08:00)
        self._clock = datetime(2026, 11, 27, 2, 0, 0, tzinfo=timezone.utc)
        self.engine = OmniPushEngine(
            storage=self.storage,
            retry_base_delay=0.0,
            now_fn=lambda: self._clock,
        )
        self.app = create_app(engine=self.engine, storage=self.storage)
        self.escalation_manager: EscalationManager = self.app.state.escalation_manager
        self.escalation_manager._now_fn = lambda: self._clock
        self.app.state.media_manager = MediaManager(
            storage=self.storage,
            media_dir=Path(self._tmp_dir.name) / "media",
        )
        self.engine.media_manager = self.app.state.media_manager

        self.client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://testserver",
        )

        # Seed primary webhook channel and strong-reach voice_sms_webhook channel
        self.storage.save_channel(
            ChannelInstance(
                id="ch_primary",
                channel_type="custom_webhook",
                name="Primary Ops Webhook",
                enabled=True,
                config={"url": "https://primary.example.test/notify"},
                max_retries=0,
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_voice",
                channel_type="voice_sms_webhook",
                name="Spug Voice Call",
                enabled=True,
                config={
                    "preset": "spug_voice",
                    "url": "https://voice.example.test/send/spug",
                    "phone": "13800138000",
                    "token": "spug_tok_123",
                },
                max_retries=0,
            )
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_escalation_disabled_by_default(self) -> None:
        self.assertFalse(bool(self.storage.get_setting("escalation_enabled", False)))
        self.assertFalse(RoutingProfile(name="default_check").escalation_enabled)

        captured_primary: List[Dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_primary.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})

        with _patch_engine_http(handler):
            report = await self.engine.dispatch(
                PushMessage(
                    title="DB Primary Down",
                    content="Connection refused on port 5432",
                    level=MessageLevel.CRITICAL,
                    require_ack=True,
                    channels=["ch_primary"],
                )
            )

        self.assertTrue(report.overall_success)
        self.assertIsNone(report.escalation_id)
        self.assertIsNone(report.ack_url)
        self.assertEqual(self.storage.list_escalations(), [])
        self.assertEqual(len(captured_primary), 1)
        self.assertNotIn("/ack/", captured_primary[0]["content"])

    async def test_timeout_escalation_dispatches_voice_bypassing_dnd_and_dedup(self) -> None:
        # Enable nighttime DND (23:00-08:00) while clock is 02:00 UTC + 300s dedup
        self.engine.configure_dnd(enabled=True, start="23:00", end="08:00")
        self.storage.set_setting("dedup_window_seconds", 300)

        self.storage.save_profile(
            RoutingProfile(
                name="critical_oncall",
                channel_ids=["ch_primary"],
                dedup_window_seconds=300,
                escalation_enabled=True,
                escalation_ack_timeout_seconds=10,
                escalation_channel_ids=["ch_voice"],
            )
        )

        primary_calls: List[Dict[str, Any]] = []
        voice_calls: List[Dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            if "primary.example.test" in str(request.url):
                primary_calls.append(body)
                return httpx.Response(200, json={"ok": True})
            if "voice.example.test" in str(request.url):
                voice_calls.append(body)
                return httpx.Response(200, json={"code": 200, "msg": "calling"})
            return httpx.Response(404)

        with _patch_engine_http(handler):
            report = await self.engine.dispatch(
                PushMessage(
                    title="核心支付库宕机",
                    content="主节点失联超过 30 秒",
                    level=MessageLevel.CRITICAL,
                    profile="critical_oncall",
                    extra={"_base_url": "http://testserver"},
                )
            )

            self.assertTrue(report.overall_success)
            self.assertIsNotNone(report.escalation_id)
            self.assertIsNotNone(report.ack_url)
            assert report.escalation_id is not None
            assert report.ack_url is not None
            self.assertTrue(report.ack_url.startswith("http://testserver/ack/"))

            self.assertEqual(len(primary_calls), 1)
            self.assertIn(report.ack_url, primary_calls[0]["content"])
            self.assertIn("点此确认已知晓", primary_calls[0]["content"])
            self.assertEqual(len(voice_calls), 0)

            hist_before = self.storage.get_history(report.message_id)
            assert hist_before is not None
            self.assertEqual(hist_before["ack_status"], "pending")

            # Before deadline (+5s): must NOT escalate
            self._clock += timedelta(seconds=5)
            early = await self.escalation_manager.check_due_escalations()
            self.assertEqual(early, [])
            self.assertEqual(len(voice_calls), 0)

            # Advance clock past 10s deadline (+10s -> total +15s, still 02:00:15 inside DND!)
            self._clock += timedelta(seconds=10)
            triggered = await self.escalation_manager.check_due_escalations()

            self.assertEqual(len(triggered), 1)
            self.assertEqual(triggered[0].id, report.escalation_id)
            self.assertEqual(triggered[0].status, "escalated")
            self.assertIsNotNone(triggered[0].escalated_at)

            # Voice escalation bypassed nighttime DND and dedup
            self.assertEqual(len(voice_calls), 1)
            self.assertTrue(
                voice_calls[0]["title"].startswith("🚨【超时未确认·强触达升级】")
            )
            self.assertIn("核心支付库宕机", voice_calls[0]["title"])
            self.assertEqual(voice_calls[0]["targets"], "13800138000")
            self.assertEqual(self.storage.count_dnd_queue(), 0)

            hist_after = self.storage.get_history(report.message_id)
            assert hist_after is not None
            self.assertEqual(hist_after["ack_status"], "escalated")

            # Subsequent scan must NOT re-escalate
            self.assertEqual(await self.escalation_manager.check_due_escalations(), [])
            self.assertEqual(len(voice_calls), 1)

    async def test_ack_endpoint_cancels_escalation_and_updates_history(self) -> None:
        # Use daytime clock outside DND and enable global escalation
        self._clock = datetime(2026, 11, 27, 14, 0, 0, tzinfo=timezone.utc)
        self.storage.set_setting("escalation_enabled", True)
        self.storage.set_setting("escalation_ack_timeout_seconds", 12)
        self.storage.set_setting("escalation_channel_ids", ["ch_voice"])

        voice_calls: List[Dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            if "voice.example.test" in str(request.url):
                voice_calls.append(body)
            return httpx.Response(200, json={"code": 200, "ok": True})

        with _patch_engine_http(handler):
            report = await self.engine.dispatch(
                PushMessage(
                    title="主备同步延迟",
                    content="复制延迟已达到 45 秒",
                    level=MessageLevel.WARNING,
                    require_ack=True,
                    channels=["ch_primary"],
                    extra={"_base_url": "http://testserver"},
                )
            )
            self.assertTrue(report.overall_success)
            self.assertIsNotNone(report.escalation_id)
            self.assertIsNotNone(report.ack_url)
            assert report.escalation_id is not None
            assert report.ack_url is not None

            ack_token = report.ack_url.rsplit("/ack/", 1)[1]

            # GET /ack/{token} returns offline HTML confirmation page
            get_resp = await self.client.get(f"/ack/{ack_token}")
            self.assertEqual(get_resp.status_code, 200)
            self.assertIn("text/html", get_resp.headers["content-type"])
            self.assertIn("主备同步延迟", get_resp.text)
            self.assertIn("我已收到，不用再催", get_resp.text)

            # POST /ack/{token} marks escalation acked and updates push_history.ack_status
            post_resp = await self.client.post(
                f"/ack/{ack_token}",
                headers={"Accept": "application/json"},
            )
            self.assertEqual(post_resp.status_code, 200)
            post_data = post_resp.json()
            self.assertTrue(post_data["ok"])
            self.assertEqual(post_data["escalation"]["status"], "acked")

            rec = self.escalation_manager.get_escalation(report.escalation_id)
            assert rec is not None
            self.assertEqual(rec.status, "acked")
            self.assertIsNotNone(rec.acked_at)

            hist = self.storage.get_history(report.message_id)
            assert hist is not None
            self.assertEqual(hist["ack_status"], "acked")

            # Advance clock well past deadline -> must NOT escalate
            self._clock += timedelta(seconds=120)
            triggered = await self.escalation_manager.check_due_escalations()
            self.assertEqual(triggered, [])
            self.assertEqual(len(voice_calls), 0)

    async def test_voice_sms_webhook_all_five_presets(self) -> None:
        # Registration & alias checks
        plugin = get_channel_plugin("voice_sms_webhook")
        self.assertIsInstance(plugin, VoiceSmsWebhookChannel)
        for alias in ("voice_sms", "phone_call", "sms_webhook", "spug_voice"):
            self.assertEqual(resolve_channel_type(alias), "voice_sms_webhook")

        requests_seen: List[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests_seen.append(request)
            return httpx.Response(200, json={"code": 200, "sid": "CA123456"})

        ch = VoiceSmsWebhookChannel()
        alert = PushMessage(
            title='节点 "A1" 宕机',
            content="数据库**连接池**耗尽",
            level=MessageLevel.CRITICAL,
        )

        async with _make_mock_client(handler) as client:
            # 1. spug_voice
            r1 = await ch.send(
                alert,
                {
                    "preset": "spug_voice",
                    "url": "https://push.spug.cc/send/demo",
                    "phone": "13900001111",
                    "token": "spug_secret",
                },
                client,
                channel_id="v1",
            )
            self.assertTrue(r1.success)

            # 2. pushplus_voice
            r2 = await ch.send(
                alert,
                {
                    "preset": "pushplus_voice",
                    "token": "pp_voice_tok",
                    "phone": "13900002222",
                },
                client,
                channel_id="v2",
            )
            self.assertTrue(r2.success)

            # 3. twilio_call
            r3 = await ch.send(
                alert,
                {
                    "preset": "twilio_call",
                    "account_sid": "AC_TEST_SID",
                    "token": "twilio_auth_tok",
                    "from_number": "+15017122661",
                    "phone": "+8613900003333",
                },
                client,
                channel_id="v3",
            )
            self.assertTrue(r3.success)

            # 4. sms_forwarder
            r4 = await ch.send(
                alert,
                {
                    "preset": "sms_forwarder",
                    "url": "http://127.0.0.1:5050/sms/send",
                    "phone": "13900004444",
                    "sim_slot": 2,
                    "token": "fwd_tok",
                },
                client,
                channel_id="v4",
            )
            self.assertTrue(r4.success)

            # 5. custom_template (with quotes in title to verify safe JSON escaping)
            r5 = await ch.send(
                alert,
                {
                    "preset": "custom_template",
                    "url": "https://custom-sms.example.test/call",
                    "phone": "13900005555",
                    "token": "custom_tok",
                    "template": '{"to": "{phone}", "sev": "{level}", "subject": "{title}", "msg": "{content}"}',
                },
                client,
                channel_id="v5",
            )
            self.assertTrue(r5.success)

        self.assertEqual(len(requests_seen), 5)

        # Verify spug_voice
        self.assertEqual(str(requests_seen[0].url), "https://push.spug.cc/send/demo")
        self.assertEqual(requests_seen[0].headers["authorization"], "Bearer spug_secret")
        spug_body = json.loads(requests_seen[0].content.decode("utf-8"))
        self.assertEqual(spug_body["targets"], "13900001111")
        self.assertIn("数据库连接池耗尽", spug_body["content"])

        # Verify pushplus_voice
        self.assertEqual(str(requests_seen[1].url), "https://www.pushplus.plus/send")
        pp_body = json.loads(requests_seen[1].content.decode("utf-8"))
        self.assertEqual(pp_body["channel"], "voice")
        self.assertEqual(pp_body["token"], "pp_voice_tok")
        self.assertEqual(pp_body["phone"], "13900002222")

        # Verify twilio_call
        self.assertEqual(
            str(requests_seen[2].url),
            "https://api.twilio.com/2010-04-01/Accounts/AC_TEST_SID/Calls.json",
        )
        expected_basic = base64.b64encode(b"AC_TEST_SID:twilio_auth_tok").decode("ascii")
        self.assertEqual(
            requests_seen[2].headers["authorization"], f"Basic {expected_basic}"
        )
        twilio_form = requests_seen[2].content.decode("utf-8")
        self.assertIn("Twiml=", twilio_form)
        self.assertIn("From=%2B15017122661", twilio_form)
        self.assertIn("To=%2B8613900003333", twilio_form)

        # Verify sms_forwarder
        self.assertEqual(str(requests_seen[3].url), "http://127.0.0.1:5050/sms/send")
        fwd_body = json.loads(requests_seen[3].content.decode("utf-8"))
        self.assertEqual(fwd_body["data"]["sim_slot"], 2)
        self.assertEqual(fwd_body["data"]["phone_numbers"], "13900004444")
        self.assertIn("数据库连接池耗尽", fwd_body["data"]["msg_content"])

        # Verify custom_template produced valid JSON despite embedded double quotes in title
        custom_body = json.loads(requests_seen[4].content.decode("utf-8"))
        self.assertEqual(custom_body["to"], "13900005555")
        self.assertEqual(custom_body["sev"], "critical")
        self.assertEqual(custom_body["subject"], '节点 "A1" 宕机')
        self.assertEqual(custom_body["msg"], "数据库连接池耗尽")


# ===========================================================================
# 5. AppToken Multi-Tenant Auth, Default Profile Injection & HTTP 429
# ===========================================================================


class TestStage7AppTokenMultiTenantAndRateLimit(unittest.IsolatedAsyncioTestCase):
    """Verify AppToken CRUD masking, default_profile injection, scoping, 429 rate limit, and disabling."""

    async def asyncSetUp(self) -> None:
        reset_app_token_rate_limiter()
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "app_tokens.db")
        self.storage.set_setting("api_key", "master_root_secret")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)
        self.app.state.media_manager = MediaManager(
            storage=self.storage,
            media_dir=Path(self._tmp_dir.name) / "media",
        )
        self.engine.media_manager = self.app.state.media_manager

        self.delivered_channels: List[str] = []

        async def _fake_webhook(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.delivered_channels.append(channel_id)
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                raw_response={"ok": True},
            )

        self._p_hook = patch.object(
            CustomWebhookChannel, "_do_send", side_effect=_fake_webhook
        )
        self._p_hook.start()

        self.storage.save_channel(
            ChannelInstance(
                id="ch_alpha",
                channel_type="custom_webhook",
                name="Alpha Channel",
                enabled=True,
                config={"url": "https://alpha.example.test/hook"},
                max_retries=0,
            )
        )
        self.storage.save_channel(
            ChannelInstance(
                id="ch_beta",
                channel_type="custom_webhook",
                name="Beta Channel",
                enabled=True,
                config={"url": "https://beta.example.test/hook"},
                max_retries=0,
            )
        )
        self.storage.save_profile(
            RoutingProfile(
                name="prof_alpha",
                description="Alpha team only",
                channel_ids=["ch_alpha"],
            )
        )

        self.local_client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://testserver",
        )
        self.remote_client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.55", 52000)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        reset_app_token_rate_limiter()
        self._p_hook.stop()
        await self.local_client.aclose()
        await self.remote_client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_app_token_auth_default_profile_scoping_429_and_disable(self) -> None:
        # Seed topics for allowed_topics verification
        for slug in ("gpu-free", "secret-ops"):
            r_top = await self.local_client.post(
                "/api/v1/topics",
                json={"slug": slug, "title": f"Topic {slug}"},
            )
            self.assertEqual(r_top.status_code, 200)
            r_sub = await self.local_client.post(
                f"/api/v1/topics/{slug}/subscribers",
                json={
                    "subscriber_name": f"Sub {slug}",
                    "channel_type": "custom_webhook",
                    "url": f"https://{slug}.example.test/hook",
                },
            )
            self.assertEqual(r_sub.status_code, 200)

        # 1. Create scoped AppToken -> full opk_... returned once
        create_resp = await self.local_client.post(
            "/api/v1/app-tokens",
            json={
                "name": "CI Deployer",
                "default_profile": "prof_alpha",
                "allowed_channels": ["ch_alpha"],
                "allowed_topics": ["gpu-free"],
                "rate_limit_per_minute": 10,
            },
        )
        self.assertEqual(create_resp.status_code, 200)
        created = create_resp.json()
        tok_id = created["id"]
        raw_secret = created["token"]
        self.assertTrue(raw_secret.startswith("opk_"))
        self.assertNotIn("****", raw_secret)

        # 2. GET /api/v1/app-tokens masks the secret value
        list_resp = await self.local_client.get("/api/v1/app-tokens")
        self.assertEqual(list_resp.status_code, 200)
        listed = list_resp.json()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], tok_id)
        self.assertTrue(listed[0]["token"].startswith("opk_****"))
        self.assertTrue(listed[0]["token"].endswith(raw_secret[-4:]))
        self.assertNotEqual(listed[0]["token"], raw_secret)

        # 3. Push with sub-token auto-injects default_profile and increments total_calls
        push_default = await self.remote_client.post(
            "/api/v1/push",
            headers={"Authorization": f"Bearer {raw_secret}"},
            json={"title": "Build Green", "content": "All tests passed"},
        )
        self.assertEqual(push_default.status_code, 200)
        self.assertTrue(push_default.json()["overall_success"])
        self.assertEqual(self.delivered_channels, ["ch_alpha"])

        stored_tok = self.storage.get_app_token(tok_id)
        assert stored_tok is not None
        self.assertEqual(stored_tok.total_calls, 1)
        self.assertIsNotNone(stored_tok.last_used_at)

        # 4. Enforce allowed_channels (403 on unauthorized ch_beta, 200 on ch_alpha)
        self.delivered_channels.clear()
        resp_ch_denied = await self.remote_client.post(
            "/api/v1/push",
            headers={"Authorization": f"Bearer {raw_secret}"},
            json={
                "title": "Unauthorized channel",
                "content": "Should be blocked",
                "channels": ["ch_beta"],
            },
        )
        self.assertEqual(resp_ch_denied.status_code, 403)
        self.assertEqual(self.delivered_channels, [])

        resp_ch_ok = await self.remote_client.post(
            "/api/v1/push",
            headers={"Authorization": f"Bearer {raw_secret}"},
            json={
                "title": "Authorized channel",
                "content": "Allowed",
                "channels": ["ch_alpha"],
            },
        )
        self.assertEqual(resp_ch_ok.status_code, 200)
        self.assertEqual(self.delivered_channels, ["ch_alpha"])

        # 5. Enforce allowed_topics (403 on secret-ops, 200 on gpu-free)
        resp_topic_denied = await self.remote_client.post(
            "/api/v1/push",
            headers={"Authorization": f"Bearer {raw_secret}"},
            json={
                "title": "Topic leak attempt",
                "content": "Blocked",
                "topic": "secret-ops",
            },
        )
        self.assertEqual(resp_topic_denied.status_code, 403)

        resp_topic_ok = await self.remote_client.post(
            "/api/v1/push",
            headers={"Authorization": f"Bearer {raw_secret}"},
            json={
                "title": "GPU Ready",
                "content": "Idle now",
                "topic": "gpu-free",
            },
        )
        self.assertEqual(resp_topic_ok.status_code, 200)

        # 6. Rate limiting (HTTP 429 + Retry-After header on burst)
        rl_resp = await self.local_client.post(
            "/api/v1/app-tokens",
            json={
                "name": "Strict Rate Token",
                "default_profile": "prof_alpha",
                "rate_limit_per_minute": 2,
            },
        )
        self.assertEqual(rl_resp.status_code, 200)
        rl_secret = rl_resp.json()["token"]

        for i in range(2):
            ok_req = await self.remote_client.post(
                "/api/v1/push",
                headers={"X-API-Key": rl_secret},
                json={"title": f"Burst {i}", "content": "Within quota"},
            )
            self.assertEqual(ok_req.status_code, 200)

        burst_429 = await self.remote_client.post(
            "/api/v1/push",
            headers={"X-API-Key": rl_secret},
            json={"title": "Burst 3", "content": "Over quota"},
        )
        self.assertEqual(burst_429.status_code, 429)
        self.assertIn("retry-after", burst_429.headers)
        self.assertGreaterEqual(int(burst_429.headers["retry-after"]), 1)

        # 7. Disabled token -> HTTP 401
        disable_resp = await self.local_client.put(
            f"/api/v1/app-tokens/{tok_id}",
            json={"enabled": False},
        )
        self.assertEqual(disable_resp.status_code, 200)
        self.assertFalse(disable_resp.json()["enabled"])

        resp_disabled = await self.remote_client.post(
            "/api/v1/push",
            headers={"Authorization": f"Bearer {raw_secret}"},
            json={"title": "Disabled test", "content": "Must fail 401"},
        )
        self.assertEqual(resp_disabled.status_code, 401)

        # Unknown opk_ token rejected with 401 even on loopback
        resp_fake = await self.local_client.post(
            "/api/v1/push",
            headers={"Authorization": "Bearer opk_completely_unknown_key"},
            json={"title": "Fake key", "content": "Must fail 401"},
        )
        self.assertEqual(resp_fake.status_code, 401)


# ===========================================================================
# 6. Topic Pub/Sub Self-Subscription, Fan-out & One-Click Unsubscribe
# ===========================================================================


class TestStage7TopicPubSubWorkflow(unittest.IsolatedAsyncioTestCase):
    """Verify Topic invite-code self-subscription, isolated fan-out, and one-click unsubscribe."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "topics.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)
        self.app.state.media_manager = MediaManager(
            storage=self.storage,
            media_dir=Path(self._tmp_dir.name) / "media",
        )
        self.engine.media_manager = self.app.state.media_manager

        self.client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_topic_subscribe_fanout_isolation_and_unsubscribe(self) -> None:
        # Seed an unrelated global enabled channel that MUST NOT receive topic-only broadcasts
        self.storage.save_channel(
            ChannelInstance(
                id="ch_global_unrelated",
                channel_type="custom_webhook",
                name="Unrelated Global Channel",
                enabled=True,
                config={"url": "https://global-unrelated.example.test/hook"},
                max_retries=0,
            )
        )

        # 1. Create invite-protected Topic
        create_resp = await self.client.post(
            "/api/v1/topics",
            json={
                "slug": "gpu-free",
                "title": "实验室 GPU 空闲广播",
                "description": "显卡空闲时自动通知订阅者",
                "allow_public_subscribe": True,
                "invite_code": "LAB2026",
            },
        )
        self.assertEqual(create_resp.status_code, 200)
        topic_data = create_resp.json()
        self.assertEqual(topic_data["slug"], "gpu-free")
        self.assertTrue(topic_data["subscribe_url"].endswith("/subscribe/gpu-free"))

        # 2. Fetch GET /subscribe/gpu-free HTML
        page_resp = await self.client.get("/subscribe/gpu-free")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("text/html", page_resp.headers["content-type"])
        self.assertIn("实验室 GPU 空闲广播", page_resp.text)
        self.assertIn("#gpu-free", page_resp.text)
        self.assertIn('name="invite_code"', page_resp.text)

        # 3. Wrong or missing invite_code -> HTTP 403
        bad_code_resp = await self.client.post(
            "/subscribe/gpu-free",
            json={
                "subscriber_name": "Intruder",
                "channel_type": "bark",
                "key": "bark_bad",
                "invite_code": "WRONG_CODE",
            },
        )
        self.assertEqual(bad_code_resp.status_code, 403)

        missing_code_resp = await self.client.post(
            "/subscribe/gpu-free",
            json={
                "subscriber_name": "NoCode",
                "channel_type": "bark",
                "key": "bark_none",
            },
        )
        self.assertEqual(missing_code_resp.status_code, 403)

        # 4. Valid POST /subscribe/gpu-free -> creates 2 subscribers with unique unsubscribe tokens
        sub1_resp = await self.client.post(
            "/subscribe/gpu-free",
            json={
                "subscriber_name": "Alice",
                "channel_type": "bark",
                "key": "alice_bark_key",
                "server": "https://bark.example.test",
                "invite_code": "LAB2026",
            },
        )
        self.assertEqual(sub1_resp.status_code, 200)
        sub1_json = sub1_resp.json()
        self.assertTrue(sub1_json["ok"])
        sub1_unsub_token = sub1_json["unsubscribe_token"]
        self.assertTrue(sub1_unsub_token)

        sub2_resp = await self.client.post(
            "/subscribe/gpu-free",
            json={
                "subscriber_name": "Bob",
                "channel_type": "custom_webhook",
                "url": "https://bob-sub.example.test/notify",
                "invite_code": "LAB2026",
            },
        )
        self.assertEqual(sub2_resp.status_code, 200)
        sub2_json = sub2_resp.json()
        sub2_unsub_token = sub2_json["unsubscribe_token"]
        self.assertNotEqual(sub1_unsub_token, sub2_unsub_token)

        # 5. Push to topic="gpu-free" -> fans out ONLY to subscribers with personal unsubscribe links
        outbound_calls: List[Tuple[str, Dict[str, Any]]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            outbound_calls.append((str(request.url), body))
            if "bark.example.test" in str(request.url):
                return httpx.Response(200, json={"code": 200, "message": "ok"})
            return httpx.Response(200, json={"ok": True})

        with _patch_engine_http(handler):
            push1 = await self.client.post(
                "/api/v1/push",
                json={
                    "title": "RTX 4090 空闲",
                    "content": "GPU #0 显存占用低于 3%",
                    "topic": "gpu-free",
                },
            )
            self.assertEqual(push1.status_code, 200)
            self.assertTrue(push1.json()["overall_success"])

            urls_hit = [u for u, _ in outbound_calls]
            self.assertEqual(len(urls_hit), 2)
            self.assertTrue(
                any("bark.example.test/alice_bark_key" in u for u in urls_hit)
            )
            self.assertTrue(
                any("bob-sub.example.test/notify" in u for u in urls_hit)
            )
            self.assertFalse(
                any("global-unrelated.example.test" in u for u in urls_hit)
            )

            alice_payload = next(
                b for u, b in outbound_calls if "alice_bark_key" in u
            )
            bob_payload = next(
                b for u, b in outbound_calls if "bob-sub.example.test" in u
            )
            self.assertIn(f"/unsubscribe/{sub1_unsub_token}", alice_payload["body"])
            self.assertIn(f"/unsubscribe/{sub2_unsub_token}", bob_payload["content"])

            # 6. Alice clicks GET /unsubscribe/{token} -> removed cleanly
            unsub_resp = await self.client.get(f"/unsubscribe/{sub1_unsub_token}")
            self.assertEqual(unsub_resp.status_code, 200)
            self.assertIn("已成功退订主题", unsub_resp.text)
            self.assertIn("gpu-free", unsub_resp.text)

            # Second click returns 404
            unsub_again = await self.client.get(f"/unsubscribe/{sub1_unsub_token}")
            self.assertEqual(unsub_again.status_code, 404)

            # 7. Subsequent push skips Alice and delivers only to Bob
            outbound_calls.clear()
            push2 = await self.client.post(
                "/api/v1/push",
                json={
                    "title": "RTX 4090 再次空闲",
                    "content": "GPU #1 空闲中",
                    "topic": "gpu-free",
                },
            )
            self.assertEqual(push2.status_code, 200)
            self.assertTrue(push2.json()["overall_success"])
            self.assertEqual(len(outbound_calls), 1)
            self.assertIn("bob-sub.example.test/notify", outbound_calls[0][0])


# ===========================================================================
# 7. New 7 Ecosystem Inbound Webhooks (POST /api/v1/webhooks/{provider})
# ===========================================================================


class TestStage7EcosystemInboundWebhooks(unittest.IsolatedAsyncioTestCase):
    """Verify structured parsing and severity level mapping for all 7 new inbound webhooks."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.storage = OmniPushStorage(Path(self._tmp_dir.name) / "webhooks.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)
        self.app.state.media_manager = MediaManager(
            storage=self.storage,
            media_dir=Path(self._tmp_dir.name) / "media",
        )
        self.engine.media_manager = self.app.state.media_manager

        self.storage.save_channel(
            ChannelInstance(
                id="ch_wh_sink",
                channel_type="custom_webhook",
                name="Webhook Sink",
                enabled=True,
                config={"url": "https://sink.example.test/inbox"},
                max_retries=0,
            )
        )

        self.received_messages: List[PushMessage] = []

        async def _capture_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Optional[httpx.AsyncClient],
            channel_id: str,
        ) -> ChannelDeliveryResult:
            self.received_messages.append(msg)
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                raw_response={"ok": True},
            )

        self._p_sink = patch.object(
            CustomWebhookChannel, "_do_send", side_effect=_capture_send
        )
        self._p_sink.start()

        self.client = _REAL_ASYNC_CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        self._p_sink.stop()
        await self.client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmp_dir.cleanup()

    async def _post_webhook(
        self, provider: str, payload: Dict[str, Any]
    ) -> Tuple[Dict[str, Any], PushMessage]:
        before_cnt = len(self.received_messages)
        resp = await self.client.post(f"/api/v1/webhooks/{provider}", json=payload)
        self.assertEqual(resp.status_code, 200, f"{provider} failed: {resp.text}")
        self.assertEqual(len(self.received_messages), before_cnt + 1)
        return resp.json(), self.received_messages[-1]

    async def test_stripe_succeeded_and_charge_failed(self) -> None:
        # payment_intent.succeeded -> SUCCESS
        data_ok, msg_ok = await self._post_webhook(
            "stripe",
            {
                "id": "evt_1001",
                "type": "payment_intent.succeeded",
                "data": {
                    "object": {
                        "id": "pi_999",
                        "amount_received": 2999,
                        "currency": "usd",
                        "status": "succeeded",
                        "receipt_email": "buyer@example.com",
                        "receipt_url": "https://pay.stripe.com/receipts/999",
                        "description": "OmniPush Pro Annual",
                    }
                },
            },
        )
        self.assertEqual(data_ok["normalized_level"], "success")
        self.assertEqual(msg_ok.level, MessageLevel.SUCCESS)
        self.assertIn("[Stripe] payment_intent.succeeded", msg_ok.title)
        self.assertIn("29.99 USD", msg_ok.title)
        self.assertIn("buyer@example.com", msg_ok.content)
        self.assertEqual(msg_ok.url, "https://pay.stripe.com/receipts/999")

        # charge.failed -> ERROR
        data_fail, msg_fail = await self._post_webhook(
            "stripe",
            {
                "id": "evt_1002",
                "type": "charge.failed",
                "data": {
                    "object": {
                        "id": "ch_fail_1",
                        "amount": 5000,
                        "currency": "cny",
                        "status": "failed",
                        "failure_message": "Your card was declined.",
                    }
                },
            },
        )
        self.assertEqual(data_fail["normalized_level"], "error")
        self.assertEqual(msg_fail.level, MessageLevel.ERROR)
        self.assertIn("charge.failed", msg_fail.title)
        self.assertIn("50.00 CNY", msg_fail.title)
        self.assertIn("Your card was declined.", msg_fail.content)

    async def test_afdian_order_webhook(self) -> None:
        data, msg = await self._post_webhook(
            "afdian",
            {
                "ec": 200,
                "em": "ok",
                "data": {
                    "type": "order",
                    "order": {
                        "out_trade_no": "20261127000188",
                        "user_id": "afd_user_42",
                        "plan_title": "开源赞助专业版",
                        "month": 3,
                        "total_amount": "99.00",
                        "status": 2,
                        "remark": "感谢作者持续更新！",
                    },
                },
            },
        )
        self.assertEqual(data["normalized_level"], "success")
        self.assertEqual(msg.level, MessageLevel.SUCCESS)
        self.assertIn("[爱发电]", msg.title)
        self.assertIn("¥99.00", msg.title)
        self.assertIn("开源赞助专业版", msg.title)
        self.assertIn("20261127000188", msg.content)
        self.assertIn("感谢作者持续更新！", msg.content)

    async def test_lemonsqueezy_webhook(self) -> None:
        data_ok, msg_ok = await self._post_webhook(
            "lemonsqueezy",
            {
                "meta": {"event_name": "order_created"},
                "data": {
                    "id": "ls_ord_777",
                    "attributes": {
                        "user_name": "Jane Dev",
                        "user_email": "jane@example.com",
                        "currency": "USD",
                        "total_formatted": "$19.00",
                        "status": "paid",
                        "first_order_item": {"product_name": "OmniPush License"},
                        "urls": {"receipt": "https://app.lemonsqueezy.com/my-orders/777"},
                    },
                },
            },
        )
        self.assertEqual(data_ok["normalized_level"], "success")
        self.assertEqual(msg_ok.level, MessageLevel.SUCCESS)
        self.assertIn("[LemonSqueezy] order_created", msg_ok.title)
        self.assertIn("OmniPush License", msg_ok.title)
        self.assertIn("$19.00", msg_ok.title)
        self.assertEqual(msg_ok.url, "https://app.lemonsqueezy.com/my-orders/777")

        data_err, msg_err = await self._post_webhook(
            "lemonsqueezy",
            {
                "meta": {"event_name": "subscription_payment_failed"},
                "data": {
                    "id": "ls_sub_888",
                    "attributes": {
                        "status": "failed",
                        "total": 1900,
                        "currency": "USD",
                    },
                },
            },
        )
        self.assertEqual(data_err["normalized_level"], "error")
        self.assertEqual(msg_err.level, MessageLevel.ERROR)

    async def test_sentry_webhook_with_stacktrace_frames_and_level(self) -> None:
        data, msg = await self._post_webhook(
            "sentry",
            {
                "action": "triggered",
                "data": {
                    "issue": {
                        "project": {"slug": "billing-api"},
                        "title": "ZeroDivisionError: division by zero",
                        "culprit": "app/billing.py in compute_tax",
                        "level": "fatal",
                        "permalink": "https://sentry.io/organizations/acme/issues/42/",
                    },
                    "event": {
                        "exception": {
                            "values": [
                                {
                                    "type": "ZeroDivisionError",
                                    "value": "division by zero",
                                    "stacktrace": {
                                        "frames": [
                                            {
                                                "filename": "app/routes.py",
                                                "lineno": 19,
                                                "function": "checkout",
                                            },
                                            {
                                                "filename": "app/billing.py",
                                                "lineno": 88,
                                                "function": "compute_tax",
                                            },
                                        ]
                                    },
                                }
                            ]
                        }
                    },
                },
            },
        )
        self.assertEqual(data["normalized_level"], "critical")
        self.assertEqual(msg.level, MessageLevel.CRITICAL)
        self.assertIn("[Sentry] [billing-api] ZeroDivisionError", msg.title)
        self.assertIn("异常调用栈摘要", msg.content)
        self.assertIn("at app/billing.py:88 in compute_tax", msg.content)
        self.assertEqual(msg.url, "https://sentry.io/organizations/acme/issues/42/")

        # Resolved Sentry alert maps to SUCCESS
        data_res, msg_res = await self._post_webhook(
            "sentry",
            {
                "action": "resolved",
                "data": {
                    "issue": {
                        "project": {"slug": "billing-api"},
                        "title": "ZeroDivisionError: division by zero",
                        "level": "error",
                    }
                },
            },
        )
        self.assertEqual(data_res["normalized_level"], "success")
        self.assertEqual(msg_res.level, MessageLevel.SUCCESS)

    async def test_synology_fnos_and_home_assistant_webhooks(self) -> None:
        # 5. Synology DSM (keyword severity inference -> CRITICAL)
        syn_data, syn_msg = await self._post_webhook(
            "synology",
            {
                "hostname": "DS920Plus",
                "event": "RAID_DEGRADED",
                "text": "存储池 1 已降级，硬盘 2 损坏，请立即更换！",
            },
        )
        self.assertEqual(syn_data["normalized_level"], "critical")
        self.assertEqual(syn_msg.level, MessageLevel.CRITICAL)
        self.assertIn("[群晖 DSM]", syn_msg.title)
        self.assertIn("DS920Plus", syn_msg.title)
        self.assertIn("硬盘 2 损坏", syn_msg.content)

        # 6. fnOS (飞牛 NAS)
        fnos_data, fnos_msg = await self._post_webhook(
            "fnos",
            {
                "device": "FnOS-Home",
                "event": "SMART_WARN",
                "title": "NVMe 温度偏高",
                "content": "硬盘 nvme0n1 温度达到 68°C",
                "level": "warning",
            },
        )
        self.assertEqual(fnos_data["normalized_level"], "warning")
        self.assertEqual(fnos_msg.level, MessageLevel.WARNING)
        self.assertIn("[飞牛 NAS] NVMe 温度偏高", fnos_msg.title)
        self.assertIn("FnOS-Home", fnos_msg.content)
        self.assertIn("68°C", fnos_msg.content)

        # 7. Home Assistant
        ha_data, ha_msg = await self._post_webhook(
            "home_assistant",
            {
                "entity_id": "binary_sensor.kitchen_water_leak",
                "state": "on",
                "message": "检测到厨房水槽下方漏水传感器触发！",
                "severity": "critical",
                "url": "https://ha.local.example/lovelace/security",
            },
        )
        self.assertEqual(ha_data["normalized_level"], "critical")
        self.assertEqual(ha_msg.level, MessageLevel.CRITICAL)
        self.assertEqual(
            ha_msg.title, "[Home Assistant] binary_sensor.kitchen_water_leak -> on"
        )
        self.assertIn("binary_sensor", ha_msg.tags)
        self.assertIn("home_assistant", ha_msg.tags)
        self.assertIn("检测到厨房水槽下方漏水传感器触发！", ha_msg.content)
        self.assertEqual(ha_msg.url, "https://ha.local.example/lovelace/security")


if __name__ == "__main__":
    unittest.main()
