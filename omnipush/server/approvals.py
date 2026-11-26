from __future__ import annotations

import asyncio
import html
import json
import logging
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

from pydantic import BaseModel

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.server.approvals")

from omnipush.engine import OmniPushEngine
from omnipush.formatter import render_markdown_fragment
from omnipush.models import (
    ApprovalRecord,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    utc_now_iso,
)
from omnipush.storage import OmniPushStorage

REJECT_DECISIONS: frozenset[str] = frozenset({"reject", "deny", "no", "拒绝"})


class ApprovalNotFoundError(KeyError):
    """Raised when an approval record ID or token does not exist."""


class ApprovalConflictError(RuntimeError):
    """Raised when attempting to decide an approval that is already decided or expired."""

    def __init__(self, record: ApprovalRecord) -> None:
        self.record = record
        super().__init__(
            f"Approval '{record.id}' is no longer pending (current status: {record.status})."
        )


def serialize_for_sse(value: Any) -> Any:
    """Recursively convert Pydantic models, Enums, and datetimes into JSON-safe primitives."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): serialize_for_sse(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [serialize_for_sse(item) for item in value]
    return value


class SSEEventHub:
    """
    Fan-out Server-Sent Events (SSE) broadcaster attached to `OmniPushEngine.subscribe`.
    Manages per-connection `asyncio.Queue` instances and guarantees leak-free cleanup.
    """

    def __init__(self, engine: OmniPushEngine) -> None:
        self.engine = engine
        self._queues: Set[asyncio.Queue[Optional[Dict[str, Any]]]] = set()
        self.engine.subscribe(self._on_engine_event)

    @property
    def active_connections(self) -> int:
        return len(self._queues)

    def create_queue(
        self, maxsize: int = 256
    ) -> asyncio.Queue[Optional[Dict[str, Any]]]:
        q: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue(maxsize=maxsize)
        self._queues.add(q)
        return q

    def remove_queue(self, q: asyncio.Queue[Optional[Dict[str, Any]]]) -> None:
        self._queues.discard(q)

    def _on_engine_event(self, raw_event: Dict[str, Any]) -> None:
        if not self._queues:
            return
        serialized = serialize_for_sse(raw_event)
        if isinstance(serialized, dict) and "timestamp" not in serialized:
            serialized["timestamp"] = utc_now_iso()

        for q in list(self._queues):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(serialized)
            except asyncio.QueueFull:
                pass

    def shutdown(self) -> None:
        """Signal all active SSE stream generators to exit cleanly and detach listener."""
        self.engine.unsubscribe(self._on_engine_event)
        for q in list(self._queues):
            while not q.empty():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    break
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                pass
        self._queues.clear()


class ApprovalManager:
    """
    Asynchronous Human-in-the-Loop approval coordinator.
    Handles creation, push notification dispatch, `asyncio.Event` coroutine suspension/wakeup,
    lazy expiration, replay prevention, and SSE event emission.
    """

    def __init__(self, storage: OmniPushStorage, engine: OmniPushEngine) -> None:
        self.storage = storage
        self.engine = engine
        self._waiters: Dict[str, asyncio.Event] = {}

    @staticmethod
    def _parse_utc(iso_str: Optional[str]) -> Optional[datetime]:
        if not iso_str:
            return None
        try:
            dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            return None

    def check_and_expire(self, record: ApprovalRecord) -> ApprovalRecord:
        """Lazily transition a `pending` approval to `expired` if past `expires_at`."""
        if record.status != "pending" or not record.expires_at:
            return record

        exp_dt = self._parse_utc(record.expires_at)
        if exp_dt is not None and datetime.now(timezone.utc) >= exp_dt:
            updated = self.storage.update_approval_status(
                identifier=record.id,
                status="expired",
                by_token=False,
            )
            ev = self._waiters.pop(record.id, None)
            if ev is not None:
                ev.set()
            return updated or record.model_copy(update={"status": "expired"})

        return record

    def resolve_base_url(self, fallback_base_url: str = "http://127.0.0.1:8000") -> str:
        configured = self.storage.get_setting("public_base_url", default=None)
        if isinstance(configured, str) and configured.strip():
            return configured.strip().rstrip("/")
        return fallback_base_url.strip().rstrip("/")

    def build_approval_url(
        self, token: str, fallback_base_url: str = "http://127.0.0.1:8000"
    ) -> str:
        base = self.resolve_base_url(fallback_base_url)
        return f"{base}/approve/{token}"

    def get_approval(self, approval_id: str) -> Optional[ApprovalRecord]:
        rec = self.storage.get_approval(approval_id)
        if rec is None:
            return None
        return self.check_and_expire(rec)

    def get_approval_by_token(self, token: str) -> Optional[ApprovalRecord]:
        rec = self.storage.get_approval_by_token(token)
        if rec is None:
            return None
        return self.check_and_expire(rec)

    def list_approvals(
        self, status: Optional[str] = None, limit: int = 50
    ) -> List[ApprovalRecord]:
        # Lazily expire stale pending items first so status filters are accurate
        for pending_rec in self.storage.list_approvals(status="pending", limit=500):
            self.check_and_expire(pending_rec)
        return self.storage.list_approvals(status=status, limit=limit)

    def count_pending(self) -> int:
        for pending_rec in self.storage.list_approvals(status="pending", limit=1000):
            self.check_and_expire(pending_rec)
        return len(self.storage.list_approvals(status="pending", limit=10000))

    async def create_approval(
        self,
        title: str,
        description: str = "",
        options: Optional[List[str]] = None,
        requester: str = "system",
        expires_in_seconds: int = 1800,
        channels: Optional[List[str]] = None,
        profile: Optional[str] = None,
        base_url: str = "http://127.0.0.1:8000",
        wait: bool = False,
        wait_timeout: float = 30.0,
    ) -> Tuple[ApprovalRecord, str, PushDispatchReport]:
        clean_options = [str(o).strip() for o in (options or []) if str(o).strip()]
        if not clean_options:
            clean_options = ["approve", "reject"]

        now_dt = datetime.now(timezone.utc)
        expires_at = (
            (now_dt + timedelta(seconds=max(1, int(expires_in_seconds)))).isoformat()
            if expires_in_seconds > 0
            else None
        )

        record = ApprovalRecord(
            title=title,
            description=description,
            options=clean_options,
            requester=requester or "system",
            created_at=now_dt.isoformat(),
            expires_at=expires_at,
        )

        wait_event = asyncio.Event()
        self._waiters[record.id] = wait_event
        self.storage.create_approval(record)

        approval_url = self.build_approval_url(record.token, fallback_base_url=base_url)

        await self.engine._emit_event(
            "approval.created",
            {
                "approval": record,
                "approval_url": approval_url,
            },
        )

        md_lines = [
            f"- **发起方**: `{record.requester}`",
            f"- **可选操作**: {', '.join(f'`{opt}`' for opt in record.options)}",
        ]
        if record.expires_at:
            md_lines.append(f"- **过期时间**: `{record.expires_at}`")
        if record.description:
            md_lines.extend(["", record.description])
        md_lines.extend(
            [
                "",
                f"👉 **[点击前往批复]({approval_url})**",
            ]
        )

        push_msg = PushMessage(
            title=f"【待审批】{record.title}",
            content="\n".join(md_lines),
            format=MessageFormat.MARKDOWN,
            level=MessageLevel.WARNING,
            url=approval_url,
            tags=["approval", record.requester],
            channels=channels,
            profile=profile,
            source="approval",
            extra={
                "approval_id": record.id,
                "bypass_dedup": True,
            },
        )
        push_report = await self.engine.dispatch(push_msg)

        if not wait:
            return record, approval_url, push_report

        effective_timeout = max(0.01, float(wait_timeout))
        try:
            await asyncio.wait_for(wait_event.wait(), timeout=effective_timeout)
        except asyncio.TimeoutError:
            pass

        latest = self.get_approval(record.id) or record
        if latest.status != "pending":
            self._waiters.pop(record.id, None)
        return latest, approval_url, push_report

    async def decide(
        self,
        identifier: str,
        decision: str,
        comment: Optional[str] = None,
        by_token: bool = False,
    ) -> ApprovalRecord:
        record = (
            self.get_approval_by_token(identifier)
            if by_token
            else self.get_approval(identifier)
        )
        if record is None:
            raise ApprovalNotFoundError(f"Approval '{identifier}' not found.")

        if record.status != "pending":
            raise ApprovalConflictError(record)

        decision_clean = str(decision or "").strip()
        if not decision_clean:
            raise ValueError("Decision must be a non-empty string.")

        comment_clean = (
            str(comment).strip()
            if comment is not None and str(comment).strip()
            else None
        )

        new_status = (
            "rejected"
            if decision_clean.lower() in REJECT_DECISIONS
            else "approved"
        )

        updated = self.storage.update_approval_status(
            identifier=identifier,
            status=new_status,
            decision=decision_clean,
            comment=comment_clean,
            by_token=by_token,
        )
        if updated is None:  # pragma: no cover
            raise ApprovalNotFoundError(f"Approval '{identifier}' not found.")

        ev = self._waiters.pop(updated.id, None)
        if ev is not None:
            ev.set()

        await self.engine._emit_event(
            "approval.decided",
            {
                "approval": updated,
            },
        )
        return updated

    def shutdown(self) -> None:
        for ev in list(self._waiters.values()):
            ev.set()
        self._waiters.clear()


def render_approval_not_found_html() -> str:
    """Render a clean mobile-friendly 404 page when an invalid approval token is visited."""
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>审批单不存在 - OmniPush</title>
  <style>
    body{margin:0;padding:24px 16px;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#0f172a;display:flex;justify-content:center;align-items:center;min-height:85vh;}
    .card{max-width:440px;width:100%;background:#fff;border-radius:16px;padding:32px 24px;text-align:center;box-shadow:0 10px 25px rgba(15,23,42,0.06);border:1px solid #e2e8f0;}
    .icon{font-size:42px;margin-bottom:12px;}
    h1{font-size:18px;margin:0 0 8px;}
    p{font-size:14px;color:#64748b;margin:0;line-height:1.6;}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">🔍</div>
    <h1>审批链接无效或不存在</h1>
    <p>请确认审批链接是否完整，或联系系统管理员核实。</p>
  </div>
</body>
</html>"""


