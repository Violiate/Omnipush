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


class MediaAttachment(BaseModel):
    """Multimodal media attachment (image or file) associated with a PushMessage."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"med_{uuid.uuid4().hex[:12]}")
    kind: Literal["image", "file"] = "image"
    filename: str = "attachment.png"
    mime_type: str = "image/png"
    url: Optional[str] = None
    base64_data: Optional[str] = None
    local_path: Optional[str] = None
    token: Optional[str] = None
    preview_url: Optional[str] = None


class RoutingProfile(BaseModel):
    """Smart routing profile binding primary channels, failover channels, dedup, DND, escalation, and AI hooks."""

    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    channel_ids: List[str] = Field(default_factory=list)
    failover_channel_ids: List[str] = Field(default_factory=list)
    dedup_window_seconds: int = Field(default=0, ge=0)
    dedup_mode: Literal["smart", "exact"] = "smart"
    respect_dnd: bool = True
    escalation_enabled: bool = False
    escalation_ack_timeout_seconds: int = Field(default=180, ge=10)
    escalation_channel_ids: List[str] = Field(default_factory=list)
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
    attachments: List[MediaAttachment] = Field(default_factory=list)
    topic: Optional[str] = None
    require_ack: bool = False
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
    storm_buffered: bool = False
    escalation_id: Optional[str] = None
    ack_url: Optional[str] = None
    results: Dict[str, ChannelDeliveryResult] = Field(default_factory=dict)
    overall_success: bool = False
    agent_analysis: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)


class ApprovalInputField(BaseModel):
    """Dynamic form input field displayed on human approval pages or chat relays."""

    model_config = ConfigDict(extra="ignore")

    key: str
    label: str
    field_type: Literal["text", "password", "number", "select"] = "text"
    required: bool = True
    placeholder: str = ""
    options: List[str] = Field(default_factory=list)


class ApprovalRecord(BaseModel):
    """Human-in-the-loop remote approval record (supports form inputs & media attachments)."""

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
    input_fields: List[ApprovalInputField] = Field(default_factory=list)
    input_values: Dict[str, Any] = Field(default_factory=dict)
    attachment_tokens: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)
    expires_at: Optional[str] = None
    decided_at: Optional[str] = None


class AppToken(BaseModel):
    """Scoped sub-application API key with routing defaults and per-minute rate limiting."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"tok_{uuid.uuid4().hex[:10]}")
    name: str
    token: str = Field(default_factory=lambda: f"opk_{secrets.token_urlsafe(24)}")
    enabled: bool = True
    default_profile: Optional[str] = None
    allowed_channels: List[str] = Field(default_factory=list)
    allowed_topics: List[str] = Field(default_factory=list)
    rate_limit_per_minute: int = Field(default=60, ge=0)
    total_calls: int = 0
    last_used_at: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)


class TopicItem(BaseModel):
    """Pub/Sub broadcast topic supporting optional public self-subscription."""

    model_config = ConfigDict(extra="ignore")

    slug: str
    title: str
    description: str = ""
    enabled: bool = True
    allow_public_subscribe: bool = True
    invite_code: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)


class TopicSubscriber(BaseModel):
    """Individual channel endpoint subscribed to a TopicItem."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"sub_{uuid.uuid4().hex[:10]}")
    topic_slug: str
    subscriber_name: str = ""
    channel_type: str
    config: Dict[str, Any] = Field(default_factory=dict)
    unsubscribe_token: str = Field(default_factory=lambda: secrets.token_urlsafe(24))
    enabled: bool = True
    created_at: str = Field(default_factory=utc_now_iso)


class EscalationRecord(BaseModel):
    """Ack-and-escalate tracking record for unacknowledged critical/require_ack alerts."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"esc_{uuid.uuid4().hex[:12]}")
    token: str = Field(default_factory=lambda: secrets.token_urlsafe(24))
    message_id: str
    title: str
    status: Literal["pending", "acked", "escalated", "cancelled"] = "pending"
    ack_deadline_at: str
    escalated_at: Optional[str] = None
    acked_at: Optional[str] = None
    escalation_channels: List[str] = Field(default_factory=list)
    message_json: str = "{}"
    created_at: str = Field(default_factory=utc_now_iso)


WatcherTypeLiteral = Literal[
    "webpage", "json_api", "rss", "gpu_idle", "file_dir", "log_stream", "ssl_cert"
]
WatcherStatusLiteral = Literal["idle", "healthy", "triggered", "error", "paused"]


