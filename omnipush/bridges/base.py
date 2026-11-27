from __future__ import annotations

import asyncio
import copy
import inspect
import logging
import re
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, AsyncIterator, Dict, List, Optional, Set, Tuple

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.bridges.base")

from omnipush.channels.base import get_shared_ssl_context
from omnipush.engine import OmniPushEngine
from omnipush.models import utc_now_iso
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.bridges.chatops import ChatOpsRouter
    from omnipush.server.approvals import ApprovalManager

SECRET_MASK = "********"


def normalize_user_ids(raw: Any) -> List[str]:
    """Normalize a list, tuple, set, scalar, or delimited string of user/chat IDs into unique strings."""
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
    for uid in items:
        if uid not in seen:
            seen.add(uid)
            deduped.append(uid)
    return deduped


def build_ws_connect_kwargs(
    connect_fn: Any,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    **extra: Any,
) -> Dict[str, Any]:
    """
    Build `websockets.connect(...)` keyword arguments compatible across both
    `websockets` legacy (`extra_headers`) and `websockets>=13` asyncio (`additional_headers`),
    while attaching TLS SSL context ONLY for `wss://` URLs.
    """
    kwargs: Dict[str, Any] = dict(extra)
    if str(url or "").strip().lower().startswith("wss://") and "ssl" not in kwargs:
        kwargs["ssl"] = get_shared_ssl_context()
    if headers:
        try:
            sig = inspect.signature(connect_fn)
            if "additional_headers" in sig.parameters:
                kwargs["additional_headers"] = headers
            elif "extra_headers" in sig.parameters:
                kwargs["extra_headers"] = headers
            else:
                kwargs["additional_headers"] = headers
        except (TypeError, ValueError):
            kwargs["additional_headers"] = headers
    return kwargs


