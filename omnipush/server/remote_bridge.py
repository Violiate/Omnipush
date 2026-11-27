from __future__ import annotations

import asyncio
import html
import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Set, Tuple

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.server.remote_bridge")

from omnipush.bridges import (
    BaseInteractiveBridge,
    ChatOpsRouter,
    DingTalkStreamBridge,
    FeishuWSBridge,
    OneBotWSBridge,
    WeChatClawBotBridge,
    WeComAiBotWSBridge,
)
from omnipush.channels.base import get_shared_ssl_context
from omnipush.engine import OmniPushEngine
from omnipush.formatter import is_safe_url, markdown_to_telegram_html
from omnipush.models import ApprovalRecord, utc_now_iso
from omnipush.server.approvals import (
     REJECT_DECISIONS,
    ApprovalConflictError,
    ApprovalManager,
)
from omnipush.server.auth import SECRET_MASK
from omnipush.storage import OmniPushStorage

TELEGRAM_BRIDGE_SETTING_KEY = "telegram_approval_bridge"
CALLBACK_PREFIX = "op_apr:"
TRYCLOUDFLARE_URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")

CLOUDFLARED_INSTALL_HINT = (
    "未检测到 cloudflared。Windows 用户可执行 `winget install Cloudflare.cloudflared` "
    "一键免费安装（无需注册账号、零配置开箱即用），macOS 用户可执行 `brew install cloudflared`。"
)

TAILSCALE_PREV_URL_SETTING_KEY = "tailscale_prev_public_base_url"
TAILSCALE_MANAGED_URL_SETTING_KEY = "tailscale_managed_public_base_url"

TAILSCALE_INSTALL_HINT = (
    "未检测到 Tailscale。请前往 https://tailscale.com/download 免费下载安装并登录账号，"
    "开启后即可获得个人永久免费的固定外网网址（如 https://设备名.ts.net），重启电脑也不会变化。"
)

_TG_COMMAND_RE = re.compile(
    r"^/(approve|reject)(?:@[A-Za-z0-9_]+)?(?:\s+(.*))?$",
    re.IGNORECASE | re.DOTALL,
)


def _normalize_chat_ids(raw: Any) -> List[str]:
    """Normalize `allowed_chat_ids` from a list, tuple, int, or delimited string into unique strings."""
    if raw is None or raw == "":
        return []
    items: List[str] = []
    if isinstance(raw, (list, tuple, set)):
        for item in raw:
            for token in re.split(r"[,;|\s]+", str(item).strip()):
                if token:
                    items.append(token)
    else:
        for token in re.split(r"[,;|\s]+", str(raw).strip()):
            if token:
                items.append(token)

    deduped: List[str] = []
    seen: Set[str] = set()
    for cid in items:
        if cid not in seen:
            seen.add(cid)
            deduped.append(cid)
    return deduped


def _format_tg_option_label(opt: str) -> str:
    """Format an approval option into an intuitive Telegram inline button label."""
    clean = str(opt).strip()
    lower = clean.lower()
    if lower in ("approve", "yes", "ok", "同意", "批准", "通过"):
        return "✅ 同意 (approve)" if lower == "approve" else f"✅ {clean}"
    if lower in REJECT_DECISIONS or lower in ("驳回", "取消"):
        return "❌ 拒绝 (reject)" if lower == "reject" else f"❌ {clean}"
    return f"🔘 {clean}"


_DEFAULT_BIN_CACHE: Dict[str, Any] = {"ts": 0.0, "path": None}


def detect_cloudflared(custom_bin: str = "") -> Optional[str]:
    """
    Locate the `cloudflared` executable across custom path, system PATH,
    and common Windows installation directories (Program Files, WinGet, Scoop, Chocolatey).
    Caches default PATH scan briefly to avoid repeated Windows filesystem stalls.
    """
    custom_clean = str(custom_bin or "").strip()
    if custom_clean:
        expanded = os.path.expanduser(os.path.expandvars(custom_clean))
        candidate = Path(expanded)
        if candidate.is_file():
            return str(candidate)
        found_custom = shutil.which(expanded)
        return found_custom if found_custom else None

    now = time.monotonic()
    cached_ts = float(_DEFAULT_BIN_CACHE.get("ts") or 0.0)
    cached_path = _DEFAULT_BIN_CACHE.get("path")
    if cached_ts > 0.0 and (now - cached_ts) < 30.0:
        if cached_path is None or Path(cached_path).is_file():
            return cached_path

    resolved: Optional[str] = None
    for bin_name in ("cloudflared", "cloudflared.exe"):
        found = shutil.which(bin_name)
        if found:
            resolved = found
            break

    if resolved is None and sys.platform == "win32":
        win_candidates = [
            os.path.expandvars(r"%ProgramFiles%\cloudflared\cloudflared.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\cloudflared\cloudflared.exe"),
            os.path.expandvars(
                r"%LocalAppData%\Microsoft\WinGet\Links\cloudflared.exe"
            ),
            os.path.expandvars(r"%UserProfile%\scoop\shims\cloudflared.exe"),
            os.path.expandvars(r"%ChocolateyInstall%\bin\cloudflared.exe"),
        ]
        for raw_path in win_candidates:
            p = Path(raw_path)
            if p.is_file():
                resolved = str(p)
                break

    _DEFAULT_BIN_CACHE["ts"] = now
    _DEFAULT_BIN_CACHE["path"] = resolved
    return resolved


def detect_tailscale(custom_bin: str = "") -> Optional[str]:
    """
    Locate the `tailscale` executable across a custom path, system PATH,
    and standard Windows Tailscale installation directories.
    """
    custom_clean = str(custom_bin or "").strip()
    if custom_clean:
        expanded = os.path.expanduser(os.path.expandvars(custom_clean))
        candidate = Path(expanded)
        if candidate.is_file():
            return str(candidate)
        found_custom = shutil.which(expanded)
        return found_custom if found_custom else None

    for bin_name in ("tailscale", "tailscale.exe"):
        found = shutil.which(bin_name)
        if found:
            return found

    win_bases: List[str] = []
    if (
        sys.platform == "win32"
        or os.environ.get("ProgramFiles")
        or os.environ.get("ProgramFiles(x86)")
    ):
        pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
        pf86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
        win_bases.extend([pf, pf86])

    for base in win_bases:
        if not base:
            continue
        candidate = Path(base) / "Tailscale" / "tailscale.exe"
        if candidate.is_file():
            return str(candidate)

    return None


