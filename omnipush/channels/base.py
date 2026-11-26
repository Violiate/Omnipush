from __future__ import annotations

import re
import ssl
import time
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, ClassVar, Dict, List, Optional, Type

import httpx

from omnipush.models import ChannelDeliveryResult, ChannelSpec, PushMessage

# Pre-create a shared default SSLContext so repeated httpx.AsyncClient instantiations
# on Windows do not reload the OS certificate store (~0.3ms vs ~3000ms) or block asyncio loops.
_SHARED_SSL_CONTEXT: ssl.SSLContext = ssl.create_default_context()


def get_shared_ssl_context() -> ssl.SSLContext:
    return _SHARED_SSL_CONTEXT


class BaseChannel(ABC):
    """Abstract base class for all OmniPush asynchronous notification channel plugins."""

    spec: ClassVar[ChannelSpec]

    @property
    def channel_type(self) -> str:
        return self.spec.channel_type

    @abstractmethod
    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        """Execute channel-specific async delivery."""

    async def send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient] = None,
        channel_id: str = "",
    ) -> ChannelDeliveryResult:
        """Safe wrapper around `_do_send` measuring latency and catching unexpected exceptions."""
        cid = channel_id or self.channel_type
        start = time.perf_counter()
        try:
            res = await self._do_send(msg, config, client, cid)
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            if res.latency_ms <= 0:
                res.latency_ms = elapsed_ms
            if not res.channel_id:
                res.channel_id = cid
            res.channel_type = self.channel_type
            return res
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return ChannelDeliveryResult(
                channel_id=cid,
                channel_type=self.channel_type,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
                latency_ms=elapsed_ms,
            )

    @staticmethod
    @asynccontextmanager
    async def get_http_client(
        shared_client: Optional[httpx.AsyncClient],
        timeout: float = 10.0,
        proxy: Optional[str] = None,
    ) -> AsyncIterator[httpx.AsyncClient]:
        """
        Yield the shared AsyncClient unless a custom proxy is needed or no shared client was supplied.
        """
        if shared_client is not None and not proxy:
            yield shared_client
            return

        client_kwargs: Dict[str, Any] = {
            "timeout": float(timeout),
            "verify": _SHARED_SSL_CONTEXT,
        }
        if proxy:
            client_kwargs["proxy"] = str(proxy).strip()

        async with httpx.AsyncClient(**client_kwargs) as local_client:
            yield local_client

    @staticmethod
    def parse_str_list(val: Any) -> List[str]:
        if val is None or val == "":
            return []
        if isinstance(val, (list, tuple, set)):
            return [str(x).strip() for x in val if str(x).strip()]
        return [s.strip() for s in re.split(r"[,;|]+", str(val)) if s.strip()]

    @staticmethod
    def parse_int_list(val: Any) -> List[int]:
        out: List[int] = []
        for item in BaseChannel.parse_str_list(val):
            try:
                out.append(int(item))
            except ValueError:
                continue
        return out

    @staticmethod
    def safe_json(resp: httpx.Response) -> Any:
        if not resp.content:
            return None
        try:
            return resp.json()
        except Exception:
            return resp.text


class ChannelRegistry:
    """Central registry of all channel plugins and their aliases."""

    def __init__(self) -> None:
        self._plugins: Dict[str, BaseChannel] = {}
        self._aliases: Dict[str, str] = {}

    def register(self, cls: Type[BaseChannel]) -> Type[BaseChannel]:
        instance = cls()
        canonical = instance.spec.channel_type.strip().lower()
        self._plugins[canonical] = instance
        self._aliases[canonical] = canonical
        for alias in instance.spec.aliases:
            alias_clean = alias.strip().lower()
            if alias_clean:
                self._aliases[alias_clean] = canonical
        return cls

    def resolve_type(self, name: str) -> Optional[str]:
        if not name:
            return None
        return self._aliases.get(name.strip().lower())

    def get(self, name: str) -> Optional[BaseChannel]:
        canonical = self.resolve_type(name)
        if canonical is None:
            return None
        return self._plugins.get(canonical)

    def list_specs(self) -> List[ChannelSpec]:
        return [plugin.spec for plugin in self._plugins.values()]

    def list_types(self) -> List[str]:
        return list(self._plugins.keys())

    def list_aliases(self) -> Dict[str, str]:
        return dict(self._aliases)


CHANNEL_REGISTRY = ChannelRegistry()
register_channel = CHANNEL_REGISTRY.register
