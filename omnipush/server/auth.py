from __future__ import annotations

import hmac
import ipaddress
import json
import os
import urllib.parse
from typing import Any, Dict, List, Optional, Set, Tuple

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
        ("_api_key", "_secret", "_password", "_token")
    ) or key_lower == "bot_token"


def _mask_nested_value(val: Any) -> Any:
    if isinstance(val, dict):
        out: Dict[str, Any] = {}
        for nk, nv in val.items():
            if is_sensitive_setting_key(nk) and nv not in (None, ""):
                out[nk] = SECRET_MASK
            else:
                out[nk] = _mask_nested_value(nv)
        return out
    return val


def _restore_nested_dict(incoming: Dict[str, Any], existing: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(incoming)
    for nk, nv in incoming.items():
        if is_sensitive_setting_key(nk) and nv == SECRET_MASK and nk in existing:
            merged[nk] = existing[nk]
        elif isinstance(nv, dict) and isinstance(existing.get(nk), dict):
            merged[nk] = _restore_nested_dict(nv, existing[nk])
    return merged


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
        elif isinstance(v, dict):
            masked[k] = _mask_nested_value(v)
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
        elif isinstance(val, dict):
            existing_dict = storage.get_setting(key, default=None)
            if isinstance(existing_dict, dict):
                val = _restore_nested_dict(val, existing_dict)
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


async def extract_request_api_key(request: Request) -> Optional[str]:
    """
    Extract candidate API key in priority order:
    1) Header `Authorization: Bearer <key>`
    2) Header `X-API-Key: <key>` or `X-Gotify-Key: <key>`
    3) URL Query parameter `?token=<key>` / `?api_key=<key>` / `?access_token=<key>` / `?key=<key>`
    4) Request Body (`POST` / `PUT` / `PATCH` / `DELETE`) via cached `await request.body()`:
       - JSON (`application/json` or leading `{`): `token`, `api_key`, `device_key`, `appToken`
       - Form (`application/x-www-form-urlencoded`): `token`, `api_key`, `device_key`, `appToken`
    """
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token

    for header_name in ("x-api-key", "x-gotify-key"):
        header_val = request.headers.get(header_name, "").strip()
        if header_val:
            return header_val

    for query_name in ("token", "api_key", "access_token", "key"):
        query_val = request.query_params.get(query_name, "").strip()
        if query_val:
            return query_val

    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        raw_bytes = await request.body()
        if raw_bytes:
            content_type = request.headers.get("content-type", "").lower()
            raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
            if "application/json" in content_type or raw_text.startswith("{"):
                try:
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, dict):
                        for field_name in ("token", "api_key", "device_key", "appToken"):
                            val = parsed.get(field_name)
                            if isinstance(val, (str, int, float)):
                                val_str = str(val).strip()
                                if val_str:
                                    return val_str
                except (json.JSONDecodeError, TypeError, ValueError):
                    pass
            elif "application/x-www-form-urlencoded" in content_type:
                qs = urllib.parse.parse_qs(raw_text, keep_blank_values=False)
                for field_name in ("token", "api_key", "device_key", "appToken"):
                    vals = qs.get(field_name)
                    if vals:
                        val_str = str(vals[0]).strip()
                        if val_str:
                            return val_str

    return None


def parse_token_and_target(
    raw_token: Optional[str],
    configured_key: Optional[str] = None,
    *,
    bypass_auth: bool = False,
) -> Tuple[bool, Optional[str]]:
    """
    Validate `raw_token` against `configured_key` and optionally extract an `@target`
    routing selector (supporting `<secret>@<profile_or_channel>` and local `@<profile_or_channel>`).

    Returns `(is_authorized, target_selector)`:
    1. If `configured_key` is set and `raw_token` matches it in full via `hmac.compare_digest`,
       returns `(True, None)` — ensuring real passwords containing `@` (e.g. `p@ssword`)
       are never mis-split.
    2. If `bypass_auth=True` or `configured_key` is empty:
       authentication passes; if `raw_token` contains `@`, extracts the suffix after the last `@`.
    3. Otherwise (remote auth required against `configured_key`):
       if `raw_token` contains `@`, splits on the last `@` into `(key_part, target_part)` and
       verifies `hmac.compare_digest(key_part, configured_key)`.
    """
    token_str = str(raw_token).strip() if raw_token is not None else ""
    cfg_key = str(configured_key).strip() if configured_key is not None else ""

    if cfg_key and token_str:
        if hmac.compare_digest(token_str.encode("utf-8"), cfg_key.encode("utf-8")):
            return True, None

    if bypass_auth or not cfg_key:
        if "@" in token_str:
            _, target_part = token_str.rsplit("@", 1)
            target_clean = target_part.strip() or None
            return True, target_clean
        return True, None

    if not token_str:
        return False, None

    if "@" in token_str:
        key_part, target_part = token_str.rsplit("@", 1)
        target_clean = target_part.strip()
        if (
            key_part
            and target_clean
            and hmac.compare_digest(key_part.encode("utf-8"), cfg_key.encode("utf-8"))
        ):
            return True, target_clean

    return False, None


def resolve_target_routing(
    target: Optional[str],
    storage: Optional[OmniPushStorage],
) -> Tuple[Optional[str], Optional[List[str]]]:
    """
    Resolve an `@target` selector into `(profile, channels)`:
    - If `target` matches a saved `RoutingProfile` name in `storage`, returns `(target, None)`.
    - Otherwise returns `(None, [channel_1, ...])` (supports comma-separated selectors).
    """
    if not target or not str(target).strip():
        return None, None
    cleaned = str(target).strip()
    if storage is not None and storage.get_profile(cleaned) is not None:
        return cleaned, None
    channels = [part.strip() for part in cleaned.split(",") if part.strip()]
    return None, (channels or None)


async def verify_api_auth(request: Request) -> None:
    """
    FastAPI dependency enforcing OmniPush dual-mode local/remote authentication:
    - Local loopback requests bypass auth when `allow_local_no_auth=True`.
    - If no `api_key` is configured in DB or environment, requests are allowed.
    - Otherwise, remote requests (or all requests when `allow_local_no_auth=False`)
      must provide a matching API key (in Header, Query, or Body) compared via `hmac.compare_digest`.
    - Also supports `key@profile_or_channel` syntax, storing any extracted selector on `request.state.auth_target`.
    """
    storage: Optional[OmniPushStorage] = getattr(request.app.state, "storage", None)
    allow_local = is_allow_local_no_auth(storage)
    bypass = allow_local and is_loopback_request(request)
    if bypass and request.method not in ("POST", "PUT", "PATCH", "DELETE") and not request.query_params:
        request.state.auth_target = None
        return

    configured_key = resolve_configured_api_key(storage)
    candidate = await extract_request_api_key(request)
    is_valid, target = parse_token_and_target(
        candidate,
        configured_key,
        bypass_auth=bypass,
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: missing or invalid API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    request.state.auth_target = target
