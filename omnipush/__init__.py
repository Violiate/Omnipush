from __future__ import annotations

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
from omnipush.formatter import (
    build_discord_embed,
    build_feishu_card,
    markdown_to_html,
    markdown_to_plain_text,
)
from omnipush.models import (
    ApprovalRecord,
    ChannelDeliveryResult,
    ChannelInstance,
    ChannelSpec,
    ConfigFieldSpec,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
)
from omnipush.storage import OmniPushStorage

__version__ = "2.0.0"

__all__ = [
    "__version__",
    "MessageLevel",
    "MessageFormat",
    "ConfigFieldSpec",
    "ChannelSpec",
    "ChannelInstance",
    "RoutingProfile",
    "PushMessage",
    "ChannelDeliveryResult",
    "PushDispatchReport",
    "ApprovalRecord",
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
]
