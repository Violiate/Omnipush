from __future__ import annotations

import asyncio
import html
import inspect
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.escalation")

from omnipush.models import (
    EscalationRecord,
    MessageLevel,
    PushMessage,
    RoutingProfile,
)
from omnipush.net_utils import (
    detect_lan_ipv4,
    extract_url_port,
    resolve_external_base_url,
)
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.engine import OmniPushEngine

EXEMPT_ESCALATION_SOURCES: frozenset[str] = frozenset(
    {"escalation", "dnd_flush", "storm_summary", "approval"}
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_utc(iso_str: Optional[str]) -> Optional[datetime]:
    if not iso_str:
        return None
    try:
        raw = str(iso_str).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        return _ensure_utc(dt)
    except ValueError:
        return None


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


class EscalationManager:
    """
    Opt-in Ack & Escalation coordinator (disabled by default: `escalation_enabled = False`).

    When enabled globally or on the active `RoutingProfile`, critical or `require_ack=True`
    notifications receive a one-time `/ack/{token}` acknowledgement URL. If unacknowledged
    past `ack_deadline_at`, the alert is automatically escalated to high-priority channels
    (bypassing DND, dedup, rules, and storm guard).
    """

    DEFAULT_BASE_URL = "http://127.0.0.1:8765"
    DEFAULT_TIMEOUT_SECONDS = 180

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        check_interval: float = 10.0,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.check_interval = max(0.2, float(check_interval))
        self._now_fn: Callable[[], datetime] = now_fn or (
            lambda: datetime.now(timezone.utc)
        )
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None

    def _now_utc(self) -> datetime:
        return _ensure_utc(self._now_fn())

    def resolve_base_url(self, base_url: str = "") -> str:
        ext = resolve_external_base_url(self.storage, base_url)
        if ext:
            return ext
        lan_ip = detect_lan_ipv4()
        if lan_ip:
            port = extract_url_port(base_url, self.DEFAULT_BASE_URL, default=8765)
            return f"http://{lan_ip}:{port}"
        return ""

    def _emit_sync_safe(self, event_type: str, payload: Dict[str, Any]) -> None:
        """
        Emit an engine event from synchronous methods such as `ack_by_token`.
        Sync listeners execute immediately; awaitable listeners are scheduled on
        the active event loop if one is running.
        """
        if self.engine is None:
            return
        event_data = {"event": event_type, **payload}
        listeners = list(getattr(self.engine, "_listeners", []))
        for listener in listeners:
            try:
                ret = listener(event_data)
                if inspect.isawaitable(ret):
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(ret)
                    except RuntimeError:
                        if inspect.iscoroutine(ret):
                            ret.close()
            except Exception as exc:  # pragma: no cover
                logger.warning(f"Escalation event listener error on '{event_type}': {exc}")

    def should_escalate(
        self,
        msg: PushMessage,
        active_profile: Optional[RoutingProfile] = None,
    ) -> Tuple[bool, int, List[str]]:
        """
        Determine whether `msg` should enter the Ack & Escalation pipeline.
        Returns `(should_trigger, timeout_seconds, escalation_channel_ids)`.
        """
        if msg.source in EXEMPT_ESCALATION_SOURCES or bool(msg.extra.get("skip_escalation")):
            return False, 0, []

        profile_enabled = bool(active_profile.escalation_enabled) if active_profile is not None else False
        global_enabled = (
            _as_bool(self.storage.get_setting("escalation_enabled", False), default=False)
            if self.storage is not None
            else False
        )
        enabled = profile_enabled or global_enabled
        if not enabled:
            return False, 0, []

        if msg.level != MessageLevel.CRITICAL and not bool(msg.require_ack):
            return False, 0, []

        if profile_enabled and active_profile is not None:
            timeout_seconds = max(1, int(active_profile.escalation_ack_timeout_seconds))
        else:
            raw_timeout = (
                self.storage.get_setting(
                    "escalation_ack_timeout_seconds", self.DEFAULT_TIMEOUT_SECONDS
                )
                if self.storage is not None
                else self.DEFAULT_TIMEOUT_SECONDS
            )
            try:
                timeout_seconds = max(1, int(raw_timeout or self.DEFAULT_TIMEOUT_SECONDS))
            except (TypeError, ValueError):
                timeout_seconds = self.DEFAULT_TIMEOUT_SECONDS

        channels: List[str] = []
        if active_profile is not None and active_profile.escalation_channel_ids:
            channels = [
                str(c).strip()
                for c in active_profile.escalation_channel_ids
                if str(c).strip()
            ]
        elif self.storage is not None:
            raw_channels = self.storage.get_setting("escalation_channel_ids", []) or []
            if isinstance(raw_channels, list):
                channels = [str(c).strip() for c in raw_channels if str(c).strip()]

        if not channels:
            return False, 0, []

        return True, timeout_seconds, channels

    def create_escalation(
        self,
        msg: PushMessage,
        timeout_seconds: int,
        escalation_channels: List[str],
        base_url: str = "",
    ) -> Tuple[EscalationRecord, str]:
        """Persist a new `pending` EscalationRecord and return `(record, ack_url)`."""
        now = self._now_utc()
        effective_timeout = max(1, int(timeout_seconds))
        deadline = now + timedelta(seconds=effective_timeout)

        record = EscalationRecord(
            message_id=msg.id,
            title=msg.title,
            status="pending",
            ack_deadline_at=deadline.isoformat(),
            escalation_channels=[str(c).strip() for c in escalation_channels if str(c).strip()],
            message_json=msg.model_dump_json(),
            created_at=now.isoformat(),
        )
        self.storage.create_escalation(record)

        resolved_base = self.resolve_base_url(base_url)
        ack_url = f"{resolved_base}/ack/{record.token}"
        return record, ack_url

    def get_escalation(self, escalation_id: str) -> Optional[EscalationRecord]:
        return self.storage.get_escalation(escalation_id)

    def get_escalation_by_token(self, token: str) -> Optional[EscalationRecord]:
        return self.storage.get_escalation_by_token(token)

    def list_escalations(
        self, status: Optional[str] = None, limit: int = 100
    ) -> List[EscalationRecord]:
        return self.storage.list_escalations(status=status, limit=limit)

    def _mark_acked(self, rec: EscalationRecord) -> EscalationRecord:
        if rec.status != "pending":
            return rec
        now_iso = self._now_utc().isoformat()
        updated = self.storage.update_escalation_status(
            rec.id,
            status="acked",
            by_token=False,
            acked_at=now_iso,
        )
        result = updated or rec.model_copy(update={"status": "acked", "acked_at": now_iso})
        self.storage.update_history_ack_status(result.message_id, "acked")
        self._emit_sync_safe(
            "escalation.acked",
            {
                "escalation": result,
                "message_id": result.message_id,
            },
        )
        return result

    def ack_by_token(self, token: str) -> Optional[EscalationRecord]:
        """Acknowledge a pending escalation by its public one-time token."""
        rec = self.storage.get_escalation_by_token(token)
        if rec is None:
            return None
        return self._mark_acked(rec)

    def ack_by_id(self, escalation_id: str) -> Optional[EscalationRecord]:
        """Acknowledge a pending escalation by its record ID."""
        rec = self.storage.get_escalation(escalation_id)
        if rec is None:
            return None
        return self._mark_acked(rec)

    def cancel_escalation(self, escalation_id: str) -> Optional[EscalationRecord]:
        """Cancel a pending escalation without dispatching escalation channels."""
        rec = self.storage.get_escalation(escalation_id)
        if rec is None:
            return None
        if rec.status != "pending":
            return rec
        updated = self.storage.update_escalation_status(
            rec.id, status="cancelled", by_token=False
        )
        result = updated or rec.model_copy(update={"status": "cancelled"})
        self.storage.update_history_ack_status(result.message_id, "cancelled")
        return result

    async def check_due_escalations(
        self, now_dt: Optional[datetime] = None
    ) -> List[EscalationRecord]:
        """
        Scan all `pending` escalations and trigger high-priority escalation delivery
        for any record whose `ack_deadline_at <= now`.
        """
        now = _ensure_utc(now_dt) if now_dt is not None else self._now_utc()
        now_iso = now.isoformat()
        pending_records = self.storage.list_escalations(status="pending", limit=500)
        triggered: List[EscalationRecord] = []

        for rec in pending_records:
            deadline = _parse_utc(rec.ack_deadline_at)
            if deadline is None or now < deadline:
                continue

            # Re-verify current status to avoid racing with an incoming ack
            fresh = self.storage.get_escalation(rec.id)
            if fresh is None or fresh.status != "pending":
                continue

            updated = self.storage.update_escalation_status(
                fresh.id,
                status="escalated",
                by_token=False,
                escalated_at=now_iso,
            )
            result_rec = updated or fresh.model_copy(
                update={"status": "escalated", "escalated_at": now_iso}
            )
            self.storage.update_history_ack_status(result_rec.message_id, "escalated")

            try:
                orig = PushMessage.model_validate_json(result_rec.message_json)
            except Exception:
                orig = PushMessage(
                    title=result_rec.title,
                    content=f"告警（ID: {result_rec.message_id}）超时未确认，已自动触发强触达升级。",
                    level=MessageLevel.CRITICAL,
                )

            escalated_msg = PushMessage(
                title=f"🚨【超时未确认·强触达升级】{orig.title}",
                content=orig.content,
                format=orig.format,
                level=MessageLevel.CRITICAL,
                url=orig.url,
                tags=list(orig.tags),
                channels=list(result_rec.escalation_channels),
                profile=None,
                attachments=list(orig.attachments),
                topic=None,
                require_ack=False,
                analyze=False,
                source="escalation",
                extra={
                    **dict(orig.extra),
                    "bypass_dnd": True,
                    "respect_dnd": False,
                    "bypass_dedup": True,
                    "bypass_rules": True,
                    "bypass_storm_guard": True,
                    "skip_escalation": True,
                    "skip_agent": True,
                    "escalated_from_id": result_rec.id,
                },
            )

            report = None
            if self.engine is not None:
                try:
                    report = await self.engine.dispatch(escalated_msg)
                except Exception as exc:  # pragma: no cover
                    logger.warning(
                        f"Escalation dispatch failed for '{result_rec.id}': {exc}"
                    )
                await self.engine._emit_event(
                    "escalation.triggered",
                    {
                        "escalation": result_rec,
                        "message": escalated_msg,
                        "report": report,
                    },
                )

            triggered.append(result_rec)

        return triggered

    async def _poll_loop(self, interval_seconds: float) -> None:
        interval = max(0.2, float(interval_seconds))
        assert self._stop_event is not None
        stop_ev = self._stop_event
        while not stop_ev.is_set():
            try:
                await self.check_due_escalations()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover
                logger.warning(f"Escalation background check error: {exc}")

            try:
                await asyncio.wait_for(stop_ev.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    def start(self, check_interval: Optional[float] = None) -> Optional[asyncio.Task[None]]:
        """Start the periodic escalation check loop on the running asyncio event loop."""
        if self._task is not None and not self._task.done():
            return self._task
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover
            logger.warning("EscalationManager.start() called without a running event loop.")
            return None

        interval = (
            max(0.2, float(check_interval))
            if check_interval is not None
            else self.check_interval
        )
        self._stop_event = asyncio.Event()
        self._task = loop.create_task(
            self._poll_loop(interval),
            name="omnipush-escalation-loop",
        )
        return self._task

    async def stop(self) -> None:
        """Stop and await the background escalation loop cleanly."""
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

    async def shutdown(self) -> None:
        """Alias for `stop()` matching OmniPush manager lifecycle conventions."""
        await self.stop()


_LEADING_EMOJI_RE = re.compile(
    r"^(?:[\U0001F1E6-\U0001FAFF\U00002600-\U000027BF\U00002300-\U000023FF\U00002B00-\U00002BFF]"
    r"[\uFE0E\uFE0F\u200D\u20E3\U0001F3FB-\U0001F3FF]*\s*)+"
)

_BRAND_MARK_SVG = (
    '<svg class="brand-mark" width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
    '<rect x="1.5" y="1.5" width="21" height="21" rx="6" fill="rgba(255,255,255,0.08)" '
    'stroke="rgba(255,255,255,0.16)" stroke-width="1.2"/>'
    '<circle cx="10.2" cy="13.8" r="2.1" fill="#f4f4f6"/>'
    '<path d="M10.2 9.2A4.6 4.6 0 0 1 14.8 13.8" stroke="#f4f4f6" stroke-width="1.6" stroke-linecap="round"/>'
    '<path d="M10.2 6A7.8 7.8 0 0 1 18 13.8" stroke="rgba(244,244,246,0.48)" stroke-width="1.4" stroke-linecap="round"/>'
    '<circle cx="17" cy="7" r="1.7" fill="#10b981"/>'
    "</svg>"
)

_MOBILE_THEME_CSS = """    :root {
      color-scheme: light dark;
      --bg: #f5f5f7;
      --surface: #ffffff;
      --surface-2: #fafafa;
      --surface-3: #f0f0f3;
      --border: rgba(9, 9, 11, 0.09);
      --border-strong: rgba(9, 9, 11, 0.18);
      --text-primary: #09090b;
      --text-secondary: #52525b;
      --text-tertiary: #71717a;
      --cta-bg: #18181b;
      --cta-hover: #27272a;
      --cta-text: #fafafa;
      --code-bg: #f0f0f3;
      --code-fg: #09090b;
      --code-border: rgba(9, 9, 11, 0.07);
      --header-bg: #111114;
      --header-fg: #f4f4f6;
      --focus-ring: rgba(139, 124, 250, 0.18);
      --shadow: 0 1px 2px rgba(9, 9, 11, 0.04), 0 8px 28px rgba(9, 9, 11, 0.06);
      --ok-bg: #ecfdf5;
      --ok-fg: #047857;
      --ok-bd: #a7f3d0;
      --warn-bg: #fffbeb;
      --warn-fg: #b45309;
      --warn-bd: #fde68a;
      --err-bg: #fef2f2;
      --err-fg: #b91c1c;
      --err-bd: #fecaca;
      --muted-bg: #f4f4f5;
      --muted-fg: #52525b;
      --muted-bd: rgba(9, 9, 11, 0.1);
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #09090b;
        --surface: #111114;
        --surface-2: #16161a;
        --surface-3: #1e1e24;
        --border: rgba(255, 255, 255, 0.09);
        --border-strong: rgba(255, 255, 255, 0.18);
        --text-primary: #f4f4f6;
        --text-secondary: #a1a1aa;
        --text-tertiary: #71717a;
        --cta-bg: #f4f4f6;
        --cta-hover: #ffffff;
        --cta-text: #09090b;
        --code-bg: #1e1e24;
        --code-fg: #e4e4e7;
        --code-border: rgba(255, 255, 255, 0.08);
        --header-bg: #16161a;
        --header-fg: #f4f4f6;
        --focus-ring: rgba(139, 124, 250, 0.26);
        --shadow: 0 1px 2px rgba(0, 0, 0, 0.45), 0 12px 32px rgba(0, 0, 0, 0.5);
        --ok-bg: rgba(16, 185, 129, 0.14);
        --ok-fg: #34d399;
        --ok-bd: rgba(16, 185, 129, 0.3);
        --warn-bg: rgba(245, 158, 11, 0.14);
        --warn-fg: #fbbf24;
        --warn-bd: rgba(245, 158, 11, 0.3);
        --err-bg: rgba(239, 68, 68, 0.14);
        --err-fg: #f87171;
        --err-bd: rgba(239, 68, 68, 0.32);
        --muted-bg: rgba(255, 255, 255, 0.07);
        --muted-fg: #a1a1aa;
        --muted-bd: rgba(255, 255, 255, 0.12);
      }
    }"""


def _strip_leading_emoji(text: str) -> str:
    """Strip leading decorative emoji characters from a display heading without mutating models."""
    raw = str(text or "")
    stripped = _LEADING_EMOJI_RE.sub("", raw).strip()
    return stripped or raw


def _render_timestamp_span(
    iso_str: Optional[str], fallback: str = "-", extra_class: str = ""
) -> str:
    """Render a timestamp span with clean server-side fallback and `data-iso` for local TZ formatting."""
    cls_attr = f"ts {extra_class}".strip()
    if not iso_str or not str(iso_str).strip():
        return f"<span>{html.escape(fallback, quote=True)}</span>"
    raw = str(iso_str).strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        display = dt.strftime("%Y-%m-%d %H:%M")
        return (
            f'<span class="{cls_attr}" data-iso="{html.escape(raw, quote=True)}">'
            f"{html.escape(display, quote=True)}</span>"
        )
    except ValueError:
        return f"<span>{html.escape(raw, quote=True)}</span>"


def render_ack_html(
    record: Optional[EscalationRecord], just_acked: bool = False
) -> str:
    """
    Render a standalone, mobile-friendly offline HTML5 acknowledgement page
    for `/ack/{token}` (zero external CDN dependencies).
    """
    if record is None:
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <meta name="color-scheme" content="light dark"/>
  <title>确认链接无效 - OmniPush</title>
  <style>
{_MOBILE_THEME_CSS}
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:24px 16px;background:var(--bg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:var(--text-primary);display:flex;justify-content:center;align-items:center;min-height:85vh;-webkit-font-smoothing:antialiased;}}
    .card{{max-width:420px;width:100%;background:var(--surface);border-radius:16px;padding:32px 24px;text-align:center;box-shadow:var(--shadow);border:1px solid var(--border);}}
    .icon-ring{{width:46px;height:46px;margin:0 auto 14px;border-radius:12px;background:var(--surface-3);border:1px solid var(--border);display:flex;align-items:center;justify-content:center;color:var(--text-secondary);}}
    h1{{font-size:17px;font-weight:640;letter-spacing:-0.015em;margin:0 0 8px;color:var(--text-primary);}}
    p{{font-size:13.5px;color:var(--text-secondary);margin:0;line-height:1.6;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon-ring">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/></svg>
    </div>
    <h1>通知回执链接无效或不存在</h1>
    <p>请确认链接是否完整，或返回 OmniPush 查看该通知状态。</p>
  </div>
</body>
</html>"""

    safe_title = html.escape(record.title, quote=True)
    safe_heading_title = html.escape(_strip_leading_emoji(record.title), quote=True)
    safe_id = html.escape(record.id, quote=True)
    safe_msg_id = html.escape(record.message_id, quote=True)
    safe_token = html.escape(record.token, quote=True)
    created_ts_html = _render_timestamp_span(record.created_at)
    deadline_ts_html = _render_timestamp_span(record.ack_deadline_at)
    deadline_inline_html = _render_timestamp_span(
        record.ack_deadline_at, extra_class="ts-inline"
    )

    status_themes = {
        "pending": ("status-warn", "等待点“收到”"),
        "acked": ("status-ok", "已点“收到”"),
        "escalated": ("status-err", "超时已用备用方式催办"),
        "cancelled": ("status-muted", "已取消"),
    }
    status_cls, status_text = status_themes.get(
        record.status, status_themes["pending"]
    )

    if record.status == "pending":
        body_section = f"""
      <div class="notice notice-warn">
        <svg class="ico" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
        <div>请尽快点击下方按钮确认已收到这条重要通知，否则在 {deadline_inline_html} 之后会自动用备用方式再催你。</div>
      </div>
      <form method="post" action="/ack/{safe_token}">
        <button type="submit" class="btn btn-ack">
          <svg class="ico" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>
          <span>我已收到，不用再催</span>
        </button>
      </form>"""
    elif record.status == "acked":
        acked_ts_html = _render_timestamp_span(record.acked_at)
        extra_note = (
            "确认成功！后续不会再用备用方式重复催你。"
            if just_acked
            else "这条重要通知你已点过“收到”，不会再用备用方式再催。"
        )
        body_section = f"""
      <div class="status-box status-ok">
        <div class="status-box-title">
          <svg class="ico" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
          <span>已点“收到”</span>
        </div>
        <div class="status-box-desc">{html.escape(extra_note, quote=True)}</div>
        <div class="status-box-meta">确认时间：{acked_ts_html}</div>
      </div>"""
    elif record.status == "escalated":
        escalated_ts_html = _render_timestamp_span(record.escalated_at)
        safe_channels = html.escape(
            ", ".join(record.escalation_channels) or "-", quote=True
        )
        body_section = f"""
      <div class="status-box status-err">
        <div class="status-box-title">
          <svg class="ico" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
          <span>超时未点“收到”，已用备用方式催办</span>
        </div>
        <div class="status-box-desc">因为超过截止时间仍未确认，系统已自动通过备用方式再提醒了你一次。</div>
        <div class="status-box-meta">催办时间：{escalated_ts_html}</div>
        <div class="status-box-meta">备用方式：<code>{safe_channels}</code></div>
      </div>"""
    else:
        body_section = """
      <div class="status-box status-muted">
        <div class="status-box-title">
          <svg class="ico" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/></svg>
          <span>已取消</span>
        </div>
        <div class="status-box-desc">这条重要通知的催办任务已被取消。</div>
      </div>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <meta name="color-scheme" content="light dark"/>
  <title>{safe_title} - OmniPush 重要通知回执</title>
  <style>
{_MOBILE_THEME_CSS}
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:20px 14px 44px;background:var(--bg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:var(--text-primary);-webkit-font-smoothing:antialiased;}}
    .container{{max-width:480px;margin:0 auto;background:var(--surface);border-radius:16px;overflow:hidden;box-shadow:var(--shadow);border:1px solid var(--border);}}
    .banner{{padding:14px 20px;background:var(--header-bg);color:var(--header-fg);display:flex;justify-content:space-between;align-items:center;gap:12px;border-bottom:1px solid rgba(255,255,255,0.06);}}
    .brand{{display:inline-flex;align-items:center;gap:8px;font-size:12.5px;font-weight:580;letter-spacing:0.01em;color:rgba(244,244,246,0.78);}}
    .brand-mark{{flex-shrink:0;display:block;}}
    .status-pill{{display:inline-flex;align-items:center;gap:6px;padding:3.5px 10px;border-radius:999px;font-size:11.5px;font-weight:600;white-space:nowrap;border:1px solid transparent;}}
    .status-dot{{width:6px;height:6px;border-radius:50%;background:currentColor;flex-shrink:0;}}
    .status-pill.status-warn{{background:rgba(245,158,11,0.16);color:#fbbf24;border-color:rgba(245,158,11,0.32);}}
    .status-pill.status-ok{{background:rgba(16,185,129,0.16);color:#34d399;border-color:rgba(16,185,129,0.32);}}
    .status-pill.status-err{{background:rgba(239,68,68,0.16);color:#f87171;border-color:rgba(239,68,68,0.32);}}
    .status-pill.status-muted{{background:rgba(255,255,255,0.09);color:#a1a1aa;border-color:rgba(255,255,255,0.14);}}
    .content{{padding:22px 20px;}}
    .title{{font-size:18.5px;font-weight:650;letter-spacing:-0.018em;line-height:1.4;margin:0 0 16px;color:var(--text-primary);}}
    .meta-grid{{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;padding:12px 14px;font-size:12.5px;color:var(--text-secondary);margin-bottom:16px;display:grid;gap:8px;}}
    .meta-row{{display:flex;justify-content:space-between;align-items:center;gap:12px;word-break:break-all;}}
    .meta-label{{color:var(--text-tertiary);flex-shrink:0;}}
    .ts{{font-variant-numeric:tabular-nums;color:var(--text-primary);font-weight:500;}}
    .ts-inline{{font-family:ui-monospace,SFMono-Regular,Consolas,Menlo,monospace;font-size:12px;background:var(--code-bg);color:var(--code-fg);border:1px solid var(--code-border);padding:1px 5.5px;border-radius:5px;}}
    code{{font-family:ui-monospace,SFMono-Regular,Consolas,Menlo,monospace;font-size:12px;background:var(--code-bg);color:var(--code-fg);border:1px solid var(--code-border);padding:1.5px 5.5px;border-radius:5px;}}
    .notice{{display:flex;align-items:flex-start;gap:10px;border-radius:10px;padding:13px 14px;font-size:13px;line-height:1.65;margin-bottom:16px;}}
    .notice .ico{{flex-shrink:0;margin-top:2px;}}
    .notice-warn{{background:var(--warn-bg);border:1px solid var(--warn-bd);color:var(--warn-fg);}}
    .btn{{width:100%;display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:13px 16px;border-radius:9px;border:1px solid transparent;font-size:15px;font-weight:590;letter-spacing:-0.005em;cursor:pointer;transition:transform 0.08s ease,background-color 0.15s ease,box-shadow 0.15s ease;}}
    .btn:active{{transform:scale(0.992);}}
    .btn:focus-visible{{outline:none;box-shadow:0 0 0 3px var(--focus-ring);}}
    .btn-ack{{background:#059669;color:#ffffff;}}
    .btn-ack:hover{{background:#047857;}}
    .status-box{{border:1px solid var(--border);border-radius:11px;padding:16px;}}
    .status-box.status-ok{{background:var(--ok-bg);border-color:var(--ok-bd);}}
    .status-box.status-ok .status-box-title{{color:var(--ok-fg);}}
    .status-box.status-err{{background:var(--err-bg);border-color:var(--err-bd);}}
    .status-box.status-err .status-box-title{{color:var(--err-fg);}}
    .status-box.status-muted{{background:var(--muted-bg);border-color:var(--muted-bd);}}
    .status-box.status-muted .status-box-title{{color:var(--muted-fg);}}
    .status-box-title{{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:640;margin-bottom:8px;}}
    .status-box-title .ico{{flex-shrink:0;}}
    .status-box-desc{{font-size:13px;line-height:1.65;color:var(--text-secondary);margin-bottom:10px;}}
    .status-box-meta{{font-size:12.5px;margin-top:5px;color:var(--text-secondary);word-break:break-all;}}
    .footer{{padding:12px 20px;background:var(--surface-2);border-top:1px solid var(--border);font-size:11.5px;color:var(--text-tertiary);text-align:center;}}
  </style>
</head>
<body>
  <div class="container">
    <div class="banner">
      <div class="brand">{_BRAND_MARK_SVG}<span>OmniPush &middot; 重要通知回执</span></div>
      <div class="status-pill {status_cls}"><span class="status-dot"></span>{status_text}</div>
    </div>
    <div class="content">
      <h1 class="title">{safe_heading_title}</h1>
      <div class="meta-grid">
        <div class="meta-row"><span class="meta-label">回执编号</span><code>{safe_id}</code></div>
        <div class="meta-row"><span class="meta-label">通知编号</span><code>{safe_msg_id}</code></div>
        <div class="meta-row"><span class="meta-label">发出时间</span>{created_ts_html}</div>
        <div class="meta-row"><span class="meta-label">催办截止</span>{deadline_ts_html}</div>
      </div>
      {body_section}
    </div>
    <div class="footer">OmniPush 重要通知回执</div>
  </div>
  <script>
    (function formatLocalTimestamps() {{
      document.querySelectorAll('[data-iso]').forEach(function (el) {{
        var iso = el.getAttribute('data-iso');
        if (!iso) return;
        var d = new Date(iso);
        if (!isNaN(d.getTime())) {{
          el.textContent = d.toLocaleString('zh-CN', {{
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
            hour12: false
          }});
        }}
      }});
    }})();
  </script>
</body>
</html>"""


__all__ = [
    "EXEMPT_ESCALATION_SOURCES",
    "EscalationManager",
    "render_ack_html",
]
