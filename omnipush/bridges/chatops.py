from __future__ import annotations

import inspect
import logging
import re
import shlex
import shutil
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.bridges.chatops")

from omnipush.engine import OmniPushEngine
from omnipush.models import ApprovalRecord
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.server.approvals import ApprovalManager

REJECT_DECISIONS: frozenset[str] = frozenset({"reject", "deny", "no", "拒绝"})

_QUICK_APPROVE_TOKENS: frozenset[str] = frozenset(
    {"1", "同意", "批准", "通过", "approve", "yes", "ok"}
)
_QUICK_REJECT_TOKENS: frozenset[str] = frozenset(
    {"2", "拒绝", "驳回", "reject", "deny", "no"}
)
_LEADING_MENTION_RE = re.compile(r"^(?:@\S+\s+|\[CQ:at,[^\]]+\]\s*)+")
_SLASH_CMD_RE = re.compile(r"^/([a-zA-Z0-9_-]+)(?:@[A-Za-z0-9_]+)?(?:\s+(.*))?$", re.DOTALL)

_CN_HELP_TOKENS: frozenset[str] = frozenset({"帮助", "菜单", "?", "？"})
_CN_PENDING_TOKENS: frozenset[str] = frozenset({"待办", "看审批"})
_CN_STATUS_TOKENS: frozenset[str] = frozenset({"状态", "电脑状态"})
_CN_RECENT_TOKENS: frozenset[str] = frozenset({"最近报错", "看报错"})
_CN_INPUT_PREFIX_RE = re.compile(r"^(?:验证码|填)[\s:：]+(.+)$", re.DOTALL)
_CN_CODE_COMPACT_RE = re.compile(r"^验证码(\d+)$")
_CN_RUNBOOK_PREFIX_RE = re.compile(r"^修复[\s:：]+(.+)$", re.DOTALL)


def _parse_kv_pairs(raw: str) -> Dict[str, str]:
    """Parse `key=val` pairs from command arguments, preserving quoted multi-word values."""
    text = raw.strip()
    if not text:
        return {}
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()

    result: Dict[str, str] = {}
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            k_clean = k.strip()
            if k_clean:
                result[k_clean] = v.strip()
    return result