class BaseInteractiveBridge(ABC):
    """
    Unified abstract base class for all NAT-free outbound/bidirectional interactive IM bridges.

    Enforces:
    - Opt-in default (`enabled = False`) with zero background traffic unless explicitly enabled
    - Strict fail-closed sender authorization (`is_sender_authorized`: empty whitelist denies all)
    - Secret masking (`SECRET_MASK = "********"`) and non-destructive secret preservation on update
    - Clean asyncio background task lifecycle (`start`, `stop`, `shutdown`)
    """

    bridge_name: str = "base"
    setting_key: str = ""
    secret_fields: Tuple[str, ...] = ()
    default_config: Dict[str, Any] = {
        "enabled": False,
        "allowed_user_ids": [],
    }

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: ApprovalManager,
        chatops_router: Optional[ChatOpsRouter] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.approval_manager = approval_manager
        self.chatops_router = chatops_router
        self._http_client = http_client

        self.last_error: Optional[str] = None
        self.last_unverified_sender: Optional[Dict[str, str]] = None
        self._task: Optional[asyncio.Task[None]] = None
        self._closing_tasks: Set[asyncio.Task[Any]] = set()
        self._stop_event: asyncio.Event = asyncio.Event()
        self._connected: bool = False
        self._subscribed: bool = False

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _normalize_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        """Optional subclass hook for field-specific normalization (URL trimming, bounds, etc.)."""
        return cfg

    def _has_required_credentials(self, cfg: Dict[str, Any]) -> bool:
        """Return True if the bridge has the minimum required credentials/URL to start."""
        return True

    def get_config(self, mask_secret: bool = False) -> Dict[str, Any]:
        """Load bridge configuration from SQLite settings, merged with safe opt-in defaults."""
        base = copy.deepcopy(self.default_config)
        base.setdefault("enabled", False)
        base.setdefault("allowed_user_ids", [])

        raw = (
            self.storage.get_setting(self.setting_key, default=None)
            if self.setting_key
            else None
        )
        if isinstance(raw, dict):
            for k, v in raw.items():
                if v is not None:
                    base[k] = v

        base["enabled"] = bool(base.get("enabled", False))
        base["allowed_user_ids"] = normalize_user_ids(base.get("allowed_user_ids"))
        if "allowed_group_ids" in base:
            base["allowed_group_ids"] = normalize_user_ids(base.get("allowed_group_ids"))

        for sf in self.secret_fields:
            base[sf] = str(base.get(sf) or "").strip()

        base = self._normalize_config(base)

        if mask_secret:
            masked = copy.deepcopy(base)
            for sf in self.secret_fields:
                if masked.get(sf):
                    masked[sf] = SECRET_MASK
            return masked
        return base

    def is_sender_authorized(
        self, sender_id: str, extra_ids: Optional[List[str]] = None
    ) -> bool:
        """
        Fail-closed sender authorization check against `allowed_user_ids`.
        Returns False whenever `allowed_user_ids` is empty!
        """
        cfg = self.get_config(mask_secret=False)
        allowed = set(cfg.get("allowed_user_ids") or [])
        if not allowed:
            return False

        candidates: List[str] = []
        primary = str(sender_id or "").strip()
        if primary:
            candidates.append(primary)
        for eid in extra_ids or []:
            clean = str(eid or "").strip()
            if clean:
                candidates.append(clean)

        return any(cid in allowed for cid in candidates)

    def record_unverified_sender(
        self,
        sender_id: str,
        sender_name: str = "",
        sample_text: str = "",
    ) -> None:
        """Record the latest unauthorized sender so the user can bind themselves in one click."""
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
        """Clear any recorded unverified sender."""
        self.last_unverified_sender = None

    def trust_last_unverified_sender(self) -> Dict[str, Any]:
        """Add `last_unverified_sender['user_id']` into `allowed_user_ids` and persist."""
        last = self.last_unverified_sender
        user_id = str((last or {}).get("user_id") or "").strip()
        if not user_id:
            raise ValueError(
                "还没有收到未绑定账号发来的消息，请先用手机给机器人发一句“你好”！"
            )
        merged = self.get_config(mask_secret=False)
        allowed = list(merged.get("allowed_user_ids") or [])
        if user_id not in allowed:
            allowed.append(user_id)
        merged["allowed_user_ids"] = normalize_user_ids(allowed)
        merged = self._normalize_config(merged)
        if self.setting_key:
            self.storage.set_setting(self.setting_key, merged)
        self.clear_unverified_sender()
        return {
            "ok": True,
            "bridge": self.bridge_name,
            "trusted_user_id": user_id,
            "status": self.get_status(),
        }

    def _build_security_warning(self, raw_cfg: Dict[str, Any]) -> Optional[str]:
        if raw_cfg.get("enabled") and not raw_cfg.get("allowed_user_ids"):
            return (
                "已开启机器人，但还没绑定你本人的账号。"
                "请用手机给机器人发一句“你好”，然后在下方点击「一键绑定我本人」即可！"
            )
        return None

    def get_status(self) -> Dict[str, Any]:
        """Return masked configuration alongside live runtime state and security diagnostics."""
        raw_cfg = self.get_config(mask_secret=False)
        masked_cfg = self.get_config(mask_secret=True)
        return {
            **masked_cfg,
            "bridge": self.bridge_name,
            "running": self.is_running,
            "connected": self._connected,
            "has_credentials": self._has_required_credentials(raw_cfg),
            "last_error": self.last_error,
            "security_warning": self._build_security_warning(raw_cfg),
            "last_unverified_sender": self.last_unverified_sender,
        }

    def update_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Persist updated bridge settings while preserving any secret field submitted as
        `SECRET_MASK` (`"********"`), then start/restart/stop the background task accordingly.
        """
        existing = self.get_config(mask_secret=False)
        incoming = payload if isinstance(payload, dict) else {}

        merged = copy.deepcopy(existing)
        for k, v in incoming.items():
            if k in self.secret_fields:
                if v == SECRET_MASK:
                    continue
                merged[k] = str(v or "").strip()
            elif k == "enabled":
                merged["enabled"] = bool(v)
            elif k in ("allowed_user_ids", "allowed_group_ids"):
                merged[k] = normalize_user_ids(v)
            elif v is not None:
                merged[k] = v

        merged["enabled"] = bool(merged.get("enabled", False))
        merged["allowed_user_ids"] = normalize_user_ids(merged.get("allowed_user_ids"))
        if "allowed_group_ids" in merged:
            merged["allowed_group_ids"] = normalize_user_ids(
                merged.get("allowed_group_ids")
            )
        merged = self._normalize_config(merged)

        if self.setting_key:
            self.storage.set_setting(self.setting_key, merged)
        if (
            self.last_unverified_sender
            and self.last_unverified_sender.get("user_id") in merged["allowed_user_ids"]
        ):
            self.clear_unverified_sender()
        self.last_error = None

        self.stop()
        if merged["enabled"] and self._has_required_credentials(merged):
            self.start()

        return self.get_status()

    @asynccontextmanager
    async def _borrow_client(
        self,
        explicit_client: Optional[httpx.AsyncClient] = None,
        timeout: float = 15.0,
    ) -> AsyncIterator[httpx.AsyncClient]:
        if explicit_client is not None:
            yield explicit_client
            return
        if self._http_client is not None:
            yield self._http_client
            return
        async with httpx.AsyncClient(
            timeout=float(timeout),
            verify=get_shared_ssl_context(),
        ) as temp_client:
            yield temp_client

    @abstractmethod
    async def _run_loop(self) -> None:
        """Background coroutine driving long-polling or WebSocket connection lifecycle."""

    def start(self) -> bool:
        """Start the background bridge worker if `enabled=True` and credentials are present."""
        cfg = self.get_config(mask_secret=False)
        if not cfg.get("enabled") or not self._has_required_credentials(cfg):
            return False
        if self.is_running:
            return True

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False

        self._stop_event = asyncio.Event()
        self._task = loop.create_task(
            self._run_loop(), name=f"omnipush-bridge-{self.bridge_name}"
        )
        return True

    def stop(self) -> None:
        """Signal the background bridge worker to stop and cancel any running task."""
        self._stop_event.set()
        self._connected = False
        if self._task is not None:
            task = self._task
            self._task = None
            if not task.done():
                task.cancel()
                self._closing_tasks.add(task)
                task.add_done_callback(self._closing_tasks.discard)

    async def shutdown(self) -> None:
        """Cleanly cancel background tasks, await termination, and release hooks."""
        self.stop()
        if self._closing_tasks:
            await asyncio.gather(*list(self._closing_tasks), return_exceptions=True)
            self._closing_tasks.clear()


__all__ = [
    "BaseInteractiveBridge",
    "normalize_user_ids",
    "build_ws_connect_kwargs",
]
