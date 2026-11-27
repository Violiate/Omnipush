from __future__ import annotations

import asyncio
import logging
import re
import secrets
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.watchdog")

from omnipush.engine import OmniPushEngine
from omnipush.models import MessageFormat, MessageLevel, PushMessage, utc_now_iso
from omnipush.storage import OmniPushStorage

WatchdogStatusLiteral = Literal[
    "waiting_first_ping", "healthy", "overdue", "paused"
]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_utc(iso_str: Optional[str]) -> Optional[datetime]:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        return _ensure_utc(dt)
    except ValueError:
        return None


def _sanitize_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw.strip()).strip("-")
    return cleaned


def format_duration_zh(seconds: float) -> str:
    """Format elapsed seconds into a clear plain-Chinese duration phrase."""
    total = max(0, int(round(seconds)))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)

    parts: List[str] = []
    if days > 0:
        parts.append(f"{days} 天")
    if hours > 0:
        parts.append(f"{hours} 小时")
    if minutes > 0:
        parts.append(f"{minutes} 分钟")
    if secs > 0 or not parts:
        parts.append(f"{secs} 秒")
    return " ".join(parts)


class WatchdogItem(BaseModel):
    """Dead Man's Switch / Heartbeat Watchdog definition and runtime state."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"wd_{uuid.uuid4().hex[:10]}")
    name: str
    slug: str = ""
    interval_seconds: int = Field(default=3600, ge=10)
    grace_seconds: int = Field(default=300, ge=0)
    enabled: bool = True
    level: MessageLevel = MessageLevel.CRITICAL
    profile: Optional[str] = None
    channels: Optional[List[str]] = None
    notify_on_recovery: bool = True
    status: WatchdogStatusLiteral = "waiting_first_ping"
    last_ping_at: Optional[str] = None
    last_ping_note: Optional[str] = None
    last_alert_at: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)

    def model_post_init(self, __context: Any) -> None:
        cleaned = _sanitize_slug(self.slug) if self.slug else ""
        if not cleaned:
            cleaned = _sanitize_slug(secrets.token_urlsafe(8).rstrip("="))
            if not cleaned:
                cleaned = uuid.uuid4().hex[:10]
        self.slug = cleaned


class WatchdogManager:
    """
    Monitors scheduled jobs, cron tasks, and background workers via passive heartbeats.
    Fires CRITICAL alerts (penetrating DND) when a task goes silent past `interval + grace`,
    and dispatches recovery notifications once heartbeats resume.
    """

    SETTINGS_KEY = "watchdogs_v1"

    def __init__(
        self,
        storage: Optional[OmniPushStorage] = None,
        engine: Optional[OmniPushEngine] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.engine = engine
        self.storage = (
            storage
            if storage is not None
            else (engine.storage if engine is not None else None)
        )
        self._now_fn: Callable[[], datetime] = now_fn or (
            lambda: datetime.now(timezone.utc)
        )
        self._lock = threading.RLock()
        self._mem_watchdogs: List[WatchdogItem] = []
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None

    def _load_raw(self) -> List[WatchdogItem]:
        if self.storage is None:
            return [w.model_copy(deep=True) for w in self._mem_watchdogs]

        raw = self.storage.get_setting(self.SETTINGS_KEY, [])
        if not isinstance(raw, list):
            return []

        items: List[WatchdogItem] = []
        for entry in raw:
            try:
                items.append(WatchdogItem.model_validate(entry))
            except Exception as exc:  # pragma: no cover
                logger.warning(f"Skipping invalid stored WatchdogItem: {exc}")
        return items

    def _persist_raw(self, items: List[WatchdogItem]) -> None:
        if self.storage is None:
            self._mem_watchdogs = [w.model_copy(deep=True) for w in items]
            return
        serialized = [w.model_dump(mode="json") for w in items]
        self.storage.set_setting(self.SETTINGS_KEY, serialized)

    def list_watchdogs(self) -> List[WatchdogItem]:
        with self._lock:
            return self._load_raw()

    def get_watchdog(self, id_or_slug: str) -> Optional[WatchdogItem]:
        key = str(id_or_slug or "").strip()
        if not key:
            return None
        with self._lock:
            items = self._load_raw()
            for item in items:
                if item.id == key:
                    return item
            for item in items:
                if item.slug == key:
                    return item
            return None

    def save_watchdog(
        self, item: Union[WatchdogItem, Dict[str, Any]]
    ) -> WatchdogItem:
        validated = (
            item.model_copy(deep=True)
            if isinstance(item, WatchdogItem)
            else WatchdogItem.model_validate(item)
        )

        if not validated.enabled:
            validated.status = "paused"
        elif validated.status == "paused":
            validated.status = (
                "healthy" if validated.last_ping_at else "waiting_first_ping"
            )

        with self._lock:
            items = self._load_raw()
            for existing in items:
                if existing.id != validated.id and existing.slug == validated.slug:
                    raise ValueError(
                        f"Watchdog slug '{validated.slug}' is already in use."
                    )

            replaced = False
            for idx, existing in enumerate(items):
                if existing.id == validated.id:
                    items[idx] = validated
                    replaced = True
                    break
            if not replaced:
                items.append(validated)

            self._persist_raw(items)
            return validated

    def delete_watchdog(self, id_or_slug: str) -> bool:
        key = str(id_or_slug or "").strip()
        if not key:
            return False
        with self._lock:
            items = self._load_raw()
            target_id: Optional[str] = None
            for item in items:
                if item.id == key:
                    target_id = item.id
                    break
            if target_id is None:
                for item in items:
                    if item.slug == key:
                        target_id = item.id
                        break
            if target_id is None:
                return False

            kept = [w for w in items if w.id != target_id]
            self._persist_raw(kept)
            return True

    def clear_watchdogs(self) -> int:
        with self._lock:
            items = self._load_raw()
            count = len(items)
            self._persist_raw([])
            return count

    async def record_ping(
        self,
        id_or_slug: str,
        note: str = "",
        now_dt: Optional[datetime] = None,
    ) -> WatchdogItem:
        now_utc = _ensure_utc(now_dt or self._now_fn())
        note_clean = str(note).strip() if note is not None and str(note).strip() else None

        with self._lock:
            current = self.get_watchdog(id_or_slug)
            if current is None:
                raise KeyError(f"Watchdog '{id_or_slug}' not found.")

            was_overdue = current.status == "overdue"
            current.last_ping_at = now_utc.isoformat()
            current.last_ping_note = note_clean
            if current.enabled:
                current.status = "healthy"
            saved = self.save_watchdog(current)

        if was_overdue and saved.enabled:
            if self.engine is not None:
                await self.engine._emit_event(
                    "watchdog.recovered", {"watchdog": saved}
                )
                if saved.notify_on_recovery:
                    lines = [
                        f"守护任务 **{saved.name}** (`{saved.slug}`) 已重新收到正常心跳信号！",
                        "",
                        f"- **恢复时间**: `{saved.last_ping_at}`",
                    ]
                    if saved.last_ping_note:
                        lines.append(f"- **附带说明**: {saved.last_ping_note}")
                    recovery_msg = PushMessage(
                        title=f"已恢复正常：{saved.name}",
                        content="\n".join(lines),
                        format=MessageFormat.MARKDOWN,
                        level=MessageLevel.SUCCESS,
                        profile=saved.profile,
                        channels=saved.channels,
                        source="watchdog",
                        extra={
                            "bypass_rules": True,
                            "bypass_dedup": True,
                            "watchdog_id": saved.id,
                            "watchdog_slug": saved.slug,
                        },
                    )
                    await self.engine.dispatch(recovery_msg)
        else:
            if self.engine is not None:
                await self.engine._emit_event(
                    "watchdog.ping", {"watchdog": saved}
                )

        return saved

    async def check_overdue(
        self, now_dt: Optional[datetime] = None
    ) -> List[WatchdogItem]:
        now_utc = _ensure_utc(now_dt or self._now_fn())
        newly_overdue: List[WatchdogItem] = []

        candidates = self.list_watchdogs()
        for item in candidates:
            if not item.enabled or item.status == "paused" or not item.last_ping_at:
                continue

            last_dt = _parse_utc(item.last_ping_at)
            if last_dt is None:
                continue

            elapsed = (now_utc - last_dt).total_seconds()
            threshold = float(item.interval_seconds + item.grace_seconds)

            if elapsed > threshold and item.status != "overdue":
                with self._lock:
                    fresh = self.get_watchdog(item.id)
                    if (
                        fresh is None
                        or not fresh.enabled
                        or fresh.status == "overdue"
                    ):
                        continue
                    fresh_last_dt = _parse_utc(fresh.last_ping_at)
                    if fresh_last_dt is None:
                        continue
                    fresh_elapsed = (now_utc - fresh_last_dt).total_seconds()
                    if fresh_elapsed <= float(
                        fresh.interval_seconds + fresh.grace_seconds
                    ):
                        continue

                    fresh.status = "overdue"
                    fresh.last_alert_at = now_utc.isoformat()
                    saved = self.save_watchdog(fresh)

                newly_overdue.append(saved)

                if self.engine is not None:
                    await self.engine._emit_event(
                        "watchdog.overdue",
                        {
                            "watchdog": saved,
                            "elapsed_seconds": round(fresh_elapsed, 1),
                        },
                    )
                    silent_zh = format_duration_zh(fresh_elapsed)
                    expected_zh = format_duration_zh(saved.interval_seconds)
                    grace_zh = format_duration_zh(saved.grace_seconds)
                    lines = [
                        f"守护任务 **{saved.name}** (`{saved.slug}`) 已连续失联 **{silent_zh}**，超过设定阈值！",
                        "",
                        f"- **期望心跳周期**: 每 {expected_zh}（宽限期 {grace_zh}）",
                        f"- **上次心跳时间**: `{saved.last_ping_at}`",
                    ]
                    if saved.last_ping_note:
                        lines.append(f"- **上次心跳备注**: {saved.last_ping_note}")
                    lines.extend(
                        [
                            "",
                            "可能原因：目标进程崩溃退出、服务器断电断网，或定时任务阻塞卡死，请尽快核查。",
                        ]
                    )

                    alert_msg = PushMessage(
                        title=f"心跳失联告警：{saved.name}",
                        content="\n".join(lines),
                        format=MessageFormat.MARKDOWN,
                        level=saved.level,
                        profile=saved.profile,
                        channels=saved.channels,
                        source="watchdog",
                        extra={
                            "bypass_rules": True,
                            "bypass_dedup": True,
                            "watchdog_id": saved.id,
                            "watchdog_slug": saved.slug,
                            "elapsed_seconds": round(fresh_elapsed, 1),
                        },
                    )
                    await self.engine.dispatch(alert_msg)

        return newly_overdue

    async def _poll_loop(self, poll_interval_seconds: float) -> None:
        interval = max(0.2, float(poll_interval_seconds))
        assert self._stop_event is not None
        stop_ev = self._stop_event
        while not stop_ev.is_set():
            try:
                await self.check_overdue()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover
                logger.warning(f"Watchdog background check error: {exc}")

            try:
                await asyncio.wait_for(stop_ev.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    def start(self, poll_interval_seconds: float = 15.0) -> Optional[asyncio.Task[None]]:
        """Start the background asyncio watchdog loop inside a running event loop."""
        if self._task is not None and not self._task.done():
            return self._task
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover
            logger.warning("WatchdogManager.start() called without a running event loop.")
            return None

        self._stop_event = asyncio.Event()
        self._task = loop.create_task(
            self._poll_loop(poll_interval_seconds),
            name="omnipush-watchdog-loop",
        )
        return self._task

    async def shutdown(self) -> None:
        """Stop and await the background asyncio watchdog loop cleanly."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            if not self._task.done():
                self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