class ChatOpsRouter:
    """
    Unified bidirectional ChatOps & zero-ID quick approval command router shared across
    all NAT-free interactive bridges (WeChat ClawBot, WeCom, DingTalk, Feishu, OneBot, etc.).
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: ApprovalManager,
        runbook_executor: Optional[Any] = None,
        watchdog_manager: Optional[Any] = None,
        watcher_manager: Optional[Any] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.approval_manager = approval_manager
        self.runbook_executor = runbook_executor
        self.watchdog_manager = watchdog_manager
        self.watcher_manager = watcher_manager

    def is_chatops_enabled(self) -> bool:
        raw = self.storage.get_setting("chatops_enabled", True)
        if isinstance(raw, str):
            return raw.strip().lower() not in ("false", "0", "no", "off")
        return bool(raw)

    @staticmethod
    def _pick_approve_decision(record: ApprovalRecord) -> str:
        for opt in record.options:
            if opt.strip().lower() in ("approve", "submit", "yes", "ok", "同意", "批准", "通过", "提交"):
                return opt
        for opt in record.options:
            if opt.strip().lower() not in REJECT_DECISIONS:
                return opt
        return record.options[0] if record.options else "approve"

    @staticmethod
    def _pick_reject_decision(record: ApprovalRecord) -> str:
        for opt in record.options:
            if opt.strip().lower() in REJECT_DECISIONS:
                return opt
        return "reject"

    @staticmethod
    def _format_pending_list(pending: List[ApprovalRecord]) -> str:
        if not pending:
            return "✅ 当前没有待处理审批单。"
        lines = [f"📋 当前共有 {len(pending)} 条待处理审批："]
        for idx, rec in enumerate(pending, start=1):
            opts = "/".join(rec.options)
            line = f"{idx}. [{rec.id}] {rec.title}（选项: {opts}）"
            if rec.input_fields:
                fields_desc = ", ".join(
                    f"{f.key}({f.label}{'*' if f.required else ''})"
                    for f in rec.input_fields
                )
                line += f"\n   📝 需填写: {fields_desc}"
            lines.append(line)
        if len(pending) == 1:
            rec = pending[0]
            if rec.input_fields:
                if len(rec.input_fields) == 1:
                    lines.append("💡 直接回复 `/input <内容>` 或 `/code <内容>` 提交，回复 `2` 拒绝。")
                else:
                    hint = " ".join(f"{f.key}=值" for f in rec.input_fields)
                    lines.append(f"💡 直接回复 `/input {hint}` 提交，回复 `2` 拒绝。")
            else:
                lines.append("💡 直接回复 `1`（同意）或 `2`（拒绝）即可秒批复！")
        else:
            lines.append("💡 多条待办请指定单号：`/approve <单号> [备注]`、`/reject <单号> [原因]` 或 `/input <单号> <内容>`。")
        return "\n".join(lines)

    @staticmethod
    def _format_help() -> str:
        return (
            "🤖 OmniPush 双向交互指令速查表\n"
            "━━━━━━━━━━━━━━\n"
            "【常用中文口语指令（直接发汉字就行）】\n"
            "• 1 或 同意 — 同意当前唯一待办事项\n"
            "• 2 或 拒绝 — 拒绝当前唯一待办事项\n"
            "• 验证码 123456 或 填 123456 — 自动把内容填入当前待办\n"
            "• 待办 / 看审批 — 查看所有等你确认的事项\n"
            "• 状态 / 电脑状态 — 查看电脑磁盘、心跳与今日通知\n"
            "• 最近报错 / 看报错 — 查看最近 5 条报错及 AI 诊断\n"
            "• 开启免打扰 / 关闭免打扰 / 汇总免打扰 — 控制免打扰模式\n"
            "• 修复 动作名称 — 执行已开启的预设修复命令\n"
            "• 帮助 / 菜单 — 查看本使用说明\n\n"
            "【进阶斜杠指令（兼容多条待办指定单号）】\n"
            "• /pending — 查看全部待审批单与所需输入项\n"
            "• /approve <单号> [备注] — 批准指定审批单\n"
            "• /reject <单号> [原因] — 拒绝指定审批单\n"
            "• /input <单号或内容> / /code <验证码> — 回填单字段或多字段（key=值）\n"
            "• /status | /recent | /dnd on|off|flush | /run <ID> | /help"
        )

    def _chatops_disabled_reply(self) -> str:
        return "⚠️ ChatOps 远程运维指令当前已关闭（仅开放审批批复），请在控制台开启「允许在聊天框查电脑状态、改设置」。"

    async def handle_text(
        self,
        text: str,
        sender_id: str = "",
        source: str = "bridge",
        reply_on_unknown: bool = True,
    ) -> Optional[str]:
        """Parse and execute an inbound text message from an already-authorized sender."""
        cleaned = _LEADING_MENTION_RE.sub("", str(text or "").strip()).strip()
        if not cleaned:
            return None

        lower = cleaned.lower()

        # 1. Zero-ID quick approve / reject
        if lower in _QUICK_APPROVE_TOKENS:
            return await self._handle_quick_approve(sender_id=sender_id, source=source)
        if lower in _QUICK_REJECT_TOKENS:
            return await self._handle_quick_reject(sender_id=sender_id, source=source)

        # 2. Pure Chinese natural-language commands (strip optional leading `/`)
        cn_text = cleaned[1:].strip() if cleaned.startswith("/") else cleaned
        if cn_text in _CN_HELP_TOKENS:
            return self._format_help()
        if cn_text in _CN_PENDING_TOKENS:
            pending = self.approval_manager.list_approvals(status="pending", limit=20)
            return self._format_pending_list(pending)
        if cn_text in _CN_STATUS_TOKENS:
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            return self._handle_status()
        if cn_text in _CN_RECENT_TOKENS:
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            return self._handle_recent()
        if cn_text == "开启免打扰":
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            return await self._handle_dnd("on")
        if cn_text == "关闭免打扰":
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            return await self._handle_dnd("off")
        if cn_text == "汇总免打扰":
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            return await self._handle_dnd("flush")

        # Chinese input/code relay (always allowed even when chatops_enabled=False, like /input)
        cn_input_match = _CN_INPUT_PREFIX_RE.match(cn_text) or _CN_CODE_COMPACT_RE.match(cn_text)
        if cn_input_match:
            return await self._handle_input_command(
                cn_input_match.group(1).strip(),
                sender_id=sender_id,
                source=source,
            )
        if cn_text in ("验证码", "填"):
            return await self._handle_input_command(
                "", sender_id=sender_id, source=source
            )

        # Chinese runbook execution (`修复 <名称或ID>`)
        cn_runbook_match = _CN_RUNBOOK_PREFIX_RE.match(cn_text)
        if cn_runbook_match:
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            return await self._handle_runbook(cn_runbook_match.group(1).strip())
        if cn_text == "修复":
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            return await self._handle_runbook("")

        # 3. English slash commands
        match = _SLASH_CMD_RE.match(cleaned)
        if not match:
            if reply_on_unknown:
                return (
                    "收到消息。直接发送 `帮助`（或 `/help`）查看用法，回复 `1`（同意）/ `2`（拒绝），"
                    "或发 `待办` 查看等你确认的事项。"
                )
            return None

        cmd = match.group(1).lower()
        arg_str = (match.group(2) or "").strip()

        # Approval & info commands always work for authorized users
        if cmd in ("help", "start"):
            return self._format_help()
        if cmd == "pending":
            pending = self.approval_manager.list_approvals(status="pending", limit=20)
            return self._format_pending_list(pending)
        if cmd == "approve":
            return await self._handle_explicit_approve(
                arg_str, sender_id=sender_id, source=source
            )
        if cmd == "reject":
            return await self._handle_explicit_reject(
                arg_str, sender_id=sender_id, source=source
            )
        if cmd in ("input", "code"):
            return await self._handle_input_command(
                arg_str, sender_id=sender_id, source=source
            )

        # ChatOps system control commands require `chatops_enabled = True`
        if cmd in ("status", "recent", "dnd", "run"):
            if not self.is_chatops_enabled():
                return self._chatops_disabled_reply()
            if cmd == "status":
                return self._handle_status()
            if cmd == "recent":
                return self._handle_recent()
            if cmd == "dnd":
                return await self._handle_dnd(arg_str)
            if cmd == "run":
                return await self._handle_runbook(arg_str)

        return f"❓ 未识别指令 `/{cmd}`，请发送 `帮助` 或 `/help` 查看支持列表。"

    # ------------------------------------------------------------------
    # Approval & Human-Input Handlers
    # ------------------------------------------------------------------
    async def _handle_quick_approve(self, sender_id: str, source: str) -> str:
        pending = self.approval_manager.list_approvals(status="pending", limit=20)
        if not pending:
            return "✅ 当前没有待审批事项。"
        if len(pending) > 1:
            return (
                "⚠️ 当前存在多条待审批事项，请使用 `/approve <单号> [备注]` 指定：\n"
                + self._format_pending_list(pending)
            )

        rec = pending[0]
        required_fields = [f for f in rec.input_fields if f.required]
        if required_fields:
            if len(rec.input_fields) == 1:
                f0 = rec.input_fields[0]
                return (
                    f"📝 审批单 `{rec.id}`（{rec.title}）需要填写必填项【{f0.label}】。\n"
                    f"请直接回复：`/input <内容>` 或 `/code <内容>` 完成提交。"
                )
            hint = " ".join(f"{f.key}=值" for f in rec.input_fields)
            return (
                f"📝 审批单 `{rec.id}`（{rec.title}）包含多个必填输入项。\n"
                f"请回复：`/input {hint}` 完成提交。"
            )

        decision = self._pick_approve_decision(rec)
        comment = (
            f"通过 {source} 快捷批复 ({sender_id})"
            if sender_id
            else f"通过 {source} 快捷批复"
        )
        try:
            updated = await self.approval_manager.decide(
                rec.id, decision=decision, comment=comment, by_token=False
            )
            return f"✅ 批复已生效：{updated.title}\n• 单号：{updated.id}\n• 决策：{updated.decision}"
        except ValueError as exc:
            return f"⚠️ 提交失败：{exc}"
        except RuntimeError as exc:
            conflict_rec = getattr(exc, "record", None)
            if conflict_rec is not None:
                return f"⚠️ 审批单 {conflict_rec.id} 已处于 {conflict_rec.status} 状态，不可重复提交。"
            raise

    async def _handle_quick_reject(self, sender_id: str, source: str) -> str:
        pending = self.approval_manager.list_approvals(status="pending", limit=20)
        if not pending:
            return "✅ 当前没有待审批事项。"
        if len(pending) > 1:
            return (
                "⚠️ 当前存在多条待审批事项，请使用 `/reject <单号> [原因]` 指定：\n"
                + self._format_pending_list(pending)
            )

        rec = pending[0]
        decision = self._pick_reject_decision(rec)
        comment = (
            f"通过 {source} 快捷拒绝 ({sender_id})"
            if sender_id
            else f"通过 {source} 快捷拒绝"
        )
        try:
            updated = await self.approval_manager.decide(
                rec.id, decision=decision, comment=comment, by_token=False
            )
            return f"❌ 已拒绝：{updated.title}\n• 单号：{updated.id}\n• 决策：{updated.decision}"
        except RuntimeError as exc:
            conflict_rec = getattr(exc, "record", None)
            if conflict_rec is not None:
                return f"⚠️ 审批单 {conflict_rec.id} 已处于 {conflict_rec.status} 状态，不可重复提交。"
            raise

    async def _handle_explicit_approve(
        self, arg_str: str, sender_id: str, source: str
    ) -> str:
        if not arg_str:
            return await self._handle_quick_approve(sender_id=sender_id, source=source)

        parts = arg_str.split(None, 1)
        apr_id = parts[0].strip()
        user_comment = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None

        rec = self.approval_manager.get_approval(apr_id)
        if rec is None:
            return f"❌ 未找到审批单：`{apr_id}`"

        required_fields = [f for f in rec.input_fields if f.required]
        if required_fields:
            if len(rec.input_fields) == 1:
                return (
                    f"📝 审批单 `{rec.id}` 需要填写【{rec.input_fields[0].label}】，"
                    f"请回复 `/input {rec.id} <内容>` 提交。"
                )
            hint = " ".join(f"{f.key}=值" for f in rec.input_fields)
            return f"📝 审批单 `{rec.id}` 需要填写表单，请回复 `/input {rec.id} {hint}`。"

        decision = self._pick_approve_decision(rec)
        comment = user_comment or f"通过 {source} 指令批复"
        try:
            updated = await self.approval_manager.decide(
                rec.id, decision=decision, comment=comment, by_token=False
            )
            reply = f"✅ 批复已生效：`{updated.id}` → {updated.decision}"
            if user_comment:
                reply += f"\n📝 备注：{user_comment}"
            return reply
        except RuntimeError as exc:
            conflict_rec = getattr(exc, "record", None)
            if conflict_rec is not None:
                return f"⚠️ 审批单 {conflict_rec.id} 已处于 {conflict_rec.status} 状态，不可重复提交。"
            raise
        except ValueError as exc:
            return f"⚠️ 提交失败：{exc}"

    async def _handle_explicit_reject(
        self, arg_str: str, sender_id: str, source: str
    ) -> str:
        if not arg_str:
            return await self._handle_quick_reject(sender_id=sender_id, source=source)

        parts = arg_str.split(None, 1)
        apr_id = parts[0].strip()
        user_comment = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None

        rec = self.approval_manager.get_approval(apr_id)
        if rec is None:
            return f"❌ 未找到审批单：`{apr_id}`"

        decision = self._pick_reject_decision(rec)
        comment = user_comment or f"通过 {source} 指令拒绝"
        try:
            updated = await self.approval_manager.decide(
                rec.id, decision=decision, comment=comment, by_token=False
            )
            reply = f"❌ 已拒绝：`{updated.id}` → {updated.decision}"
            if user_comment:
                reply += f"\n📝 原因：{user_comment}"
            return reply
        except RuntimeError as exc:
            conflict_rec = getattr(exc, "record", None)
            if conflict_rec is not None:
                return f"⚠️ 审批单 {conflict_rec.id} 已处于 {conflict_rec.status} 状态，不可重复提交。"
            raise

    async def _handle_input_command(
        self, arg_str: str, sender_id: str, source: str
    ) -> str:
        if not arg_str:
            return "用法：`/input <值>`、`/code <验证码>` 或 `/input <单号> <key=val ...>`"

        parts = arg_str.split(None, 1)
        first_tok = parts[0].strip()
        target_rec = self.approval_manager.get_approval(first_tok)

        if target_rec is not None:
            payload_str = parts[1].strip() if len(parts) > 1 else ""
            if not payload_str:
                return f"⚠️ 请提供要填入 `{target_rec.id}` 的内容，例如：`/input {target_rec.id} <内容>`"
        else:
            pending = self.approval_manager.list_approvals(status="pending", limit=20)
            if not pending:
                return "✅ 当前没有待填写/待审批事项。"
            if len(pending) > 1:
                return (
                    "⚠️ 当前存在多条待办，请指定单号 `/input <单号> <内容>`：\n"
                    + self._format_pending_list(pending)
                )
            target_rec = pending[0]
            payload_str = arg_str

        input_values: Dict[str, Any] = {}
        fields = target_rec.input_fields or []
        if len(fields) == 1:
            f0 = fields[0]
            prefix = f"{f0.key}="
            if payload_str.startswith(prefix):
                input_values[f0.key] = payload_str[len(prefix) :].strip()
            else:
                kv = _parse_kv_pairs(payload_str)
                if f0.key in kv and len(kv) == 1:
                    input_values[f0.key] = kv[f0.key]
                else:
                    input_values[f0.key] = payload_str.strip()
        elif len(fields) > 1:
            kv = _parse_kv_pairs(payload_str)
            if kv:
                input_values.update(kv)
            else:
                # Fallback: assign single token to first required field if unambiguous
                req_fields = [f for f in fields if f.required]
                if len(req_fields) == 1:
                    input_values[req_fields[0].key] = payload_str.strip()
        else:
            kv = _parse_kv_pairs(payload_str)
            input_values = kv if kv else {"answer": payload_str.strip()}

        decision = target_rec.options[0] if target_rec.options else "submit"
        comment = (
            f"通过 {source} 回填提交 ({sender_id})"
            if sender_id
            else f"通过 {source} 回填提交"
        )
        try:
            updated = await self.approval_manager.decide(
                target_rec.id,
                decision=decision,
                comment=comment,
                by_token=False,
                input_values=input_values,
            )
        except RuntimeError as exc:
            conflict_rec = getattr(exc, "record", None)
            if conflict_rec is not None:
                return f"⚠️ 审批单 {conflict_rec.id} 已处于 {conflict_rec.status} 状态，不可重复提交。"
            raise
        except ValueError as exc:
            return f"⚠️ 表单校验未通过：{exc}"

        field_map = {f.key: f for f in updated.input_fields}
        preview_items: List[str] = []
        for k, v in (updated.input_values or {}).items():
            spec = field_map.get(k)
            val_display = (
                "********" if (spec and spec.field_type == "password") else str(v)
            )
            preview_items.append(f"{k}={val_display}")
        summary = ", ".join(preview_items) if preview_items else "-"
        return (
            f"✅ 表单已提交生效：{updated.title}\n"
            f"• 单号：{updated.id}\n"
            f"• 决策：{updated.decision}\n"
            f"• 已填内容：{summary}"
        )

    # ------------------------------------------------------------------
    # ChatOps System Commands
    # ------------------------------------------------------------------
    def _handle_status(self) -> str:
        # 1. Disk usage
        try:
            usage = shutil.disk_usage(".")
            free_gb = usage.free / (1024 ** 3)
            total_gb = usage.total / (1024 ** 3)
            used_pct = (usage.used / usage.total * 100.0) if usage.total > 0 else 0.0
            disk_line = f"{free_gb:.1f} GB 可用 / {total_gb:.1f} GB（已用 {used_pct:.0f}%）"
        except Exception as exc:
            disk_line = f"读取失败 ({exc})"

        # 2. Watchdog healthy / total
        watchdogs: List[Any] = []
        if self.watchdog_manager is not None and hasattr(self.watchdog_manager, "list_watchdogs"):
            try:
                watchdogs = list(self.watchdog_manager.list_watchdogs())
            except Exception:
                watchdogs = []
        else:
            raw_wd = self.storage.get_setting("watchdogs_v1", [])
            if isinstance(raw_wd, list):
                watchdogs = raw_wd

        wd_total = len(watchdogs)
        wd_healthy = 0
        for w in watchdogs:
            st_val = w.get("status") if isinstance(w, dict) else getattr(w, "status", "")
            if st_val == "healthy":
                wd_healthy += 1

        # 3. DND status
        dnd_enabled = bool(self.storage.get_setting("dnd_enabled", False))
        dnd_start = str(self.storage.get_setting("dnd_start", "23:00"))
        dnd_end = str(self.storage.get_setting("dnd_end", "08:00"))
        dnd_queued = self.storage.count_dnd_queue()
        dnd_line = (
            f"已开启（{dnd_start}~{dnd_end}，暂存 {dnd_queued} 条）"
            if dnd_enabled
            else f"已关闭（暂存 {dnd_queued} 条）"
        )

        # 4. Today push count & success rate
        today_utc = datetime.now(timezone.utc).date().isoformat()
        today_local = datetime.now().astimezone().date().isoformat()
        recent_items = self.storage.list_history(limit=500)
        today_items = [
            item
            for item in recent_items
            if str(item.get("created_at") or "").startswith((today_utc, today_local))
        ]
        today_total = len(today_items)
        today_ok = sum(1 for item in today_items if item.get("overall_success"))
        today_rate = (today_ok / today_total * 100.0) if today_total > 0 else 100.0

        pending_cnt = self.approval_manager.count_pending()

        lines = [
            "📊 OmniPush 系统运行快照",
            "━━━━━━━━━━━━━━",
            f"• 磁盘空间：{disk_line}",
            f"• 心跳看门狗：{wd_healthy}/{wd_total} 健康",
            f"• 免打扰状态：{dnd_line}",
            f"• 今日推送：{today_total} 条（成功率 {today_rate:.1f}%）",
            f"• 待处理审批：{pending_cnt} 条",
        ]
        if self.watcher_manager is not None and hasattr(self.watcher_manager, "list_watchers"):
            try:
                watchers = list(self.watcher_manager.list_watchers())
                active_w = sum(1 for w in watchers if getattr(w, "enabled", False))
                lines.append(f"• 自动盯梢任务：{active_w}/{len(watchers)} 启用")
            except Exception:
                pass
        return "\n".join(lines)

    def _handle_recent(self) -> str:
        crit = self.storage.list_history(limit=10, level="critical")
        errs = self.storage.list_history(limit=10, level="error")
        combined = crit + errs
        combined.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        top5 = combined[:5]

        if not top5:
            return "✅ 近期暂无 error / critical 级别告警。"

        lines = [f"🚨 最近 {len(top5)} 条高危告警："]
        for idx, item in enumerate(top5, start=1):
            lvl = str(item.get("level") or "error").upper()
            title = str(item.get("title") or "未命名告警")
            ts = str(item.get("created_at") or "")[:19].replace("T", " ")
            entry = f"{idx}. [{lvl}] {title} ({ts})"
            analysis = str(item.get("agent_analysis") or "").strip()
            if analysis:
                first_line = next(
                    (ln.strip().lstrip("#*- ") for ln in analysis.splitlines() if ln.strip()),
                    "",
                )
                if first_line:
                    if len(first_line) > 100:
                        first_line = first_line[:97] + "..."
                    entry += f"\n   🤖 AI 诊断：{first_line}"
            lines.append(entry)
        return "\n".join(lines)

    async def _handle_dnd(self, arg_str: str) -> str:
        sub = arg_str.strip().lower()
        if sub == "on":
            self.storage.set_setting("dnd_enabled", True)
            start = str(self.storage.get_setting("dnd_start", "23:00"))
            end = str(self.storage.get_setting("dnd_end", "08:00"))
            return f"🌙 免打扰模式已开启（时段：{start} ~ {end}，critical 告警仍将穿透）。"
        if sub == "off":
            self.storage.set_setting("dnd_enabled", False)
            return "☀️ 免打扰模式已关闭，所有通知恢复即时推送。"
        if sub == "flush":
            report = await self.engine.flush_dnd_queue()
            if report is None:
                return "📭 免打扰队列当前为空，无需排空汇总。"
            return (
                f"📬 已排空并发送免打扰队列汇总：{report.title}"
                f"（投递{'成功' if report.overall_success else '部分失败'}）"
            )
        enabled = bool(self.storage.get_setting("dnd_enabled", False))
        queued = self.storage.count_dnd_queue()
        return (
            f"免打扰当前为：{'开启' if enabled else '关闭'}（暂存 {queued} 条）。\n"
            "用法：`/dnd on` | `/dnd off` | `/dnd flush`"
        )

    async def _handle_runbook(self, arg_str: str) -> str:
        full_arg = arg_str.strip()
        if not full_arg:
            return "用法：发送 `修复 <动作名称或ID>`（或 `/run <ID>`）执行已开启的修复动作。"

        all_runbooks = self.storage.list_runbooks()
        runbook = self.storage.get_runbook(full_arg)
        if runbook is None:
            for candidate in all_runbooks:
                if candidate.name.strip() == full_arg:
                    runbook = candidate
                    break
        if runbook is None:
            first_token = full_arg.split()[0]
            if first_token != full_arg:
                runbook = self.storage.get_runbook(first_token)
                if runbook is None:
                    for candidate in all_runbooks:
                        if candidate.name.strip() == first_token:
                            runbook = candidate
                            break

        if runbook is None:
            return f"❌ 未找到修复动作：`{full_arg}`"
        if not runbook.enabled:
            return f"⛔ 修复动作 `{runbook.name}`（{runbook.id}）当前未启用，拒绝执行。"
        if self.runbook_executor is None:
            return "⚠️ 修复动作执行器尚未初始化，暂无法执行。"

        try:
            ret = self.runbook_executor.execute(runbook.id)
            result = await ret if inspect.isawaitable(ret) else ret
        except Exception as exc:
            logger.warning(f"ChatOps /run {runbook.id} failed: {exc}")
            return f"❌ 执行修复动作 `{runbook.name}` 异常：{type(exc).__name__}: {exc}"

        if isinstance(result, dict):
            ok = bool(result.get("success", result.get("ok", True)))
            summary = (
                result.get("summary")
                or result.get("error")
                or result.get("stdout")
                or str(result)
            )
        else:
            ok = bool(getattr(result, "success", True))
            summary = (
                getattr(result, "summary", None)
                or getattr(result, "error", None)
                or getattr(result, "stdout", None)
                or str(result)
            )
        summary_str = str(summary).strip()
        if len(summary_str) > 300:
            summary_str = summary_str[:297] + "..."
        icon = "✅" if ok else "❌"
        return f"{icon} 修复动作 `{runbook.name}` ({runbook.id}) 执行{'成功' if ok else '失败'}：\n{summary_str}"


__all__ = ["ChatOpsRouter"]
