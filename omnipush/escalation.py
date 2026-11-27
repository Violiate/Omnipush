from __future__ import annotations

import asyncio
import html
import inspect
import logging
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


def render_ack_html(
    record: Optional[EscalationRecord], just_acked: bool = False
) -> str:
    """
    Render a standalone, mobile-friendly offline HTML5 acknowledgement page
    for `/ack/{token}` (zero external CDN dependencies).
    """
    if record is None:
        return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>确认链接无效 - OmniPush</title>
  <style>
    *{box-sizing:border-box;}
    body{margin:0;padding:24px 16px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;display:flex;justify-content:center;align-items:center;min-height:85vh;}
    .card{max-width:420px;width:100%;background:#fff;border-radius:14px;padding:32px 24px;text-align:center;box-shadow:0 2px 10px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}
    .icon-ring{width:44px;height:44px;margin:0 auto 14px;border-radius:10px;background:#f4f4f5;border:1px solid rgba(9,9,11,0.08);display:flex;align-items:center;justify-content:center;font-size:20px;}
    h1{font-size:17px;font-weight:620;margin:0 0 8px;}
    p{font-size:13.5px;color:#71717a;margin:0;line-height:1.6;}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon-ring">!</div>
    <h1>通知回执链接无效或不存在</h1>
    <p>请确认链接是否完整，或返回 OmniPush 查看该通知状态。</p>
  </div>
</body>
</html>"""

    safe_title = html.escape(record.title, quote=True)
    safe_id = html.escape(record.id, quote=True)
    safe_msg_id = html.escape(record.message_id, quote=True)
    safe_token = html.escape(record.token, quote=True)
    safe_deadline = html.escape(record.ack_deadline_at or "-", quote=True)
    safe_created = html.escape(record.created_at or "-", quote=True)

    status_themes = {
        "pending": ("#b45309", "#fef3c7", "等待点“收到”"),
        "acked": ("#047857", "#ecfdf5", "已点“收到”"),
        "escalated": ("#b91c1c", "#fef2f2", "超时已用备用方式催办"),
        "cancelled": ("#52525b", "#f4f4f5", "已取消"),
    }
    fg_color, bg_color, status_text = status_themes.get(
        record.status, status_themes["pending"]
    )

    if record.status == "pending":
        body_section = f"""
      <div class="notice notice-warn">
        请尽快点击下方按钮确认已收到这条重要通知，否则在 <code>{safe_deadline}</code> 之后会自动用备用方式再催你。
      </div>
      <form method="post" action="/ack/{safe_token}">
        <button type="submit" class="btn btn-ack">我已收到，不用再催</button>
      </form>"""
    elif record.status == "acked":
        safe_acked_at = html.escape(record.acked_at or "-", quote=True)
        extra_note = (
            "确认成功！后续不会再用备用方式重复催你。"
            if just_acked
            else "这条重要通知你已点过“收到”，不会再用备用方式再催。"
        )
        body_section = f"""
      <div class="status-box" style="background:#ecfdf5;border-color:#a7f3d0;color:#065f46;">
        <div class="status-box-title">✓ 已点“收到”</div>
        <div class="status-box-desc">{html.escape(extra_note, quote=True)}</div>
        <div class="status-box-meta">确认时间：<code>{safe_acked_at}</code></div>
      </div>"""
    elif record.status == "escalated":
        safe_escalated_at = html.escape(record.escalated_at or "-", quote=True)
        safe_channels = html.escape(
            ", ".join(record.escalation_channels) or "-", quote=True
        )
        body_section = f"""
      <div class="status-box" style="background:#fef2f2;border-color:#fecaca;color:#991b1b;">
        <div class="status-box-title">! 超时未点“收到”，已用备用方式催办</div>
        <div class="status-box-desc">因为超过截止时间仍未确认，系统已自动通过备用方式再提醒了你一次。</div>
        <div class="status-box-meta">催办时间：<code>{safe_escalated_at}</code></div>
        <div class="status-box-meta">备用方式：<code>{safe_channels}</code></div>
      </div>"""
    else:
        body_section = """
      <div class="status-box" style="background:#f4f4f5;border-color:#e4e4e7;color:#3f3f46;">
        <div class="status-box-title">已取消</div>
        <div class="status-box-desc">这条重要通知的催办任务已被取消。</div>
      </div>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>{safe_title} - OmniPush 重要通知回执</title>
  <style>
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:20px 14px 40px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;-webkit-font-smoothing:antialiased;}}
    .container{{max-width:460px;margin:0 auto;background:#ffffff;border-radius:14px;overflow:hidden;box-shadow:0 2px 12px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}}
    .banner{{padding:15px 20px;background:#09090b;color:#f4f4f6;display:flex;justify-content:space-between;align-items:center;gap:12px;}}
    .brand{{font-size:12px;font-weight:600;letter-spacing:0.04em;color:#a1a1aa;}}
    .status-pill{{padding:3px 10px;border-radius:6px;font-size:11.5px;font-weight:600;background:{bg_color};color:{fg_color};white-space:nowrap;}}
    .content{{padding:22px 20px;}}
    .title{{font-size:18px;font-weight:640;line-height:1.4;margin:0 0 16px;color:#09090b;}}
    .meta-grid{{background:#fafafa;border:1px solid rgba(9,9,11,0.07);border-radius:9px;padding:12px 14px;font-size:12.5px;color:#52525b;margin-bottom:16px;display:grid;gap:7px;}}
    .meta-row{{display:flex;justify-content:space-between;gap:10px;word-break:break-all;}}
    .meta-label{{color:#71717a;flex-shrink:0;}}
    code{{font-family:Consolas,Menlo,monospace;font-size:12px;background:#f0f0f3;padding:1px 5px;border-radius:4px;color:#09090b;}}
    .notice{{border-radius:9px;padding:12px 14px;font-size:13px;line-height:1.6;margin-bottom:16px;}}
    .notice-warn{{background:#fffbeb;border:1px solid #fde68a;color:#92400e;}}
    .btn{{width:100%;padding:13px 16px;border-radius:9px;border:none;font-size:15px;font-weight:600;cursor:pointer;transition:opacity 0.14s,background 0.14s;}}
    .btn-ack{{background:#059669;color:#ffffff;}}
    .btn-ack:hover{{background:#047857;}}
    .status-box{{border:1px solid transparent;border-radius:10px;padding:16px;}}
    .status-box-title{{font-size:15px;font-weight:640;margin-bottom:6px;}}
    .status-box-desc{{font-size:13px;line-height:1.6;margin-bottom:8px;}}
    .status-box-meta{{font-size:12px;margin-top:4px;opacity:0.9;word-break:break-all;}}
    .footer{{padding:11px 20px;background:#fafafa;border-top:1px solid rgba(9,9,11,0.06);font-size:11.5px;color:#a1a1aa;text-align:center;}}
  </style>
</head>
<body>
  <div class="container">
    <div class="banner">
      <div class="brand">OmniPush &bull; 重要通知回执</div>
      <div class="status-pill">{status_text}</div>
    </div>
    <div class="content">
      <h1 class="title">{safe_title}</h1>
      <div class="meta-grid">
        <div class="meta-row"><span class="meta-label">回执编号</span><code>{safe_id}</code></div>
        <div class="meta-row"><span class="meta-label">通知编号</span><code>{safe_msg_id}</code></div>
        <div class="meta-row"><span class="meta-label">发出时间</span><span>{safe_created}</span></div>
        <div class="meta-row"><span class="meta-label">催办截止</span><span>{safe_deadline}</span></div>
      </div>
      {body_section}
    </div>
    <div class="footer">OmniPush 重要通知回执</div>
  </div>
</body>
</html>"""


__all__ = [
    "EXEMPT_ESCALATION_SOURCES",
    "EscalationManager",
    "render_ack_html",
]
