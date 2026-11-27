from __future__ import annotations

import asyncio
from collections import deque
import concurrent.futures
import hashlib
import inspect
import json
import re
from datetime import datetime, time as dt_time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import httpx
import logging

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.engine")

from omnipush.channels import get_channel_plugin, resolve_channel_type
from omnipush.channels.base import get_shared_ssl_context
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelInstance,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
)
from omnipush.net_utils import is_valid_external_http_url, resolve_external_base_url
from omnipush.rules import RuleManager
from omnipush.storage import OmniPushStorage


def parse_hhmm(time_str: str) -> dt_time:
    """Parse 'HH:MM' string into `datetime.time`."""
    parts = str(time_str).strip().split(":")
    hour = int(parts[0])
    minute = int(parts[1]) if len(parts) > 1 else 0
    return dt_time(hour=hour, minute=minute)


def is_in_dnd_window(now_time: dt_time, start_str: str, end_str: str) -> bool:
    """
    Evaluate whether `now_time` falls within `[start_str, end_str)`,
    properly handling cross-midnight spans such as `23:00` ~ `08:00`.
    """
    start = parse_hhmm(start_str)
    end = parse_hhmm(end_str)
    if start == end:
        return False
    if start < end:
        return start <= now_time < end
    # Cross-midnight interval (e.g., 23:00 -> 08:00)
    return now_time >= start or now_time < end


# ---------------------------------------------------------------------------
# Smart Normalization Deduplication Patterns (Stage 7.4)
# ---------------------------------------------------------------------------
_RE_SMART_TIMESTAMP = re.compile(
    r"(?<![0-9A-Za-z_])\d{4}[-/]\d{1,2}[-/]\d{1,2}"
    r"(?:[T\s]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"(?![0-9A-Za-z_])"
    r"|(?<![0-9A-Za-z_:])\d{1,2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?(?![0-9A-Za-z_:])"
)
_RE_SMART_UUID = re.compile(
    r"(?<![0-9a-fA-F])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9a-fA-F])"
)
_RE_SMART_IP = re.compile(
    r"\[(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}\](?::\d{1,5})?"
    r"|(?<![0-9.])(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}(?::\d{1,5})?(?![0-9.])"
    r"|(?<![0-9A-Za-z_:])(?:[0-9a-fA-F]{1,4}:){3,7}[0-9a-fA-F]{1,4}(?![0-9A-Za-z_:])"
    r"|(?<![0-9A-Za-z_:])(?:[0-9a-fA-F]{1,4}:){1,6}:[0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{1,4})*(?![0-9A-Za-z_:])"
    r"|(?<![0-9A-Za-z_:])::(?:[0-9a-fA-F]{1,4}:)*[0-9a-fA-F]{1,4}(?![0-9A-Za-z_:])"
)
_RE_SMART_HEX = re.compile(r"(?<![0-9A-Za-z_])0[xX][0-9a-fA-F]{4,}(?![0-9A-Za-z_])")
_RE_SMART_NUM = re.compile(
    r"(?<![0-9A-Za-z.])\d+(?:\.\d+)?(?:"
    r"%|°[CFcf]|"
    r"\s?(?i:ms|us|µs|ns|sec|secs|min|mins|hr|hrs|"
    r"kib|mib|gib|tib|pib|kb|mb|gb|tb|pb|"
    r"khz|mhz|ghz|hz|qps|rps|fps|rpm|bps|kbps|mbps|gbps)(?![A-Za-z0-9_])|"
    r"[sB](?![A-Za-z0-9_])"
    r")"
    r"|(?<![0-9A-Za-z.])\d{3,}(?:\.\d+)?(?![0-9A-Za-z.])"
)

_STORM_ALERT_LEVELS: frozenset[MessageLevel] = frozenset(
    {MessageLevel.WARNING, MessageLevel.ERROR, MessageLevel.CRITICAL}
)


def normalize_for_smart_dedup(text: str) -> str:
    """
    Normalize volatile runtime tokens (timestamps, UUIDs, IP:port, hex addresses,
    numbers with units, and standalone 3+ digit numbers) into stable placeholders
    so semantically identical alerts collapse under SHA-256 deduplication.
    """
    if not text:
        return ""
    out = str(text)
    out = _RE_SMART_TIMESTAMP.sub("<TS>", out)
    out = _RE_SMART_UUID.sub("<UUID>", out)
    out = _RE_SMART_IP.sub("<IP>", out)
    out = _RE_SMART_HEX.sub("<HEX>", out)
    out = _RE_SMART_NUM.sub("<NUM>", out)
    return out


EventListener = Callable[[Dict[str, Any]], Any]
PreDispatchHook = Callable[[PushMessage, Optional[RoutingProfile], bool], Any]


