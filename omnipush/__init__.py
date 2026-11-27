from __future__ import annotations

import os
from pathlib import Path

DEFAULT_VERSION = "2.0.1"


def _normalize_version(raw: str) -> str:
    cleaned = str(raw or "").strip()
    if cleaned.startswith(("v", "V")) and len(cleaned) > 1 and cleaned[1].isdigit():
        cleaned = cleaned[1:]
    return cleaned


def _resolve_version() -> str:
    """Resolve runtime version with CI/container pass-through priority.

    Priority:
      1. `OMNIPUSH_VERSION` environment variable (injected by Docker/CI/Electron).
      2. `omnipush/_build_version.txt` baked during CI/Docker image build.
      3. Fallback `DEFAULT_VERSION` for raw source checkouts.
    """
    env_ver = _normalize_version(os.environ.get("OMNIPUSH_VERSION", ""))
    if env_ver:
        return env_ver

    build_file = Path(__file__).resolve().parent / "_build_version.txt"
    try:
        if build_file.is_file():
            baked = _normalize_version(build_file.read_text(encoding="utf-8"))
            if baked:
                return baked
    except OSError:
        pass

    return DEFAULT_VERSION


__version__ = _resolve_version()

from omnipush.channels import (
    BaseChannel,
    CHANNEL_REGISTRY,
    ChannelRegistry,
    get_channel_plugin,
    list_channel_specs,
    register_channel,
    resolve_channel_type,
)
from omnipush.engine import OmniPushEngine, is_in_dnd_window
from omnipush.escalation import EscalationManager
from omnipush.formatter import (
    build_discord_embed,
    build_feishu_card,
    markdown_to_html,
    markdown_to_plain_text,
)
from omnipush.media import MediaManager
from omnipush.models import (
    AppToken,
    ApprovalInputField,
    ApprovalRecord,
    ChannelDeliveryResult,
    ChannelInstance,
    ChannelSpec,
    ConfigFieldSpec,
    EscalationRecord,
    MCPGuardRule,
    MCPUpstreamConfig,
    MediaAttachment,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
    RunbookItem,
    SmtpRelayAccount,
    SmtpRelayConfig,
    SmtpRelayLog,
    SmtpRelayUpstream,
    TopicItem,
    TopicSubscriber,
    WatcherItem,
)
from omnipush.runbooks import RunbookExecutor
from omnipush.smtp_relay import SmtpRelayManager
from omnipush.storage import OmniPushStorage
from omnipush.topics import TopicManager
from omnipush.watchers import WatcherManager

__all__ = [
    "__version__",
    "MessageLevel",
    "MessageFormat",
    "ConfigFieldSpec",
    "ChannelSpec",
    "ChannelInstance",
    "MediaAttachment",
    "RoutingProfile",
    "PushMessage",
    "ChannelDeliveryResult",
    "PushDispatchReport",
    "ApprovalInputField",
    "ApprovalRecord",
    "AppToken",
    "TopicItem",
    "TopicSubscriber",
    "EscalationRecord",
    "WatcherItem",
    "RunbookItem",
    "MCPGuardRule",
    "MCPUpstreamConfig",
    "SmtpRelayConfig",
    "SmtpRelayUpstream",
    "SmtpRelayAccount",
    "SmtpRelayLog",
    "markdown_to_html",
    "markdown_to_plain_text",
    "build_discord_embed",
    "build_feishu_card",
    "OmniPushStorage",
    "BaseChannel",
    "ChannelRegistry",
    "CHANNEL_REGISTRY",
    "register_channel",
    "get_channel_plugin",
    "resolve_channel_type",
    "list_channel_specs",
    "OmniPushEngine",
    "is_in_dnd_window",
    "MediaManager",
    "EscalationManager",
    "TopicManager",
    "WatcherManager",
    "RunbookExecutor",
    "SmtpRelayManager",
]
