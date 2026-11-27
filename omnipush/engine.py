from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import inspect
import json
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

    # ------------------------------------------------------------------
    # Routing & Deduplication Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def compute_fingerprint(msg: PushMessage) -> str:
        raw = json.dumps(
            {
                "profile": msg.profile or "",
                "channels": sorted(msg.channels or []),
                "level": msg.level.value,
                "title": msg.title,
                "content": msg.content,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _check_dedup(
        self, msg: PushMessage, window_seconds: int, now_ts: float
    ) -> Tuple[bool, int]:
        if window_seconds <= 0:
            return False, 0
        fp = self.compute_fingerprint(msg)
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

        # 1. Fingerprint Deduplication
        if "dedup_window_seconds" in msg.extra:
            dedup_window = int(msg.extra["dedup_window_seconds"] or 0)
        elif active_profile is not None and active_profile.dedup_window_seconds > 0:
            dedup_window = active_profile.dedup_window_seconds
        else:
            dedup_window = int(self._get_setting("dedup_window_seconds", 0) or 0)

        if dedup_window > 0 and not msg.extra.get("bypass_dedup"):
            suppressed, dedup_cnt = self._check_dedup(
                msg, dedup_window, now_ts=now_dt.timestamp()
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
        if "respect_dnd" in msg.extra:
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

        # 3. Concurrent Delivery + Retries + Failover
        results_map: Dict[str, ChannelDeliveryResult] = {}
        if primaries:
            async with httpx.AsyncClient(
                timeout=self.default_timeout,
                verify=get_shared_ssl_context(),
            ) as shared_client:
                chain_outputs = await asyncio.gather(
                    *(
                        self._deliver_primary_chain(ch, msg, shared_client, channel_map)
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
                                    fc, msg, shared_client, used_fallback=True
                                )
                                for fc in pending_failovers
                            )
                        )
                        for fb_res in fb_outputs:
                            results_map[fb_res.channel_id] = fb_res

        overall_ok = any(r.success for r in results_map.values())
        report = PushDispatchReport(
            message_id=msg.id,
            title=msg.title,
            suppressed_by_dedup=False,
            dedup_count=1 if dedup_window > 0 else 0,
            queued_by_dnd=False,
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