class WatcherItem(BaseModel):
    """Zero-code active watcher monitor definition and runtime state."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"wat_{uuid.uuid4().hex[:10]}")
    name: str
    watcher_type: WatcherTypeLiteral
    enabled: bool = False
    interval_seconds: int = Field(default=300, ge=15)
    config: Dict[str, Any] = Field(default_factory=dict)
    semantic_prompt: str = ""
    level: MessageLevel = MessageLevel.INFO
    profile: Optional[str] = None
    channels: Optional[List[str]] = None
    topic: Optional[str] = None
    status: WatcherStatusLiteral = "idle"
    last_check_at: Optional[str] = None
    last_trigger_at: Optional[str] = None
    last_fingerprint: Optional[str] = None
    last_excerpt: Optional[str] = None
    last_error: Optional[str] = None
    state: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class RunbookItem(BaseModel):
    """Administrator-whitelisted remediation runbook (no arbitrary shell injection)."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"rb_{uuid.uuid4().hex[:10]}")
    name: str
    description: str = ""
    enabled: bool = False
    action_type: Literal["exec_argv", "http_request"] = "exec_argv"
    exec_argv: List[str] = Field(default_factory=list)
    http_config: Dict[str, Any] = Field(default_factory=dict)
    working_dir: Optional[str] = None
    timeout_seconds: int = Field(default=30, ge=1, le=600)
    require_approval: bool = True
    verify_url: Optional[str] = None
    verify_delay_seconds: int = Field(default=3, ge=0, le=120)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class MCPGuardRule(BaseModel):
    """Tool interception rule evaluated by MCPGuardProxy on `tools/call`."""

    model_config = ConfigDict(extra="ignore")

    name: str = "高危工具拦截"
    tool_pattern: str = "*delete*,*drop*,*remove*,*exec*,*truncate*,*destroy*"
    arg_regex: str = ""
    action: Literal["require_approval", "deny", "allow"] = "require_approval"


class MCPUpstreamConfig(BaseModel):
    """Upstream MCP server protected transparently by MCPGuardProxy."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"mcp_{uuid.uuid4().hex[:10]}")
    name: str
    enabled: bool = False
    transport: Literal["stdio", "http"] = "stdio"
    command: str = ""
    args: List[str] = Field(default_factory=list)
    env: Dict[str, str] = Field(default_factory=dict)
    http_url: str = ""
    http_headers: Dict[str, str] = Field(default_factory=dict)
    rules: List[MCPGuardRule] = Field(default_factory=list)
    approval_timeout_seconds: int = Field(default=300, ge=10)
    approval_profile: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class SmtpRelayConfig(BaseModel):
    """Global listener and security configuration for the built-in SMTP Relay server."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    listen_host: str = "127.0.0.1"
    listen_port: int = Field(default=2525, ge=0, le=65535)
    tls_mode: Literal["plain", "starttls", "ssl"] = "plain"
    require_tls_for_auth: bool = False
    tls_cert_path: str = ""
    tls_key_path: str = ""
    max_message_size_mb: int = Field(default=10, ge=1, le=50)
    max_connections: int = Field(default=64, ge=1, le=512)
    auth_fail_max_attempts: int = Field(default=10, ge=3, le=100)
    banner_hostname: str = "omnipush.local"
    public_host_hint: str = ""


class SmtpRelayUpstream(BaseModel):
    """Real upstream SMTP mailbox credential managed centrally by OmniPush SMTP Relay."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"sru_{uuid.uuid4().hex[:10]}")
    name: str
    host: str
    port: int = Field(default=465, ge=1, le=65535)
    security: Literal["ssl", "starttls", "plain"] = "ssl"
    user: str = ""
    password: str = ""
    sender: str = ""
    sender_name: str = ""
    enabled: bool = True
    daily_limit: int = Field(default=0, ge=0)
    timeout_seconds: int = Field(default=20, ge=3, le=120)
    sent_today: int = 0
    sent_today_date: str = ""
    total_sent: int = 0
    total_failed: int = 0
    last_error: Optional[str] = None
    last_used_at: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class SmtpRelayAccount(BaseModel):
    """Isolated per-service SMTP sub-credential backed by PBKDF2-HMAC-SHA256 hash."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: f"sra_{uuid.uuid4().hex[:10]}")
    name: str
    username: str
    password_hash: str = ""
    password_salt: str = ""
    password_hint: str = ""
    enabled: bool = True
    upstream_ids: List[str] = Field(default_factory=list)
    routing_strategy: Literal["failover", "round_robin"] = "failover"
    delivery_mode: Literal["smtp_only", "push_only", "both"] = "smtp_only"
    push_profile: Optional[str] = None
    push_channels: List[str] = Field(default_factory=list)
    allowed_recipients: List[str] = Field(default_factory=list)
    rate_limit_per_minute: int = Field(default=20, ge=0)
    daily_limit: int = Field(default=200, ge=0)
    max_recipients_per_mail: int = Field(default=10, ge=1, le=100)
    sender_rewrite_mode: Literal[
        "rewrite_preserve_name", "rewrite_strict", "passthrough"
    ] = "rewrite_preserve_name"
    subject_prefix: str = ""
    sent_today: int = 0
    sent_today_date: str = ""
    total_sent: int = 0
    total_failed: int = 0
    last_used_at: Optional[str] = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class SmtpRelayLog(BaseModel):
    """Metadata-only audit record for every SMTP relay delivery or policy decision."""

    model_config = ConfigDict(extra="ignore")

    id: int = 0
    account_id: Optional[str] = None
    account_name: str = ""
    username: str = ""
    client_ip: str = ""
    mail_from: str = ""
    rcpt_to: List[str] = Field(default_factory=list)
    subject: str = ""
    size_bytes: int = 0
    delivery_mode: str = "smtp_only"
    upstream_id: Optional[str] = None
    upstream_name: str = ""
    status: Literal["sent", "failed", "rejected"] = "sent"
    error_message: str = ""
    duration_ms: int = 0
    created_at: str = Field(default_factory=utc_now_iso)
