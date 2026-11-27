from __future__ import annotations

import asyncio
import base64
import logging
import random
import time
import uuid
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.bridges.wechat_clawbot")

from omnipush.bridges.base import SECRET_MASK, BaseInteractiveBridge, normalize_user_ids
from omnipush.engine import OmniPushEngine
from omnipush.models import ApprovalRecord, MessageFormat, MessageLevel, PushMessage
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.bridges.chatops import ChatOpsRouter
    from omnipush.server.approvals import ApprovalManager

WECHAT_CLAWBOT_SETTING_KEY = "wechat_clawbot_bridge"
DEFAULT_CLAWBOT_BASE_URL = "https://ilinkai.weixin.qq.com"
WAKE_FALLBACK_HINT = (
    "\n\n💡 请在微信对 ClawBot 回复 `1`（批准）或 `/pending` 唤醒免公网双向会话"
)


class WeChatClawBotBridge(BaseInteractiveBridge):
    """
    Personal WeChat Official ClawBot NAT-free bidirectional bridge over Tencent `ilinkai`
    HTTP/JSON long-polling (`get_bot_qrcode`, `get_qrcode_status`, `getupdates`, `sendmessage`).

    Key resilience features:
    - Caches latest `(context_token, monotonic_ts)` per `from_user_id` for replies & active pushes.
    - Never loops/retries on dormant session (`ret == -2` or missing `context_token`):
      immediately evicts expired token and optionally dispatches a wake-up notice through
      `wake_fallback_channel_id`.
    """

    bridge_name = "wechat_clawbot"
    setting_key = WECHAT_CLAWBOT_SETTING_KEY
    secret_fields = ("bot_token",)
    default_config = {
        "enabled": False,
        "base_url": DEFAULT_CLAWBOT_BASE_URL,
        "bot_token": "",
        "ilink_bot_id": "",
        "ilink_user_id": "",
        "allowed_user_ids": [],
        "wake_fallback_channel_id": "",
        "poll_timeout_seconds": 45,
    }

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: ApprovalManager,
        chatops_router: Optional[ChatOpsRouter] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        super().__init__(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=chatops_router,
            http_client=http_client,
        )
        self._cursor: str = ""
        self._context_tokens: Dict[str, Tuple[str, float]] = {}
        self._ensure_subscribed()

    @property
    def cursor(self) -> str:
        return self._cursor

    def _ensure_subscribed(self) -> None:
        if not self._subscribed:
            self.engine.subscribe(self._on_engine_event)
            self._subscribed = True

    def _normalize_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        base_url = (
            str(cfg.get("base_url") or DEFAULT_CLAWBOT_BASE_URL).strip().rstrip("/")
            or DEFAULT_CLAWBOT_BASE_URL
        )
        cfg["base_url"] = base_url
        cfg["ilink_bot_id"] = str(cfg.get("ilink_bot_id") or "").strip()
        cfg["ilink_user_id"] = str(cfg.get("ilink_user_id") or "").strip()
        cfg["wake_fallback_channel_id"] = str(
            cfg.get("wake_fallback_channel_id") or ""
        ).strip()
        try:
            timeout_s = int(cfg.get("poll_timeout_seconds", 45))
        except (TypeError, ValueError):
            timeout_s = 45
        cfg["poll_timeout_seconds"] = max(5, min(120, timeout_s))
        return cfg

    def _has_required_credentials(self, cfg: Dict[str, Any]) -> bool:
        return bool(str(cfg.get("bot_token") or "").strip())

    def get_status(self) -> Dict[str, Any]:
        st = super().get_status()
        st["has_bot_token"] = bool(self.get_config(mask_secret=False).get("bot_token"))
        st["cursor_active"] = bool(self._cursor)
        st["active_sessions"] = len(self._context_tokens)
        return st

    @staticmethod
    def _build_headers(bot_token: str = "") -> Dict[str, str]:
        """Build required `ilinkai` headers including random uint32 base64 `X-WECHAT-UIN`."""
        uin = str(random.randint(1, (1 << 32) - 1))
        uin_b64 = base64.b64encode(uin.encode("utf-8")).decode("ascii")
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "X-WECHAT-UIN": uin_b64,
        }
        tok = str(bot_token or "").strip()
        if tok:
            headers["AuthorizationType"] = "ilink_bot_token"
            headers["Authorization"] = f"Bearer {tok}"
        return headers

    def set_context_token(self, user_id: str, context_token: str) -> None:
        uid = str(user_id or "").strip()
        tok = str(context_token or "").strip()
        if uid and tok:
            self._context_tokens[uid] = (tok, time.monotonic())

    def get_context_token(self, user_id: str) -> Optional[str]:
        entry = self._context_tokens.get(str(user_id or "").strip())
        return entry[0] if entry else None

    # ------------------------------------------------------------------
    # QR Code Login Flow (for Desktop UI Modal)
    # ------------------------------------------------------------------
    async def get_qrcode(
        self, client: Optional[httpx.AsyncClient] = None
    ) -> Dict[str, Any]:
        """Fetch login QR code (`qrcode` and `qrcode_img_content`) from ilinkai."""
        cfg = self.get_config(mask_secret=False)
        url = f"{cfg['base_url']}/ilink/bot/get_bot_qrcode"
        async with self._borrow_client(explicit_client=client, timeout=15.0) as http:
            resp = await http.get(
                url,
                params={"bot_type": 3},
                headers=self._build_headers(),
            )
            if resp.status_code != 200:
                self.last_error = (
                    f"WeChat ClawBot get_bot_qrcode HTTP {resp.status_code}: {resp.text[:200]}"
                )
                return {
                    "ok": False,
                    "status_code": resp.status_code,
                    "error": self.last_error,
                }
            data = resp.json() if resp.content else {}
            if not isinstance(data, dict):
                data = {}
            self.last_error = None
            return {
                "ok": True,
                "qrcode": data.get("qrcode") or "",
                "qrcode_img_content": data.get("qrcode_img_content") or "",
                "raw": data,
            }

    async def poll_qrcode_status(
        self,
        qrcode: str,
        client: Optional[httpx.AsyncClient] = None,
    ) -> Dict[str, Any]:
        """
        Poll QR code scan status. When `status == "confirmed"`, persists credentials
        (`bot_token`, `ilink_bot_id`, `ilink_user_id`, `base_url`) and auto-whitelists
        `ilink_user_id` into `allowed_user_ids`.
        """
        qr_clean = str(qrcode or "").strip()
        if not qr_clean:
            return {"ok": False, "status": "invalid", "error": "Missing qrcode parameter."}

        cfg = self.get_config(mask_secret=False)
        url = f"{cfg['base_url']}/ilink/bot/get_qrcode_status"
        async with self._borrow_client(explicit_client=client, timeout=35.0) as http:
            resp = await http.get(
                url,
                params={"qrcode": qr_clean},
                headers=self._build_headers(),
            )
            if resp.status_code != 200:
                self.last_error = (
                    f"WeChat ClawBot get_qrcode_status HTTP {resp.status_code}: {resp.text[:200]}"
                )
                return {
                    "ok": False,
                    "status": "error",
                    "status_code": resp.status_code,
                    "error": self.last_error,
                }

            data = resp.json() if resp.content else {}
            if not isinstance(data, dict):
                data = {}

            qr_status = str(data.get("status") or "wait").strip()
            result: Dict[str, Any] = {
                "ok": True,
                "status": qr_status,
                "confirmed": qr_status == "confirmed",
            }

            if qr_status == "confirmed":
                bot_token = str(data.get("bot_token") or "").strip()
                ilink_bot_id = str(data.get("ilink_bot_id") or "").strip()
                ilink_user_id = str(data.get("ilink_user_id") or "").strip()
                returned_base = str(
                    data.get("baseurl") or data.get("base_url") or ""
                ).strip().rstrip("/")

                updated_cfg = dict(cfg)
                if bot_token:
                    updated_cfg["bot_token"] = bot_token
                if ilink_bot_id:
                    updated_cfg["ilink_bot_id"] = ilink_bot_id
                if ilink_user_id:
                    updated_cfg["ilink_user_id"] = ilink_user_id
                    allowed = list(updated_cfg.get("allowed_user_ids") or [])
                    if ilink_user_id not in allowed:
                        allowed.append(ilink_user_id)
                    updated_cfg["allowed_user_ids"] = normalize_user_ids(allowed)
                if returned_base:
                    updated_cfg["base_url"] = returned_base

                updated_cfg = self._normalize_config(updated_cfg)
                self.storage.set_setting(self.setting_key, updated_cfg)
                self.last_error = None

                if updated_cfg.get("enabled") and updated_cfg.get("bot_token"):
                    self.stop()
                    self.start()

                result.update(
                    {
                        "ilink_bot_id": updated_cfg["ilink_bot_id"],
                        "ilink_user_id": updated_cfg["ilink_user_id"],
                        "base_url": updated_cfg["base_url"],
                        "allowed_user_ids": updated_cfg["allowed_user_ids"],
                        "bot_token": SECRET_MASK if bot_token else "",
                    }
                )
            return result

    # ------------------------------------------------------------------
    # Outbound Messaging & Ret=-2 Dormant Session Wake-Fallback
    # ------------------------------------------------------------------
    async def _dispatch_wake_fallback(
        self, text: str, title: str = "微信 ClawBot 提醒"
    ) -> bool:
        cfg = self.get_config(mask_secret=False)
        fallback_channel = str(cfg.get("wake_fallback_channel_id") or "").strip()
        if not fallback_channel:
            return False

        msg = PushMessage(
            title=title or "微信 ClawBot 提醒",
            content=f"{text}{WAKE_FALLBACK_HINT}",
            format=MessageFormat.MARKDOWN,
            level=MessageLevel.WARNING,
            channels=[fallback_channel],
            source="wechat_clawbot_fallback",
            extra={
                "bypass_dedup": True,
                "bypass_rules": True,
                "skip_agent": True,
            },
        )
        try:
            report = await self.engine.dispatch(msg)
            if report is None:
                return True
            return bool(getattr(report, "overall_success", True))
        except Exception as exc:
            logger.warning(f"WeChat ClawBot wake fallback dispatch failed: {exc}")
            return False

    async def send_typing(
        self,
        to_user_id: str,
        context_token: str,
        client: Optional[httpx.AsyncClient] = None,
    ) -> bool:
        """Best-effort typing indicator before long-running operations."""
        cfg = self.get_config(mask_secret=False)
        if not cfg.get("bot_token") or not context_token:
            return False
        url = f"{cfg['base_url']}/ilink/bot/sendtyping"
        payload = {
            "ilink_user_id": to_user_id,
            "context_token": context_token,
            "status": 1,
        }
        try:
            async with self._borrow_client(explicit_client=client, timeout=8.0) as http:
                resp = await http.post(
                    url,
                    headers=self._build_headers(cfg["bot_token"]),
                    json=payload,
                )
                return resp.status_code == 200
        except Exception:
            return False

    async def send_text(
        self,
        to_user_id: str,
        text: str,
        context_token: Optional[str] = None,
        fallback_title: str = "微信 ClawBot 提醒",
        client: Optional[httpx.AsyncClient] = None,
        trigger_fallback: bool = True,
    ) -> Dict[str, Any]:
        """
        Send a text message to a WeChat user via `/ilink/bot/sendmessage`.

        If `context_token` is missing or the API returns `ret == -2` (dormant/expired session),
        evicts the cached token immediately with ZERO retry loop and triggers wake fallback.
        """
        uid = str(to_user_id or "").strip()
        cfg = self.get_config(mask_secret=False)
        ctx_tok = str(context_token or "").strip() or (self.get_context_token(uid) or "")

        if not ctx_tok:
            fb_sent = (
                await self._dispatch_wake_fallback(text, title=fallback_title)
                if trigger_fallback
                else False
            )
            return {
                "ok": False,
                "ret": -2,
                "reason": "missing_context_token",
                "fallback_sent": fb_sent,
            }

        if not cfg.get("bot_token"):
            return {
                "ok": False,
                "error": "Missing bot_token",
                "fallback_sent": False,
            }

        url = f"{cfg['base_url']}/ilink/bot/sendmessage"
        payload = {
            "msg": {
                "from_user_id": "",
                "to_user_id": uid,
                "client_id": str(uuid.uuid4()),
                "message_type": 2,
                "message_state": 2,
                "context_token": ctx_tok,
                "item_list": [
                    {
                        "type": 1,
                        "text_item": {"text": text},
                    }
                ],
            }
        }

        async with self._borrow_client(explicit_client=client, timeout=15.0) as http:
            resp = await http.post(
                url,
                headers=self._build_headers(cfg["bot_token"]),
                json=payload,
            )
            data: Dict[str, Any] = {}
            if resp.content:
                try:
                    parsed = resp.json()
                    if isinstance(parsed, dict):
                        data = parsed
                except Exception:
                    data = {"raw_text": resp.text[:300]}

            ret_code = data.get("ret", 0)
            if ret_code == -2:
                # Session expired/dormant: immediately pop token, NEVER retry in a loop!
                self._context_tokens.pop(uid, None)
                fb_sent = (
                    await self._dispatch_wake_fallback(text, title=fallback_title)
                    if trigger_fallback
                    else False
                )
                return {
                    "ok": False,
                    "ret": -2,
                    "fallback_sent": fb_sent,
                    "raw": data,
                }

            if resp.status_code != 200 or (isinstance(ret_code, int) and ret_code != 0):
                self.last_error = (
                    f"WeChat ClawBot sendmessage failed (HTTP {resp.status_code}, ret={ret_code})"
                )
                return {
                    "ok": False,
                    "ret": ret_code,
                    "status_code": resp.status_code,
                    "fallback_sent": False,
                    "raw": data,
                }

            self.last_error = None
            return {
                "ok": True,
                "ret": 0,
                "fallback_sent": False,
                "raw": data,
            }

    # ------------------------------------------------------------------
    # Long-Polling Receive Loop (`getupdates`)
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_message_text(msg: Dict[str, Any]) -> str:
        item_list = msg.get("item_list")
        parts: List[str] = []
        if isinstance(item_list, list):
            for item in item_list:
                if not isinstance(item, dict):
                    continue
                text_item = item.get("text_item")
                if isinstance(text_item, dict):
                    t = str(text_item.get("text") or "").strip()
                    if t:
                        parts.append(t)
                elif item.get("type") == 1 and item.get("text"):
                    t = str(item.get("text") or "").strip()
                    if t:
                        parts.append(t)
        if not parts and msg.get("text"):
            parts.append(str(msg.get("text") or "").strip())
        return "\n".join(parts).strip()

    async def poll_once(
        self, client: Optional[httpx.AsyncClient] = None
    ) -> int:
        """Execute a single outbound `/ilink/bot/getupdates` long-poll cycle."""
        cfg = self.get_config(mask_secret=False)
        if not cfg.get("enabled") or not cfg.get("bot_token"):
            return 0

        url = f"{cfg['base_url']}/ilink/bot/getupdates"
        poll_timeout = float(cfg.get("poll_timeout_seconds", 45))
        body = {
            "get_updates_buf": self._cursor,
            "base_info": {"channel_version": "2.4.6"},
        }

        async with self._borrow_client(
            explicit_client=client, timeout=max(45.0, poll_timeout + 5.0)
        ) as http:
            resp = await http.post(
                url,
                headers=self._build_headers(cfg["bot_token"]),
                json=body,
            )
            if resp.status_code != 200:
                self.last_error = (
                    f"WeChat ClawBot getupdates HTTP {resp.status_code}: {resp.text[:200]}"
                )
                return 0

            payload = resp.json() if resp.content else {}
            if not isinstance(payload, dict):
                return 0

            ret_code = payload.get("ret", 0)
            if isinstance(ret_code, int) and ret_code not in (0,):
                self.last_error = f"WeChat ClawBot getupdates API ret={ret_code}"
                return 0

            self.last_error = None
            self._connected = True

            new_buf = payload.get("get_updates_buf")
            if isinstance(new_buf, str) and new_buf != "":
                self._cursor = new_buf

            msgs = payload.get("msgs") or []
            if not isinstance(msgs, list) or not msgs:
                return 0

            processed = 0
            for msg in msgs:
                if not isinstance(msg, dict):
                    continue
                processed += 1
                from_user_id = str(msg.get("from_user_id") or "").strip()
                ctx_tok = str(msg.get("context_token") or "").strip()
                if from_user_id and ctx_tok:
                    self._context_tokens[from_user_id] = (ctx_tok, time.monotonic())

                text = self._extract_message_text(msg)
                if not self.is_sender_authorized(from_user_id):
                    sender_name = str(
                        msg.get("from_user_name")
                        or msg.get("sender_name")
                        or msg.get("nickname")
                        or ""
                    ).strip()
                    self.record_unverified_sender(
                        sender_id=from_user_id,
                        sender_name=sender_name,
                        sample_text=text,
                    )
                    logger.debug(
                        f"WeChat ClawBot blocked unauthorized sender: {from_user_id!r}"
                    )
                    continue

                if not text or self.chatops_router is None:
                    continue

                reply = await self.chatops_router.handle_text(
                    text,
                    sender_id=from_user_id,
                    source="wechat_clawbot",
                )
                if reply:
                    await self.send_text(
                        to_user_id=from_user_id,
                        text=reply,
                        context_token=ctx_tok or None,
                        client=http,
                    )

            return processed

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self.get_config(mask_secret=False)
            if not cfg.get("enabled") or not cfg.get("bot_token"):
                break
            t0 = time.monotonic()
            try:
                processed = await self.poll_once()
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
                self._connected = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"WeChatClawBotBridge poll error: {self.last_error}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
        self._connected = False

    # ------------------------------------------------------------------
    # Proactive Approval Notification Push on `approval.created`
    # ------------------------------------------------------------------
    @staticmethod
    def _build_approval_summary(
        record: ApprovalRecord, approval_url: Optional[str] = None
    ) -> str:
        lines = [
            f"🔔 【待人工审批】{record.title}",
            f"• 单号：{record.id}",
            f"• 发起方：{record.requester}",
            f"• 选项：{' / '.join(record.options)}",
        ]
        if record.input_fields:
            fields_desc = ", ".join(
                f"{f.label}({f.key}{'*' if f.required else ''})"
                for f in record.input_fields
            )
            lines.append(f"• 需填字段：{fields_desc}")
        if record.description:
            snippet = record.description.strip()
            if len(snippet) > 400:
                snippet = snippet[:397] + "..."
            lines.extend(["", snippet])
        if approval_url:
            low = approval_url.lower()
            if not ("://127.0.0.1" in low or "://localhost" in low or "://[::1]" in low):
                lines.append(f"\n🌐 审批页：{approval_url}")

        if record.input_fields:
            if len(record.input_fields) == 1:
                lines.append("\n💡 回复 `/input <内容>` 或 `/code <验证码>` 提交，回复 `2` 拒绝。")
            else:
                hint = " ".join(f"{f.key}=值" for f in record.input_fields)
                lines.append(f"\n💡 回复 `/input {hint}` 提交，回复 `2` 拒绝。")
        else:
            lines.append("\n💡 回复 `1` 同意 / `2` 拒绝，或 `/approve 单号 备注`。")
        return "\n".join(lines)

    async def _on_engine_event(self, event: Dict[str, Any]) -> None:
        if not isinstance(event, dict) or event.get("event") != "approval.created":
            return

        cfg = self.get_config(mask_secret=False)
        if not cfg.get("enabled") or not cfg.get("bot_token"):
            return

        allowed_users: List[str] = cfg.get("allowed_user_ids") or []
        if not allowed_users:
            return

        raw_record = event.get("approval")
        if isinstance(raw_record, ApprovalRecord):
            record = raw_record
        elif isinstance(raw_record, dict):
            record = ApprovalRecord.model_validate(raw_record)
        else:
            return

        approval_url = str(event.get("approval_url") or "").strip() or None
        summary_text = self._build_approval_summary(record, approval_url=approval_url)

        fallback_already_sent = False
        for uid in allowed_users:
            try:
                res = await self.send_text(
                    to_user_id=uid,
                    text=summary_text,
                    fallback_title=f"【待审批】{record.title}",
                    trigger_fallback=not fallback_already_sent,
                )
                if res.get("fallback_sent"):
                    fallback_already_sent = True
            except Exception as exc:
                self.last_error = f"WeChat ClawBot approval push failed: {exc}"
                logger.warning(self.last_error)

    async def shutdown(self) -> None:
        if self._subscribed:
            self.engine.unsubscribe(self._on_engine_event)
            self._subscribed = False
        await super().shutdown()


__all__ = [
    "WECHAT_CLAWBOT_SETTING_KEY",
    "DEFAULT_CLAWBOT_BASE_URL",
    "WAKE_FALLBACK_HINT",
    "WeChatClawBotBridge",
]