class TelegramApprovalPoller:
    """
    NAT-free outbound Telegram Bot approval bridge.

    1. Subscribes to `OmniPushEngine` `"approval.created"` events and pushes interactive
       HTML cards with inline keyboard buttons (`callback_data="op_apr:{id}:{idx}"`, < 64 bytes)
       to all authorized `allowed_chat_ids`.
    2. Runs an outbound `getUpdates` long-polling loop (requiring zero public IP / port forwarding)
       that processes inline button taps and `/approve <id> [comment]` / `/reject <id> [comment]`
       commands strictly gated by `allowed_chat_ids`.
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: ApprovalManager,
        http_client: Optional[httpx.AsyncClient] = None,
        chatops_router: Optional[ChatOpsRouter] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.approval_manager = approval_manager
        self._http_client = http_client
        self.chatops_router = chatops_router

        self._offset: int = 0
        self.last_error: Optional[str] = None
        self.last_unverified_sender: Optional[Dict[str, str]] = None
        self._task: Optional[asyncio.Task[None]] = None
        self._closing_tasks: Set[asyncio.Task[Any]] = set()
        self._stop_event: asyncio.Event = asyncio.Event()
        self._subscribed: bool = False

        self._ensure_subscribed()

    @staticmethod
    def _extract_sender_name(from_obj: Any, chat_obj: Any) -> str:
        for obj in (from_obj, chat_obj):
            if not isinstance(obj, dict):
                continue
            username = str(obj.get("username") or "").strip()
            first = str(obj.get("first_name") or "").strip()
            last = str(obj.get("last_name") or "").strip()
            full_name = " ".join(part for part in (first, last) if part).strip()
            if full_name and username:
                return f"{full_name} (@{username})"
            if username:
                return f"@{username}"
            if full_name:
                return full_name
            title = str(obj.get("title") or "").strip()
            if title:
                return title
        return ""

    def record_unverified_sender(
        self,
        sender_id: str,
        sender_name: str = "",
        sample_text: str = "",
    ) -> None:
        """Record the latest unauthorized Telegram sender for one-click trust."""
        clean_id = str(sender_id or "").strip()
        if not clean_id:
            return
        self.last_unverified_sender = {
            "user_id": clean_id,
            "sender_name": str(sender_name or "").strip(),
            "sample_text": str(sample_text or "").strip()[:30],
            "seen_at": utc_now_iso(),
        }

    def clear_unverified_sender(self) -> None:
        """Clear any recorded unverified Telegram sender."""
        self.last_unverified_sender = None

    def trust_last_unverified_sender(self) -> Dict[str, Any]:
        """Add `last_unverified_sender['user_id']` into `allowed_chat_ids` and persist."""
        last = self.last_unverified_sender
        user_id = str((last or {}).get("user_id") or "").strip()
        if not user_id:
            raise ValueError(
                "还没有收到未绑定账号发来的消息，请先用手机给机器人发一句“你好”！"
            )
        merged = self.get_config(mask_secret=False)
        allowed = list(merged.get("allowed_chat_ids") or [])
        if user_id not in allowed:
            allowed.append(user_id)
        merged["allowed_chat_ids"] = _normalize_chat_ids(allowed)
        self.storage.set_setting(TELEGRAM_BRIDGE_SETTING_KEY, merged)
        self.clear_unverified_sender()
        return {
            "ok": True,
            "bridge": "telegram",
            "trusted_user_id": user_id,
            "status": self.get_status(),
        }

    @property
    def offset(self) -> int:
        return self._offset

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _ensure_subscribed(self) -> None:
        if not self._subscribed:
            self.engine.subscribe(self._on_engine_event)
            self._subscribed = True

    def get_config(self, mask_secret: bool = False) -> Dict[str, Any]:
        """Read and normalize `telegram_approval_bridge` configuration from SQLite settings."""
        raw = self.storage.get_setting(TELEGRAM_BRIDGE_SETTING_KEY, default=None)
        data = raw if isinstance(raw, dict) else {}

        enabled = bool(data.get("enabled", False))
        bot_token = str(data.get("bot_token") or "").strip()
        allowed_chat_ids = _normalize_chat_ids(data.get("allowed_chat_ids"))
        api_base = (
            str(data.get("api_base") or "https://api.telegram.org").strip().rstrip("/")
            or "https://api.telegram.org"
        )
        proxy = str(data.get("proxy") or "").strip()
        try:
            poll_timeout = int(data.get("poll_timeout_seconds", 15))
        except (TypeError, ValueError):
            poll_timeout = 15
        poll_timeout = max(1, min(60, poll_timeout))

        out_token = (
            SECRET_MASK if (mask_secret and bot_token) else bot_token
        )
        return {
            "enabled": enabled,
            "bot_token": out_token,
            "allowed_chat_ids": allowed_chat_ids,
            "api_base": api_base,
            "proxy": proxy,
            "poll_timeout_seconds": poll_timeout,
        }

    def get_status(self) -> Dict[str, Any]:
        """Return masked configuration alongside live poller state and security diagnostics."""
        raw_cfg = self.get_config(mask_secret=False)
        masked_cfg = self.get_config(mask_secret=True)
        security_warning: Optional[str] = None
        if raw_cfg["enabled"] and not raw_cfg["allowed_chat_ids"]:
            security_warning = (
                "已开启机器人，但还没绑定你本人的账号。"
                "请用手机给机器人发一句“你好”，然后在下方点击「一键绑定我本人」即可！"
            )
        return {
            **masked_cfg,
            "has_bot_token": bool(raw_cfg["bot_token"]),
            "running": self.is_running,
            "offset": self._offset,
            "last_error": self.last_error,
            "security_warning": security_warning,
            "last_unverified_sender": self.last_unverified_sender,
        }

    def update_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Persist updated Telegram bridge settings while preserving existing `bot_token`
        when `payload['bot_token'] == '********'`, then start/restart/stop polling accordingly.
        """
        existing = self.get_config(mask_secret=False)
        incoming = payload if isinstance(payload, dict) else {}

        if "bot_token" not in incoming or incoming.get("bot_token") == SECRET_MASK:
            bot_token = existing["bot_token"]
        else:
            bot_token = str(incoming.get("bot_token") or "").strip()

        enabled = (
            bool(incoming["enabled"])
            if "enabled" in incoming
            else existing["enabled"]
        )
        allowed_chat_ids = (
            _normalize_chat_ids(incoming["allowed_chat_ids"])
            if "allowed_chat_ids" in incoming
            else existing["allowed_chat_ids"]
        )
        api_base = (
            str(incoming.get("api_base") or "https://api.telegram.org").strip().rstrip("/")
            if "api_base" in incoming
            else existing["api_base"]
        ) or "https://api.telegram.org"
        proxy = (
            str(incoming.get("proxy") or "").strip()
            if "proxy" in incoming
            else existing["proxy"]
        )
        if "poll_timeout_seconds" in incoming:
            try:
                poll_timeout = max(1, min(60, int(incoming["poll_timeout_seconds"])))
            except (TypeError, ValueError):
                poll_timeout = existing["poll_timeout_seconds"]
        else:
            poll_timeout = existing["poll_timeout_seconds"]

        new_cfg = {
            "enabled": enabled,
            "bot_token": bot_token,
            "allowed_chat_ids": allowed_chat_ids,
            "api_base": api_base,
            "proxy": proxy,
            "poll_timeout_seconds": poll_timeout,
        }
        self.storage.set_setting(TELEGRAM_BRIDGE_SETTING_KEY, new_cfg)
        if (
            self.last_unverified_sender
            and self.last_unverified_sender.get("user_id") in allowed_chat_ids
        ):
            self.clear_unverified_sender()
        self.last_error = None

        # Restart or stop background poller to reflect updated credentials/settings
        self.stop()
        if enabled and bot_token:
            self.start()

        return self.get_status()

    @asynccontextmanager
    async def _borrow_client(
        self,
        explicit_client: Optional[httpx.AsyncClient],
        timeout: float,
        proxy: str,
    ) -> AsyncIterator[httpx.AsyncClient]:
        if explicit_client is not None:
            yield explicit_client
            return
        if self._http_client is not None:
            yield self._http_client
            return

        kwargs: Dict[str, Any] = {
            "timeout": float(timeout),
            "verify": get_shared_ssl_context(),
        }
        if proxy:
            kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**kwargs) as temp_client:
            yield temp_client

    @staticmethod
    def _build_approval_card_html(
        record: ApprovalRecord, approval_url: Optional[str] = None
    ) -> str:
        safe_title = html.escape(record.title, quote=True)
        safe_id = html.escape(record.id, quote=True)
        safe_requester = html.escape(record.requester or "system", quote=True)

        lines: List[str] = [
            f"<b>🔔 【待人工审批】{safe_title}</b>",
            "",
            f"• <b>审批单号</b>：<code>{safe_id}</code>",
            f"• <b>发起服务</b>：<code>{safe_requester}</code>",
        ]
        if record.expires_at:
            lines.append(
                f"• <b>有效期限</b>：<code>{html.escape(record.expires_at, quote=True)}</code>"
            )
        if record.description:
            desc_html = markdown_to_telegram_html(record.description)
            lines.extend(["", desc_html])

        if approval_url and is_safe_url(approval_url):
            lower_url = approval_url.lower()
            if not (
                "://127.0.0.1" in lower_url
                or "://localhost" in lower_url
                or "://[::1]" in lower_url
            ):
                safe_href = html.escape(approval_url.strip(), quote=True)
                lines.extend(["", f'🌐 <a href="{safe_href}">打开网页端审批卡片</a>'])

        lines.extend(
            [
                "",
                "💡 <i>如需附带批复备注，可直接回复指令：</i>",
                f"<code>/approve {safe_id} 你的备注</code>",
                f"<code>/reject {safe_id} 原因</code>",
            ]
        )
        return "\n".join(lines)

    @staticmethod
    def _build_inline_keyboard(record: ApprovalRecord) -> List[List[Dict[str, str]]]:
        buttons: List[Dict[str, str]] = []
        for idx, opt in enumerate(record.options):
            cb_data = f"{CALLBACK_PREFIX}{record.id}:{idx}"
            if len(cb_data.encode("utf-8")) > 64:
                logger.warning(
                    f"Skipping inline button with oversized callback_data ({len(cb_data)}B): {cb_data}"
                )
                continue
            buttons.append(
                {
                    "text": _format_tg_option_label(opt),
                    "callback_data": cb_data,
                }
            )
        return [buttons[i : i + 2] for i in range(0, len(buttons), 2)]

    async def _on_engine_event(self, event: Dict[str, Any]) -> None:
        if not isinstance(event, dict) or event.get("event") != "approval.created":
            return

        cfg = self.get_config(mask_secret=False)
        if not cfg["enabled"] or not cfg["bot_token"]:
            return

        allowed_chat_ids: List[str] = cfg["allowed_chat_ids"]
        if not allowed_chat_ids:
            self.last_error = (
                "安全拦截：未配置 allowed_chat_ids 白名单，已拒绝向 Telegram 推送待审批卡片。"
            )
            return

        raw_record = event.get("approval")
        if isinstance(raw_record, ApprovalRecord):
            record = raw_record
        elif isinstance(raw_record, dict):
            record = ApprovalRecord.model_validate(raw_record)
        else:
            return

        approval_url = str(event.get("approval_url") or "").strip() or None
        text_html = self._build_approval_card_html(record, approval_url=approval_url)
        inline_keyboard = self._build_inline_keyboard(record)
        send_url = f"{cfg['api_base']}/bot{cfg['bot_token']}/sendMessage"

        try:
            async with self._borrow_client(
                explicit_client=None, timeout=12.0, proxy=cfg["proxy"]
            ) as http:
                for chat_id in allowed_chat_ids:
                    payload: Dict[str, Any] = {
                        "chat_id": chat_id,
                        "text": text_html,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    }
                    if inline_keyboard:
                        payload["reply_markup"] = {"inline_keyboard": inline_keyboard}

                    resp = await http.post(send_url, json=payload)
                    if resp.status_code != 200:
                        self.last_error = (
                            f"Telegram sendMessage HTTP {resp.status_code}: {resp.text[:200]}"
                        )
        except Exception as exc:
            self.last_error = f"Telegram sendMessage failed: {type(exc).__name__}: {exc}"
            logger.warning(self.last_error)

    async def _tg_post(
        self,
        http: httpx.AsyncClient,
        cfg: Dict[str, Any],
        method: str,
        payload: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        url = f"{cfg['api_base']}/bot{cfg['bot_token']}/{method}"
        try:
            resp = await http.post(url, json=payload)
            if resp.content:
                data = resp.json()
                if isinstance(data, dict):
                    return data
        except Exception as exc:
            logger.warning(f"Telegram API '{method}' failed: {exc}")
        return None

    async def _handle_callback_query(
        self,
        cq: Dict[str, Any],
        http: httpx.AsyncClient,
        cfg: Dict[str, Any],
        allowed_set: Set[str],
    ) -> None:
        data = str(cq.get("data") or "").strip()
        if not data.startswith(CALLBACK_PREFIX):
            return

        cq_id = str(cq.get("id") or "").strip()
        from_user = cq.get("from") or {}
        from_user_id = str(from_user.get("id") or "").strip()
        msg_obj = cq.get("message") or {}
        chat_obj = msg_obj.get("chat") or {}
        message_chat_id = str(chat_obj.get("id") or "").strip()
        message_id = msg_obj.get("message_id")

        if not allowed_set:
            self.record_unverified_sender(
                sender_id=message_chat_id or from_user_id,
                sender_name=self._extract_sender_name(from_user, chat_obj),
                sample_text=data,
            )
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": "安全拦截：未配置 allowed_chat_ids 白名单，无权操作该审批单",
                        "show_alert": True,
                    },
                )
            return

        is_authorized = (from_user_id and from_user_id in allowed_set) or (
            message_chat_id and message_chat_id in allowed_set
        )
        if not is_authorized:
            self.record_unverified_sender(
                sender_id=message_chat_id or from_user_id,
                sender_name=self._extract_sender_name(from_user, chat_obj),
                sample_text=data,
            )
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": "无权操作该审批单",
                        "show_alert": True,
                    },
                )
            return

        parts = data.split(":")
        if len(parts) != 3:
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": "无效的审批回调数据",
                        "show_alert": True,
                    },
                )
            return

        _, apr_id, idx_raw = parts
        try:
            opt_idx = int(idx_raw)
        except ValueError:
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": "无效的审批选项索引",
                        "show_alert": True,
                    },
                )
            return

        record = self.approval_manager.get_approval(apr_id)
        if record is None:
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": "审批单不存在或已被清理",
                        "show_alert": True,
                    },
                )
            return

        if opt_idx < 0 or opt_idx >= len(record.options):
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": "审批选项超出范围",
                        "show_alert": True,
                    },
                )
            return

        decision = record.options[opt_idx]
        try:
            updated = await self.approval_manager.decide(
                apr_id,
                decision=decision,
                comment="通过 Telegram 手机端按钮批复",
                by_token=False,
            )
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": f"批复已生效：{decision}",
                        "show_alert": False,
                    },
                )
            if message_chat_id and message_id is not None:
                safe_title = html.escape(updated.title, quote=True)
                safe_id = html.escape(updated.id, quote=True)
                safe_dec = html.escape(decision, quote=True)
                edited_html = (
                    f"<b>✅ 已处理：{safe_dec}</b>\n\n"
                    f"• <b>标题</b>：{safe_title}\n"
                    f"• <b>审批单号</b>：<code>{safe_id}</code>\n"
                    f"• <b>状态</b>：<code>{html.escape(updated.status, quote=True)}</code>"
                )
                await self._tg_post(
                    http,
                    cfg,
                    "editMessageText",
                    {
                        "chat_id": message_chat_id,
                        "message_id": message_id,
                        "text": edited_html,
                        "parse_mode": "HTML",
                        "reply_markup": {"inline_keyboard": []},
                    },
                )
        except ApprovalConflictError as exc:
            curr = exc.record
            curr_label = curr.decision or curr.status
            if cq_id:
                await self._tg_post(
                    http,
                    cfg,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cq_id,
                        "text": f"该审批单已处理：{curr_label}",
                        "show_alert": True,
                    },
                )
            if message_chat_id and message_id is not None:
                safe_title = html.escape(curr.title, quote=True)
                safe_id = html.escape(curr.id, quote=True)
                safe_curr = html.escape(str(curr_label), quote=True)
                await self._tg_post(
                    http,
                    cfg,
                    "editMessageText",
                    {
                        "chat_id": message_chat_id,
                        "message_id": message_id,
                        "text": (
                            f"<b>✅ 已处理：{safe_curr}</b>\n\n"
                            f"• <b>标题</b>：{safe_title}\n"
                            f"• <b>审批单号</b>：<code>{safe_id}</code>\n"
                            f"• <b>状态</b>：<code>{html.escape(curr.status, quote=True)}</code>"
                        ),
                        "parse_mode": "HTML",
                        "reply_markup": {"inline_keyboard": []},
                    },
                )

    @staticmethod
    def _resolve_command_decision(verb: str, record: ApprovalRecord) -> str:
        verb_lower = verb.lower()
        if verb_lower == "reject":
            for opt in record.options:
                if opt.strip().lower() in REJECT_DECISIONS:
                    return opt
            return "reject"
        for opt in record.options:
            if opt.strip().lower() in ("approve", "yes", "ok", "同意", "批准", "通过"):
                return opt
        return "approve"

    async def _handle_message_command(
        self,
        msg: Dict[str, Any],
        http: httpx.AsyncClient,
        cfg: Dict[str, Any],
        allowed_set: Set[str],
    ) -> None:
        text = str(msg.get("text") or "").strip()
        chat_obj = msg.get("chat") or {}
        from_obj = msg.get("from") or {}
        chat_id = str(chat_obj.get("id") or "").strip()
        from_user_id = str(from_obj.get("id") or "").strip()

        is_authorized = bool(allowed_set) and (
            (chat_id and chat_id in allowed_set)
            or (from_user_id and from_user_id in allowed_set)
        )
        if not is_authorized:
            self.record_unverified_sender(
                sender_id=chat_id or from_user_id,
                sender_name=self._extract_sender_name(from_obj, chat_obj),
                sample_text=text,
            )
            if text.startswith("/") and _TG_COMMAND_RE.match(text) and chat_id:
                reject_text = (
                    "⛔ 安全拦截：尚未配置 allowed_chat_ids 白名单，拒绝执行批复指令。"
                    if not allowed_set
                    else "⛔ 无权操作该审批单"
                )
                await self._tg_post(
                    http,
                    cfg,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": reject_text,
                    },
                )
            return

        if not text:
            return

        match = _TG_COMMAND_RE.match(text) if text.startswith("/") else None
        if not match:
            if self.chatops_router is not None:
                reply = await self.chatops_router.handle_text(
                    text,
                    sender_id=from_user_id or chat_id,
                    source="telegram",
                )
                if reply and chat_id:
                    await self._tg_post(
                        http,
                        cfg,
                        "sendMessage",
                        {
                            "chat_id": chat_id,
                            "text": reply,
                        },
                    )
            return

        verb = match.group(1).lower()
        rest = (match.group(2) or "").strip()

        if not rest:
            if chat_id:
                await self._tg_post(
                    http,
                    cfg,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": f"用法：/{verb} <审批单号> [批复备注]",
                    },
                )
            return

        args = rest.split(None, 1)
        apr_id = args[0].strip()
        user_comment = args[1].strip() if len(args) > 1 and args[1].strip() else None

        record = self.approval_manager.get_approval(apr_id)
        if record is None:
            if chat_id:
                await self._tg_post(
                    http,
                    cfg,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": f"❌ 未找到审批单：{apr_id}",
                    },
                )
            return

        decision = self._resolve_command_decision(verb, record)
        comment_to_save = user_comment or "通过 Telegram 指令批复"

        try:
            updated = await self.approval_manager.decide(
                apr_id,
                decision=decision,
                comment=comment_to_save,
                by_token=False,
            )
            if chat_id:
                safe_id = html.escape(updated.id, quote=True)
                safe_dec = html.escape(decision, quote=True)
                reply_lines = [
                    f"✅ 批复已生效：<code>{safe_id}</code> → <b>{safe_dec}</b>"
                ]
                if user_comment:
                    reply_lines.append(
                        f"📝 备注：{html.escape(user_comment, quote=True)}"
                    )
                await self._tg_post(
                    http,
                    cfg,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": "\n".join(reply_lines),
                        "parse_mode": "HTML",
                    },
                )
        except ApprovalConflictError as exc:
            if chat_id:
                curr = exc.record
                await self._tg_post(
                    http,
                    cfg,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": f"⚠️ 审批单 {curr.id} 已处于 {curr.status} 状态（{curr.decision or curr.status}），不可重复提交。",
                    },
                )

    async def poll_once(self, client: Optional[httpx.AsyncClient] = None) -> int:
        """
        Execute a single outbound `getUpdates` poll cycle.
        Returns the number of updates fetched and processed.
        """
        cfg = self.get_config(mask_secret=False)
        if not cfg["enabled"] or not cfg["bot_token"]:
            return 0

        poll_timeout = int(cfg["poll_timeout_seconds"])
        http_timeout = max(10.0, float(poll_timeout) + 10.0)
        get_updates_url = f"{cfg['api_base']}/bot{cfg['bot_token']}/getUpdates"
        params: Dict[str, Any] = {
            "offset": self._offset,
            "timeout": poll_timeout,
            "allowed_updates": json.dumps(
                ["message", "callback_query"], separators=(",", ":")
            ),
        }

        async with self._borrow_client(
            explicit_client=client, timeout=http_timeout, proxy=cfg["proxy"]
        ) as http:
            resp = await http.get(get_updates_url, params=params)
            if resp.status_code != 200:
                self.last_error = (
                    f"Telegram getUpdates HTTP {resp.status_code}: {resp.text[:200]}"
                )
                return 0

            payload = resp.json() if resp.content else {}
            if not isinstance(payload, dict) or not payload.get("ok"):
                self.last_error = f"Telegram getUpdates API error: {payload}"
                return 0

            self.last_error = None
            updates = payload.get("result") or []
            if not isinstance(updates, list) or not updates:
                return 0

            allowed_set = set(cfg["allowed_chat_ids"])
            processed = 0
            for upd in updates:
                if not isinstance(upd, dict):
                    continue
                if "update_id" in upd:
                    try:
                        upd_id = int(upd["update_id"])
                        if upd_id + 1 > self._offset:
                            self._offset = upd_id + 1
                    except (TypeError, ValueError):
                        pass

                processed += 1
                if isinstance(upd.get("callback_query"), dict):
                    await self._handle_callback_query(
                        upd["callback_query"], http, cfg, allowed_set
                    )
                elif isinstance(upd.get("message"), dict):
                    await self._handle_message_command(
                        upd["message"], http, cfg, allowed_set
                    )

            return processed

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self.get_config(mask_secret=False)
            if not cfg["enabled"] or not cfg["bot_token"]:
                break
            t0 = time.monotonic()
            try:
                processed = await self.poll_once()
                # Prevent tight CPU loops if an upstream proxy/mock returns empty immediately
                if processed == 0 and (time.monotonic() - t0) < 0.05:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=0.05)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(0)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"TelegramApprovalPoller poll error: {self.last_error}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass

    def start(self) -> bool:
        """Start background `getUpdates` long-polling task if `enabled` and `bot_token` are set."""
        self._ensure_subscribed()
        cfg = self.get_config(mask_secret=False)
        if not cfg["enabled"] or not cfg["bot_token"]:
            return False
        if self.is_running:
            return True

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False

        self._stop_event = asyncio.Event()
        task = loop.create_task(
            self._poll_loop(), name="omnipush-telegram-approval-poller"
        )
        self._task = task
        return True

    def stop(self) -> None:
        """Signal the background polling task to stop without unsubscribing the engine listener."""
        self._stop_event.set()
        if self._task is not None:
            task = self._task
            self._task = None
            if not task.done():
                task.cancel()
                self._closing_tasks.add(task)
                task.add_done_callback(self._closing_tasks.discard)

    async def shutdown(self) -> None:
        """Cleanly cancel background polling tasks, await completion, and detach engine listener."""
        self.stop()
        if self._subscribed:
            self.engine.unsubscribe(self._on_engine_event)
            self._subscribed = False
        if self._closing_tasks:
            await asyncio.gather(*list(self._closing_tasks), return_exceptions=True)
            self._closing_tasks.clear()


