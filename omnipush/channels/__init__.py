from __future__ import annotations

from typing import List, Optional

# Trigger registration of all 22 channel plugins
from omnipush.channels import domestic, international, system_custom
from omnipush.channels.base import BaseChannel, CHANNEL_REGISTRY, ChannelRegistry, register_channel
from omnipush.channels.domestic import (
    DingTalkChannel,
    FeishuChannel,
    OneBotChannel,
    PushDeerChannel,
    PushPlusChannel,
    ServerChan3Channel,
    ServerChanTurboChannel,
    WeChatClawBotChannel,
    WeComAppChannel,
    WeComWebhookChannel,
    WxPusherChannel,
)
from omnipush.channels.international import (
    BarkChannel,
    DiscordChannel,
    GotifyChannel,
    NtfyChannel,
    PushoverChannel,
    SlackChannel,
    TelegramChannel,
)
from omnipush.channels.system_custom import (
    CustomWebhookChannel,
    DesktopToastChannel,
    SmtpChannel,
    VoiceSmsWebhookChannel,
)
from omnipush.models import ChannelSpec


def get_channel_plugin(name: str) -> Optional[BaseChannel]:
    """Retrieve a registered channel plugin instance by canonical type or alias."""
    return CHANNEL_REGISTRY.get(name)


def resolve_channel_type(name: str) -> Optional[str]:
    """Resolve a channel type name or alias to its canonical channel_type."""
    return CHANNEL_REGISTRY.resolve_type(name)


def list_channel_specs() -> List[ChannelSpec]:
    """Return self-describing ChannelSpec definitions for all registered channels."""
    return CHANNEL_REGISTRY.list_specs()


__all__ = [
    "BaseChannel",
    "CHANNEL_REGISTRY",
    "ChannelRegistry",
    "register_channel",
    "get_channel_plugin",
    "resolve_channel_type",
    "list_channel_specs",
    "DingTalkChannel",
    "FeishuChannel",
    "WeComWebhookChannel",
    "WeComAppChannel",
    "PushPlusChannel",
    "ServerChanTurboChannel",
    "ServerChan3Channel",
    "WxPusherChannel",
    "PushDeerChannel",
    "OneBotChannel",
    "WeChatClawBotChannel",
    "BarkChannel",
    "TelegramChannel",
    "DiscordChannel",
    "SlackChannel",
    "NtfyChannel",
    "GotifyChannel",
    "PushoverChannel",
    "SmtpChannel",
    "DesktopToastChannel",
    "CustomWebhookChannel",
    "VoiceSmsWebhookChannel",
    "domestic",
    "international",
    "system_custom",
]