class OmniPushEngine:
    """
    Intelligent asynchronous notification engine for OmniPush.
    Orchestrates routing resolution, SHA-256 fingerprint deduplication, cross-midnight DND queueing
    with critical-level penetration, concurrent HTTP/2-ready delivery, exponential backoff retries,
    channel-level & profile-level automatic failover, SQLite history persistence, and pub/sub events.
    """

    def __init__(
        self,
        storage: Optional[OmniPushStorage] = None,
        db_path: Optional[str] = None,
        persist_history: bool = True,
        retry_base_delay: float = 0.25,
        default_timeout: float = 10.0,
        now_fn: Optional[Callable[[], datetime]] = None,
        pre_dispatch_hook: Optional[PreDispatchHook] = None,
    ) -> None:
        self.persist_history = persist_history
        self.retry_base_delay = max(0.0, float(retry_base_delay))
        self.default_timeout = float(default_timeout)
        self._now_fn: Callable[[], datetime] = now_fn or (lambda: datetime.now().astimezone())

        self._owns_storage = False
        if storage is not None:
            self.storage: Optional[OmniPushStorage] = storage
        elif db_path is not None:
            self.storage = OmniPushStorage(db_path)
            self._owns_storage = True
        elif persist_history:
            self.storage = OmniPushStorage()
            self._owns_storage = True
        else:
            self.storage = None

        # Stateless in-memory fallbacks when running with storage=None
        self._mem_dedup: Dict[str, Tuple[int, float]] = {}
        self._mem_dnd_queue: List[PushMessage] = []
        self._mem_settings: Dict[str, Any] = {}
        self._storm_timestamps: Dict[str, deque[float]] = {}
        self._storm_buffer: Dict[str, List[PushMessage]] = {}
        self._storm_buffer_started_at: Dict[str, float] = {}
        self.media_manager: Optional[Any] = None
        self.escalation_manager: Optional[Any] = None
        self.topic_manager: Optional[Any] = None
        self.rule_manager = RuleManager(storage=self.storage)
        self._listeners: List[EventListener] = []
        self._pre_dispatch_hooks: List[PreDispatchHook] = []
        if pre_dispatch_hook is not None:
            self._pre_dispatch_hooks.append(pre_dispatch_hook)

    def close(self) -> None:
        """Close underlying storage if attached."""
        if self.storage is not None:
            self.storage.close()

    # ------------------------------------------------------------------
    # Event Bus & Pre-Dispatch Hooks (Stage 2 SSE & Stage 3 AI Agent)
    # ------------------------------------------------------------------
    def subscribe(self, listener: EventListener) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def unsubscribe(self, listener: EventListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def add_pre_dispatch_hook(self, hook: PreDispatchHook) -> None:
        if hook not in self._pre_dispatch_hooks:
            self._pre_dispatch_hooks.append(hook)

    def remove_pre_dispatch_hook(self, hook: PreDispatchHook) -> None:
        if hook in self._pre_dispatch_hooks:
            self._pre_dispatch_hooks.remove(hook)

    def set_pre_dispatch_hook(self, hook: Optional[PreDispatchHook]) -> None:
        self._pre_dispatch_hooks.clear()
        if hook is not None:
            self._pre_dispatch_hooks.append(hook)

    async def _emit_event(self, event_type: str, payload: Dict[str, Any]) -> None:
        event_data = {"event": event_type, **payload}
        for listener in list(self._listeners):
            try:
                ret = listener(event_data)
                if inspect.isawaitable(ret):
                    await ret
            except Exception as exc:
                logger.warning(f"OmniPush event listener error on '{event_type}': {exc}")

    # ------------------------------------------------------------------
    # Settings Helpers (Storage-backed or Stateless)
    # ------------------------------------------------------------------
    def _get_setting(self, key: str, default: Any = None) -> Any:
        if self.storage is not None:
            return self.storage.get_setting(key, default)
        return self._mem_settings.get(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        if self.storage is not None:
            self.storage.set_setting(key, value)
        else:
            self._mem_settings[key] = value

    def configure_dnd(
        self, enabled: bool, start: str = "23:00", end: str = "08:00"
    ) -> None:
        """Convenience helper to configure global Do-Not-Disturb hours."""
        self.set_setting("dnd_enabled", bool(enabled))
        self.set_setting("dnd_start", start)
        self.set_setting("dnd_end", end)

    def _resolve_external_base_url(self, candidate_base_url: str = "") -> str:
        if self.storage is not None:
            return resolve_external_base_url(self.storage, candidate_base_url)
        mem_pub = str(self._mem_settings.get("public_base_url") or "")
        if is_valid_external_http_url(mem_pub):
            return mem_pub.strip().rstrip("/")
        return resolve_external_base_url(None, candidate_base_url)

    # ------------------------------------------------------------------
    # Routing, Deduplication & Stage 7 Optional Sub-Managers
    # ------------------------------------------------------------------
    def _get_escalation_manager(self) -> Optional[Any]:
        if self.escalation_manager is not None:
            return self.escalation_manager
        if self.storage is None:
            return None
        from omnipush.escalation import EscalationManager

        self.escalation_manager = EscalationManager(
            storage=self.storage,
            engine=self,
            now_fn=self._now_fn,
        )
        return self.escalation_manager

    def _get_topic_manager(self) -> Optional[Any]:
        if self.topic_manager is not None:
            return self.topic_manager
        if self.storage is None:
            return None
        from omnipush.topics import TopicManager

        self.topic_manager = TopicManager(storage=self.storage, engine=self)
        return self.topic_manager

    def _storm_settings(self) -> Tuple[bool, int, int]:
        raw_enabled = self._get_setting("storm_guard_enabled", False)
        if isinstance(raw_enabled, str):
            enabled = raw_enabled.strip().lower() in ("true", "1", "yes", "on")
        else:
            enabled = bool(raw_enabled)

        raw_window = self._get_setting("storm_window_seconds", 60)
        try:
            window_seconds = max(1, int(raw_window or 60))
        except (TypeError, ValueError):
            window_seconds = 60

        raw_threshold = self._get_setting("storm_threshold", 10)
        try:
            threshold = max(1, int(raw_threshold or 10))
        except (TypeError, ValueError):
            threshold = 10

        return enabled, window_seconds, threshold

    def get_storm_buffered_count(self) -> int:
        return sum(len(items) for items in self._storm_buffer.values())

    @staticmethod
    def compute_fingerprint(msg: PushMessage, dedup_mode: str = "smart") -> str:
        mode = str(dedup_mode or "smart").strip().lower()
        if mode == "exact":
            title_val = msg.title
            content_val = msg.content
        else:
            title_val = normalize_for_smart_dedup(msg.title)
            content_val = normalize_for_smart_dedup(msg.content)

        payload_obj: Dict[str, Any] = {
            "profile": msg.profile or "",
            "channels": sorted(msg.channels or []),
            "level": msg.level.value,
            "title": title_val,
            "content": content_val,
        }
        if msg.topic:
            payload_obj["topic"] = msg.topic
        raw = json.dumps(payload_obj, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _check_dedup(
        self,
        msg: PushMessage,
        window_seconds: int,
        now_ts: float,
        dedup_mode: str = "smart",
    ) -> Tuple[bool, int]:
        if window_seconds <= 0:
            return False, 0
        fp = self.compute_fingerprint(msg, dedup_mode=dedup_mode)
        if self.storage is not None:
            return self.storage.check_and_record_dedup(
                fingerprint=fp,
                window_seconds=window_seconds,
                sample_title=msg.title,
                now_ts=now_ts,
            )

        existing = self._mem_dedup.get(fp)
        if existing is not None and (now_ts - existing[1]) < window_seconds:
            new_cnt = existing[0] + 1
            self._mem_dedup[fp] = (new_cnt, existing[1])
            return True, new_cnt
        self._mem_dedup[fp] = (1, now_ts)
        return False, 1

    def _resolve_targets(
        self,
        msg: PushMessage,
        adhoc_channels: Optional[List[ChannelInstance]] = None,
    ) -> Tuple[
        Optional[RoutingProfile],
        List[ChannelInstance],
        List[ChannelInstance],
        Dict[str, ChannelInstance],
    ]:
        """
        Resolve `(active_profile, primary_channels, profile_failover_channels, all_channel_map)`.
        """
        pool: List[ChannelInstance] = []
        seen_ids: set[str] = set()

        if adhoc_channels:
            for ch in adhoc_channels:
                if ch.id not in seen_ids:
                    pool.append(ch)
                    seen_ids.add(ch.id)

        if self.storage is not None:
            for ch in self.storage.list_channels(enabled_only=False):
                if ch.id not in seen_ids:
                    pool.append(ch)
                    seen_ids.add(ch.id)

        channel_map: Dict[str, ChannelInstance] = {ch.id: ch for ch in pool}
        active_profile: Optional[RoutingProfile] = None

        if msg.profile and self.storage is not None:
            active_profile = self.storage.get_profile(msg.profile)

        if active_profile is not None:
            primaries = [
                channel_map[cid]
                for cid in active_profile.channel_ids
                if cid in channel_map and channel_map[cid].enabled
            ]
            extra_selectors = msg.extra.get("_extra_channels")
            if isinstance(extra_selectors, list) and extra_selectors:
                picked_ids = {ch.id for ch in primaries}
                for selector in extra_selectors:
                    sel_clean = str(selector).strip()
                    if not sel_clean:
                        continue
                    canonical_sel = resolve_channel_type(sel_clean)
                    for ch in pool:
                        if not ch.enabled or ch.id in picked_ids:
                            continue
                        ch_canonical = (
                            resolve_channel_type(ch.channel_type) or ch.channel_type
                        )
                        if (
                            ch.id == sel_clean
                            or ch.name == sel_clean
                            or ch.channel_type.lower() == sel_clean.lower()
                            or (
                                canonical_sel is not None
                                and ch_canonical == canonical_sel
                            )
                        ):
                            primaries.append(ch)
                            picked_ids.add(ch.id)
            failovers = [
                channel_map[cid]
                for cid in active_profile.failover_channel_ids
                if cid in channel_map and channel_map[cid].enabled
            ]
            return active_profile, primaries, failovers, channel_map

        if msg.channels is not None:
            primaries = []
            picked_ids: set[str] = set()
            for selector in msg.channels:
                sel_clean = str(selector).strip()
                if not sel_clean:
                    continue
                canonical_sel = resolve_channel_type(sel_clean)
                for ch in pool:
                    if not ch.enabled or ch.id in picked_ids:
                        continue
                    ch_canonical = resolve_channel_type(ch.channel_type) or ch.channel_type
                    if (
                        ch.id == sel_clean
                        or ch.name == sel_clean
                        or ch.channel_type.lower() == sel_clean.lower()
                        or (canonical_sel is not None and ch_canonical == canonical_sel)
                    ):
                        primaries.append(ch)
                        picked_ids.add(ch.id)
            return None, primaries, [], channel_map

        # When delivering to a Topic without explicit channels/profile/adhoc_channels,
        # route strictly to topic subscribers instead of broadcasting to all global channels.
        if msg.topic and not msg.profile and msg.channels is None and adhoc_channels is None:
            return None, [], [], channel_map

        # Default: if adhoc_channels were explicitly provided, use enabled adhoc_channels;
        # otherwise use all enabled channels from storage.
        source_list = adhoc_channels if adhoc_channels is not None else pool
        primaries = [ch for ch in source_list if ch.enabled]
        return None, primaries, [], channel_map

    # ------------------------------------------------------------------
    # Single-Channel Retry & Failover Execution
    # ------------------------------------------------------------------
    async def _deliver_with_retry(
        self,
        instance: ChannelInstance,
        msg: PushMessage,
        client: httpx.AsyncClient,
        used_fallback: bool = False,
    ) -> ChannelDeliveryResult:
        plugin = get_channel_plugin(instance.channel_type)
        if plugin is None:
            return ChannelDeliveryResult(
                channel_id=instance.id,
                channel_type=instance.channel_type,
                success=False,
                error=f"Unsupported channel_type: '{instance.channel_type}'",
                used_fallback=used_fallback,
                attempts=1,
            )

        total_attempts = 1 + max(0, int(instance.max_retries))
        last_result: Optional[ChannelDeliveryResult] = None

        for attempt in range(1, total_attempts + 1):
            res = await plugin.send(
                msg=msg,
                config=instance.config,
                client=client,
                channel_id=instance.id,
            )
            res.channel_id = instance.id
            res.attempts = attempt
            res.used_fallback = used_fallback
            last_result = res

            if res.success:
                return res

            if attempt < total_attempts and self.retry_base_delay > 0:
                delay = self.retry_base_delay * (2 ** (attempt - 1))
                await asyncio.sleep(delay)

        assert last_result is not None
        return last_result

    async def _deliver_primary_chain(
        self,
        primary: ChannelInstance,
        msg: PushMessage,
        client: httpx.AsyncClient,
        channel_map: Dict[str, ChannelInstance],
    ) -> Tuple[List[ChannelDeliveryResult], bool]:
        """
        Deliver to `primary`; if it fails after retries and has `fallback_channel_id`,
        automatically switch to that fallback channel.
        Returns `(results_list, chain_succeeded)`.
        """
        primary_res = await self._deliver_with_retry(
            primary, msg, client, used_fallback=False
        )
        if primary_res.success:
            return [primary_res], True

        fb_id = primary.fallback_channel_id
        if fb_id and fb_id != primary.id:
            fb_instance = channel_map.get(fb_id)
            if fb_instance is None and self.storage is not None:
                fb_instance = self.storage.get_channel(fb_id)
            if fb_instance is not None and fb_instance.enabled:
                fb_res = await self._deliver_with_retry(
                    fb_instance, msg, client, used_fallback=True
                )
                return [primary_res, fb_res], fb_res.success

        return [primary_res], False

    # ------------------------------------------------------------------
    # Core Async & Sync Dispatch Pipeline
    # ------------------------------------------------------------------
    async def dispatch(
        self,
        message: Union[PushMessage, Dict[str, Any]],
        adhoc_channels: Optional[List[ChannelInstance]] = None,
    ) -> PushDispatchReport:
        msg = (
            message
            if isinstance(message, PushMessage)
            else PushMessage.model_validate(message)
        )
        if self.rule_manager.storage is None and self.storage is not None:
            self.rule_manager.storage = self.storage

        # 0. Smart Keyword Filter & Escalation Rules (runs BEFORE DND & Dedup!)
        msg, rule_outcome = self.rule_manager.evaluate(msg)
        if rule_outcome.dropped:
            report = PushDispatchReport(
                message_id=msg.id,
                title=msg.title,
                suppressed_by_rule=rule_outcome.dropped_by_rule_name
                or rule_outcome.dropped_by_rule_id,
                overall_success=True,
            )
            if self.persist_history and self.storage is not None:
                self.storage.save_history(msg, report)
            await self._emit_event(
                "message.filtered",
                {
                    "message": msg,
                    "report": report,
                    "rule_outcome": rule_outcome,
                },
            )
            return report

        now_dt = self._now_fn()

        active_profile, primaries, profile_failovers, channel_map = self._resolve_targets(
            msg, adhoc_channels=adhoc_channels
        )

        # 1. Fingerprint Deduplication (with Smart Normalization or Exact mode)
        if "dedup_window_seconds" in msg.extra:
            dedup_window = int(msg.extra["dedup_window_seconds"] or 0)
        elif active_profile is not None and active_profile.dedup_window_seconds > 0:
            dedup_window = active_profile.dedup_window_seconds
        else:
            dedup_window = int(self._get_setting("dedup_window_seconds", 0) or 0)

        dedup_mode = str(
            msg.extra.get("dedup_mode")
            or (active_profile.dedup_mode if active_profile is not None else None)
            or self._get_setting("dedup_mode", "smart")
            or "smart"
        ).strip().lower()

        if dedup_window > 0 and not msg.extra.get("bypass_dedup"):
            suppressed, dedup_cnt = self._check_dedup(
                msg, dedup_window, now_ts=now_dt.timestamp(), dedup_mode=dedup_mode
            )
            if suppressed:
                report = PushDispatchReport(
                    message_id=msg.id,
                    title=msg.title,
                    suppressed_by_dedup=True,
                    dedup_count=dedup_cnt,
                    overall_success=True,
                )
                if self.persist_history and self.storage is not None:
                    self.storage.save_history(msg, report)
                await self._emit_event(
                    "message.deduplicated", {"message": msg, "report": report}
                )
                return report

        # 2. Do-Not-Disturb (DND) Window Check (CRITICAL level always penetrates!)
        if msg.extra.get("bypass_dnd"):
            respect_dnd = False
        elif "respect_dnd" in msg.extra:
            respect_dnd = bool(msg.extra["respect_dnd"])
        elif active_profile is not None:
            respect_dnd = active_profile.respect_dnd
        else:
            respect_dnd = True

        dnd_enabled = bool(self._get_setting("dnd_enabled", False))
        if (
            dnd_enabled
            and respect_dnd
            and msg.level != MessageLevel.CRITICAL
        ):
            dnd_start = str(self._get_setting("dnd_start", "23:00"))
            dnd_end = str(self._get_setting("dnd_end", "08:00"))
            if is_in_dnd_window(now_dt.time(), dnd_start, dnd_end):
                if self.storage is not None:
                    self.storage.enqueue_dnd(msg)
                else:
                    self._mem_dnd_queue.append(msg)

                report = PushDispatchReport(
                    message_id=msg.id,
                    title=msg.title,
                    queued_by_dnd=True,
                    overall_success=True,
                )
                if self.persist_history and self.storage is not None:
                    self.storage.save_history(msg, report)
                await self._emit_event(
                    "message.dnd_queued", {"message": msg, "report": report}
                )
                return report

        # 2.5 Opt-in Sliding-Window Alert Storm Guard (default storm_guard_enabled = False)
        storm_enabled, storm_window, storm_threshold = self._storm_settings()
        storm_exempt = (
            msg.source in ("storm_summary", "escalation", "dnd_flush")
            or bool(msg.extra.get("bypass_storm_guard"))
        )
        if storm_enabled and not storm_exempt:
            now_ts = now_dt.timestamp()
            stale_sources = [
                src
                for src, started_ts in list(self._storm_buffer_started_at.items())
                if self._storm_buffer.get(src) and (now_ts - started_ts) >= storm_window
            ]
            for stale_src in stale_sources:
                await self.flush_storm_buffer(
                    source=stale_src, adhoc_channels=adhoc_channels
                )

            if msg.level in _STORM_ALERT_LEVELS:
                src_key = msg.source or "default"
                src_dq = self._storm_timestamps.setdefault(src_key, deque())
                global_dq = self._storm_timestamps.setdefault("__global__", deque())
                cutoff = now_ts - float(storm_window)
                while src_dq and src_dq[0] <= cutoff:
                    src_dq.popleft()
                while global_dq and global_dq[0] <= cutoff:
                    global_dq.popleft()

                if len(src_dq) >= storm_threshold or len(global_dq) >= storm_threshold:
                    buf = self._storm_buffer.setdefault(src_key, [])
                    if src_key not in self._storm_buffer_started_at:
                        self._storm_buffer_started_at[src_key] = now_ts
                    buf.append(msg)

                    report = PushDispatchReport(
                        message_id=msg.id,
                        title=msg.title,
                        storm_buffered=True,
                        overall_success=True,
                    )
                    if self.persist_history and self.storage is not None:
                        self.storage.save_history(msg, report)
                    await self._emit_event(
                        "message.storm_buffered",
                        {
                            "message": msg,
                            "report": report,
                            "buffered_count": len(buf),
                            "source": src_key,
                        },
                    )
                    return report

                src_dq.append(now_ts)
                global_dq.append(now_ts)

        is_agent_exempt = msg.source == "agent_followup" or bool(
            msg.extra.get("skip_agent")
        )
        trigger_levels = (
            active_profile.trigger_agent_on_levels
            if active_profile is not None
            else [MessageLevel.ERROR, MessageLevel.CRITICAL]
        )
        should_trigger_agent = (
            False
            if is_agent_exempt
            else bool(msg.analyze or (msg.level in trigger_levels))
        )

        # Optional Pre-Dispatch Enrichment Hook (e.g. Stage 3 inline_enrich AI summary)
        inline_agent_analysis: Optional[str] = None
        if self._pre_dispatch_hooks and not is_agent_exempt:
            for hook in list(self._pre_dispatch_hooks):
                try:
                    hook_res = hook(msg, active_profile, should_trigger_agent)
                    if inspect.isawaitable(hook_res):
                        hook_res = await hook_res
                    if isinstance(hook_res, tuple) and len(hook_res) == 2:
                        new_msg, analysis_text = hook_res
                        if isinstance(new_msg, PushMessage):
                            msg = new_msg
                        if analysis_text:
                            inline_agent_analysis = str(analysis_text)
                    elif isinstance(hook_res, PushMessage):
                        msg = hook_res
                    elif isinstance(hook_res, str) and hook_res.strip():
                        inline_agent_analysis = hook_res.strip()
                except Exception as exc:
                    logger.warning(f"OmniPush pre_dispatch_hook failed (ignored): {exc}")

        # 2.6 Multimodal Media Materialization & Optional Ephemeral Cloud Relay Hook
        if msg.attachments:
            if self.media_manager is None:
                from omnipush.media import MediaManager

                self.media_manager = MediaManager(storage=self.storage)
            trusted_local = (
                msg.source in ("sdk", "cli", "watcher", "approval")
                or bool(msg.extra.get("_trusted_local_media"))
            )
            media_base_url = self._resolve_external_base_url(
                str(msg.extra.get("_base_url") or "")
            )
            msg = self.media_manager.materialize_attachments(
                msg,
                trusted_local=trusted_local,
                base_url=media_base_url,
            )
            raw_relay_enabled = (
                self.storage.get_setting("media_cloud_relay_enabled", False)
                if self.storage is not None
                else False
            )
            relay_enabled = (
                raw_relay_enabled.strip().lower() in ("true", "1", "yes", "on")
                if isinstance(raw_relay_enabled, str)
                else bool(raw_relay_enabled)
            )
            if relay_enabled:
                async with httpx.AsyncClient(
                    timeout=self.default_timeout,
                    verify=get_shared_ssl_context(),
                ) as relay_client:
                    msg = await self.media_manager.relay_public_urls_if_needed(
                        msg, http_client=relay_client
                    )

        # 2.7 Opt-in Ack & Escalation Hook (default escalation_enabled = False)
        escalation_id: Optional[str] = None
        ack_url: Optional[str] = None
        esc_mgr = self._get_escalation_manager()
        if esc_mgr is not None:
            do_escalate, esc_timeout, esc_channels = esc_mgr.should_escalate(
                msg, active_profile
            )
            if do_escalate:
                esc_base_url = self._resolve_external_base_url(
                    str(msg.extra.get("_base_url") or "")
                )
                esc_rec, ack_url = esc_mgr.create_escalation(
                    msg=msg,
                    timeout_seconds=esc_timeout,
                    escalation_channels=esc_channels,
                    base_url=esc_base_url,
                )
                escalation_id = esc_rec.id
                ack_footer = (
                    f"\n\n---\n🔔 **[点此确认已知晓 (Ack)，避免 {esc_timeout} 秒后升级强呼]({ack_url})**"
                )
                msg = msg.model_copy(update={"content": f"{msg.content}{ack_footer}"})

        # 2.8 Topic Subscriber Fan-out Resolution
        topic_targets: List[Tuple[ChannelInstance, str]] = []
        if msg.topic and self.storage is not None:
            topic_mgr = self._get_topic_manager()
            if topic_mgr is not None:
                topic_base_url = self._resolve_external_base_url(
                    str(msg.extra.get("_base_url") or "")
                )
                topic_targets = topic_mgr.build_subscriber_channels(
                    msg.topic, base_url=topic_base_url
                )

        # Attach non-persisted Feishu app credentials for native image upload if available
        dispatch_msg = msg
        if (
            msg.attachments
            and self.storage is not None
            and "_feishu_app_creds" not in msg.extra
        ):
            fs_bridge_cfg = self.storage.get_setting("feishu_ws_bridge", None)
            if (
                isinstance(fs_bridge_cfg, dict)
                and bool(fs_bridge_cfg.get("enabled", True))
                and not bool(fs_bridge_cfg.get("disable_image_upload", False))
            ):
                fs_app_id = str(fs_bridge_cfg.get("app_id") or "").strip()
                fs_app_secret = str(fs_bridge_cfg.get("app_secret") or "").strip()
                if fs_app_id and fs_app_secret and fs_app_secret != "********":
                    creds: Dict[str, str] = {
                        "app_id": fs_app_id,
                        "app_secret": fs_app_secret,
                    }
                    fs_api_base = (
                        str(fs_bridge_cfg.get("api_base") or "").strip().rstrip("/")
                    )
                    if fs_api_base:
                        creds["api_base"] = fs_api_base
                    dispatch_msg = msg.model_copy(
                        update={"extra": {**dict(msg.extra), "_feishu_app_creds": creds}}
                    )

        # 3. Concurrent Delivery + Retries + Failover + Topic Fan-out
        results_map: Dict[str, ChannelDeliveryResult] = {}
        if primaries or topic_targets:
            async with httpx.AsyncClient(
                timeout=self.default_timeout,
                verify=get_shared_ssl_context(),
            ) as shared_client:
                if primaries:
                    chain_outputs = await asyncio.gather(
                        *(
                            self._deliver_primary_chain(
                                ch, dispatch_msg, shared_client, channel_map
                            )
                            for ch in primaries
                        )
                    )

                    any_primary_failed = False
                    for chain_results, chain_ok in chain_outputs:
                        if not chain_ok:
                            any_primary_failed = True
                        for res in chain_results:
                            results_map[res.channel_id] = res

                    # Activate profile-level failover channels if any primary chain failed
                    if any_primary_failed and profile_failovers:
                        pending_failovers = [
                            fc for fc in profile_failovers if fc.id not in results_map
                        ]
                        if pending_failovers:
                            fb_outputs = await asyncio.gather(
                                *(
                                    self._deliver_with_retry(
                                        fc,
                                        dispatch_msg,
                                        shared_client,
                                        used_fallback=True,
                                    )
                                    for fc in pending_failovers
                                )
                            )
                            for fb_res in fb_outputs:
                                results_map[fb_res.channel_id] = fb_res

                if topic_targets:
                    topic_deliveries: List[Tuple[ChannelInstance, PushMessage]] = []
                    for sub_ch, unsub_url in topic_targets:
                        unsub_footer = (
                            f"\n\n---\n🔕 [退订主题「{msg.topic}」]({unsub_url})"
                        )
                        sub_msg = dispatch_msg.model_copy(
                            update={"content": f"{dispatch_msg.content}{unsub_footer}"}
                        )
                        topic_deliveries.append((sub_ch, sub_msg))
                    topic_outputs = await asyncio.gather(
                        *(
                            self._deliver_with_retry(
                                sub_ch, sub_msg, shared_client, used_fallback=False
                            )
                            for sub_ch, sub_msg in topic_deliveries
                        )
                    )
                    for t_res in topic_outputs:
                        results_map[t_res.channel_id] = t_res

        overall_ok = any(r.success for r in results_map.values())
        report = PushDispatchReport(
            message_id=msg.id,
            title=msg.title,
            suppressed_by_dedup=False,
            dedup_count=1 if dedup_window > 0 else 0,
            queued_by_dnd=False,
            escalation_id=escalation_id,
            ack_url=ack_url,
            results=results_map,
            overall_success=overall_ok,
            agent_analysis=inline_agent_analysis,
        )

        if self.persist_history and self.storage is not None:
            self.storage.save_history(msg, report)

        await self._emit_event(
            "message.dispatched",
            {
                "message": msg,
                "report": report,
                "trigger_agent": should_trigger_agent,
            },
        )
        return report

    def dispatch_sync(
        self,
        message: Union[PushMessage, Dict[str, Any]],
        adhoc_channels: Optional[List[ChannelInstance]] = None,
    ) -> PushDispatchReport:
        """
        Synchronous wrapper around `dispatch(...)`.
        Safely executes even when called from inside an already-running asyncio event loop.
        """
        try:
            asyncio.get_running_loop()
            has_running_loop = True
        except RuntimeError:
            has_running_loop = False

        if not has_running_loop:
            return asyncio.run(self.dispatch(message, adhoc_channels=adhoc_channels))

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                asyncio.run, self.dispatch(message, adhoc_channels=adhoc_channels)
            )
            return future.result()

    # ------------------------------------------------------------------
    # DND Queue Digest Flush
    # ------------------------------------------------------------------
    async def flush_dnd_queue(
        self,
        title: Optional[str] = None,
        channels: Optional[List[str]] = None,
        profile: Optional[str] = None,
        adhoc_channels: Optional[List[ChannelInstance]] = None,
    ) -> Optional[PushDispatchReport]:
        """
        Drain all messages buffered during Do-Not-Disturb hours and dispatch a single
        consolidated Markdown digest notification.
        """
        if self.storage is not None:
            queued = self.storage.pop_all_dnd()
        else:
            queued = list(self._mem_dnd_queue)
            self._mem_dnd_queue.clear()

        if not queued:
            return None

        lines: List[str] = [
            f"免打扰时段共暂存 **{len(queued)}** 条通知，现为您合并汇总如下：",
            "",
        ]
        inferred_channels: List[str] = []
        inferred_profile: Optional[str] = profile

        for idx, item in enumerate(queued, start=1):
            badge = item.level.value.upper()
            lines.append(f"### {idx}. [{badge}] {item.title}")
            lines.append(item.content)
            if item.url:
                lines.append(f"- 链接: [{item.url}]({item.url})")
            lines.append("")

            if item.channels:
                for ch_ref in item.channels:
                    if ch_ref not in inferred_channels:
                        inferred_channels.append(ch_ref)
            if inferred_profile is None and item.profile:
                inferred_profile = item.profile

        digest_title = title or f"免打扰消息汇总 ({len(queued)} 条)"
        target_channels = channels if channels is not None else (inferred_channels or None)

        summary_msg = PushMessage(
            title=digest_title,
            content="\n".join(lines).strip(),
            format=MessageFormat.MARKDOWN,
            level=MessageLevel.INFO,
            channels=target_channels if inferred_profile is None else None,
            profile=inferred_profile,
            source="dnd_flush",
            extra={
                "respect_dnd": False,
                "bypass_dedup": True,
                "bypass_rules": True,
                "flushed_count": len(queued),
                "flushed_message_ids": [m.id for m in queued],
            },
        )

        report = await self.dispatch(summary_msg, adhoc_channels=adhoc_channels)
        await self._emit_event(
            "dnd.flushed",
            {
                "count": len(queued),
                "messages": queued,
                "summary_message": summary_msg,
                "report": report,
            },
        )
        return report

    def flush_dnd_queue_sync(
        self,
        title: Optional[str] = None,
        channels: Optional[List[str]] = None,
        profile: Optional[str] = None,
        adhoc_channels: Optional[List[ChannelInstance]] = None,
    ) -> Optional[PushDispatchReport]:
        try:
            asyncio.get_running_loop()
            has_running_loop = True
        except RuntimeError:
            has_running_loop = False

        if not has_running_loop:
            return asyncio.run(
                self.flush_dnd_queue(
                    title=title,
                    channels=channels,
                    profile=profile,
                    adhoc_channels=adhoc_channels,
                )
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                asyncio.run,
                self.flush_dnd_queue(
                    title=title,
                    channels=channels,
                    profile=profile,
                    adhoc_channels=adhoc_channels,
                ),
            )
            return future.result()

    # ------------------------------------------------------------------
    # Alert Storm Buffer Digest Flush (Stage 7.4)
    # ------------------------------------------------------------------
    async def flush_storm_buffer(
        self,
        source: Optional[str] = None,
        adhoc_channels: Optional[List[ChannelInstance]] = None,
    ) -> Optional[PushDispatchReport]:
        """
        Drain alert messages buffered by the sliding-window Storm Guard (for a specific
        `source` or across all sources) and dispatch 1 consolidated Markdown summary.
        """
        buffered: List[PushMessage] = []
        if source is not None:
            items = self._storm_buffer.pop(source, [])
            self._storm_buffer_started_at.pop(source, None)
            buffered.extend(items)
        else:
            for key in list(self._storm_buffer.keys()):
                items = self._storm_buffer.pop(key, [])
                self._storm_buffer_started_at.pop(key, None)
                buffered.extend(items)

        if not buffered:
            return None

        _, storm_window, _ = self._storm_settings()
        count = len(buffered)
        level_counts: Dict[str, int] = {}
        inferred_channels: List[str] = []
        inferred_profile: Optional[str] = None
        highest_level = MessageLevel.WARNING
        level_rank = {
            MessageLevel.WARNING: 1,
            MessageLevel.ERROR: 2,
            MessageLevel.CRITICAL: 3,
        }

        lines: List[str] = [
            f"检测到告警风暴，已自动折叠最近 **{storm_window} 秒** 内触发的 **{count}** 条告警：",
            "",
        ]
        for idx, item in enumerate(buffered, start=1):
            lvl = item.level
            level_counts[lvl.value] = level_counts.get(lvl.value, 0) + 1
            if level_rank.get(lvl, 0) > level_rank.get(highest_level, 0):
                highest_level = lvl

            if idx <= 20:
                raw_lines = [ln.strip() for ln in (item.content or "").splitlines() if ln.strip()]
                snippet = raw_lines[0] if raw_lines else ""
                if len(snippet) > 120:
                    snippet = snippet[:117] + "..."
                badge = lvl.value.upper()
                if snippet:
                    lines.append(f"{idx}. **[{badge}] {item.title}** — {snippet}")
                else:
                    lines.append(f"{idx}. **[{badge}] {item.title}**")

            if item.channels:
                for ch_ref in item.channels:
                    if ch_ref not in inferred_channels:
                        inferred_channels.append(ch_ref)
            if inferred_profile is None and item.profile:
                inferred_profile = item.profile

        if count > 20:
            lines.append(f"\n*...其余 {count - 20} 条告警已折叠省略*")

        summary_msg = PushMessage(
            title=f"🌪️ 告警风暴汇总（{storm_window}秒内共触发 {count} 条）",
            content="\n".join(lines).strip(),
            format=MessageFormat.MARKDOWN,
            level=highest_level,
            channels=(
                inferred_channels
                if (inferred_profile is None and inferred_channels)
                else None
            ),
            profile=inferred_profile,
            source="storm_summary",
            extra={
                "bypass_storm_guard": True,
                "bypass_dedup": True,
                "bypass_rules": True,
                "skip_escalation": True,
                "storm_buffered_count": count,
                "storm_level_counts": level_counts,
                "storm_message_ids": [m.id for m in buffered],
            },
        )

        report = await self.dispatch(summary_msg, adhoc_channels=adhoc_channels)
        await self._emit_event(
            "storm.flushed",
            {
                "count": count,
                "source": source,
                "messages": buffered,
                "summary_message": summary_msg,
                "report": report,
            },
        )
        return report

    def flush_storm_buffer_sync(
        self,
        source: Optional[str] = None,
        adhoc_channels: Optional[List[ChannelInstance]] = None,
    ) -> Optional[PushDispatchReport]:
        try:
            asyncio.get_running_loop()
            has_running_loop = True
        except RuntimeError:
            has_running_loop = False

        if not has_running_loop:
            return asyncio.run(
                self.flush_storm_buffer(source=source, adhoc_channels=adhoc_channels)
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                asyncio.run,
                self.flush_storm_buffer(source=source, adhoc_channels=adhoc_channels),
            )
            return future.result()
