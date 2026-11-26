from __future__ import annotations

import hmac
import ipaddress
import os
from typing import Any, Dict, Optional, Set

from fastapi import HTTPException, Request, status

from omnipush.channels import get_channel_plugin
from omnipush.models import ChannelInstance
from omnipush.storage import OmniPushStorage

SECRET_MASK = "********"

SENSITIVE_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "agent_api_key",
        "openai_api_key",
        "llm_api_key",
    }
)

LOOPBACK_ALIASES: frozenset[str] = frozenset(
    {
        "127.0.0.1",
        "::1",
        "localhost",
        "testclient",
        "::ffff:127.0.0.1",
    }
)


def is_sensitive_setting_key(key: str) -> bool:
    """Determine whether a global setting key stores a secret credential."""
    key_lower = str(key).strip().lower()
    return key_lower in SENSITIVE_SETTING_KEYS or key_lower.endswith(
        ("_api_key", "_secret", "_password")
    )


def mask_settings_dict(
    settings: Dict[str, Any], reveal_secrets: bool = False
) -> Dict[str, Any]:
    """Return a copy of settings with non-empty secret values replaced by SECRET_MASK."""
    if reveal_secrets:
        return dict(settings)

    masked: Dict[str, Any] = {}
    for k, v in settings.items():
        if is_sensitive_setting_key(k) and v not in (None, ""):
            masked[k] = SECRET_MASK
        else:
            masked[k] = v
    return masked


def apply_settings_update(
    storage: OmniPushStorage, incoming: Dict[str, Any]
) -> None:
    """
    Persist incoming settings into SQLite while preserving original secrets
    whenever a sensitive field is submitted as SECRET_MASK ("********").
    """
    for key, val in incoming.items():
        if is_sensitive_setting_key(key) and val == SECRET_MASK:
            existing = storage.get_setting(key, default=None)
            if existing is not None:
                continue
        storage.set_setting(key, val)


def get_password_field_keys(channel_type: str) -> Set[str]:
    """Return the set of password-typed config field keys declared on a channel's spec."""
    plugin = get_channel_plugin(channel_type)
    if plugin is None:
        return set()
    return {
        field.key
        for field in plugin.spec.config_fields
        if field.field_type == "password"
    }


def mask_channel_instance(
    channel: ChannelInstance, reveal_secrets: bool = False
) -> ChannelInstance:
    """Mask non-empty password fields in a ChannelInstance config unless `reveal_secrets=True`."""
    if reveal_secrets:
        return channel

    pwd_keys = get_password_field_keys(channel.channel_type)
    if not pwd_keys or not channel.config:
        return channel

    masked_cfg = dict(channel.config)
    changed = False
    for key in pwd_keys:
        val = masked_cfg.get(key)
        if val not in (None, ""):
            masked_cfg[key] = SECRET_MASK
            changed = True

    if not changed:
        return channel
    return channel.model_copy(update={"config": masked_cfg})


def restore_masked_channel_config(
    channel_type: str,
    incoming_config: Dict[str, Any],
    existing_config: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Restore original secret values from `existing_config` for any password field
    whose incoming value equals SECRET_MASK ("********").
    """
    merged = dict(incoming_config or {})
    if not existing_config:
        return merged

    pwd_keys = get_password_field_keys(channel_type)
    for key in pwd_keys:
        if merged.get(key) == SECRET_MASK and key in existing_config:
            merged[key] = existing_config[key]
    return merged


def resolve_configured_api_key(storage: Optional[OmniPushStorage]) -> str:
    """
    Resolve active gateway API key with priority:
    `storage.get_setting("api_key")` (when non-empty) > `OMNIPUSH_API_KEY` env var.
    """
    if storage is not None:
        db_val = storage.get_setting("api_key", default=None)
        if db_val is not None:
            db_str = str(db_val).strip()
            if db_str:
                return db_str

    env_val = os.environ.get("OMNIPUSH_API_KEY", "").strip()
    return env_val


def is_allow_local_no_auth(storage: Optional[OmniPushStorage]) -> bool:
    """Read `allow_local_no_auth` setting (defaults to True)."""
    if storage is None:
        return True
    raw = storage.get_setting("allow_local_no_auth", True)
    if isinstance(raw, str):
        return raw.strip().lower() not in ("false", "0", "no", "off")
    return bool(raw)


def is_loopback_host(host: Optional[str]) -> bool:
    """Check whether a client host string represents a local loopback interface."""
    if not host:
        return False
    cleaned = host.strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned in LOOPBACK_ALIASES:
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
        if addr.is_loopback:
            return True
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            return addr.ipv4_mapped.is_loopback
        return False
    except ValueError:
        return False


def is_loopback_request(request: Request) -> bool:
    """Determine if the incoming ASGI request originates directly from a loopback client."""
    client = request.client
    if client is None:
        return False
    return is_loopback_host(client.host)


def extract_request_api_key(request: Request) -> Optional[str]:
    """
    Extract candidate API key from:
    1) `Authorization: Bearer <key>`
    2) `X-API-Key: <key>`
    3) Query parameter `?api_key=<key>`
    """
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token

    header_key = request.headers.get("x-api-key", "").strip()
    if header_key:
        return header_key

    query_key = request.query_params.get("api_key", "").strip()
    if query_key:
        return query_key

    return None


async def verify_api_auth(request: Request) -> None:
    """
    FastAPI dependency enforcing OmniPush dual-mode local/remote authentication:
    - Local loopback requests bypass auth when `allow_local_no_auth=True`.
    - If no `api_key` is configured in DB or environment, requests are allowed.
    - Otherwise, remote requests (or all requests when `allow_local_no_auth=False`)
      must provide a matching API key compared via `hmac.compare_digest`.
    """
    storage: Optional[OmniPushStorage] = getattr(request.app.state, "storage", None)
    allow_local = is_allow_local_no_auth(storage)

    if allow_local and is_loopback_request(request):
        return

    configured_key = resolve_configured_api_key(storage)
    if not configured_key:
        return

    candidate = extract_request_api_key(request)
    if not candidate or not hmac.compare_digest(
        candidate.encode("utf-8"),
        configured_key.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: missing or invalid API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