class CloudflaredTunnelManager:
    """
    One-click zero-account temporary public HTTPS tunnel powered by Cloudflare Quick Tunnels
    (`cloudflared tunnel --url http://127.0.0.1:8765 --no-autoupdate`).

    Automatically updates `public_base_url` in `OmniPushStorage` when active so mobile 5G
    devices can open `/approve/{token}` links, and restores the prior `public_base_url` on stop.
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        process_factory: Optional[Callable[[List[str]], Any]] = None,
    ) -> None:
        self.storage = storage
        self._process_factory = process_factory

        self._proc: Optional[Any] = None
        self._drain_tasks: List[asyncio.Task[Any]] = []
        self.public_url: Optional[str] = None
        self._local_url: Optional[str] = None
        self._previous_public_url: Optional[str] = None
        self._last_error: Optional[str] = None
        self._custom_bin: str = ""

    @staticmethod
    def detect_cloudflared(custom_bin: str = "") -> Optional[str]:
        return detect_cloudflared(custom_bin)

    @property
    def is_running(self) -> bool:
        return self._proc is not None and getattr(self._proc, "returncode", None) is None

    def get_status(self, custom_bin: str = "") -> Dict[str, Any]:
        # Clean up stale state if process exited unexpectedly
        if self._proc is not None and getattr(self._proc, "returncode", None) is not None:
            if self.public_url is not None and not self._last_error:
                self._last_error = (
                    f"cloudflared 进程已退出 (code={self._proc.returncode})"
                )

        effective_custom = custom_bin or self._custom_bin
        bin_path = detect_cloudflared(effective_custom)
        return {
            "installed": bin_path is not None,
            "binary_path": bin_path,
            "running": self.is_running,
            "public_url": self.public_url if self.is_running else None,
            "local_url": self._local_url if self.is_running else None,
            "error": self._last_error,
            "install_hint": CLOUDFLARED_INSTALL_HINT,
        }

    async def start_tunnel(
        self,
        local_url: str = "http://127.0.0.1:8765",
        custom_bin: str = "",
        timeout: float = 15.0,
    ) -> Dict[str, Any]:
        clean_local = str(local_url or "http://127.0.0.1:8765").strip()
        if self.is_running:
            if clean_local == self._local_url and self.public_url:
                return self.get_status(custom_bin=custom_bin)
            await self.stop_tunnel()
        elif self._proc is not None:
            await self.stop_tunnel()

        self._custom_bin = str(custom_bin or "").strip()
        bin_path = detect_cloudflared(self._custom_bin)
        if bin_path is None:
            if self._process_factory is not None:
                bin_path = self._custom_bin or "cloudflared"
            else:
                self._last_error = (
                    "未检测到 cloudflared 可执行文件，请先安装 cloudflared 或指定正确路径。"
                )
                return self.get_status(custom_bin=self._custom_bin)

        cmd = [bin_path, "tunnel", "--url", clean_local, "--no-autoupdate"]
        self._last_error = None

        try:
            if self._process_factory is not None:
                maybe_proc = self._process_factory(cmd)
                proc = (
                    await maybe_proc if inspect.isawaitable(maybe_proc) else maybe_proc
                )
            else:
                creationflags = (
                    getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    if sys.platform == "win32"
                    else 0
                )
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    creationflags=creationflags,
                )
        except Exception as exc:
            self._last_error = f"启动 cloudflared 失败: {type(exc).__name__}: {exc}"
            return self.get_status(custom_bin=self._custom_bin)

        self._proc = proc
        loop = asyncio.get_running_loop()
        url_future: asyncio.Future[str] = loop.create_future()
        recent_lines: List[str] = []

        async def _drain_stream(stream: Any) -> None:
            if stream is None:
                return
            try:
                while True:
                    raw_line = await stream.readline()
                    if not raw_line:
                        break
                    text_line = (
                        raw_line.decode("utf-8", errors="replace")
                        if isinstance(raw_line, (bytes, bytearray))
                        else str(raw_line)
                    ).strip()
                    if not text_line:
                        continue
                    if len(recent_lines) < 20:
                        recent_lines.append(text_line)
                    match = TRYCLOUDFLARE_URL_RE.search(text_line)
                    if match and not url_future.done():
                        url_future.set_result(match.group(0))
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # pragma: no cover
                logger.debug(f"cloudflared stream reader stopped: {exc}")

        self._drain_tasks = [
            loop.create_task(_drain_stream(getattr(proc, "stderr", None))),
            loop.create_task(_drain_stream(getattr(proc, "stdout", None))),
        ]

        async def _watch_early_exit() -> None:
            try:
                await asyncio.gather(*self._drain_tasks, return_exceptions=True)
                wait_fn = getattr(proc, "wait", None)
                if callable(wait_fn):
                    res = wait_fn()
                    if inspect.isawaitable(res):
                        await res
                if not url_future.done():
                    snippet = " | ".join(recent_lines[-3:]) if recent_lines else "无输出"
                    url_future.set_exception(
                        RuntimeError(
                            f"cloudflared 在生成公网地址前退出: {snippet}"
                        )
                    )
            except asyncio.CancelledError:
                pass

        watcher_task = loop.create_task(_watch_early_exit())

        try:
            tunnel_url = await asyncio.wait_for(
                asyncio.shield(url_future), timeout=max(0.1, float(timeout))
            )
            watcher_task.cancel()
            await asyncio.gather(watcher_task, return_exceptions=True)
        except asyncio.TimeoutError:
            watcher_task.cancel()
            await asyncio.gather(watcher_task, return_exceptions=True)
            snippet = " | ".join(recent_lines[-3:]) if recent_lines else "等待超时"
            await self.stop_tunnel()
            self._last_error = f"等待 TryCloudflare 临时公网域名超时: {snippet}"
            return self.get_status(custom_bin=self._custom_bin)
        except Exception as exc:
            watcher_task.cancel()
            await asyncio.gather(watcher_task, return_exceptions=True)
            await self.stop_tunnel()
            self._last_error = str(exc)
            return self.get_status(custom_bin=self._custom_bin)

        prev_val = self.storage.get_setting("public_base_url", "")
        self._previous_public_url = "" if prev_val is None else str(prev_val)
        self.public_url = tunnel_url
        self._local_url = clean_local
        self._last_error = None
        self.storage.set_setting("public_base_url", tunnel_url)

        status_dict = self.get_status(custom_bin=self._custom_bin)
        status_dict["running"] = True
        status_dict["public_url"] = tunnel_url
        status_dict["local_url"] = clean_local
        return status_dict

    async def stop_tunnel(self) -> Dict[str, Any]:
        """Terminate `cloudflared` subprocess cleanly and restore prior `public_base_url`."""
        active_url = self.public_url
        prev_url = self._previous_public_url
        proc = self._proc
        self._proc = None
        self.public_url = None
        self._local_url = None
        self._previous_public_url = None

        if proc is not None:
            if getattr(proc, "returncode", None) is None:
                term_fn = getattr(proc, "terminate", None)
                if callable(term_fn):
                    try:
                        term_res = term_fn()
                        if inspect.isawaitable(term_res):
                            await term_res
                    except ProcessLookupError:
                        pass

                wait_fn = getattr(proc, "wait", None)
                if callable(wait_fn):
                    try:
                        wait_res = wait_fn()
                        if inspect.isawaitable(wait_res):
                            await asyncio.wait_for(wait_res, timeout=3.0)
                    except asyncio.TimeoutError:
                        kill_fn = getattr(proc, "kill", None)
                        if callable(kill_fn):
                            try:
                                kill_res = kill_fn()
                                if inspect.isawaitable(kill_res):
                                    await kill_res
                            except ProcessLookupError:
                                pass
                        w2 = wait_fn()
                        if inspect.isawaitable(w2):
                            await asyncio.gather(w2, return_exceptions=True)

        if self._drain_tasks:
            for t in self._drain_tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*self._drain_tasks, return_exceptions=True)
            self._drain_tasks.clear()

        if active_url is not None and prev_url is not None:
            current_url = self.storage.get_setting("public_base_url", "")
            current_str = "" if current_url is None else str(current_url)
            if current_str == active_url:
                self.storage.set_setting("public_base_url", prev_url)

        return self.get_status(custom_bin=self._custom_bin)

    async def shutdown(self) -> None:
        await self.stop_tunnel()


class TailscaleFunnelManager:
    """
    One-click permanent public HTTPS domain manager powered by Tailscale Funnel
    (`tailscale funnel --bg --yes <port>`).

    Automatically writes `https://<device>.ts.net` to `public_base_url` when enabled
    and safely restores the previous `public_base_url` when stopped (unless the user
    manually changed `public_base_url` to another custom domain in the meantime).
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        detect_fn: Optional[Callable[[str], Optional[str]]] = None,
        subprocess_runner: Optional[
            Callable[..., Awaitable[Tuple[int, str, str]]]
        ] = None,
    ) -> None:
        self.storage = storage
        self._detect_fn: Callable[[str], Optional[str]] = (
            detect_fn if detect_fn is not None else detect_tailscale
        )
        self._subprocess_runner = subprocess_runner

        self._running: bool = False
        self._public_url: str = ""
        self._dns_name: str = ""
        self._last_error: Optional[str] = None
        self._managed_prev_url: Optional[str] = None
        self._managed_set_url: Optional[str] = None
        self._custom_bin: str = ""
        self._cached_status: Dict[str, Any] = {
            "installed": False,
            "logged_in": False,
            "running": False,
            "public_url": "",
            "dns_name": "",
            "error": None,
            "install_hint": TAILSCALE_INSTALL_HINT,
        }

    def _detect(self, custom_bin: str = "") -> Optional[str]:
        try:
            params = inspect.signature(self._detect_fn).parameters
            accepts_arg = any(
                p.kind
                in (
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.VAR_POSITIONAL,
                )
                for p in params.values()
            )
        except (TypeError, ValueError):
            accepts_arg = True
        if accepts_arg:
            return self._detect_fn(custom_bin)
        return self._detect_fn()  # type: ignore[call-arg]

    async def _run_cmd(
        self, argv: List[str], timeout: float = 5.0
    ) -> Tuple[int, str, str]:
        if self._subprocess_runner is not None:
            try:
                sig = inspect.signature(self._subprocess_runner)
                has_timeout = "timeout" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD
                    for p in sig.parameters.values()
                )
            except (TypeError, ValueError):
                has_timeout = True
            res = (
                self._subprocess_runner(argv, timeout=timeout)
                if has_timeout
                else self._subprocess_runner(argv)
            )
            if inspect.isawaitable(res):
                res = await res
            rc, out, err = res
            return int(rc), str(out or ""), str(err or "")

        exec_kwargs: Dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }
        if sys.platform == "win32":
            exec_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
        proc = await asyncio.create_subprocess_exec(*argv, **exec_kwargs)
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=max(0.5, float(timeout))
            )
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass
            raise TimeoutError(f"执行 Tailscale 命令超时 ({timeout:.1f}s)")
        rc = proc.returncode if proc.returncode is not None else -1
        out_str = (
            stdout_b.decode("utf-8", errors="replace").strip()
            if isinstance(stdout_b, (bytes, bytearray))
            else str(stdout_b or "").strip()
        )
        err_str = (
            stderr_b.decode("utf-8", errors="replace").strip()
            if isinstance(stderr_b, (bytes, bytearray))
            else str(stderr_b or "").strip()
        )
        return int(rc), out_str, err_str

    def get_cached_status(self) -> Dict[str, Any]:
        """Return synchronous cached Tailscale status snapshot."""
        return dict(self._cached_status)

    async def get_status(self, custom_bin: str = "") -> Dict[str, Any]:
        """Probe local Tailscale CLI state via `tailscale status --json` and cache result."""
        effective_custom = str(custom_bin or self._custom_bin or "").strip()
        bin_path = self._detect(effective_custom)
        if not bin_path:
            st: Dict[str, Any] = {
                "installed": False,
                "logged_in": False,
                "running": False,
                "public_url": "",
                "dns_name": "",
                "error": None,
                "install_hint": TAILSCALE_INSTALL_HINT,
            }
            self._cached_status = dict(st)
            return st

        logged_in = False
        dns_name = ""
        err_msg: Optional[str] = None
        try:
            rc, stdout_str, stderr_str = await self._run_cmd(
                [bin_path, "status", "--json"], timeout=5.0
            )
            parsed: Optional[Dict[str, Any]] = None
            if stdout_str:
                try:
                    loaded = json.loads(stdout_str)
                    if isinstance(loaded, dict):
                        parsed = loaded
                except json.JSONDecodeError as exc:
                    err_msg = stderr_str or f"解析 Tailscale 状态失败：{exc}"

            if parsed is not None:
                backend_state = str(parsed.get("BackendState") or "").strip()
                logged_in = backend_state == "Running"
                self_node = (
                    parsed.get("Self")
                    if isinstance(parsed.get("Self"), dict)
                    else {}
                )
                dns_name = str(self_node.get("DNSName") or "").strip().rstrip(".")
                if rc != 0 and not logged_in and stderr_str:
                    err_msg = stderr_str
            elif rc != 0 and not err_msg:
                err_msg = (
                    stderr_str
                    or stdout_str
                    or f"Tailscale 状态检查失败 (code={rc})"
                )
        except Exception as exc:
            err_msg = f"检查 Tailscale 状态失败：{exc}"

        if dns_name:
            self._dns_name = dns_name
        elif self._dns_name and self._running:
            dns_name = self._dns_name

        stored_pub_raw = self.storage.get_setting("public_base_url", "")
        stored_pub = (
            "" if stored_pub_raw is None else str(stored_pub_raw).strip().rstrip("/")
        )
        expected_url = f"https://{dns_name}" if dns_name else ""
        is_running = bool(
            self._running
            or (expected_url and stored_pub.lower() == expected_url.lower())
        )
        public_url = expected_url if (is_running and dns_name) else ""
        if is_running and public_url:
            self._public_url = public_url
        self._last_error = err_msg

        st = {
            "installed": True,
            "logged_in": logged_in,
            "running": is_running,
            "public_url": public_url,
            "dns_name": dns_name,
            "error": err_msg,
            "install_hint": TAILSCALE_INSTALL_HINT,
        }
        self._cached_status = dict(st)
        return st

    async def start(
        self, port: int = 8765, custom_bin: str = ""
    ) -> Dict[str, Any]:
        """Enable Tailscale Funnel for `port` and persist `https://<dns_name>` into `public_base_url`."""
        if custom_bin:
            self._custom_bin = str(custom_bin).strip()
        effective_custom = str(custom_bin or self._custom_bin or "").strip()

        st = await self.get_status(custom_bin=effective_custom)
        if not st.get("installed"):
            err = "尚未检测到 Tailscale，请先安装并登录 Tailscale 后再点击开启。"
            self._last_error = err
            raise RuntimeError(err)

        dns_name = str(st.get("dns_name") or "").strip().rstrip(".")
        if not st.get("logged_in") or not dns_name:
            err = "Tailscale 尚未登录或未分配设备域名，请先在 Tailscale 客户端完成登录。"
            self._last_error = err
            raise RuntimeError(err)

        bin_path = self._detect(effective_custom)
        if not bin_path:
            err = "尚未检测到 Tailscale，请先安装并登录 Tailscale 后再点击开启。"
            self._last_error = err
            raise RuntimeError(err)

        try:
            rc, stdout_str, stderr_str = await self._run_cmd(
                [bin_path, "funnel", "--bg", "--yes", str(int(port))],
                timeout=15.0,
            )
        except Exception as exc:
            err = f"开启 Tailscale 外网访问失败：{exc}"
            self._last_error = err
            raise RuntimeError(err) from exc

        if rc != 0:
            detail = stderr_str or stdout_str or f"退出码 {rc}"
            err = f"开启 Tailscale 外网访问失败：{detail}"
            self._last_error = err
            raise RuntimeError(err)

        permanent_url = f"https://{dns_name}"
        current_pub_raw = self.storage.get_setting("public_base_url", "")
        current_pub = (
            "" if current_pub_raw is None else str(current_pub_raw).strip()
        )
        persisted_managed = str(
            self.storage.get_setting(TAILSCALE_MANAGED_URL_SETTING_KEY, "") or ""
        ).strip()
        already_managed = (
            (
                self._managed_set_url is not None
                and current_pub.rstrip("/").lower()
                == self._managed_set_url.rstrip("/").lower()
            )
            or (
                bool(persisted_managed)
                and current_pub.rstrip("/").lower()
                == persisted_managed.rstrip("/").lower()
            )
            or (current_pub.rstrip("/").lower() == permanent_url.lower())
        )
        if not already_managed:
            self._managed_prev_url = current_pub
            self.storage.set_setting(TAILSCALE_PREV_URL_SETTING_KEY, current_pub)
        elif self._managed_prev_url is None:
            saved_prev = self.storage.get_setting(
                TAILSCALE_PREV_URL_SETTING_KEY, None
            )
            if saved_prev is not None:
                self._managed_prev_url = str(saved_prev)
            else:
                self._managed_prev_url = ""
                self.storage.set_setting(TAILSCALE_PREV_URL_SETTING_KEY, "")

        self.storage.set_setting("public_base_url", permanent_url)
        self.storage.set_setting(TAILSCALE_MANAGED_URL_SETTING_KEY, permanent_url)
        self._managed_set_url = permanent_url
        self._running = True
        self._public_url = permanent_url
        self._dns_name = dns_name
        self._last_error = None

        updated = await self.get_status(custom_bin=effective_custom)
        updated["installed"] = True
        updated["logged_in"] = True
        updated["running"] = True
        updated["public_url"] = permanent_url
        updated["dns_name"] = dns_name
        updated["error"] = None
        self._cached_status = dict(updated)
        return updated

    async def stop(self, custom_bin: str = "") -> Dict[str, Any]:
        """Disable Tailscale Funnel and restore `public_base_url` if still managed by us."""
        effective_custom = str(custom_bin or self._custom_bin or "").strip()
        bin_path = self._detect(effective_custom)
        if bin_path:
            try:
                await self._run_cmd(
                    [bin_path, "funnel", "--https=443", "off"], timeout=10.0
                )
            except Exception as exc:
                logger.debug(f"Tailscale funnel stop ignored error: {exc}")

        managed_url = (
            self._managed_set_url
            or self._public_url
            or str(
                self.storage.get_setting(TAILSCALE_MANAGED_URL_SETTING_KEY, "")
                or ""
            ).strip()
        )
        if self._managed_prev_url is not None:
            prev_url = self._managed_prev_url
        else:
            raw_prev = self.storage.get_setting(TAILSCALE_PREV_URL_SETTING_KEY, "")
            prev_url = "" if raw_prev is None else str(raw_prev)

        current_pub_raw = self.storage.get_setting("public_base_url", "")
        current_pub = (
            "" if current_pub_raw is None else str(current_pub_raw).strip()
        )
        if (
            managed_url
            and current_pub.rstrip("/").lower()
            == managed_url.rstrip("/").lower()
        ):
            self.storage.set_setting("public_base_url", prev_url)

        self.storage.delete_setting(TAILSCALE_MANAGED_URL_SETTING_KEY)
        self.storage.delete_setting(TAILSCALE_PREV_URL_SETTING_KEY)

        self._running = False
        self._public_url = ""
        self._managed_set_url = None
        self._managed_prev_url = None
        self._last_error = None

        updated = await self.get_status(custom_bin=effective_custom)
        updated["running"] = False
        updated["public_url"] = ""
        self._cached_status = dict(updated)
        return updated