def _format_option_button(opt: str) -> Tuple[str, str]:
    """Return `(css_class, button_label)` for a dynamic approval option."""
    lower = opt.strip().lower()
    escaped = html.escape(opt, quote=True)
    if lower in ("approve", "yes", "ok", "批准", "同意", "通过"):
        label = f"✅ 批准 ({escaped})" if lower == "approve" else f"✅ {escaped}"
        return "btn btn-approve", label
    if lower in REJECT_DECISIONS or lower in ("驳回", "取消"):
        label = f"❌ 拒绝 ({escaped})" if lower == "reject" else f"❌ {escaped}"
        return "btn btn-reject", label
    return "btn btn-custom", f"👉 {escaped}"


def render_approval_html(record: ApprovalRecord) -> str:
    """
    Render a responsive, Mobile-First standalone HTML5 approval card page
    with inline CSS + JS, XSS-safe Markdown description, remark input,
    dynamic action buttons, and read-only badge protection once decided/expired.
    """
    safe_title = html.escape(record.title, quote=True)
    safe_requester = html.escape(record.requester, quote=True)
    safe_created = html.escape(record.created_at, quote=True)
    safe_expires = html.escape(record.expires_at or "长期有效", quote=True)
    safe_id = html.escape(record.id, quote=True)
    desc_html = (
        render_markdown_fragment(record.description)
        if record.description
        else '<p style="color:#94a3b8;margin:0;">暂无补充说明</p>'
    )

    status_themes = {
        "pending": ("#d97706", "#fffbeb", "⏳ 待人工批复"),
        "approved": ("#16a34a", "#f0fdf4", "✅ 已批准通过"),
        "rejected": ("#dc2626", "#fef2f2", "❌ 已拒绝驳回"),
        "expired": ("#64748b", "#f1f5f9", "⌛ 已超时过期"),
    }
    fg_color, bg_color, status_text = status_themes.get(
        record.status, status_themes["pending"]
    )

    if record.status == "pending":
        buttons_html_parts: List[str] = []
        for opt in record.options:
            btn_cls, btn_label = _format_option_button(opt)
            opt_attr = html.escape(opt, quote=True)
            buttons_html_parts.append(
                f'<button type="button" class="{btn_cls}" data-decision="{opt_attr}" '
                f'onclick="submitDecision(this.getAttribute(\'data-decision\'))">{btn_label}</button>'
            )
        buttons_html = "\n          ".join(buttons_html_parts)

        action_section = f"""
      <form id="approval-form" method="post" action="/approve/{html.escape(record.token, quote=True)}/decide" onsubmit="return handleFormSubmit(event)">
        <div class="field-group">
          <label for="comment-input">审批备注 (选填)</label>
          <textarea id="comment-input" name="comment" rows="3" placeholder="可输入批复意见、回滚要求或操作指示..."></textarea>
        </div>
        <div id="error-banner" class="error-banner" style="display:none;"></div>
        <div class="btn-group" id="action-buttons">
          {buttons_html}
        </div>
      </form>"""
    else:
        safe_decision = html.escape(record.decision or record.status, quote=True)
        safe_decided_at = html.escape(record.decided_at or "-", quote=True)
        comment_block = ""
        if record.comment:
            comment_block = (
                f'<div class="result-row"><span>批复备注：</span>'
                f'<strong>{html.escape(record.comment, quote=True)}</strong></div>'
            )
        action_section = f"""
      <div class="readonly-result" style="background:{bg_color};border-color:{fg_color}40;">
        <div class="readonly-badge" style="color:{fg_color};">{status_text}</div>
        <div class="result-row"><span>最终决策：</span><code>{safe_decision}</code></div>
        {comment_block}
        <div class="result-row"><span>处理时间：</span><span>{safe_decided_at}</span></div>
        <div class="readonly-hint">该审批单已闭环锁定，无需重复提交。</div>
      </div>"""

    token_js_literal = json.dumps(record.token)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>{safe_title} - OmniPush 远程审批</title>
  <style>
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:16px 12px 36px;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#0f172a;-webkit-font-smoothing:antialiased;}}
    .container{{max-width:520px;margin:0 auto;background:#ffffff;border-radius:18px;overflow:hidden;box-shadow:0 10px 30px rgba(15,23,42,0.07);border:1px solid #e2e8f0;}}
    .banner{{padding:18px 20px;background:linear-gradient(135deg,#0f172a,#1e293b);color:#ffffff;display:flex;justify-content:space-between;align-items:center;gap:12px;}}
    .brand{{font-size:12px;font-weight:700;letter-spacing:0.08em;color:#94a3b8;text-transform:uppercase;}}
    .status-pill{{padding:5px 12px;border-radius:999px;font-size:12px;font-weight:700;background:{bg_color};color:{fg_color};white-space:nowrap;}}
    .content{{padding:20px;}}
    .title{{font-size:20px;font-weight:700;line-height:1.4;margin:0 0 14px;color:#0f172a;}}
    .meta-grid{{background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;padding:12px 14px;font-size:13px;color:#475569;margin-bottom:16px;display:grid;gap:6px;}}
    .meta-row{{display:flex;justify-content:space-between;gap:8px;word-break:break-all;}}
    .meta-label{{color:#64748b;flex-shrink:0;}}
    .desc-box{{border:1px solid #e2e8f0;border-radius:12px;padding:14px 16px;background:#ffffff;margin-bottom:20px;font-size:14px;overflow-x:auto;}}
    .field-group{{margin-bottom:16px;}}
    .field-group label{{display:block;font-size:13px;font-weight:600;color:#334155;margin-bottom:6px;}}
    textarea{{width:100%;border:1px solid #cbd5e1;border-radius:10px;padding:10px 12px;font-size:14px;font-family:inherit;resize:vertical;outline:none;transition:border-color 0.15s;}}
    textarea:focus{{border-color:#2563eb;box-shadow:0 0 0 3px rgba(37,99,235,0.12);}}
    .btn-group{{display:flex;flex-direction:column;gap:10px;}}
    .btn{{width:100%;padding:13px 16px;border-radius:11px;border:none;font-size:15px;font-weight:700;cursor:pointer;transition:opacity 0.15s,transform 0.05s;}}
    .btn:active{{transform:scale(0.99);}}
    .btn:disabled{{opacity:0.55;cursor:not-allowed;}}
    .btn-approve{{background:#16a34a;color:#ffffff;}}
    .btn-reject{{background:#dc2626;color:#ffffff;}}
    .btn-custom{{background:#2563eb;color:#ffffff;}}
    .error-banner{{background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:10px;padding:10px 12px;font-size:13px;margin-bottom:12px;}}
    .readonly-result{{border:1px solid #cbd5e1;border-radius:12px;padding:16px;}}
    .readonly-badge{{font-size:16px;font-weight:700;margin-bottom:10px;}}
    .result-row{{font-size:13px;color:#334155;margin:6px 0;line-height:1.5;word-break:break-word;}}
    .readonly-hint{{margin-top:10px;font-size:12px;color:#64748b;}}
    .footer{{padding:12px 20px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#94a3b8;text-align:center;}}
  </style>
</head>
<body>
  <div class="container">
    <div class="banner">
      <div class="brand">OmniPush &bull; Human Approval</div>
      <div class="status-pill" id="status-pill">{status_text}</div>
    </div>
    <div class="content">
      <h1 class="title">{safe_title}</h1>
      <div class="meta-grid">
        <div class="meta-row"><span class="meta-label">审批单号</span><code>{safe_id}</code></div>
        <div class="meta-row"><span class="meta-label">发起服务</span><strong>{safe_requester}</strong></div>
        <div class="meta-row"><span class="meta-label">发起时间</span><span>{safe_created}</span></div>
        <div class="meta-row"><span class="meta-label">有效期限</span><span>{safe_expires}</span></div>
      </div>
      <div class="desc-box">{desc_html}</div>
      <div id="decision-area">{action_section}
      </div>
    </div>
    <div class="footer">OmniPush 通用推送与智能人工审批网关</div>
  </div>
  <script>
    const APPROVAL_TOKEN = {token_js_literal};
    function handleFormSubmit(ev) {{
      ev.preventDefault();
      return false;
    }}
    async function submitDecision(decision) {{
      const buttons = document.querySelectorAll('#action-buttons button');
      const errBox = document.getElementById('error-banner');
      const commentEl = document.getElementById('comment-input');
      const comment = commentEl ? commentEl.value.trim() : '';
      errBox.style.display = 'none';
      buttons.forEach(b => b.disabled = true);
      try {{
        const resp = await fetch('/approve/' + encodeURIComponent(APPROVAL_TOKEN) + '/decide', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ decision: decision, comment: comment }})
        }});
        if (resp.ok) {{
          window.location.reload();
          return;
        }}
        const errData = await resp.json().catch(() => ({{}}));
        errBox.textContent = errData.detail || ('提交失败 (HTTP ' + resp.status + ')');
        errBox.style.display = 'block';
        if (resp.status === 409) {{
          setTimeout(() => window.location.reload(), 900);
          return;
        }}
        buttons.forEach(b => b.disabled = false);
      }} catch (e) {{
        errBox.textContent = '网络请求异常，请稍后重试。';
        errBox.style.display = 'block';
        buttons.forEach(b => b.disabled = false);
      }}
    }}
  </script>
</body>
</html>"""
