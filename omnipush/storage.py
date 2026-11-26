from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from omnipush.models import (
    ApprovalRecord,
    ChannelDeliveryResult,
    ChannelInstance,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    RoutingProfile,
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
                    respect_dnd INTEGER NOT NULL DEFAULT 1,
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
                """
            )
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
                    dedup_window_seconds, respect_dnd, trigger_agent_on_levels_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    description = excluded.description,
                    channel_ids_json = excluded.channel_ids_json,
                    failover_channel_ids_json = excluded.failover_channel_ids_json,
                    dedup_window_seconds = excluded.dedup_window_seconds,
                    respect_dnd = excluded.respect_dnd,
                    trigger_agent_on_levels_json = excluded.trigger_agent_on_levels_json,
                    updated_at = excluded.updated_at
                """,
                (
                    profile.name,
                    profile.description,
                    json.dumps(profile.channel_ids, ensure_ascii=False),
                    json.dumps(profile.failover_channel_ids, ensure_ascii=False),
                    profile.dedup_window_seconds,
                    1 if profile.respect_dnd else 0,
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
        return RoutingProfile(
            name=row["name"],
            description=row["description"],
            channel_ids=json.loads(row["channel_ids_json"] or "[]"),
            failover_channel_ids=json.loads(row["failover_channel_ids_json"] or "[]"),
            dedup_window_seconds=int(row["dedup_window_seconds"]),
            respect_dnd=bool(row["respect_dnd"]),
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
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO push_history (
                    message_id, title, content, format, level, url, tags_json,
                    profile, source, suppressed_by_dedup, dedup_count, queued_by_dnd,
                    overall_success, results_json, agent_analysis, extra_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    suppressed_by_dedup = excluded.suppressed_by_dedup,
                    dedup_count = excluded.dedup_count,
                    queued_by_dnd = excluded.queued_by_dnd,
                    overall_success = excluded.overall_success,
                    results_json = excluded.results_json,
                    agent_analysis = COALESCE(excluded.agent_analysis, push_history.agent_analysis)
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
                    report.created_at or msg.created_at,
                ),
            )
            conn.commit()

    @staticmethod
    def _row_to_history_dict(row: sqlite3.Row) -> Dict[str, Any]:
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
                    decision, comment, requester, created_at, expires_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    record.created_at,
                    record.expires_at,
                    record.decided_at,
                ),
            )
            conn.commit()
        return record

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> ApprovalRecord:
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
    ) -> Optional[ApprovalRecord]:
        decided_at = utc_now_iso() if status in ("approved", "rejected", "expired") else None
        col = "token" if by_token else "id"
        with self._lock:
            conn = self._require_conn()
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
