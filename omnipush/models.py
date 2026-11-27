from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class MessageLevel(str, Enum):
    """Notification severity levels."""

    DEBUG = "debug"
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class MessageFormat(str, Enum):
    """Payload body formatting modes."""

    TEXT = "text"
    MARKDOWN = "markdown"
    HTML = "html"


FieldTypeLiteral = Literal[
    "text", "password", "number", "boolean", "select", "textarea"
]
ChannelCategoryLiteral = Literal["domestic", "international", "system"]
ApprovalStatusLiteral = Literal["pending", "approved", "rejected", "expired"]


class ConfigFieldSpec(BaseModel):
    """Self-describing configuration field specification for UI dynamic form rendering."""

    model_config = ConfigDict(extra="ignore")

    key: str
    label: str
    field_type: FieldTypeLiteral = "text"
    required: bool = False
    default: Any = None
    placeholder: str = ""
    description: str = ""
    options: List[Dict[str, Any]] = Field(default_factory=list)


class ChannelSpec(BaseModel):
    """Metadata and configuration schema for a registered push channel plugin."""

    model_config = ConfigDict(extra="ignore")

    channel_type: str
    display_name: str
    category: ChannelCategoryLiteral
    description: str = ""
    supports_markdown: bool = False
    supports_rich_card: bool = False
    config_fields: List[ConfigFieldSpec] = Field(default_factory=list)
    aliases: List[str] = Field(default_factory=list)


class ChannelInstance(BaseModel):
    """Configured push channel instance stored in SQLite or passed ad-hoc."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"ch_{uuid.uuid4().hex[:10]}")
    channel_type: str
    name: str = ""
    enabled: bool = True
    config: Dict[str, Any] = Field(default_factory=dict)
    fallback_channel_id: Optional[str] = None
    max_retries: int = Field(default=2, ge=0)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)

    def model_post_init(self, __context: Any) -> None:
        if not self.name:
            self.name = f"{self.channel_type}:{self.id}"


class RoutingProfile(BaseModel):
    """Smart routing profile binding primary channels, failover channels, dedup, DND, and AI hooks."""

    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    channel_ids: List[str] = Field(default_factory=list)
    failover_channel_ids: List[str] = Field(default_factory=list)
    dedup_window_seconds: int = Field(default=0, ge=0)
    respect_dnd: bool = True
    trigger_agent_on_levels: List[MessageLevel] = Field(
        default_factory=lambda: [MessageLevel.ERROR, MessageLevel.CRITICAL]
    )


class PushMessage(BaseModel):
    """Unified push message envelope accepted by OmniPushEngine and REST/MCP gateways."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:12]}")
    title: str = "有新推送消息"
    content: str
    format: MessageFormat = MessageFormat.MARKDOWN
    level: MessageLevel = MessageLevel.INFO
    url: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    channels: Optional[List[str]] = None
    profile: Optional[str] = None
    extra: Dict[str, Any] = Field(default_factory=dict)
    analyze: bool = False
    source: str = "sdk"
    created_at: str = Field(default_factory=utc_now_iso)


class ChannelDeliveryResult(BaseModel):
    """Per-channel delivery outcome for a single PushMessage."""

    model_config = ConfigDict(extra="ignore")

    channel_id: str
    channel_type: str
    success: bool
    status_code: Optional[int] = None
    error: Optional[str] = None
    latency_ms: float = 0.0
    used_fallback: bool = False
    attempts: int = 1
    raw_response: Optional[Any] = None


class PushDispatchReport(BaseModel):
    """Aggregated dispatch report returned after OmniPushEngine processes a PushMessage."""

    model_config = ConfigDict(extra="ignore")

    message_id: str
    title: str
    suppressed_by_rule: Optional[str] = None
    suppressed_by_dedup: bool = False
    dedup_count: int = 0
    queued_by_dnd: bool = False
    results: Dict[str, ChannelDeliveryResult] = Field(default_factory=dict)
    overall_success: bool = False
    agent_analysis: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)


class ApprovalRecord(BaseModel):
    """Human-in-the-loop remote approval record (reserved for Stage 2 REST & Stage 3 MCP Agent)."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"apr_{uuid.uuid4().hex[:12]}")
    token: str = Field(default_factory=lambda: secrets.token_urlsafe(24))
    title: str
    description: str = ""
    options: List[str] = Field(default_factory=lambda: ["approve", "reject"])
    status: ApprovalStatusLiteral = "pending"
    decision: Optional[str] = None
    comment: Optional[str] = None
    requester: str = "system"
    created_at: str = Field(default_factory=utc_now_iso)
    expires_at: Optional[str] = None
    decided_at: Optional[str] = None