class RemoteAccessBridge:
    """
    Unified facade managing all NAT-free remote approval & bidirectional interactive bridges:
    1. `TelegramApprovalPoller` (outbound Telegram Bot inline buttons + long-polling)
    2. `CloudflaredTunnelManager` (one-click temporary `https://*.trycloudflare.com` tunnel)
    3. `ChatOpsRouter` + 5 domestic/community NAT-free interactive bridges:
       - `wechat_clawbot` (`WeChatClawBotBridge`)
       - `wecom_aibot` (`WeComAiBotWSBridge`)
       - `dingtalk_stream` (`DingTalkStreamBridge`)
       - `feishu_ws` (`FeishuWSBridge`)
       - `onebot_ws` (`OneBotWSBridge`)
    """

    _BRIDGE_ALIASES: Dict[str, str] = {
        "wechat": "wechat_clawbot",
        "wechat_clawbot": "wechat_clawbot",
        "clawbot": "wechat_clawbot",
        "wecom": "wecom_aibot",
        "wecom_aibot": "wecom_aibot",
        "dingtalk": "dingtalk_stream",
        "dingtalk_stream": "dingtalk_stream",
        "feishu": "feishu_ws",
        "feishu_ws": "feishu_ws",
        "lark": "feishu_ws",
        "onebot": "onebot_ws",
        "onebot_ws": "onebot_ws",
        "qq": "onebot_ws",
    }

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: ApprovalManager,
        http_client: Optional[httpx.AsyncClient] = None,
        process_factory: Optional[Callable[[List[str]], Any]] = None,
        runbook_executor: Optional[Any] = None,
        watchdog_manager: Optional[Any] = None,
        watcher_manager: Optional[Any] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.approval_manager = approval_manager

        self.telegram_poller = TelegramApprovalPoller(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            http_client=http_client,
        )
        self.telegram = self.telegram_poller

        self.tunnel_manager = CloudflaredTunnelManager(
            storage=storage,
            process_factory=process_factory,
        )
        self.tunnel = self.tunnel_manager

        self.tailscale_manager = TailscaleFunnelManager(storage=storage)

        self.chatops_router = ChatOpsRouter(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            runbook_executor=runbook_executor,
            watchdog_manager=watchdog_manager,
            watcher_manager=watcher_manager,
        )
        self.telegram_poller.chatops_router = self.chatops_router

        self.wechat_clawbot = WeChatClawBotBridge(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=self.chatops_router,
            http_client=http_client,
        )
        self.wecom_aibot = WeComAiBotWSBridge(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=self.chatops_router,
            http_client=http_client,
        )
        self.dingtalk_stream = DingTalkStreamBridge(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=self.chatops_router,
            http_client=http_client,
        )
        self.feishu_ws = FeishuWSBridge(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=self.chatops_router,
            http_client=http_client,
        )
        self.onebot_ws = OneBotWSBridge(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=self.chatops_router,
            http_client=http_client,
        )

        self._interactive_bridges: Dict[str, BaseInteractiveBridge] = {
            "wechat_clawbot": self.wechat_clawbot,
            "wecom_aibot": self.wecom_aibot,
            "dingtalk_stream": self.dingtalk_stream,
            "feishu_ws": self.feishu_ws,
            "onebot_ws": self.onebot_ws,
        }

    def attach_managers(
        self,
        *,
        runbook_executor: Optional[Any] = None,
        watchdog_manager: Optional[Any] = None,
        watcher_manager: Optional[Any] = None,
    ) -> None:
        """Wire optional runtime managers into `chatops_router` after construction."""
        if runbook_executor is not None:
            self.chatops_router.runbook_executor = runbook_executor
        if watchdog_manager is not None:
            self.chatops_router.watchdog_manager = watchdog_manager
        if watcher_manager is not None:
            self.chatops_router.watcher_manager = watcher_manager

    def get_bridge(self, bridge_name: str) -> BaseInteractiveBridge:
        canonical = self._BRIDGE_ALIASES.get(str(bridge_name or "").strip().lower())
        if not canonical or canonical not in self._interactive_bridges:
            raise KeyError(f"Unknown interactive bridge: '{bridge_name}'.")
        return self._interactive_bridges[canonical]

    def get_all_bridges_status(self) -> Dict[str, Any]:
        """Return masked config & runtime status for all 5 Stage 8 interactive bridges."""
        return {
            name: bridge.get_status()
            for name, bridge in self._interactive_bridges.items()
        }

    def update_bridge_config(
        self, bridge_name: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Update config for a named interactive bridge (or `'telegram'`), returning its status."""
        key = str(bridge_name or "").strip().lower()
        if key == "telegram":
            return self.telegram_poller.update_config(payload)
        bridge = self.get_bridge(key)
        return bridge.update_config(payload)

    def trust_last_sender(self, bridge_name: str) -> Dict[str, Any]:
        """Promote the last unverified sender for `bridge_name` into its whitelist."""
        normalized = str(bridge_name or "").strip().lower().replace("-", "_")
        if normalized in ("telegram", "tg"):
            return self.telegram_poller.trust_last_unverified_sender()
        bridge = self.get_bridge(normalized)
        return bridge.trust_last_unverified_sender()

    def get_status(self) -> Dict[str, Any]:
        """Return masked Telegram bridge, Cloudflared tunnel, Tailscale, and all interactive bridge statuses."""
        pub = self.storage.get_setting("public_base_url", "")
        return {
            "telegram": self.telegram_poller.get_status(),
            "tunnel": self.tunnel_manager.get_status(),
            "tailscale": self.tailscale_manager.get_cached_status(),
            "public_base_url": "" if pub is None else str(pub),
            "chatops_enabled": self.chatops_router.is_chatops_enabled(),
            "bridges": self.get_all_bridges_status(),
        }

    async def get_status_async(self) -> Dict[str, Any]:
        """Return full bridge status with a live async Tailscale Funnel status probe."""
        ts_st = await self.tailscale_manager.get_status()
        return {
            **self.get_status(),
            "tailscale": ts_st,
        }

    def update_telegram_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Update Telegram approval bridge config (preserving `bot_token` when `"********"`),
        start/restart/stop the poller accordingly, and return the refreshed bridge status.
        """
        self.telegram_poller.update_config(payload)
        return self.get_status()

    async def start_tunnel(
        self,
        local_url: str = "http://127.0.0.1:8765",
        custom_bin: str = "",
        timeout: float = 15.0,
    ) -> Dict[str, Any]:
        return await self.tunnel_manager.start_tunnel(
            local_url=local_url, custom_bin=custom_bin, timeout=timeout
        )

    async def stop_tunnel(self) -> Dict[str, Any]:
        return await self.tunnel_manager.stop_tunnel()

    def start(self) -> bool:
        """Auto-start Telegram poller and any enabled interactive bridges (all opt-in)."""
        started = self.telegram_poller.start()
        for bridge in self._interactive_bridges.values():
            if bridge.start():
                started = True
        return started

    async def shutdown(self) -> None:
        """Cleanly stop Telegram poller, all interactive bridges, and any running Cloudflared tunnel."""
        await self.telegram_poller.shutdown()
        for bridge in self._interactive_bridges.values():
            await bridge.shutdown()
        await self.tunnel_manager.shutdown()


__all__ = [
    "TELEGRAM_BRIDGE_SETTING_KEY",
    "CALLBACK_PREFIX",
    "CLOUDFLARED_INSTALL_HINT",
    "TAILSCALE_INSTALL_HINT",
    "detect_cloudflared",
    "detect_tailscale",
    "TelegramApprovalPoller",
    "CloudflaredTunnelManager",
    "TailscaleFunnelManager",
    "RemoteAccessBridge",
]
