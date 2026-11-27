from __future__ import annotations

import asyncio
import html
import json
import logging
import urllib.parse
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from pydantic import BaseModel

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.server.approvals")

from omnipush.engine import OmniPushEngine
from omnipush.formatter import render_markdown_fragment
from omnipush.models import (
    ApprovalInputField,
    ApprovalRecord,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    utc_now_iso,
)
from omnipush.net_utils import resolve_external_base_url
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
        ext = resolve_external_base_url(self.storage, fallback_base_url)
        if ext:
            return ext
        return str(fallback_base_url or "").strip().rstrip("/")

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
        input_fields: Optional[List[Union[ApprovalInputField, Dict[str, Any]]]] = None,
        attachment_tokens: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Tuple[ApprovalRecord, str, PushDispatchReport]:
        clean_options = [str(o).strip() for o in (options or []) if str(o).strip()]
        if not clean_options:
            clean_options = ["approve", "reject"]

        normalized_fields: List[ApprovalInputField] = []
        for raw_field in input_fields or []:
            if isinstance(raw_field, ApprovalInputField):
                normalized_fields.append(raw_field)
            elif isinstance(raw_field, dict):
                normalized_fields.append(ApprovalInputField.model_validate(raw_field))

        clean_attachment_tokens = [
            str(tok).strip()
            for tok in (attachment_tokens or [])
            if str(tok).strip()
        ]
        clean_metadata = dict(metadata) if isinstance(metadata, dict) else {}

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
            input_fields=normalized_fields,
            attachment_tokens=clean_attachment_tokens,
            metadata=clean_metadata,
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
        if record.input_fields:
            field_hints = [
                f"`{f.label}` ({f.key}{'*' if f.required else ''})"
                for f in record.input_fields
            ]
            md_lines.append(f"- **需填写字段**: {', '.join(field_hints)}")
        if record.attachment_tokens:
            md_lines.append(
                f"- **附带图片**: {len(record.attachment_tokens)} 张（点击审批页查看高清大图）"
            )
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
        input_values: Optional[Dict[str, Any]] = None,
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

        cleaned_inputs: Optional[Dict[str, Any]] = (
            dict(input_values) if isinstance(input_values, dict) else None
        )
        if new_status != "rejected" and record.input_fields:
            supplied = cleaned_inputs or {}
            for field in record.input_fields:
                if field.required:
                    raw_val = supplied.get(field.key)
                    if raw_val is None or str(raw_val).strip() == "":
                        raise ValueError(f"Missing required input field: {field.key}")

        updated = self.storage.update_approval_status(
            identifier=identifier,
            status=new_status,
            decision=decision_clean,
            comment=comment_clean,
            by_token=by_token,
            input_values=cleaned_inputs,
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
      body{margin:0;padding:24px 16px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;display:flex;justify-content:center;align-items:center;min-height:85vh;-webkit-font-smoothing:antialiased;}
      .card{max-width:420px;width:100%;background:#fff;border-radius:14px;padding:32px 24px;text-align:center;box-shadow:0 2px 10px rgba(9,9,11,0.04);border:1px solid rgba(9,9,11,0.08);}
      .icon-ring{width:44px;height:44px;margin:0 auto 14px;border-radius:10px;background:#f4f4f5;border:1px solid rgba(9,9,11,0.08);display:flex;align-items:center;justify-content:center;color:#52525b;}
      h1{font-size:16px;font-weight:620;margin:0 0 8px;}
      p{font-size:13.5px;color:#71717a;margin:0;line-height:1.6;}
    </style>
</head>
<body>
  <div class="card">
    <div class="icon-ring">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/></svg>
    </div>
    <h1>审批链接无效或不存在</h1>
    <p>请确认链接是否完整，或返回控制台核实审批状态。</p>
  </div>
</body>
</html>"""


def _format_option_button(opt: str) -> Tuple[str, str]:
    """Return `(css_class, button_label)` for a dynamic approval option."""
    lower = opt.strip().lower()
    escaped = html.escape(opt, quote=True)
    if lower in ("approve", "yes", "ok", "批准", "同意", "通过"):
        label = f"批准执行 ({escaped})" if lower == "approve" else escaped
        return "btn btn-approve", label
    if lower in ("submit", "提交", "确认提交"):
        label = f"提交确认 ({escaped})" if lower == "submit" else escaped
        return "btn btn-approve", label
    if lower in REJECT_DECISIONS or lower in ("驳回", "取消"):
        label = f"拒绝 ({escaped})" if lower == "reject" else escaped
        return "btn btn-reject", label
    return "btn btn-custom", escaped


def _render_media_gallery_html(attachment_tokens: List[str]) -> str:
    """Render centered responsive image gallery for attached media tokens."""
    if not attachment_tokens:
        return ""
    items: List[str] = []
    for raw_tok in attachment_tokens:
        tok_clean = str(raw_tok or "").strip()
        if not tok_clean:
            continue
        encoded_tok = urllib.parse.quote(tok_clean, safe="-_.")
        safe_url = html.escape(f"/media/{encoded_tok}", quote=True)
        items.append(
            f'<a class="media-item" href="{safe_url}" target="_blank" rel="noopener">'
            f'<img src="{safe_url}" alt="审批附件图片" loading="eager"/>'
            f"</a>"
        )
    if not items:
        return ""
    return (
        '<div class="media-gallery" id="media-gallery">\n        '
        + "\n        ".join(items)
        + "\n      </div>"
    )


def _render_input_fields_html(input_fields: List[ApprovalInputField]) -> str:
    """Render mobile-friendly large-font form inputs for pending human-input approvals."""
    if not input_fields:
        return ""
    parts: List[str] = ['<div class="dynamic-inputs-box" id="dynamic-inputs">']
    for idx, field in enumerate(input_fields):
        safe_key = html.escape(field.key, quote=True)
        safe_label = html.escape(field.label, quote=True)
        safe_placeholder = html.escape(
            field.placeholder or f"请输入{field.label}", quote=True
        )
        input_id = f"dyn-input-{idx}"
        req_badge = (
            '<span class="req-star">*</span>'
            if field.required
            else '<span class="opt-tag">（选填）</span>'
        )
        req_attr = " required" if field.required else ""

        if field.field_type == "select":
            opt_tags = ['<option value="">-- 请选择 --</option>']
            for opt_val in field.options:
                safe_opt = html.escape(str(opt_val), quote=True)
                opt_tags.append(f'<option value="{safe_opt}">{safe_opt}</option>')
            control_html = (
                f'<select id="{input_id}" class="dynamic-input" '
                f'data-input-key="{safe_key}"{req_attr}>'
                + "".join(opt_tags)
                + "</select>"
            )
        else:
            html_type = (
                field.field_type
                if field.field_type in ("text", "password", "number")
                else "text"
            )
            inputmode = ' inputmode="decimal"' if html_type == "number" else ""
            control_html = (
                f'<input type="{html_type}" id="{input_id}" class="dynamic-input" '
                f'data-input-key="{safe_key}" placeholder="{safe_placeholder}" '
                f'autocomplete="off"{inputmode}{req_attr}/>'
            )

        parts.append(
            f'  <div class="field-group dynamic-field">\n'
            f'    <label for="{input_id}">{safe_label}{req_badge}</label>\n'
            f"    {control_html}\n"
            f"  </div>"
        )
    parts.append("</div>")
    return "\n        ".join(parts)


def _render_submitted_inputs_html(record: ApprovalRecord) -> str:
    """Render submitted `input_values` on read-only decided pages, masking password fields."""
    if not record.input_values:
        return ""
    field_map = {f.key: f for f in record.input_fields}
    rows: List[str] = []
    for k, v in record.input_values.items():
        spec = field_map.get(k)
        label = html.escape(spec.label if spec else str(k), quote=True)
        is_secret = spec is not None and spec.field_type == "password"
        if is_secret:
            display_val = "********" if v not in (None, "") else "-"
        else:
            display_val = html.escape(
                "-" if v is None or str(v) == "" else str(v), quote=True
            )
        rows.append(
            f'<div class="result-row"><span>{label}：</span><code>{display_val}</code></div>'
        )
    return "\n        ".join(rows)


def render_approval_html(record: ApprovalRecord) -> str:
    """
    Render a responsive, Mobile-First standalone HTML5 approval card page
    with inline CSS + JS, optional high-res image gallery, dynamic form inputs,
    XSS-safe Markdown description, remark input, dynamic action buttons,
    and read-only badge protection once decided/expired.
    """
    safe_title = html.escape(record.title, quote=True)
    safe_requester = html.escape(record.requester, quote=True)
    safe_created = html.escape(record.created_at, quote=True)
    safe_expires = html.escape(record.expires_at or "长期有效", quote=True)
    safe_id = html.escape(record.id, quote=True)
    media_gallery_html = _render_media_gallery_html(record.attachment_tokens)
    desc_html = (
        render_markdown_fragment(record.description)
        if record.description
        else '<p style="color:#71717a;margin:0;">暂无补充说明</p>'
    )

    status_themes = {
        "pending": ("#b45309", "#fef3c7", "待人工批复"),
        "approved": ("#047857", "#ecfdf5", "已批准通过"),
        "rejected": ("#b91c1c", "#fef2f2", "已拒绝驳回"),
        "expired": ("#52525b", "#f4f4f5", "已超时过期"),
    }
    fg_color, bg_color, status_text = status_themes.get(
        record.status, status_themes["pending"]
    )

    if record.status == "pending":
        dynamic_inputs_html = _render_input_fields_html(record.input_fields)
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
        {dynamic_inputs_html}
        <div class="field-group">
          <label for="comment-input">补充备注（选填）</label>
          <textarea id="comment-input" name="comment" rows="3" placeholder="可输入批复意见、备份要求或附加指令..."></textarea>
        </div>
        <div id="error-banner" class="error-banner" style="display:none;"></div>
        <div class="btn-group" id="action-buttons">
          {buttons_html}
        </div>
      </form>"""
    else:
        safe_decision = html.escape(record.decision or record.status, quote=True)
        safe_decided_at = html.escape(record.decided_at or "-", quote=True)
        submitted_inputs_block = _render_submitted_inputs_html(record)
        comment_block = ""
        if record.comment:
            comment_block = (
                f'<div class="result-row"><span>批复备注：</span>'
                f'<strong>{html.escape(record.comment, quote=True)}</strong></div>'
            )
        action_section = f"""
      <div class="readonly-result" style="background:{bg_color};border-color:{fg_color}30;">
        <div class="readonly-badge" style="color:{fg_color};">{status_text}</div>
        <div class="result-row"><span>最终决策：</span><code>{safe_decision}</code></div>
        {submitted_inputs_block}
        {comment_block}
        <div class="result-row"><span>处理时间：</span><span>{safe_decided_at}</span></div>
        <div class="readonly-hint">该审批单已锁定生效，不可重复提交。</div>
      </div>"""

    token_js_literal = json.dumps(record.token)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>{safe_title} - OmniPush 手机确认</title>
  <style>
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:20px 14px 40px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;-webkit-font-smoothing:antialiased;}}
    .container{{max-width:480px;margin:0 auto;background:#ffffff;border-radius:14px;overflow:hidden;box-shadow:0 2px 12px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}}
    .banner{{padding:15px 20px;background:#09090b;color:#f4f4f6;display:flex;justify-content:space-between;align-items:center;gap:12px;}}
    .brand{{font-size:12px;font-weight:600;letter-spacing:0.04em;color:#a1a1aa;}}
    .status-pill{{padding:3px 10px;border-radius:6px;font-size:11.5px;font-weight:600;background:{bg_color};color:{fg_color};white-space:nowrap;}}
    .content{{padding:22px 20px;}}
    .title{{font-size:18px;font-weight:640;letter-spacing:-0.015em;line-height:1.4;margin:0 0 16px;color:#09090b;}}
    .meta-grid{{background:#fafafa;border:1px solid rgba(9,9,11,0.07);border-radius:9px;padding:12px 14px;font-size:12.5px;color:#52525b;margin-bottom:16px;display:grid;gap:7px;}}
    .meta-row{{display:flex;justify-content:space-between;gap:10px;word-break:break-all;}}
    .meta-label{{color:#71717a;flex-shrink:0;}}
    code{{font-family:Consolas,Menlo,monospace;font-size:12px;background:#f0f0f3;padding:1px 5px;border-radius:4px;color:#09090b;}}
    .media-gallery{{display:flex;flex-direction:column;align-items:center;gap:10px;margin-bottom:16px;padding:10px;background:#fafafa;border:1px solid rgba(9,9,11,0.08);border-radius:10px;}}
    .media-item{{display:block;width:100%;text-align:center;}}
    .media-item img{{max-width:100%;max-height:360px;height:auto;border-radius:8px;border:1px solid rgba(9,9,11,0.08);object-fit:contain;background:#fff;display:inline-block;}}
    .desc-box{{border:1px solid rgba(9,9,11,0.08);border-radius:9px;padding:14px 16px;background:#ffffff;margin-bottom:18px;font-size:13.5px;line-height:1.6;overflow-x:auto;}}
    .dynamic-inputs-box{{background:#fafafa;border:1px solid rgba(9,9,11,0.08);border-radius:10px;padding:14px 14px 2px;margin-bottom:16px;}}
    .field-group{{margin-bottom:16px;}}
    .field-group label{{display:block;font-size:13px;font-weight:600;color:#27272a;margin-bottom:6px;}}
    .req-star{{color:#dc2626;margin-left:3px;}}
    .opt-tag{{color:#71717a;font-weight:400;font-size:12px;margin-left:4px;}}
    .dynamic-input{{width:100%;border:1.5px solid rgba(9,9,11,0.18);border-radius:9px;padding:12px 13px;font-size:16px;font-family:inherit;background:#ffffff;color:#09090b;outline:none;transition:border-color 0.14s,box-shadow 0.14s;}}
    .dynamic-input:focus{{border-color:#09090b;box-shadow:0 0 0 3px rgba(9,9,11,0.08);}}
    textarea{{width:100%;border:1px solid rgba(9,9,11,0.14);border-radius:8px;padding:9px 11px;font-size:14px;font-family:inherit;resize:vertical;outline:none;transition:border-color 0.14s;}}
    textarea:focus{{border-color:#09090b;}}
    .btn-group{{display:flex;flex-direction:column;gap:8px;}}
    .btn{{width:100%;padding:12px 16px;border-radius:8px;border:1px solid transparent;font-size:14.5px;font-weight:580;cursor:pointer;transition:opacity 0.14s,background 0.14s;}}
    .btn:disabled{{opacity:0.5;cursor:not-allowed;}}
    .btn-approve{{background:#09090b;color:#fafafa;}}
    .btn-approve:hover:not(:disabled){{background:#27272a;}}
    .btn-reject{{background:#ffffff;color:#dc2626;border-color:rgba(220,38,38,0.32);}}
    .btn-reject:hover:not(:disabled){{background:#fef2f2;}}
    .btn-custom{{background:#f4f4f5;color:#09090b;border-color:rgba(9,9,11,0.12);}}
    .error-banner{{background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:8px;padding:9px 12px;font-size:12.5px;margin-bottom:12px;}}
    .readonly-result{{border:1px solid rgba(9,9,11,0.1);border-radius:9px;padding:15px 16px;}}
    .readonly-badge{{font-size:15px;font-weight:620;margin-bottom:8px;}}
    .result-row{{font-size:13px;color:#3f3f46;margin:5px 0;line-height:1.5;word-break:break-word;}}
    .readonly-hint{{margin-top:8px;font-size:11.5px;color:#71717a;}}
    .footer{{padding:11px 20px;background:#fafafa;border-top:1px solid rgba(9,9,11,0.06);font-size:11.5px;color:#a1a1aa;text-align:center;}}
  </style>
</head>
<body>
  <div class="container">
    <div class="banner">
      <div class="brand">OmniPush &bull; 手机确认</div>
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
      {media_gallery_html}
      <div class="desc-box">{desc_html}</div>
      <div id="decision-area">{action_section}
      </div>
    </div>
    <div class="footer">OmniPush 手机远程确认</div>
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
      const inputValues = {{}};
      document.querySelectorAll('[data-input-key]').forEach(el => {{
        const key = el.getAttribute('data-input-key');
        if (key) {{
          inputValues[key] = typeof el.value === 'string' ? el.value.trim() : el.value;
        }}
      }});
      errBox.style.display = 'none';
      buttons.forEach(b => b.disabled = true);
      try {{
        const resp = await fetch('/approve/' + encodeURIComponent(APPROVAL_TOKEN) + '/decide', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ decision: decision, comment: comment, input_values: inputValues }})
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
