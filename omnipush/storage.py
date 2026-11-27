from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from omnipush.models import (
    AppToken,
    ApprovalInputField,
    ApprovalRecord,
    ChannelDeliveryResult,
    ChannelInstance,
    EscalationRecord,
    MCPGuardRule,
    MCPUpstreamConfig,
    MediaAttachment,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
    RunbookItem,
    SmtpRelayAccount,
    SmtpRelayLog,
    SmtpRelayUpstream,
    TopicItem,
    TopicSubscriber,
    WatcherItem,
    utc_now_iso,
)


class OmniPushStorage:
    """
    Thread-safe SQLite persistence layer for OmniPush.
    Supports WAL concurrency, atomic deduplication, DND queueing, human-in-the-loop approvals,
    and clean `.close()` teardown for Windows file-lock safety.
    """

    DEFAULT_DB_PATH = "data/omnipush.db"

    def __init__(self, db_path: Union[str, Path, None] = None) -> None:
        self.db_path = str(db_path) if db_path is not None else self.DEFAULT_DB_PATH
        self._lock = threading.RLock()

        if self.db_path != ":memory:":
            parent = Path(self.db_path).parent
            if str(parent) and str(parent) != ".":
                parent.mkdir(parents=True, exist_ok=True)

        self._conn: Optional[sqlite3.Connection] = sqlite3.connect(
            self.db_path,
            check_same_thread=False,
            timeout=30.0,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("OmniPushStorage connection has already been closed.")
        return self._conn

    @staticmethod
    def _ensure_column(
        conn: sqlite3.Connection, table: str, col_name: str, col_ddl: str
    ) -> None:
        """Idempotently add a column to an existing SQLite table if missing."""
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        existing_cols = {str(r["name"]).lower() for r in rows}
        if col_name.lower() not in existing_cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_ddl}")

    def _init_db(self) -> None:
        with self._lock:
            conn = self._require_conn()
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS channels (
                    id TEXT PRIMARY KEY,
                    channel_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    fallback_channel_id TEXT,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS profiles (
                    name TEXT PRIMARY KEY,
                    description TEXT NOT NULL DEFAULT '',
                    channel_ids_json TEXT NOT NULL DEFAULT '[]',
                    failover_channel_ids_json TEXT NOT NULL DEFAULT '[]',
                    dedup_window_seconds INTEGER NOT NULL DEFAULT 0,
                    dedup_mode TEXT NOT NULL DEFAULT 'smart',
                    respect_dnd INTEGER NOT NULL DEFAULT 1,
                    escalation_enabled INTEGER NOT NULL DEFAULT 0,
                    escalation_ack_timeout_seconds INTEGER NOT NULL DEFAULT 180,
                    escalation_channel_ids_json TEXT NOT NULL DEFAULT '[]',
                    trigger_agent_on_levels_json TEXT NOT NULL DEFAULT '["error","critical"]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS push_history (
                    message_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    format TEXT NOT NULL,
                    level TEXT NOT NULL,
                    url TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    profile TEXT,
                    source TEXT NOT NULL DEFAULT 'sdk',
                    suppressed_by_dedup INTEGER NOT NULL DEFAULT 0,
                    dedup_count INTEGER NOT NULL DEFAULT 0,
                    queued_by_dnd INTEGER NOT NULL DEFAULT 0,
                    overall_success INTEGER NOT NULL DEFAULT 0,
                    results_json TEXT NOT NULL DEFAULT '{}',
                    agent_analysis TEXT,
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    attachments_json TEXT NOT NULL DEFAULT '[]',
                    topic TEXT,
                    ack_status TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_push_history_created_at ON push_history(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_push_history_level ON push_history(level);

                CREATE TABLE IF NOT EXISTS dedup_cache (
                    fingerprint TEXT PRIMARY KEY,
                    count INTEGER NOT NULL DEFAULT 1,
                    first_seen_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    sample_title TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS dnd_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    token TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    options_json TEXT NOT NULL DEFAULT '["approve","reject"]',
                    status TEXT NOT NULL DEFAULT 'pending',
                    decision TEXT,
                    comment TEXT,
                    requester TEXT NOT NULL DEFAULT 'system',
                    input_fields_json TEXT NOT NULL DEFAULT '[]',
                    input_values_json TEXT NOT NULL DEFAULT '{}',
                    attachment_tokens_json TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    expires_at TEXT,
                    decided_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_approvals_token ON approvals(token);
                CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status);

                CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_logs_msg ON agent_logs(message_id);

                CREATE TABLE IF NOT EXISTS media_blobs (
                    token TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_media_blobs_expires ON media_blobs(expires_at);

                CREATE TABLE IF NOT EXISTS escalations (
                    id TEXT PRIMARY KEY,
                    token TEXT UNIQUE NOT NULL,
                    message_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    ack_deadline_at TEXT NOT NULL,
                    escalated_at TEXT,
                    acked_at TEXT,
                    escalation_channels_json TEXT NOT NULL DEFAULT '[]',
                    message_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_escalations_token ON escalations(token);
                CREATE INDEX IF NOT EXISTS idx_escalations_status ON escalations(status);

                CREATE TABLE IF NOT EXISTS app_tokens (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    token TEXT UNIQUE NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    default_profile TEXT,
                    allowed_channels_json TEXT NOT NULL DEFAULT '[]',
                    allowed_topics_json TEXT NOT NULL DEFAULT '[]',
                    rate_limit_per_minute INTEGER NOT NULL DEFAULT 60,
                    total_calls INTEGER NOT NULL DEFAULT 0,
                    last_used_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_app_tokens_token ON app_tokens(token);

                CREATE TABLE IF NOT EXISTS topics (
                    slug TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    allow_public_subscribe INTEGER NOT NULL DEFAULT 1,
                    invite_code TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS topic_subscribers (
                    id TEXT PRIMARY KEY,
                    topic_slug TEXT NOT NULL,
                    subscriber_name TEXT NOT NULL DEFAULT '',
                    channel_type TEXT NOT NULL,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    unsubscribe_token TEXT UNIQUE NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_topic_subs_slug ON topic_subscribers(topic_slug);
                CREATE INDEX IF NOT EXISTS idx_topic_subs_unsub ON topic_subscribers(unsubscribe_token);

                CREATE TABLE IF NOT EXISTS watchers (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    watcher_type TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    interval_seconds INTEGER NOT NULL DEFAULT 300,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    semantic_prompt TEXT NOT NULL DEFAULT '',
                    level TEXT NOT NULL DEFAULT 'info',
                    profile TEXT,
                    channels_json TEXT,
                    topic TEXT,
                    status TEXT NOT NULL DEFAULT 'idle',
                    last_check_at TEXT,
                    last_trigger_at TEXT,
                    last_fingerprint TEXT,
                    last_excerpt TEXT,
                    last_error TEXT,
                    state_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS runbooks (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 0,
                    action_type TEXT NOT NULL DEFAULT 'exec_argv',
                    exec_argv_json TEXT NOT NULL DEFAULT '[]',
                    http_config_json TEXT NOT NULL DEFAULT '{}',
                    working_dir TEXT,
                    timeout_seconds INTEGER NOT NULL DEFAULT 30,
                    require_approval INTEGER NOT NULL DEFAULT 1,
                    verify_url TEXT,
                    verify_delay_seconds INTEGER NOT NULL DEFAULT 3,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS mcp_guard_upstreams (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    transport TEXT NOT NULL DEFAULT 'stdio',
                    command TEXT NOT NULL DEFAULT '',
                    args_json TEXT NOT NULL DEFAULT '[]',
                    env_json TEXT NOT NULL DEFAULT '{}',
                    http_url TEXT NOT NULL DEFAULT '',
                    http_headers_json TEXT NOT NULL DEFAULT '{}',
                    rules_json TEXT NOT NULL DEFAULT '[]',
                    approval_timeout_seconds INTEGER NOT NULL DEFAULT 300,
                    approval_profile TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS smtp_relay_upstreams (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL DEFAULT 465,
                    security TEXT NOT NULL DEFAULT 'ssl',
                    user TEXT NOT NULL DEFAULT '',
                    password TEXT NOT NULL DEFAULT '',
                    sender TEXT NOT NULL DEFAULT '',
                    sender_name TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    daily_limit INTEGER NOT NULL DEFAULT 0,
                    timeout_seconds INTEGER NOT NULL DEFAULT 20,
                    sent_today INTEGER NOT NULL DEFAULT 0,
                    sent_today_date TEXT NOT NULL DEFAULT '',
                    total_sent INTEGER NOT NULL DEFAULT 0,
                    total_failed INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    last_used_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS smtp_relay_accounts (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    username TEXT NOT NULL,
                    password_hash TEXT NOT NULL DEFAULT '',
                    password_salt TEXT NOT NULL DEFAULT '',
                    password_hint TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    upstream_ids_json TEXT NOT NULL DEFAULT '[]',
                    routing_strategy TEXT NOT NULL DEFAULT 'failover',
                    delivery_mode TEXT NOT NULL DEFAULT 'smtp_only',
                    push_profile TEXT,
                    push_channels_json TEXT NOT NULL DEFAULT '[]',
                    allowed_recipients_json TEXT NOT NULL DEFAULT '[]',
                    rate_limit_per_minute INTEGER NOT NULL DEFAULT 20,
                    daily_limit INTEGER NOT NULL DEFAULT 200,
                    max_recipients_per_mail INTEGER NOT NULL DEFAULT 10,
                    sender_rewrite_mode TEXT NOT NULL DEFAULT 'rewrite_preserve_name',
                    subject_prefix TEXT NOT NULL DEFAULT '',
                    sent_today INTEGER NOT NULL DEFAULT 0,
                    sent_today_date TEXT NOT NULL DEFAULT '',
                    total_sent INTEGER NOT NULL DEFAULT 0,
                    total_failed INTEGER NOT NULL DEFAULT 0,
                    last_used_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_smtp_relay_accounts_username
                    ON smtp_relay_accounts(LOWER(username));

                CREATE TABLE IF NOT EXISTS smtp_relay_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT,
                    account_name TEXT NOT NULL DEFAULT '',
                    username TEXT NOT NULL DEFAULT '',
                    client_ip TEXT NOT NULL DEFAULT '',
                    mail_from TEXT NOT NULL DEFAULT '',
                    rcpt_to_json TEXT NOT NULL DEFAULT '[]',
                    subject TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    delivery_mode TEXT NOT NULL DEFAULT 'smtp_only',
                    upstream_id TEXT,
                    upstream_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'sent',
                    error_message TEXT NOT NULL DEFAULT '',
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_smtp_relay_logs_created_at
                    ON smtp_relay_logs(created_at DESC, id DESC);
                CREATE INDEX IF NOT EXISTS idx_smtp_relay_logs_account_id
                    ON smtp_relay_logs(account_id);
                """
            )

            # Idempotent schema migrations for pre-existing Stage 1~6 databases
            self._ensure_column(conn, "profiles", "dedup_mode", "TEXT NOT NULL DEFAULT 'smart'")
            self._ensure_column(conn, "profiles", "escalation_enabled", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "profiles", "escalation_ack_timeout_seconds", "INTEGER NOT NULL DEFAULT 180")
            self._ensure_column(conn, "profiles", "escalation_channel_ids_json", "TEXT NOT NULL DEFAULT '[]'")

            self._ensure_column(conn, "push_history", "attachments_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column(conn, "push_history", "topic", "TEXT")
            self._ensure_column(conn, "push_history", "ack_status", "TEXT")

            self._ensure_column(conn, "approvals", "input_fields_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column(conn, "approvals", "input_values_json", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column(conn, "approvals", "attachment_tokens_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column(conn, "approvals", "metadata_json", "TEXT NOT NULL DEFAULT '{}'")

            conn.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection and release file locks cleanly."""
        with self._lock:
            if self._conn is not None:
                try:
                    if self.db_path != ":memory:":
                        try:
                            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                        except sqlite3.Error:
                            pass
                    self._conn.close()
                finally:
                    self._conn = None

    def __enter__(self) -> "OmniPushStorage":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Global Settings CRUD
    # ------------------------------------------------------------------
    def set_setting(self, key: str, value: Any) -> None:
        serialized = json.dumps(value, ensure_ascii=False)
        now = utc_now_iso()
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, serialized, now),
            )
            conn.commit()

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row["value"])
            except json.JSONDecodeError:
                return row["value"]

    def get_all_settings(self) -> Dict[str, Any]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute("SELECT key, value FROM settings ORDER BY key").fetchall()
            out: Dict[str, Any] = {}
            for row in rows:
                try:
                    out[row["key"]] = json.loads(row["value"])
                except json.JSONDecodeError:
                    out[row["key"]] = row["value"]
            return out

    def delete_setting(self, key: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM settings WHERE key = ?", (key,))
            conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Channels CRUD
    # ------------------------------------------------------------------
    def save_channel(self, channel: ChannelInstance) -> ChannelInstance:
        now = utc_now_iso()
        updated = channel.model_copy(update={"updated_at": now})
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO channels (
                    id, channel_type, name, enabled, config_json,
                    fallback_channel_id, max_retries, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    channel_type = excluded.channel_type,
                    name = excluded.name,
                    enabled = excluded.enabled,
                    config_json = excluded.config_json,
                    fallback_channel_id = excluded.fallback_channel_id,
                    max_retries = excluded.max_retries,
                    updated_at = excluded.updated_at
                """,
                (
                    updated.id,
                    updated.channel_type,
                    updated.name,
                    1 if updated.enabled else 0,
                    json.dumps(updated.config, ensure_ascii=False),
                    updated.fallback_channel_id,
                    updated.max_retries,
                    updated.created_at,
                    updated.updated_at,
                ),
            )
            conn.commit()
        return updated

    upsert_channel = save_channel

    @staticmethod
    def _row_to_channel(row: sqlite3.Row) -> ChannelInstance:
        return ChannelInstance(
            id=row["id"],
            channel_type=row["channel_type"],
            name=row["name"],
            enabled=bool(row["enabled"]),
            config=json.loads(row["config_json"] or "{}"),
            fallback_channel_id=row["fallback_channel_id"],
            max_retries=int(row["max_retries"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_channel(self, channel_id: str) -> Optional[ChannelInstance]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM channels WHERE id = ?", (channel_id,)
            ).fetchone()
            return self._row_to_channel(row) if row else None

    def list_channels(
        self,
        enabled_only: bool = False,
        channel_type: Optional[str] = None,
    ) -> List[ChannelInstance]:
        clauses: List[str] = []
        params: List[Any] = []
        if enabled_only:
            clauses.append("enabled = 1")
        if channel_type:
            clauses.append("channel_type = ?")
            params.append(channel_type)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM channels {where_sql} ORDER BY created_at ASC, id ASC",
                params,
            ).fetchall()
            return [self._row_to_channel(r) for r in rows]

    def delete_channel(self, channel_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))
            conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Routing Profiles CRUD
    # ------------------------------------------------------------------
    def save_profile(self, profile: RoutingProfile) -> RoutingProfile:
        now = utc_now_iso()
        levels_str = [
            lvl.value if isinstance(lvl, MessageLevel) else str(lvl)
            for lvl in profile.trigger_agent_on_levels
        ]
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO profiles (
                    name, description, channel_ids_json, failover_channel_ids_json,
                    dedup_window_seconds, dedup_mode, respect_dnd,
                    escalation_enabled, escalation_ack_timeout_seconds, escalation_channel_ids_json,
                    trigger_agent_on_levels_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    description = excluded.description,
                    channel_ids_json = excluded.channel_ids_json,
                    failover_channel_ids_json = excluded.failover_channel_ids_json,
                    dedup_window_seconds = excluded.dedup_window_seconds,
                    dedup_mode = excluded.dedup_mode,
                    respect_dnd = excluded.respect_dnd,
                    escalation_enabled = excluded.escalation_enabled,
                    escalation_ack_timeout_seconds = excluded.escalation_ack_timeout_seconds,
                    escalation_channel_ids_json = excluded.escalation_channel_ids_json,
                    trigger_agent_on_levels_json = excluded.trigger_agent_on_levels_json,
                    updated_at = excluded.updated_at
                """,
                (
                    profile.name,
                    profile.description,
                    json.dumps(profile.channel_ids, ensure_ascii=False),
                    json.dumps(profile.failover_channel_ids, ensure_ascii=False),
                    profile.dedup_window_seconds,
                    profile.dedup_mode,
                    1 if profile.respect_dnd else 0,
                    1 if profile.escalation_enabled else 0,
                    int(profile.escalation_ack_timeout_seconds),
                    json.dumps(profile.escalation_channel_ids, ensure_ascii=False),
                    json.dumps(levels_str, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            conn.commit()
        return profile

    upsert_profile = save_profile

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> RoutingProfile:
        keys = set(row.keys())
        return RoutingProfile(
            name=row["name"],
            description=row["description"],
            channel_ids=json.loads(row["channel_ids_json"] or "[]"),
            failover_channel_ids=json.loads(row["failover_channel_ids_json"] or "[]"),
            dedup_window_seconds=int(row["dedup_window_seconds"]),
            dedup_mode=(row["dedup_mode"] if "dedup_mode" in keys and row["dedup_mode"] else "smart"),
            respect_dnd=bool(row["respect_dnd"]),
            escalation_enabled=bool(row["escalation_enabled"]) if "escalation_enabled" in keys else False,
            escalation_ack_timeout_seconds=(
                int(row["escalation_ack_timeout_seconds"])
                if "escalation_ack_timeout_seconds" in keys and row["escalation_ack_timeout_seconds"] is not None
                else 180
            ),
            escalation_channel_ids=(
                json.loads(row["escalation_channel_ids_json"] or "[]")
                if "escalation_channel_ids_json" in keys
                else []
            ),
            trigger_agent_on_levels=[
                MessageLevel(v)
                for v in json.loads(row["trigger_agent_on_levels_json"] or "[]")
            ],
        )

    def get_profile(self, name: str) -> Optional[RoutingProfile]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM profiles WHERE name = ?", (name,)
            ).fetchone()
            return self._row_to_profile(row) if row else None

    def list_profiles(self) -> List[RoutingProfile]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute("SELECT * FROM profiles ORDER BY name ASC").fetchall()
            return [self._row_to_profile(r) for r in rows]

    def delete_profile(self, name: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM profiles WHERE name = ?", (name,))
            conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Push History CRUD
    # ------------------------------------------------------------------
    def save_history(
        self, msg: PushMessage, report: PushDispatchReport
    ) -> None:
        results_dict = {
            cid: res.model_dump(mode="json") for cid, res in report.results.items()
        }
        # Strip inline raw base64_data before saving to history table to keep DB lightweight
        sanitized_attachments: List[Dict[str, Any]] = []
        for att in msg.attachments or []:
            dumped_att = att.model_dump(mode="json")
            if dumped_att.get("base64_data"):
                dumped_att["base64_data"] = None
            sanitized_attachments.append(dumped_att)

        ack_status: Optional[str] = None
        if report.escalation_id:
            ack_status = "pending"

        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO push_history (
                    message_id, title, content, format, level, url, tags_json,
                    profile, source, suppressed_by_dedup, dedup_count, queued_by_dnd,
                    overall_success, results_json, agent_analysis, extra_json,
                    attachments_json, topic, ack_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    suppressed_by_dedup = excluded.suppressed_by_dedup,
                    dedup_count = excluded.dedup_count,
                    queued_by_dnd = excluded.queued_by_dnd,
                    overall_success = excluded.overall_success,
                    results_json = excluded.results_json,
                    agent_analysis = COALESCE(excluded.agent_analysis, push_history.agent_analysis),
                    attachments_json = excluded.attachments_json,
                    topic = COALESCE(excluded.topic, push_history.topic),
                    ack_status = COALESCE(excluded.ack_status, push_history.ack_status)
                """,
                (
                    msg.id,
                    msg.title,
                    msg.content,
                    msg.format.value,
                    msg.level.value,
                    msg.url,
                    json.dumps(msg.tags, ensure_ascii=False),
                    msg.profile,
                    msg.source,
                    1 if report.suppressed_by_dedup else 0,
                    report.dedup_count,
                    1 if report.queued_by_dnd else 0,
                    1 if report.overall_success else 0,
                    json.dumps(results_dict, ensure_ascii=False),
                    report.agent_analysis,
                    json.dumps(msg.extra, ensure_ascii=False),
                    json.dumps(sanitized_attachments, ensure_ascii=False),
                    msg.topic,
                    ack_status,
                    report.created_at or msg.created_at,
                ),
            )
            conn.commit()

    def update_history_ack_status(self, message_id: str, ack_status: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                "UPDATE push_history SET ack_status = ? WHERE message_id = ?",
                (ack_status, message_id),
            )
            conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_history_dict(row: sqlite3.Row) -> Dict[str, Any]:
        keys = set(row.keys())
        raw_results = json.loads(row["results_json"] or "{}")
        parsed_results = {
            k: ChannelDeliveryResult.model_validate(v).model_dump(mode="json")
            for k, v in raw_results.items()
        }
        return {
            "message_id": row["message_id"],
            "title": row["title"],
            "content": row["content"],
            "format": row["format"],
            "level": row["level"],
            "url": row["url"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "profile": row["profile"],
            "source": row["source"],
            "suppressed_by_dedup": bool(row["suppressed_by_dedup"]),
            "dedup_count": int(row["dedup_count"]),
            "queued_by_dnd": bool(row["queued_by_dnd"]),
            "overall_success": bool(row["overall_success"]),
            "results": parsed_results,
            "agent_analysis": row["agent_analysis"],
            "extra": json.loads(row["extra_json"] or "{}"),
            "attachments": (
                json.loads(row["attachments_json"] or "[]")
                if "attachments_json" in keys
                else []
            ),
            "topic": row["topic"] if "topic" in keys else None,
            "ack_status": row["ack_status"] if "ack_status" in keys else None,
            "created_at": row["created_at"],
        }

    def get_history(self, message_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM push_history WHERE message_id = ?", (message_id,)
            ).fetchone()
            return self._row_to_history_dict(row) if row else None

    def _build_history_filter(
        self,
        level: Optional[str] = None,
        overall_success: Optional[bool] = None,
        source: Optional[str] = None,
        profile: Optional[str] = None,
        search: Optional[str] = None,
    ) -> Tuple[str, List[Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if level:
            lvl_val = level.value if isinstance(level, MessageLevel) else str(level)
            clauses.append("level = ?")
            params.append(lvl_val)
        if overall_success is not None:
            clauses.append("overall_success = ?")
            params.append(1 if overall_success else 0)
        if source:
            clauses.append("source = ?")
            params.append(source)
        if profile:
            clauses.append("profile = ?")
            params.append(profile)
        if search:
            clauses.append("(title LIKE ? OR content LIKE ?)")
            pattern = f"%{search}%"
            params.extend([pattern, pattern])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where_sql, params

    def list_history(
        self,
        limit: int = 50,
        offset: int = 0,
        level: Optional[str] = None,
        overall_success: Optional[bool] = None,
        source: Optional[str] = None,
        profile: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        where_sql, params = self._build_history_filter(
            level=level,
            overall_success=overall_success,
            source=source,
            profile=profile,
            search=search,
        )
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM push_history {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                [*params, int(limit), int(offset)],
            ).fetchall()
            return [self._row_to_history_dict(r) for r in rows]

    def count_history(
        self,
        level: Optional[str] = None,
        overall_success: Optional[bool] = None,
        source: Optional[str] = None,
        profile: Optional[str] = None,
        search: Optional[str] = None,
    ) -> int:
        where_sql, params = self._build_history_filter(
            level=level,
            overall_success=overall_success,
            source=source,
            profile=profile,
            search=search,
        )
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM push_history {where_sql}", params
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def update_agent_analysis(self, message_id: str, agent_analysis: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                "UPDATE push_history SET agent_analysis = ? WHERE message_id = ?",
                (agent_analysis, message_id),
            )
            conn.commit()
            return cur.rowcount > 0

    update_history_analysis = update_agent_analysis

    # ------------------------------------------------------------------
    # Deduplication Cache
    # ------------------------------------------------------------------
    def check_and_record_dedup(
        self,
        fingerprint: str,
        window_seconds: int,
        sample_title: str = "",
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, int]:
        """
        Atomically check whether `fingerprint` is a duplicate within `window_seconds`.
        Returns `(suppressed_by_dedup, current_count_in_window)`.
        """
        if window_seconds <= 0:
            return False, 0

        now = float(now_ts) if now_ts is not None else time.time()
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT count, first_seen_at FROM dedup_cache WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()

            if row is not None and (now - float(row["first_seen_at"])) < window_seconds:
                new_count = int(row["count"]) + 1
                conn.execute(
                    "UPDATE dedup_cache SET count = ?, last_seen_at = ? WHERE fingerprint = ?",
                    (new_count, now, fingerprint),
                )
                conn.commit()
                return True, new_count

            conn.execute(
                """
                INSERT INTO dedup_cache (fingerprint, count, first_seen_at, last_seen_at, sample_title)
                VALUES (?, 1, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    count = 1,
                    first_seen_at = excluded.first_seen_at,
                    last_seen_at = excluded.last_seen_at,
                    sample_title = excluded.sample_title
                """,
                (fingerprint, now, now, sample_title),
            )
            # Prune stale entries older than max(86400, window_seconds * 4)
            cutoff = now - max(86400.0, float(window_seconds) * 4.0)
            conn.execute("DELETE FROM dedup_cache WHERE last_seen_at < ?", (cutoff,))
            conn.commit()
            return False, 1

    def clear_dedup_cache(self) -> None:
        with self._lock:
            conn = self._require_conn()
            conn.execute("DELETE FROM dedup_cache")
            conn.commit()

    # ------------------------------------------------------------------
    # Do-Not-Disturb (DND) Queue
    # ------------------------------------------------------------------
    def enqueue_dnd(self, msg: PushMessage) -> int:
        payload_json = msg.model_dump_json()
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                "INSERT INTO dnd_queue (message_json, created_at) VALUES (?, ?)",
                (payload_json, msg.created_at or utc_now_iso()),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    def list_dnd_queue(self) -> List[PushMessage]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT message_json FROM dnd_queue ORDER BY id ASC"
            ).fetchall()
            return [PushMessage.model_validate_json(r["message_json"]) for r in rows]

    def count_dnd_queue(self) -> int:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute("SELECT COUNT(*) AS cnt FROM dnd_queue").fetchone()
            return int(row["cnt"]) if row else 0

    def pop_all_dnd(self) -> List[PushMessage]:
        """Atomically fetch and drain all queued DND messages."""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT message_json FROM dnd_queue ORDER BY id ASC"
            ).fetchall()
            conn.execute("DELETE FROM dnd_queue")
            conn.commit()
            return [PushMessage.model_validate_json(r["message_json"]) for r in rows]

    # ------------------------------------------------------------------
    # Approvals CRUD (Stage 2/3 Human-in-the-Loop Reserve)
    # ------------------------------------------------------------------
    def create_approval(self, record: ApprovalRecord) -> ApprovalRecord:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO approvals (
                    id, token, title, description, options_json, status,
                    decision, comment, requester,
                    input_fields_json, input_values_json, attachment_tokens_json, metadata_json,
                    created_at, expires_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.token,
                    record.title,
                    record.description,
                    json.dumps(record.options, ensure_ascii=False),
                    record.status,
                    record.decision,
                    record.comment,
                    record.requester,
                    json.dumps(
                        [f.model_dump(mode="json") for f in record.input_fields],
                        ensure_ascii=False,
                    ),
                    json.dumps(record.input_values or {}, ensure_ascii=False),
                    json.dumps(record.attachment_tokens or [], ensure_ascii=False),
                    json.dumps(record.metadata or {}, ensure_ascii=False),
                    record.created_at,
                    record.expires_at,
                    record.decided_at,
                ),
            )
            conn.commit()
        return record

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> ApprovalRecord:
        keys = set(row.keys())
        raw_fields = (
            json.loads(row["input_fields_json"] or "[]")
            if "input_fields_json" in keys
            else []
        )
        return ApprovalRecord(
            id=row["id"],
            token=row["token"],
            title=row["title"],
            description=row["description"],
            options=json.loads(row["options_json"] or '["approve","reject"]'),
            status=row["status"],
            decision=row["decision"],
            comment=row["comment"],
            requester=row["requester"],
            input_fields=[ApprovalInputField.model_validate(f) for f in raw_fields],
            input_values=(
                json.loads(row["input_values_json"] or "{}")
                if "input_values_json" in keys
                else {}
            ),
            attachment_tokens=(
                json.loads(row["attachment_tokens_json"] or "[]")
                if "attachment_tokens_json" in keys
                else []
            ),
            metadata=(
                json.loads(row["metadata_json"] or "{}")
                if "metadata_json" in keys
                else {}
            ),
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            decided_at=row["decided_at"],
        )

    def get_approval(self, approval_id: str) -> Optional[ApprovalRecord]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
            return self._row_to_approval(row) if row else None

    def get_approval_by_token(self, token: str) -> Optional[ApprovalRecord]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM approvals WHERE token = ?", (token,)
            ).fetchone()
            return self._row_to_approval(row) if row else None

    def list_approvals(
        self, status: Optional[str] = None, limit: int = 50
    ) -> List[ApprovalRecord]:
        with self._lock:
            conn = self._require_conn()
            if status:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_approval(r) for r in rows]

    def update_approval_status(
        self,
        identifier: str,
        status: str,
        decision: Optional[str] = None,
        comment: Optional[str] = None,
        by_token: bool = False,
        input_values: Optional[Dict[str, Any]] = None,
    ) -> Optional[ApprovalRecord]:
        decided_at = utc_now_iso() if status in ("approved", "rejected", "expired") else None
        col = "token" if by_token else "id"
        with self._lock:
            conn = self._require_conn()
            if input_values is not None:
                cur = conn.execute(
                    f"""
                    UPDATE approvals
                    SET status = ?, decision = ?, comment = ?, input_values_json = ?,
                        decided_at = COALESCE(?, decided_at)
                    WHERE {col} = ?
                    """,
                    (
                        status,
                        decision,
                        comment,
                        json.dumps(input_values, ensure_ascii=False),
                        decided_at,
                        identifier,
                    ),
                )
            else:
                cur = conn.execute(
                    f"""
                    UPDATE approvals
                    SET status = ?, decision = ?, comment = ?, decided_at = COALESCE(?, decided_at)
                    WHERE {col} = ?
                    """,
                    (status, decision, comment, decided_at, identifier),
                )
            conn.commit()
            if cur.rowcount == 0:
                return None
            return (
                self.get_approval_by_token(identifier)
                if by_token
                else self.get_approval(identifier)
            )

    # ------------------------------------------------------------------
    # Agent Diagnostic Logs CRUD
    # ------------------------------------------------------------------
    def add_agent_log(
        self,
        event_type: str,
        summary: str,
        message_id: Optional[str] = None,
        detail: Optional[Dict[str, Any]] = None,
    ) -> int:
        now = utc_now_iso()
        detail_str = json.dumps(detail or {}, ensure_ascii=False)
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                """
                INSERT INTO agent_logs (message_id, event_type, summary, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (message_id, event_type, summary, detail_str, now),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    save_agent_log = add_agent_log

    def list_agent_logs(
        self,
        message_id: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if message_id:
            clauses.append("message_id = ?")
            params.append(message_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM agent_logs {where_sql} ORDER BY id DESC LIMIT ?",
                [*params, int(limit)],
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "message_id": r["message_id"],
                    "event_type": r["event_type"],
                    "summary": r["summary"],
                    "detail": json.loads(r["detail_json"] or "{}"),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    # ------------------------------------------------------------------
    # Media Blobs CRUD (Stage 7 Multimodal Media Warehouse)
    # ------------------------------------------------------------------
    def save_media_blob(
        self,
        token: str,
        filename: str,
        mime_type: str,
        file_path: str,
        expires_at: str,
        created_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = created_at or utc_now_iso()
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO media_blobs (token, filename, mime_type, file_path, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(token) DO UPDATE SET
                    filename = excluded.filename,
                    mime_type = excluded.mime_type,
                    file_path = excluded.file_path,
                    expires_at = excluded.expires_at
                """,
                (token, filename, mime_type, file_path, expires_at, now),
            )
            conn.commit()
        return {
            "token": token,
            "filename": filename,
            "mime_type": mime_type,
            "file_path": file_path,
            "expires_at": expires_at,
            "created_at": now,
        }

    def get_media_blob(self, token: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM media_blobs WHERE token = ?", (token,)
            ).fetchone()
            return dict(row) if row else None

    def delete_media_blob(self, token: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM media_blobs WHERE token = ?", (token,))
            conn.commit()
            return cur.rowcount > 0

    def list_expired_media_blobs(self, now_iso: Optional[str] = None) -> List[Dict[str, Any]]:
        cutoff = now_iso or utc_now_iso()
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT * FROM media_blobs WHERE expires_at <= ?", (cutoff,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Escalations CRUD (Stage 7 Opt-in Ack & Escalation)
    # ------------------------------------------------------------------
    def create_escalation(self, record: EscalationRecord) -> EscalationRecord:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO escalations (
                    id, token, message_id, title, status, ack_deadline_at,
                    escalated_at, acked_at, escalation_channels_json, message_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.token,
                    record.message_id,
                    record.title,
                    record.status,
                    record.ack_deadline_at,
                    record.escalated_at,
                    record.acked_at,
                    json.dumps(record.escalation_channels, ensure_ascii=False),
                    record.message_json,
                    record.created_at,
                ),
            )
            conn.commit()
        return record

    @staticmethod
    def _row_to_escalation(row: sqlite3.Row) -> EscalationRecord:
        return EscalationRecord(
            id=row["id"],
            token=row["token"],
            message_id=row["message_id"],
            title=row["title"],
            status=row["status"],
            ack_deadline_at=row["ack_deadline_at"],
            escalated_at=row["escalated_at"],
            acked_at=row["acked_at"],
            escalation_channels=json.loads(row["escalation_channels_json"] or "[]"),
            message_json=row["message_json"] or "{}",
            created_at=row["created_at"],
        )

    def get_escalation(self, escalation_id: str) -> Optional[EscalationRecord]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM escalations WHERE id = ?", (escalation_id,)
            ).fetchone()
            return self._row_to_escalation(row) if row else None

    def get_escalation_by_token(self, token: str) -> Optional[EscalationRecord]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM escalations WHERE token = ?", (token,)
            ).fetchone()
            return self._row_to_escalation(row) if row else None

    def list_escalations(
        self, status: Optional[str] = None, limit: int = 100
    ) -> List[EscalationRecord]:
        with self._lock:
            conn = self._require_conn()
            if status:
                rows = conn.execute(
                    "SELECT * FROM escalations WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM escalations ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_escalation(r) for r in rows]

    def update_escalation_status(
        self,
        identifier: str,
        status: str,
        by_token: bool = False,
        acked_at: Optional[str] = None,
        escalated_at: Optional[str] = None,
    ) -> Optional[EscalationRecord]:
        col = "token" if by_token else "id"
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                f"""
                UPDATE escalations
                SET status = ?,
                    acked_at = COALESCE(?, acked_at),
                    escalated_at = COALESCE(?, escalated_at)
                WHERE {col} = ?
                """,
                (status, acked_at, escalated_at, identifier),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            return (
                self.get_escalation_by_token(identifier)
                if by_token
                else self.get_escalation(identifier)
            )

    # ------------------------------------------------------------------
    # App Tokens CRUD (Stage 7 Multi-Tenant Sub-Keys)
    # ------------------------------------------------------------------
    def save_app_token(self, app_token: AppToken) -> AppToken:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO app_tokens (
                    id, name, token, enabled, default_profile,
                    allowed_channels_json, allowed_topics_json,
                    rate_limit_per_minute, total_calls, last_used_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    enabled = excluded.enabled,
                    default_profile = excluded.default_profile,
                    allowed_channels_json = excluded.allowed_channels_json,
                    allowed_topics_json = excluded.allowed_topics_json,
                    rate_limit_per_minute = excluded.rate_limit_per_minute,
                    total_calls = excluded.total_calls,
                    last_used_at = excluded.last_used_at
                """,
                (
                    app_token.id,
                    app_token.name,
                    app_token.token,
                    1 if app_token.enabled else 0,
                    app_token.default_profile,
                    json.dumps(app_token.allowed_channels, ensure_ascii=False),
                    json.dumps(app_token.allowed_topics, ensure_ascii=False),
                    int(app_token.rate_limit_per_minute),
                    int(app_token.total_calls),
                    app_token.last_used_at,
                    app_token.created_at,
                ),
            )
            conn.commit()
        return app_token

    @staticmethod
    def _row_to_app_token(row: sqlite3.Row) -> AppToken:
        return AppToken(
            id=row["id"],
            name=row["name"],
            token=row["token"],
            enabled=bool(row["enabled"]),
            default_profile=row["default_profile"],
            allowed_channels=json.loads(row["allowed_channels_json"] or "[]"),
            allowed_topics=json.loads(row["allowed_topics_json"] or "[]"),
            rate_limit_per_minute=int(row["rate_limit_per_minute"]),
            total_calls=int(row["total_calls"]),
            last_used_at=row["last_used_at"],
            created_at=row["created_at"],
        )

    def get_app_token(self, token_id: str) -> Optional[AppToken]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM app_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            return self._row_to_app_token(row) if row else None

    def get_app_token_by_value(self, token_value: str) -> Optional[AppToken]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM app_tokens WHERE token = ?", (token_value,)
            ).fetchone()
            return self._row_to_app_token(row) if row else None

    def list_app_tokens(self) -> List[AppToken]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT * FROM app_tokens ORDER BY created_at DESC"
            ).fetchall()
            return [self._row_to_app_token(r) for r in rows]

    def delete_app_token(self, token_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM app_tokens WHERE id = ?", (token_id,))
            conn.commit()
            return cur.rowcount > 0

    def record_app_token_usage(self, token_id: str) -> None:
        now = utc_now_iso()
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                "UPDATE app_tokens SET total_calls = total_calls + 1, last_used_at = ? WHERE id = ?",
                (now, token_id),
            )
            conn.commit()

    # ------------------------------------------------------------------
    # Topics & Subscribers CRUD (Stage 7 Pub/Sub Topics)
    # ------------------------------------------------------------------
    def save_topic(self, topic: TopicItem) -> TopicItem:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO topics (
                    slug, title, description, enabled, allow_public_subscribe, invite_code, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    enabled = excluded.enabled,
                    allow_public_subscribe = excluded.allow_public_subscribe,
                    invite_code = excluded.invite_code
                """,
                (
                    topic.slug,
                    topic.title,
                    topic.description,
                    1 if topic.enabled else 0,
                    1 if topic.allow_public_subscribe else 0,
                    topic.invite_code,
                    topic.created_at,
                ),
            )
            conn.commit()
        return topic

    @staticmethod
    def _row_to_topic(row: sqlite3.Row) -> TopicItem:
        return TopicItem(
            slug=row["slug"],
            title=row["title"],
            description=row["description"],
            enabled=bool(row["enabled"]),
            allow_public_subscribe=bool(row["allow_public_subscribe"]),
            invite_code=row["invite_code"],
            created_at=row["created_at"],
        )

    def get_topic(self, slug: str) -> Optional[TopicItem]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM topics WHERE slug = ?", (slug,)
            ).fetchone()
            return self._row_to_topic(row) if row else None

    def list_topics(self) -> List[TopicItem]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT * FROM topics ORDER BY created_at DESC"
            ).fetchall()
            return [self._row_to_topic(r) for r in rows]

    def delete_topic(self, slug: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            conn.execute("DELETE FROM topic_subscribers WHERE topic_slug = ?", (slug,))
            cur = conn.execute("DELETE FROM topics WHERE slug = ?", (slug,))
            conn.commit()
            return cur.rowcount > 0

    def save_topic_subscriber(self, sub: TopicSubscriber) -> TopicSubscriber:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO topic_subscribers (
                    id, topic_slug, subscriber_name, channel_type, config_json,
                    unsubscribe_token, enabled, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    topic_slug = excluded.topic_slug,
                    subscriber_name = excluded.subscriber_name,
                    channel_type = excluded.channel_type,
                    config_json = excluded.config_json,
                    enabled = excluded.enabled
                """,
                (
                    sub.id,
                    sub.topic_slug,
                    sub.subscriber_name,
                    sub.channel_type,
                    json.dumps(sub.config, ensure_ascii=False),
                    sub.unsubscribe_token,
                    1 if sub.enabled else 0,
                    sub.created_at,
                ),
            )
            conn.commit()
        return sub

    @staticmethod
    def _row_to_topic_subscriber(row: sqlite3.Row) -> TopicSubscriber:
        return TopicSubscriber(
            id=row["id"],
            topic_slug=row["topic_slug"],
            subscriber_name=row["subscriber_name"],
            channel_type=row["channel_type"],
            config=json.loads(row["config_json"] or "{}"),
            unsubscribe_token=row["unsubscribe_token"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
        )

    def get_topic_subscriber(self, sub_id: str) -> Optional[TopicSubscriber]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM topic_subscribers WHERE id = ?", (sub_id,)
            ).fetchone()
            return self._row_to_topic_subscriber(row) if row else None

    def get_topic_subscriber_by_token(self, token: str) -> Optional[TopicSubscriber]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM topic_subscribers WHERE unsubscribe_token = ?", (token,)
            ).fetchone()
            return self._row_to_topic_subscriber(row) if row else None

    def list_topic_subscribers(
        self, topic_slug: Optional[str] = None, enabled_only: bool = False
    ) -> List[TopicSubscriber]:
        clauses: List[str] = []
        params: List[Any] = []
        if topic_slug is not None:
            clauses.append("topic_slug = ?")
            params.append(topic_slug)
        if enabled_only:
            clauses.append("enabled = 1")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM topic_subscribers {where_sql} ORDER BY created_at ASC",
                params,
            ).fetchall()
            return [self._row_to_topic_subscriber(r) for r in rows]

    def delete_topic_subscriber(self, sub_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM topic_subscribers WHERE id = ?", (sub_id,))
            conn.commit()
            return cur.rowcount > 0

    def delete_topic_subscriber_by_token(self, token: str) -> Optional[TopicSubscriber]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM topic_subscribers WHERE unsubscribe_token = ?", (token,)
            ).fetchone()
            if row is None:
                return None
            sub = self._row_to_topic_subscriber(row)
            conn.execute(
                "DELETE FROM topic_subscribers WHERE unsubscribe_token = ?", (token,)
            )
            conn.commit()
            return sub

    # ------------------------------------------------------------------
    # Watchers CRUD (Stage 9 Active Watchers)
    # ------------------------------------------------------------------
    def save_watcher(self, watcher: WatcherItem) -> WatcherItem:
        now = utc_now_iso()
        updated = watcher.model_copy(update={"updated_at": now})
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO watchers (
                    id, name, watcher_type, enabled, interval_seconds, config_json,
                    semantic_prompt, level, profile, channels_json, topic,
                    status, last_check_at, last_trigger_at, last_fingerprint,
                    last_excerpt, last_error, state_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    watcher_type = excluded.watcher_type,
                    enabled = excluded.enabled,
                    interval_seconds = excluded.interval_seconds,
                    config_json = excluded.config_json,
                    semantic_prompt = excluded.semantic_prompt,
                    level = excluded.level,
                    profile = excluded.profile,
                    channels_json = excluded.channels_json,
                    topic = excluded.topic,
                    status = excluded.status,
                    last_check_at = excluded.last_check_at,
                    last_trigger_at = excluded.last_trigger_at,
                    last_fingerprint = excluded.last_fingerprint,
                    last_excerpt = excluded.last_excerpt,
                    last_error = excluded.last_error,
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (
                    updated.id,
                    updated.name,
                    updated.watcher_type,
                    1 if updated.enabled else 0,
                    int(updated.interval_seconds),
                    json.dumps(updated.config, ensure_ascii=False),
                    updated.semantic_prompt,
                    updated.level.value if isinstance(updated.level, MessageLevel) else str(updated.level),
                    updated.profile,
                    json.dumps(updated.channels, ensure_ascii=False)
                    if updated.channels is not None
                    else None,
                    updated.topic,
                    updated.status,
                    updated.last_check_at,
                    updated.last_trigger_at,
                    updated.last_fingerprint,
                    updated.last_excerpt,
                    updated.last_error,
                    json.dumps(updated.state, ensure_ascii=False),
                    updated.created_at,
                    updated.updated_at,
                ),
            )
            conn.commit()
        return updated

    @staticmethod
    def _row_to_watcher(row: sqlite3.Row) -> WatcherItem:
        raw_ch = row["channels_json"]
        channels = json.loads(raw_ch) if raw_ch is not None else None
        return WatcherItem(
            id=row["id"],
            name=row["name"],
            watcher_type=row["watcher_type"],
            enabled=bool(row["enabled"]),
            interval_seconds=int(row["interval_seconds"]),
            config=json.loads(row["config_json"] or "{}"),
            semantic_prompt=row["semantic_prompt"] or "",
            level=MessageLevel(row["level"] or "info"),
            profile=row["profile"],
            channels=channels,
            topic=row["topic"],
            status=row["status"] or "idle",
            last_check_at=row["last_check_at"],
            last_trigger_at=row["last_trigger_at"],
            last_fingerprint=row["last_fingerprint"],
            last_excerpt=row["last_excerpt"],
            last_error=row["last_error"],
            state=json.loads(row["state_json"] or "{}"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_watcher(self, watcher_id: str) -> Optional[WatcherItem]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM watchers WHERE id = ?", (watcher_id,)
            ).fetchone()
            return self._row_to_watcher(row) if row else None

    def list_watchers(self, enabled_only: bool = False) -> List[WatcherItem]:
        where_sql = "WHERE enabled = 1" if enabled_only else ""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM watchers {where_sql} ORDER BY created_at DESC"
            ).fetchall()
            return [self._row_to_watcher(r) for r in rows]

    def delete_watcher(self, watcher_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM watchers WHERE id = ?", (watcher_id,))
            conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Runbooks CRUD (Stage 10 Whitelisted Auto-Remediation)
    # ------------------------------------------------------------------
    def save_runbook(self, runbook: RunbookItem) -> RunbookItem:
        now = utc_now_iso()
        updated = runbook.model_copy(update={"updated_at": now})
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO runbooks (
                    id, name, description, enabled, action_type, exec_argv_json,
                    http_config_json, working_dir, timeout_seconds, require_approval,
                    verify_url, verify_delay_seconds, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    enabled = excluded.enabled,
                    action_type = excluded.action_type,
                    exec_argv_json = excluded.exec_argv_json,
                    http_config_json = excluded.http_config_json,
                    working_dir = excluded.working_dir,
                    timeout_seconds = excluded.timeout_seconds,
                    require_approval = excluded.require_approval,
                    verify_url = excluded.verify_url,
                    verify_delay_seconds = excluded.verify_delay_seconds,
                    updated_at = excluded.updated_at
                """,
                (
                    updated.id,
                    updated.name,
                    updated.description,
                    1 if updated.enabled else 0,
                    updated.action_type,
                    json.dumps(updated.exec_argv, ensure_ascii=False),
                    json.dumps(updated.http_config, ensure_ascii=False),
                    updated.working_dir,
                    int(updated.timeout_seconds),
                    1 if updated.require_approval else 0,
                    updated.verify_url,
                    int(updated.verify_delay_seconds),
                    updated.created_at,
                    updated.updated_at,
                ),
            )
            conn.commit()
        return updated

    @staticmethod
    def _row_to_runbook(row: sqlite3.Row) -> RunbookItem:
        return RunbookItem(
            id=row["id"],
            name=row["name"],
            description=row["description"] or "",
            enabled=bool(row["enabled"]),
            action_type=row["action_type"] or "exec_argv",
            exec_argv=json.loads(row["exec_argv_json"] or "[]"),
            http_config=json.loads(row["http_config_json"] or "{}"),
            working_dir=row["working_dir"],
            timeout_seconds=int(row["timeout_seconds"]),
            require_approval=bool(row["require_approval"]),
            verify_url=row["verify_url"],
            verify_delay_seconds=int(row["verify_delay_seconds"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_runbook(self, runbook_id: str) -> Optional[RunbookItem]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM runbooks WHERE id = ?", (runbook_id,)
            ).fetchone()
            return self._row_to_runbook(row) if row else None

    def list_runbooks(self, enabled_only: bool = False) -> List[RunbookItem]:
        where_sql = "WHERE enabled = 1" if enabled_only else ""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM runbooks {where_sql} ORDER BY created_at DESC"
            ).fetchall()
            return [self._row_to_runbook(r) for r in rows]

    def delete_runbook(self, runbook_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM runbooks WHERE id = ?", (runbook_id,))
            conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # MCP Guard Upstreams CRUD (Stage 10 MCP Security Guard Proxy)
    # ------------------------------------------------------------------
    def save_mcp_upstream(self, upstream: MCPUpstreamConfig) -> MCPUpstreamConfig:
        now = utc_now_iso()
        updated = upstream.model_copy(update={"updated_at": now})
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO mcp_guard_upstreams (
                    id, name, enabled, transport, command, args_json, env_json,
                    http_url, http_headers_json, rules_json,
                    approval_timeout_seconds, approval_profile, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    enabled = excluded.enabled,
                    transport = excluded.transport,
                    command = excluded.command,
                    args_json = excluded.args_json,
                    env_json = excluded.env_json,
                    http_url = excluded.http_url,
                    http_headers_json = excluded.http_headers_json,
                    rules_json = excluded.rules_json,
                    approval_timeout_seconds = excluded.approval_timeout_seconds,
                    approval_profile = excluded.approval_profile,
                    updated_at = excluded.updated_at
                """,
                (
                    updated.id,
                    updated.name,
                    1 if updated.enabled else 0,
                    updated.transport,
                    updated.command,
                    json.dumps(updated.args, ensure_ascii=False),
                    json.dumps(updated.env, ensure_ascii=False),
                    updated.http_url,
                    json.dumps(updated.http_headers, ensure_ascii=False),
                    json.dumps(
                        [r.model_dump(mode="json") for r in updated.rules],
                        ensure_ascii=False,
                    ),
                    int(updated.approval_timeout_seconds),
                    updated.approval_profile,
                    updated.created_at,
                    updated.updated_at,
                ),
            )
            conn.commit()
        return updated

    @staticmethod
    def _row_to_mcp_upstream(row: sqlite3.Row) -> MCPUpstreamConfig:
        raw_rules = json.loads(row["rules_json"] or "[]")
        return MCPUpstreamConfig(
            id=row["id"],
            name=row["name"],
            enabled=bool(row["enabled"]),
            transport=row["transport"] or "stdio",
            command=row["command"] or "",
            args=json.loads(row["args_json"] or "[]"),
            env=json.loads(row["env_json"] or "{}"),
            http_url=row["http_url"] or "",
            http_headers=json.loads(row["http_headers_json"] or "{}"),
            rules=[MCPGuardRule.model_validate(r) for r in raw_rules],
            approval_timeout_seconds=int(row["approval_timeout_seconds"]),
            approval_profile=row["approval_profile"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_mcp_upstream(self, upstream_id: str) -> Optional[MCPUpstreamConfig]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM mcp_guard_upstreams WHERE id = ?", (upstream_id,)
            ).fetchone()
            return self._row_to_mcp_upstream(row) if row else None

    def list_mcp_upstreams(self, enabled_only: bool = False) -> List[MCPUpstreamConfig]:
        where_sql = "WHERE enabled = 1" if enabled_only else ""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM mcp_guard_upstreams {where_sql} ORDER BY created_at DESC"
            ).fetchall()
            return [self._row_to_mcp_upstream(r) for r in rows]

    def delete_mcp_upstream(self, upstream_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                "DELETE FROM mcp_guard_upstreams WHERE id = ?", (upstream_id,)
            )
            conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Stage 13: SMTP Relay Upstreams, Sub-Accounts & Audit Logs
    # ------------------------------------------------------------------
    def save_smtp_relay_upstream(
        self, upstream: SmtpRelayUpstream
    ) -> SmtpRelayUpstream:
        now = utc_now_iso()
        updated = upstream.model_copy(update={"updated_at": now})
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO smtp_relay_upstreams (
                    id, name, host, port, security, user, password, sender, sender_name,
                    enabled, daily_limit, timeout_seconds,
                    sent_today, sent_today_date, total_sent, total_failed,
                    last_error, last_used_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    host = excluded.host,
                    port = excluded.port,
                    security = excluded.security,
                    user = excluded.user,
                    password = excluded.password,
                    sender = excluded.sender,
                    sender_name = excluded.sender_name,
                    enabled = excluded.enabled,
                    daily_limit = excluded.daily_limit,
                    timeout_seconds = excluded.timeout_seconds,
                    updated_at = excluded.updated_at
                """,
                (
                    updated.id,
                    updated.name,
                    updated.host,
                    int(updated.port),
                    updated.security,
                    updated.user,
                    updated.password,
                    updated.sender,
                    updated.sender_name,
                    1 if updated.enabled else 0,
                    int(updated.daily_limit),
                    int(updated.timeout_seconds),
                    int(updated.sent_today),
                    updated.sent_today_date,
                    int(updated.total_sent),
                    int(updated.total_failed),
                    updated.last_error,
                    updated.last_used_at,
                    updated.created_at,
                    updated.updated_at,
                ),
            )
            conn.commit()
        return self.get_smtp_relay_upstream(updated.id) or updated

    @staticmethod
    def _row_to_smtp_relay_upstream(row: sqlite3.Row) -> SmtpRelayUpstream:
        return SmtpRelayUpstream(
            id=row["id"],
            name=row["name"],
            host=row["host"],
            port=int(row["port"]),
            security=row["security"] or "ssl",
            user=row["user"] or "",
            password=row["password"] or "",
            sender=row["sender"] or "",
            sender_name=row["sender_name"] or "",
            enabled=bool(row["enabled"]),
            daily_limit=int(row["daily_limit"] or 0),
            timeout_seconds=int(row["timeout_seconds"] or 20),
            sent_today=int(row["sent_today"] or 0),
            sent_today_date=row["sent_today_date"] or "",
            total_sent=int(row["total_sent"] or 0),
            total_failed=int(row["total_failed"] or 0),
            last_error=row["last_error"],
            last_used_at=row["last_used_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_smtp_relay_upstream(
        self, upstream_id: str
    ) -> Optional[SmtpRelayUpstream]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM smtp_relay_upstreams WHERE id = ?", (upstream_id,)
            ).fetchone()
            return self._row_to_smtp_relay_upstream(row) if row else None

    def list_smtp_relay_upstreams(
        self, enabled_only: bool = False
    ) -> List[SmtpRelayUpstream]:
        where_sql = "WHERE enabled = 1" if enabled_only else ""
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"SELECT * FROM smtp_relay_upstreams {where_sql} ORDER BY created_at ASC"
            ).fetchall()
            return [self._row_to_smtp_relay_upstream(r) for r in rows]

    def delete_smtp_relay_upstream(self, upstream_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                "DELETE FROM smtp_relay_upstreams WHERE id = ?", (upstream_id,)
            )
            conn.commit()
            return cur.rowcount > 0

    def record_smtp_relay_upstream_result(
        self,
        upstream_id: str,
        success: bool,
        error: Optional[str] = None,
        today_str: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        day = today_str or now[:10]
        with self._lock:
            conn = self._require_conn()
            if success:
                conn.execute(
                    """
                    UPDATE smtp_relay_upstreams
                    SET sent_today = CASE WHEN sent_today_date = ? THEN sent_today + 1 ELSE 1 END,
                        sent_today_date = ?,
                        total_sent = total_sent + 1,
                        last_error = NULL,
                        last_used_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (day, day, now, now, upstream_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE smtp_relay_upstreams
                    SET total_failed = total_failed + 1,
                        last_error = ?,
                        last_used_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (str(error or "")[:500] or None, now, now, upstream_id),
                )
            conn.commit()

    def save_smtp_relay_account(
        self, account: SmtpRelayAccount
    ) -> SmtpRelayAccount:
        now = utc_now_iso()
        updated = account.model_copy(
            update={
                "username": account.username.strip().lower(),
                "updated_at": now,
            }
        )
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO smtp_relay_accounts (
                    id, name, username, password_hash, password_salt, password_hint,
                    enabled, upstream_ids_json, routing_strategy, delivery_mode,
                    push_profile, push_channels_json, allowed_recipients_json,
                    rate_limit_per_minute, daily_limit, max_recipients_per_mail,
                    sender_rewrite_mode, subject_prefix,
                    sent_today, sent_today_date, total_sent, total_failed,
                    last_used_at, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    username = excluded.username,
                    password_hash = excluded.password_hash,
                    password_salt = excluded.password_salt,
                    password_hint = excluded.password_hint,
                    enabled = excluded.enabled,
                    upstream_ids_json = excluded.upstream_ids_json,
                    routing_strategy = excluded.routing_strategy,
                    delivery_mode = excluded.delivery_mode,
                    push_profile = excluded.push_profile,
                    push_channels_json = excluded.push_channels_json,
                    allowed_recipients_json = excluded.allowed_recipients_json,
                    rate_limit_per_minute = excluded.rate_limit_per_minute,
                    daily_limit = excluded.daily_limit,
                    max_recipients_per_mail = excluded.max_recipients_per_mail,
                    sender_rewrite_mode = excluded.sender_rewrite_mode,
                    subject_prefix = excluded.subject_prefix,
                    updated_at = excluded.updated_at
                """,
                (
                    updated.id,
                    updated.name,
                    updated.username,
                    updated.password_hash,
                    updated.password_salt,
                    updated.password_hint,
                    1 if updated.enabled else 0,
                    json.dumps(updated.upstream_ids, ensure_ascii=False),
                    updated.routing_strategy,
                    updated.delivery_mode,
                    updated.push_profile,
                    json.dumps(updated.push_channels, ensure_ascii=False),
                    json.dumps(updated.allowed_recipients, ensure_ascii=False),
                    int(updated.rate_limit_per_minute),
                    int(updated.daily_limit),
                    int(updated.max_recipients_per_mail),
                    updated.sender_rewrite_mode,
                    updated.subject_prefix,
                    int(updated.sent_today),
                    updated.sent_today_date,
                    int(updated.total_sent),
                    int(updated.total_failed),
                    updated.last_used_at,
                    updated.created_at,
                    updated.updated_at,
                ),
            )
            conn.commit()
        return self.get_smtp_relay_account(updated.id) or updated

    @staticmethod
    def _row_to_smtp_relay_account(row: sqlite3.Row) -> SmtpRelayAccount:
        return SmtpRelayAccount(
            id=row["id"],
            name=row["name"],
            username=row["username"],
            password_hash=row["password_hash"] or "",
            password_salt=row["password_salt"] or "",
            password_hint=row["password_hint"] or "",
            enabled=bool(row["enabled"]),
            upstream_ids=json.loads(row["upstream_ids_json"] or "[]"),
            routing_strategy=row["routing_strategy"] or "failover",
            delivery_mode=row["delivery_mode"] or "smtp_only",
            push_profile=row["push_profile"],
            push_channels=json.loads(row["push_channels_json"] or "[]"),
            allowed_recipients=json.loads(row["allowed_recipients_json"] or "[]"),
            rate_limit_per_minute=int(row["rate_limit_per_minute"] or 0),
            daily_limit=int(row["daily_limit"] or 0),
            max_recipients_per_mail=int(row["max_recipients_per_mail"] or 10),
            sender_rewrite_mode=row["sender_rewrite_mode"] or "rewrite_preserve_name",
            subject_prefix=row["subject_prefix"] or "",
            sent_today=int(row["sent_today"] or 0),
            sent_today_date=row["sent_today_date"] or "",
            total_sent=int(row["total_sent"] or 0),
            total_failed=int(row["total_failed"] or 0),
            last_used_at=row["last_used_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_smtp_relay_account(
        self, account_id: str
    ) -> Optional[SmtpRelayAccount]:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM smtp_relay_accounts WHERE id = ?", (account_id,)
            ).fetchone()
            return self._row_to_smtp_relay_account(row) if row else None

    def get_smtp_relay_account_by_username(
        self, username: str
    ) -> Optional[SmtpRelayAccount]:
        cleaned = str(username or "").strip().lower()
        if not cleaned:
            return None
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT * FROM smtp_relay_accounts WHERE LOWER(username) = ?",
                (cleaned,),
            ).fetchone()
            return self._row_to_smtp_relay_account(row) if row else None

    def list_smtp_relay_accounts(self) -> List[SmtpRelayAccount]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT * FROM smtp_relay_accounts ORDER BY created_at DESC"
            ).fetchall()
            return [self._row_to_smtp_relay_account(r) for r in rows]

    def delete_smtp_relay_account(self, account_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                "DELETE FROM smtp_relay_accounts WHERE id = ?", (account_id,)
            )
            conn.commit()
            return cur.rowcount > 0

    def record_smtp_relay_account_result(
        self,
        account_id: str,
        success: bool,
        today_str: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        day = today_str or now[:10]
        with self._lock:
            conn = self._require_conn()
            if success:
                conn.execute(
                    """
                    UPDATE smtp_relay_accounts
                    SET sent_today = CASE WHEN sent_today_date = ? THEN sent_today + 1 ELSE 1 END,
                        sent_today_date = ?,
                        total_sent = total_sent + 1,
                        last_used_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (day, day, now, now, account_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE smtp_relay_accounts
                    SET total_failed = total_failed + 1,
                        last_used_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now, now, account_id),
                )
            conn.commit()

    def add_smtp_relay_log(
        self, log: SmtpRelayLog, max_keep: int = 1000
    ) -> SmtpRelayLog:
        now = log.created_at or utc_now_iso()
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                """
                INSERT INTO smtp_relay_logs (
                    account_id, account_name, username, client_ip,
                    mail_from, rcpt_to_json, subject, size_bytes,
                    delivery_mode, upstream_id, upstream_name,
                    status, error_message, duration_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log.account_id,
                    log.account_name[:120],
                    log.username[:120],
                    log.client_ip[:64],
                    log.mail_from[:256],
                    json.dumps(log.rcpt_to[:50], ensure_ascii=False),
                    log.subject[:300],
                    int(log.size_bytes),
                    log.delivery_mode[:32],
                    log.upstream_id,
                    log.upstream_name[:120],
                    log.status,
                    log.error_message[:600],
                    int(log.duration_ms),
                    now,
                ),
            )
            row_id = int(cur.lastrowid or 0)
            if max_keep > 0:
                conn.execute(
                    """
                    DELETE FROM smtp_relay_logs
                    WHERE id NOT IN (
                        SELECT id FROM smtp_relay_logs ORDER BY id DESC LIMIT ?
                    )
                    """,
                    (int(max_keep),),
                )
            conn.commit()
        return log.model_copy(update={"id": row_id, "created_at": now})

    @staticmethod
    def _row_to_smtp_relay_log(row: sqlite3.Row) -> SmtpRelayLog:
        return SmtpRelayLog(
            id=int(row["id"]),
            account_id=row["account_id"],
            account_name=row["account_name"] or "",
            username=row["username"] or "",
            client_ip=row["client_ip"] or "",
            mail_from=row["mail_from"] or "",
            rcpt_to=json.loads(row["rcpt_to_json"] or "[]"),
            subject=row["subject"] or "",
            size_bytes=int(row["size_bytes"] or 0),
            delivery_mode=row["delivery_mode"] or "smtp_only",
            upstream_id=row["upstream_id"],
            upstream_name=row["upstream_name"] or "",
            status=row["status"] or "sent",
            error_message=row["error_message"] or "",
            duration_ms=int(row["duration_ms"] or 0),
            created_at=row["created_at"],
        )

    def list_smtp_relay_logs(
        self,
        limit: int = 50,
        offset: int = 0,
        account_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Tuple[List[SmtpRelayLog], int]:
        clauses: List[str] = []
        params: List[Any] = []
        if account_id:
            clauses.append("account_id = ?")
            params.append(account_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            conn = self._require_conn()
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM smtp_relay_logs {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0
            rows = conn.execute(
                f"SELECT * FROM smtp_relay_logs {where_sql} "
                "ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, max(1, min(int(limit), 200)), max(0, int(offset))],
            ).fetchall()
            return [self._row_to_smtp_relay_log(r) for r in rows], total

    def clear_smtp_relay_logs(self) -> int:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM smtp_relay_logs")
            conn.commit()
            return cur.rowcount
