from __future__ import annotations

import asyncio
import base64
import copy
import email
import email.header
import email.message
import hmac
import imaplib
import json
import logging
import mimetypes
import re
import secrets
import urllib.parse
from contextlib import asynccontextmanager
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Set, Tuple

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.inboxes")

from omnipush.agent.analyzers import (
    AgentConfig,
    is_local_keyless_llm_url,
    load_agent_config,
)
from omnipush.channels.base import get_shared_ssl_context
from omnipush.engine import OmniPushEngine
from omnipush.formatter import is_safe_url
from omnipush.models import (
    MediaAttachment,
    MessageFormat,
    MessageLevel,
    PushDispatchReport,
    PushMessage,
    utc_now_iso,
)
from omnipush.net_utils import detect_lan_ipv4, resolve_external_base_url
from omnipush.storage import OmniPushStorage

# ---------------------------------------------------------------------------
# Constants & RFC 2971 IMAP ID Command Registration (Iron Rule A)
# ---------------------------------------------------------------------------

CLOUD_MAILBOX_SETTING_KEY = "cloud_mailbox_config"
CLOUD_MAILBOX_SEEN_IDS_KEY = "cloud_mailbox_seen_ids"
IMAP_INBOX_SETTING_KEY = "imap_inbox_config"
SECRET_MASK = "********"

MAX_SEEN_IDS = 300
MAX_IMAP_FETCH_PER_CYCLE = 20
MAX_EMAIL_BODY_CHARS = 2500
MAX_EMAIL_IMAGE_BYTES = 2 * 1024 * 1024

_IMAP_CLIENT_ID_PAYLOAD = '("name" "OmniPush" "version" "2.0" "vendor" "OmniPush")'

if "ID" not in imaplib.Commands:
    imaplib.Commands["ID"] = ("AUTH", "SELECTED")

_HTML_SKIP_TAGS: frozenset[str] = frozenset(
    {"script", "style", "noscript", "svg", "iframe", "head"}
)
_HTML_BLOCK_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "div",
        "br",
        "hr",
        "li",
        "ul",
        "ol",
        "tr",
        "table",
        "section",
        "article",
        "header",
        "footer",
        "blockquote",
        "pre",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    }
)


# ---------------------------------------------------------------------------
# Shared Helpers: Webhook Auto-Detection, Level Mapping, Email/HTML Decoding
# ---------------------------------------------------------------------------


def _map_message_level(
    raw: Any, default: MessageLevel = MessageLevel.INFO
) -> MessageLevel:
    raw_lvl = str(raw or "").strip().lower()
    lvl_map = {
        "debug": MessageLevel.DEBUG,
        "info": MessageLevel.INFO,
        "information": MessageLevel.INFO,
        "notice": MessageLevel.INFO,
        "success": MessageLevel.SUCCESS,
        "ok": MessageLevel.SUCCESS,
        "warning": MessageLevel.WARNING,
        "warn": MessageLevel.WARNING,
        "error": MessageLevel.ERROR,
        "err": MessageLevel.ERROR,
        "fail": MessageLevel.ERROR,
        "failed": MessageLevel.ERROR,
        "critical": MessageLevel.CRITICAL,
        "crit": MessageLevel.CRITICAL,
        "fatal": MessageLevel.CRITICAL,
        "emergency": MessageLevel.CRITICAL,
        "alert": MessageLevel.CRITICAL,
    }
    return lvl_map.get(raw_lvl, default)


def _ntfy_priority_to_level(priority: Any) -> MessageLevel:
    try:
        prio = int(priority)
    except (TypeError, ValueError):
        return MessageLevel.INFO
    if prio >= 5:
        return MessageLevel.CRITICAL
    if prio == 4:
        return MessageLevel.WARNING
    if prio <= 1:
        return MessageLevel.DEBUG
    return MessageLevel.INFO


def _detect_webhook_provider(payload: Dict[str, Any]) -> Optional[str]:
    """Auto-detect third-party webhook provider from JSON payload structure."""
    if not isinstance(payload, dict):
        return None

    # GitHub
    if "repository" in payload and any(
        k in payload
        for k in ("commits", "workflow_run", "pull_request", "issue", "zen", "release")
    ):
        return "github"

    # Afdian (爱发电)
    if (
        "ec" in payload
        and isinstance(payload.get("data"), dict)
        and "order" in payload["data"]
    ):
        return "afdian"

    # Stripe
    if (
        "type" in payload
        and isinstance(payload.get("data"), dict)
        and "object" in payload["data"]
    ):
        return "stripe"

    # Grafana / Alertmanager
    if "alerts" in payload and isinstance(payload.get("alerts"), list):
        return "grafana"

    # Sentry
    if "event" in payload and (
        "project" in payload or "project_name" in payload or "culprit" in payload
    ):
        return "sentry"
    if (
        "action" in payload
        and isinstance(payload.get("data"), dict)
        and ("issue" in payload["data"] or "event" in payload["data"])
    ):
        return "sentry"

    # GitLab
    if "object_kind" in payload:
        return "gitlab"

    # Uptime Kuma
    if "heartbeat" in payload and "monitor" in payload:
        return "uptime_kuma"

    # LemonSqueezy
    if (
        isinstance(payload.get("meta"), dict)
        and "event_name" in payload["meta"]
        and isinstance(payload.get("data"), dict)
        and "attributes" in payload["data"]
    ):
        return "lemonsqueezy"

    return None


def _normalize_keyword_list(raw: Any) -> List[str]:
    if raw is None or raw == "":
        return []
    tokens: List[str] = []
    if isinstance(raw, (list, tuple, set)):
        for item in raw:
            for part in re.split(r"[,;\r\n]+", str(item or "")):
                cleaned = part.strip()
                if cleaned:
                    tokens.append(cleaned)
    else:
        for part in re.split(r"[,;\r\n]+", str(raw)):
            cleaned = part.strip()
            if cleaned:
                tokens.append(cleaned)

    out: List[str] = []
    seen: Set[str] = set()
    for tok in tokens:
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            out.append(tok)
    return out


def _strip_pin_from_text(text: str, pin: str) -> str:
    if not text or not pin:
        return text
    # Remove labeled patterns like `pin: 1234` or `token=1234` first
    labeled = re.sub(
        r"(?i)\b(?:pin|secret_pin|token)\s*[:=：]\s*" + re.escape(pin),
        "",
        text,
    )
    cleaned = labeled.replace(pin, "")
    # Collapse leftover blank spaces cleanly while preserving newlines
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def _decode_bytes_safely(raw_bytes: bytes, declared_charset: Optional[str] = None) -> str:
    if not raw_bytes:
        return ""

    candidates: List[str] = []
    if declared_charset:
        cs = str(declared_charset).strip().lower().replace("_", "-")
        # GB18030 is a strict superset of GB2312 and GBK; try it first for GB-family charsets
        if cs in ("gb2312", "gbk", "gb-2312", "cp936", "x-gbk"):
            candidates.extend(["gb18030", "gbk", cs])
        elif cs not in ("unknown-8bit", "x-unknown", "default"):
            candidates.append(cs)

    for fallback in ("utf-8", "gb18030", "gbk", "latin-1"):
        if fallback not in candidates:
            candidates.append(fallback)

    for enc in candidates:
        try:
            return raw_bytes.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _decode_mime_header(raw_value: Optional[str]) -> str:
    if not raw_value:
        return ""
    try:
        chunks = email.header.decode_header(str(raw_value))
    except Exception:
        return str(raw_value).strip()

    parts: List[str] = []
    for chunk, charset in chunks:
        if isinstance(chunk, bytes):
            parts.append(_decode_bytes_safely(chunk, charset))
        else:
            parts.append(str(chunk))
    joined = "".join(parts)
    # Collapse MIME folding newlines/tabs cleanly
    return re.sub(r"[\r\n\t]+", " ", joined).strip()


class _EmailHTMLTextParser(HTMLParser):
    """Lightweight stdlib HTML-to-text converter stripping <style>/<script> blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: List[str] = []
        self._chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        lower = tag.lower()
        if lower in _HTML_SKIP_TAGS:
            self._skip_stack.append(lower)
        elif not self._skip_stack and lower in _HTML_BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_startendtag(
        self, tag: str, attrs: List[Tuple[str, Optional[str]]]
    ) -> None:
        lower = tag.lower()
        if not self._skip_stack and lower in _HTML_BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in _HTML_SKIP_TAGS and self._skip_stack:
            if self._skip_stack[-1] == lower:
                self._skip_stack.pop()
        elif not self._skip_stack and lower in _HTML_BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_stack and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        cleaned_lines: List[str] = []
        prev_blank = False
        for ln in lines:
            if not ln:
                if not prev_blank and cleaned_lines:
                    cleaned_lines.append("")
                prev_blank = True
            else:
                cleaned_lines.append(ln)
                prev_blank = False
        return "\n".join(cleaned_lines).strip()


def _html_to_clean_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    parser = _EmailHTMLTextParser()
    try:
        parser.feed(raw_html)
        parser.close()
        return parser.get_text()
    except Exception:
        # Regex fallback if malformed HTML triggers parser edge case
        no_blocks = re.sub(
            r"(?is)<(script|style|head|noscript)[^>]*>.*?</\1>", "", raw_html
        )
        no_tags = re.sub(r"(?s)<[^>]+>", " ", no_blocks)
        return re.sub(r"\s+", " ", no_tags).strip()


def _extract_email_body_and_images(
    msg: email.message.Message,
    *,
    extract_images: bool = True,
) -> Tuple[str, List[Dict[str, str]]]:
    plain_parts: List[str] = []
    html_parts: List[str] = []
    images: List[Dict[str, str]] = []

    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        maintype = (part.get_content_maintype() or "").lower()
        if maintype == "multipart":
            continue

        ctype = (part.get_content_type() or "").lower()
        disposition = str(part.get("Content-Disposition") or "").lower()

        if maintype == "image":
            if extract_images:
                raw_img = part.get_payload(decode=True)
                if raw_img and 0 < len(raw_img) <= MAX_EMAIL_IMAGE_BYTES:
                    fname = _decode_mime_header(part.get_filename())
                    if not fname:
                        ext = mimetypes.guess_extension(ctype) or ".png"
                        if ext == ".jpe":
                            ext = ".jpg"
                        fname = f"email_image_{len(images) + 1}{ext}"
                    images.append(
                        {
                            "filename": fname,
                            "mime_type": ctype or "image/png",
                            "base64_data": base64.b64encode(raw_img).decode("ascii"),
                        }
                    )
            continue

        if "attachment" in disposition and ctype not in ("text/plain", "text/html"):
            continue

        if ctype == "text/plain" and "attachment" not in disposition:
            payload = part.get_payload(decode=True)
            if isinstance(payload, (bytes, bytearray)):
                decoded = _decode_bytes_safely(bytes(payload), part.get_content_charset())
                if decoded.strip():
                    plain_parts.append(decoded.strip())
            elif isinstance(payload, str) and payload.strip():
                plain_parts.append(payload.strip())
        elif ctype == "text/html" and "attachment" not in disposition:
            payload = part.get_payload(decode=True)
            if isinstance(payload, (bytes, bytearray)):
                decoded = _decode_bytes_safely(bytes(payload), part.get_content_charset())
                if decoded.strip():
                    html_parts.append(decoded)
            elif isinstance(payload, str) and payload.strip():
                html_parts.append(payload)

    if plain_parts:
        body = "\n\n".join(plain_parts).strip()
    elif html_parts:
        body = _html_to_clean_text("\n".join(html_parts))
    else:
        body = ""

    if len(body) > MAX_EMAIL_BODY_CHARS:
        body = body[:MAX_EMAIL_BODY_CHARS].rstrip() + "\n...(正文过长已截断)"

    return body, images


def _send_imap_client_id(conn: Any) -> bool:
    """
    Iron Rule A: Send RFC 2971 IMAP `ID` client identification after `login()` so NetEase
    163 / 126 / yeah.net servers do not reject `SELECT INBOX` with `Unsafe Login`.
    Gracefully catches and ignores errors for servers or mocks that do not implement `ID`.
    """
    try:
        if hasattr(conn, "_simple_command") and callable(conn._simple_command):
            typ, data = conn._simple_command("ID", _IMAP_CLIENT_ID_PAYLOAD)
            if isinstance(conn, imaplib.IMAP4) and hasattr(conn, "_untagged_response"):
                try:
                    conn._untagged_response(typ, data, "ID")
                except Exception:
                    pass
            return True
        if hasattr(conn, "xatom") and callable(conn.xatom):
            conn.xatom("ID", _IMAP_CLIENT_ID_PAYLOAD)
            return True
        if hasattr(conn, "id") and callable(conn.id):
            conn.id(_IMAP_CLIENT_ID_PAYLOAD)
            return True
    except Exception as exc:
        logger.debug(f"IMAP ID handshake ignored: {exc}")
    return False


def _parse_uid_search_response(search_data: Any) -> List[int]:
    uids: Set[int] = set()
    if not isinstance(search_data, (list, tuple)):
        return []
    for item in search_data:
        if item is None:
            continue
        text = (
            item.decode("ascii", errors="ignore")
            if isinstance(item, (bytes, bytearray))
            else str(item)
        )
        for tok in text.split():
            if tok.isdigit():
                val = int(tok)
                if val > 0:
                    uids.add(val)
    return sorted(uids)


def _extract_rfc822_bytes(fetch_data: Any) -> Optional[bytes]:
    if not isinstance(fetch_data, (list, tuple)):
        return None
    for item in fetch_data:
        if isinstance(item, tuple) and len(item) >= 2:
            raw = item[1]
            if isinstance(raw, (bytes, bytearray)) and raw:
                return bytes(raw)
            if isinstance(raw, str) and raw:
                return raw.encode("utf-8", errors="replace")
        elif isinstance(item, (bytes, bytearray)) and len(item) > 20 and b":" in item:
            return bytes(item)
    return None


def _close_imap_safely(conn: Any) -> None:
    if conn is None:
        return
    try:
        if hasattr(conn, "logout") and callable(conn.logout):
            conn.logout()
    except Exception:
        try:
            if hasattr(conn, "shutdown") and callable(conn.shutdown):
                conn.shutdown()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# A. CloudMailboxReceiver (ntfy-based NAT-free Permanent Cloud Inbox)
# ---------------------------------------------------------------------------


class CloudMailboxReceiver:
    """
    NAT-free permanent cloud inbox powered by outbound streaming over ntfy JSON streams.

    - Opt-in (`enabled=False` by default) with zero background traffic unless explicitly enabled.
    - Persists up to 300 seen ntfy message IDs to guarantee idempotent catch-up after reboot.
    - Supports optional `secret_pin` verification, ntfy attachment forwarding, and 3-in-1 smart
      parsing (auto-detected third-party webhooks, OmniPush JSON payloads, and plain text).
    """

    DEFAULT_CONFIG: Dict[str, Any] = {
        "enabled": False,
        "server_url": "https://ntfy.sh",
        "inbox_code": "",
        "secret_pin": "",
        "default_profile": None,
        "catchup_window": "12h",
    }

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self._http_client = http_client

        self._task: Optional[asyncio.Task[None]] = None
        self._closing_tasks: Set[asyncio.Task[Any]] = set()
        self._stop_event: asyncio.Event = asyncio.Event()
        self._connected: bool = False
        self.last_error: Optional[str] = None
        self._received_count: int = 0
        self._last_event_id: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def received_count(self) -> int:
        return self._received_count

    @staticmethod
    def _normalize_config(raw: Dict[str, Any]) -> Dict[str, Any]:
        cfg = copy.deepcopy(CloudMailboxReceiver.DEFAULT_CONFIG)
        for k, v in (raw or {}).items():
            if k in cfg:
                cfg[k] = v

        cfg["enabled"] = bool(cfg.get("enabled", False))

        server_url = str(cfg.get("server_url") or "").strip().rstrip("/")
        if not server_url:
            server_url = "https://ntfy.sh"
        elif not server_url.lower().startswith(("http://", "https://")):
            server_url = f"https://{server_url}"
        cfg["server_url"] = server_url

        cfg["inbox_code"] = str(cfg.get("inbox_code") or "").strip().strip("/")
        cfg["secret_pin"] = str(cfg.get("secret_pin") or "").strip()

        raw_profile = cfg.get("default_profile")
        if raw_profile is None or not str(raw_profile).strip():
            cfg["default_profile"] = None
        else:
            cfg["default_profile"] = str(raw_profile).strip()

        catchup = str(cfg.get("catchup_window") or "").strip()
        cfg["catchup_window"] = catchup or "12h"
        return cfg

    def get_config(self, mask_secret: bool = False) -> Dict[str, Any]:
        stored = self.storage.get_setting(CLOUD_MAILBOX_SETTING_KEY, default=None)
        cfg = self._normalize_config(stored if isinstance(stored, dict) else {})
        if mask_secret and cfg.get("secret_pin"):
            masked = copy.deepcopy(cfg)
            masked["secret_pin"] = SECRET_MASK
            return masked
        return cfg

    def get_status(self) -> Dict[str, Any]:
        masked_cfg = self.get_config(mask_secret=True)
        server_url = masked_cfg["server_url"]
        inbox_code = masked_cfg["inbox_code"]
        inbox_url = f"{server_url}/{inbox_code}" if inbox_code else ""
        return {
            **masked_cfg,
            "inbox_url": inbox_url,
            "running": self.is_running,
            "connected": self._connected,
            "last_error": self.last_error,
            "received_count": self._received_count,
        }

    def generate_inbox_code(self) -> Dict[str, Any]:
        cfg = self.get_config(mask_secret=False)
        cfg["inbox_code"] = f"op_box_{secrets.token_hex(14)}"
        self.storage.set_setting(CLOUD_MAILBOX_SETTING_KEY, cfg)
        self._last_event_id = None
        self.last_error = None
        if cfg["enabled"]:
            self.stop()
            self.start()
        return self.get_status()

    def update_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        existing = self.get_config(mask_secret=False)
        incoming = payload if isinstance(payload, dict) else {}

        merged = copy.deepcopy(existing)
        for key in (
            "enabled",
            "server_url",
            "inbox_code",
            "secret_pin",
            "default_profile",
            "catchup_window",
        ):
            if key not in incoming:
                continue
            val = incoming[key]
            if key == "secret_pin":
                if val == SECRET_MASK:
                    continue
                merged["secret_pin"] = str(val or "").strip()
            elif key == "enabled":
                merged["enabled"] = bool(val)
            elif key == "default_profile":
                merged["default_profile"] = (
                    str(val).strip() or None if val is not None else None
                )
            elif val is not None:
                merged[key] = val

        merged = self._normalize_config(merged)
        self.storage.set_setting(CLOUD_MAILBOX_SETTING_KEY, merged)
        if merged["inbox_code"] != existing["inbox_code"]:
            self._last_event_id = None
        self.last_error = None

        self.stop()
        if merged["enabled"] and merged["inbox_code"]:
            self.start()
        return self.get_status()

    # ------------------------------------------------------------------
    # Deduplication Store (last 300 ntfy message IDs)
    # ------------------------------------------------------------------

    def _get_seen_ids(self) -> List[str]:
        raw = self.storage.get_setting(CLOUD_MAILBOX_SEEN_IDS_KEY, default=[])
        if not isinstance(raw, list):
            return []
        return [str(x).strip() for x in raw if str(x).strip()]

    def _is_seen_id(self, msg_id: str) -> bool:
        cleaned = str(msg_id or "").strip()
        if not cleaned:
            return False
        return cleaned in self._get_seen_ids()

    def _record_seen_id(self, msg_id: str) -> None:
        cleaned = str(msg_id or "").strip()
        if not cleaned:
            return
        seen = self._get_seen_ids()
        if cleaned not in seen:
            seen.append(cleaned)
        if len(seen) > MAX_SEEN_IDS:
            seen = seen[-MAX_SEEN_IDS:]
        self.storage.set_setting(CLOUD_MAILBOX_SEEN_IDS_KEY, seen)
        self._last_event_id = cleaned

    # ------------------------------------------------------------------
    # Event Line Processing & 3-in-1 Smart Parsing
    # ------------------------------------------------------------------

    async def process_event_line(
        self, raw_line: str
    ) -> Optional[PushDispatchReport]:
        if isinstance(raw_line, (bytes, bytearray)):
            line = raw_line.decode("utf-8", errors="replace").strip()
        else:
            line = str(raw_line or "").strip()
        if not line:
            return None

        try:
            evt = json.loads(line)
        except (json.JSONDecodeError, TypeError, ValueError):
            return None

        if not isinstance(evt, dict):
            return None
        if str(evt.get("event") or "").strip().lower() != "message":
            return None

        msg_id = str(evt.get("id") or "").strip()
        if msg_id and self._is_seen_id(msg_id):
            return None

        raw_title = str(evt.get("title") or "").strip()
        raw_message = str(evt.get("message") or "")
        raw_tags = evt.get("tags")
        tags: List[str] = (
            [str(t).strip() for t in raw_tags if str(t).strip()]
            if isinstance(raw_tags, list)
            else []
        )

        # Attempt JSON parse of raw_message
        parsed_json: Optional[Dict[str, Any]] = None
        stripped_msg = raw_message.strip()
        if stripped_msg.startswith("{") and stripped_msg.endswith("}"):
            try:
                cand = json.loads(stripped_msg)
                if isinstance(cand, dict):
                    parsed_json = dict(cand)
            except (json.JSONDecodeError, TypeError, ValueError):
                parsed_json = None

        cfg = self.get_config(mask_secret=False)
        secret_pin = cfg.get("secret_pin") or ""

        cleaned_title = raw_title
        cleaned_message = raw_message

        # Optional Secret PIN Authorization
        if secret_pin:
            authorized = False
            pin_bytes = secret_pin.encode("utf-8")

            if parsed_json is not None:
                for pin_key in ("pin", "token", "secret_pin"):
                    cand_val = parsed_json.get(pin_key)
                    if cand_val is not None and hmac.compare_digest(
                        str(cand_val).strip().encode("utf-8"), pin_bytes
                    ):
                        authorized = True
                        parsed_json.pop(pin_key, None)

            if not authorized:
                matched_tag = False
                kept_tags: List[str] = []
                for t in tags:
                    if hmac.compare_digest(t.encode("utf-8"), pin_bytes):
                        matched_tag = True
                        continue
                    if secret_pin in t:
                        matched_tag = True
                        stripped_tag = t.replace(secret_pin, "").strip()
                        if stripped_tag:
                            kept_tags.append(stripped_tag)
                        continue
                    kept_tags.append(t)
                if matched_tag:
                    authorized = True
                    tags = kept_tags

            if not authorized and (
                secret_pin in raw_message or secret_pin in raw_title
            ):
                authorized = True
                if secret_pin in cleaned_title:
                    cleaned_title = _strip_pin_from_text(cleaned_title, secret_pin)
                if parsed_json is None and secret_pin in cleaned_message:
                    cleaned_message = _strip_pin_from_text(
                        cleaned_message, secret_pin
                    )

            if not authorized:
                logger.warning(
                    f"CloudMailboxReceiver blocked unauthorized message id='{msg_id or '-'}' (PIN mismatch)."
                )
                return None

        # Record seen ID once authorized to prevent duplicate replay
        if msg_id:
            self._record_seen_id(msg_id)

        # Attachment extraction from ntfy event
        attachments: List[MediaAttachment] = []
        att_obj = evt.get("attachment")
        if isinstance(att_obj, dict):
            att_url = str(att_obj.get("url") or "").strip()
            if is_safe_url(att_url):
                att_name = str(att_obj.get("name") or "").strip()
                if not att_name:
                    path_tail = urllib.parse.urlparse(att_url).path.rsplit("/", 1)[-1]
                    att_name = path_tail or "attachment"
                att_mime = str(att_obj.get("type") or "").strip().lower()
                if not att_mime:
                    att_mime = (
                        mimetypes.guess_type(att_name)[0] or "application/octet-stream"
                    )
                att_kind = "image" if att_mime.startswith("image/") else "file"
                attachments.append(
                    MediaAttachment(
                        kind=att_kind,
                        filename=att_name,
                        mime_type=att_mime,
                        url=att_url,
                        preview_url=att_url,
                    )
                )

        click_url_raw = str(evt.get("click") or "").strip()
        click_url = click_url_raw if is_safe_url(click_url_raw) else None
        default_profile = cfg.get("default_profile")

        # 3-in-1 Smart Parsing
        push_msg: PushMessage
        if parsed_json is not None:
            provider = _detect_webhook_provider(parsed_json)
            if provider is not None:
                from omnipush.server.webhooks import normalize_inbound_webhook

                base_msg = normalize_inbound_webhook(
                    provider,
                    parsed_json,
                    headers={},
                    profile=default_profile,
                )
                merged_tags = list(dict.fromkeys([*base_msg.tags, *tags]))
                merged_extra = {
                    **base_msg.extra,
                    "cloud_mailbox_id": msg_id,
                    "webhook_provider": provider,
                }
                push_msg = base_msg.model_copy(
                    update={
                        "source": "cloud_mailbox",
                        "profile": base_msg.profile or default_profile,
                        "tags": merged_tags,
                        "attachments": [*base_msg.attachments, *attachments],
                        "extra": merged_extra,
                    }
                )
            elif "title" in parsed_json or "content" in parsed_json:
                msg_title = (
                    str(parsed_json.get("title") or "").strip()
                    or cleaned_title
                    or "收到云端收件箱通知"
                )
                msg_content = (
                    str(
                        parsed_json.get("content")
                        if parsed_json.get("content") is not None
                        else (
                            parsed_json.get("message")
                            if parsed_json.get("message") is not None
                            else (parsed_json.get("text") or "")
                        )
                    ).strip()
                    or "(空消息)"
                )
                msg_level = _map_message_level(
                    parsed_json.get("level") or parsed_json.get("severity"),
                    default=_ntfy_priority_to_level(evt.get("priority")),
                )
                raw_url = str(parsed_json.get("url") or "").strip()
                msg_url = raw_url if is_safe_url(raw_url) else click_url
                raw_json_tags = parsed_json.get("tags")
                json_tags = (
                    [str(t).strip() for t in raw_json_tags if str(t).strip()]
                    if isinstance(raw_json_tags, list)
                    else []
                )
                merged_tags = list(dict.fromkeys([*json_tags, *tags]))
                raw_channels = parsed_json.get("channels")
                msg_channels = (
                    [str(c).strip() for c in raw_channels if str(c).strip()]
                    if isinstance(raw_channels, list)
                    else None
                )
                msg_profile = (
                    str(parsed_json.get("profile")).strip()
                    if parsed_json.get("profile")
                    else default_profile
                )
                push_msg = PushMessage(
                    title=msg_title,
                    content=msg_content,
                    format=MessageFormat.MARKDOWN,
                    level=msg_level,
                    url=msg_url,
                    tags=merged_tags,
                    channels=msg_channels or None,
                    profile=msg_profile,
                    attachments=attachments,
                    source="cloud_mailbox",
                    extra={"cloud_mailbox_id": msg_id},
                )
            else:
                pretty_body = (
                    "```json\n"
                    + json.dumps(parsed_json, ensure_ascii=False, indent=2)
                    + "\n```"
                )
                push_msg = PushMessage(
                    title=cleaned_title or "收到云端收件箱通知",
                    content=pretty_body,
                    format=MessageFormat.MARKDOWN,
                    level=_ntfy_priority_to_level(evt.get("priority")),
                    url=click_url,
                    tags=tags,
                    profile=default_profile,
                    attachments=attachments,
                    source="cloud_mailbox",
                    extra={"cloud_mailbox_id": msg_id},
                )
        else:
            push_msg = PushMessage(
                title=cleaned_title or "收到云端收件箱通知",
                content=cleaned_message.strip() or "(空消息)",
                format=MessageFormat.MARKDOWN,
                level=_ntfy_priority_to_level(evt.get("priority")),
                url=click_url,
                tags=tags,
                profile=default_profile,
                attachments=attachments,
                source="cloud_mailbox",
                extra={"cloud_mailbox_id": msg_id},
            )

        report = await self.engine.dispatch(push_msg)
        self._received_count += 1
        return report

    @asynccontextmanager
    async def _borrow_client(
        self, explicit_client: Optional[httpx.AsyncClient] = None
    ) -> AsyncIterator[httpx.AsyncClient]:
        if explicit_client is not None:
            yield explicit_client
            return
        if self._http_client is not None:
            yield self._http_client
            return
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=15.0, read=None, write=15.0, pool=15.0),
            verify=get_shared_ssl_context(),
        ) as local_client:
            yield local_client

    async def poll_stream_once(
        self,
        client: Optional[httpx.AsyncClient] = None,
        *,
        _stop_event: Optional[asyncio.Event] = None,
    ) -> int:
        cfg = self.get_config(mask_secret=False)
        inbox_code = cfg.get("inbox_code") or ""
        if not inbox_code:
            return 0

        server_url = cfg["server_url"]
        since = self._last_event_id or cfg.get("catchup_window") or "12h"
        encoded_code = urllib.parse.quote(inbox_code, safe="")
        encoded_since = urllib.parse.quote(str(since), safe="")
        stream_url = f"{server_url}/{encoded_code}/json?since={encoded_since}"

        dispatched = 0
        try:
            async with self._borrow_client(client) as http:
                async with http.stream("GET", stream_url) as resp:
                    resp.raise_for_status()
                    self._connected = True
                    self.last_error = None
                    async for line in resp.aiter_lines():
                        if _stop_event is not None and _stop_event.is_set():
                            break
                        report = await self.process_event_line(line)
                        if report is not None:
                            dispatched += 1
        finally:
            self._connected = False
        return dispatched

    async def _run_loop(self) -> None:
        backoff = 2.0
        try:
            while not self._stop_event.is_set():
                cfg = self.get_config(mask_secret=False)
                if not cfg.get("enabled") or not cfg.get("inbox_code"):
                    break
                try:
                    dispatched = await self.poll_stream_once(
                        _stop_event=self._stop_event
                    )
                    if dispatched > 0:
                        backoff = 2.0
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(f"CloudMailboxReceiver stream error: {self.last_error}")

                if self._stop_event.is_set():
                    break
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                    break
                except asyncio.TimeoutError:
                    backoff = min(backoff * 2.0, 60.0)
        except asyncio.CancelledError:
            raise
        finally:
            self._connected = False

    def start(self) -> bool:
        cfg = self.get_config(mask_secret=False)
        if not cfg.get("enabled") or not cfg.get("inbox_code"):
            return False
        if self.is_running:
            return True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False

        self._stop_event = asyncio.Event()
        self._task = loop.create_task(
            self._run_loop(), name="omnipush-inbox-cloud-mailbox"
        )
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._connected = False
        if self._task is not None:
            task = self._task
            self._task = None
            if not task.done():
                task.cancel()
                self._closing_tasks.add(task)
                task.add_done_callback(self._closing_tasks.discard)

    async def shutdown(self) -> None:
        self.stop()
        if self._closing_tasks:
            await asyncio.gather(*list(self._closing_tasks), return_exceptions=True)
            self._closing_tasks.clear()


# ---------------------------------------------------------------------------
# B. ImapEmailReceiver (Zero-Dependency stdlib IMAP Email Forwarder)
# ---------------------------------------------------------------------------


class ImapEmailReceiver:
    """
    Zero-dependency stdlib IMAP inbox forwarder (`imaplib` + `email` + `asyncio.to_thread`).

    Enforces:
    - Iron Rule A: Sends RFC 2971 IMAP `ID` command after `login()` for 163/126/yeah.net compatibility.
    - Iron Rule B: First run (`last_seen_uid <= 0`) or email address change only records the max UID
      baseline and pushes ZERO historical emails.
    - Clean UTF-8 / GB18030 / GBK MIME header & body decoding, optional image attachment extraction,
      keyword filtering, and optional AI summarization with graceful fallback.
    """

    DEFAULT_CONFIG: Dict[str, Any] = {
        "enabled": False,
        "imap_host": "",
        "imap_port": 993,
        "use_ssl": True,
        "email_address": "",
        "email_password": "",
        "folder": "INBOX",
        "poll_interval_seconds": 45,
        "keyword_filters": [],
        "ai_summarize": False,
        "extract_images": True,
        "default_profile": None,
        "last_seen_uid": 0,
    }

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        imap_factory: Optional[Callable[..., Any]] = None,
        agent_orchestrator: Optional[Any] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self._imap_factory = imap_factory
        self.agent_orchestrator = agent_orchestrator
        self._http_client = http_client

        self._task: Optional[asyncio.Task[None]] = None
        self._closing_tasks: Set[asyncio.Task[Any]] = set()
        self._stop_event: asyncio.Event = asyncio.Event()
        self._connected: bool = False
        self.last_error: Optional[str] = None
        self._received_count: int = 0
        self._last_poll_at: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def received_count(self) -> int:
        return self._received_count

    @staticmethod
    def _normalize_config(raw: Dict[str, Any]) -> Dict[str, Any]:
        cfg = copy.deepcopy(ImapEmailReceiver.DEFAULT_CONFIG)
        for k, v in (raw or {}).items():
            if k in cfg:
                cfg[k] = v

        cfg["enabled"] = bool(cfg.get("enabled", False))
        cfg["imap_host"] = str(cfg.get("imap_host") or "").strip()
        cfg["use_ssl"] = bool(cfg.get("use_ssl", True))

        default_port = 993 if cfg["use_ssl"] else 143
        try:
            port = int(cfg.get("imap_port") or default_port)
        except (TypeError, ValueError):
            port = default_port
        if port < 1 or port > 65535:
            port = default_port
        cfg["imap_port"] = port

        cfg["email_address"] = str(cfg.get("email_address") or "").strip()
        cfg["email_password"] = str(cfg.get("email_password") or "").strip()
        cfg["folder"] = str(cfg.get("folder") or "").strip() or "INBOX"

        try:
            interval = int(cfg.get("poll_interval_seconds") or 45)
        except (TypeError, ValueError):
            interval = 45
        cfg["poll_interval_seconds"] = max(15, interval)

        cfg["keyword_filters"] = _normalize_keyword_list(cfg.get("keyword_filters"))
        cfg["ai_summarize"] = bool(cfg.get("ai_summarize", False))
        cfg["extract_images"] = bool(cfg.get("extract_images", True))

        raw_profile = cfg.get("default_profile")
        if raw_profile is None or not str(raw_profile).strip():
            cfg["default_profile"] = None
        else:
            cfg["default_profile"] = str(raw_profile).strip()

        try:
            uid_val = int(cfg.get("last_seen_uid") or 0)
        except (TypeError, ValueError):
            uid_val = 0
        cfg["last_seen_uid"] = max(0, uid_val)
        return cfg

    @staticmethod
    def _has_required_credentials(cfg: Dict[str, Any]) -> bool:
        return bool(
            cfg.get("imap_host")
            and cfg.get("email_address")
            and cfg.get("email_password")
        )

    def get_config(self, mask_secret: bool = False) -> Dict[str, Any]:
        stored = self.storage.get_setting(IMAP_INBOX_SETTING_KEY, default=None)
        cfg = self._normalize_config(stored if isinstance(stored, dict) else {})
        if mask_secret and cfg.get("email_password"):
            masked = copy.deepcopy(cfg)
            masked["email_password"] = SECRET_MASK
            return masked
        return cfg

    def get_status(self) -> Dict[str, Any]:
        masked_cfg = self.get_config(mask_secret=True)
        return {
            **masked_cfg,
            "running": self.is_running,
            "connected": self._connected,
            "last_error": self.last_error,
            "received_count": self._received_count,
            "last_poll_at": self._last_poll_at,
        }

    def update_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        existing = self.get_config(mask_secret=False)
        incoming = payload if isinstance(payload, dict) else {}

        merged = copy.deepcopy(existing)
        for key in ImapEmailReceiver.DEFAULT_CONFIG.keys():
            if key not in incoming:
                continue
            val = incoming[key]
            if key == "email_password":
                if val == SECRET_MASK:
                    continue
                merged["email_password"] = str(val or "").strip()
            elif key in ("enabled", "use_ssl", "ai_summarize", "extract_images"):
                merged[key] = bool(val)
            elif key == "default_profile":
                merged["default_profile"] = (
                    str(val).strip() or None if val is not None else None
                )
            elif val is not None:
                merged[key] = val

        merged = self._normalize_config(merged)

        # Iron Rule B: Reset UID baseline whenever mailbox account changes
        if (
            merged["email_address"].strip().lower()
            != existing["email_address"].strip().lower()
        ):
            merged["last_seen_uid"] = 0
        elif (
            (
                merged["imap_host"].strip().lower()
                != existing["imap_host"].strip().lower()
                or merged["folder"].strip() != existing["folder"].strip()
            )
            and "last_seen_uid" not in incoming
        ):
            merged["last_seen_uid"] = 0

        self.storage.set_setting(IMAP_INBOX_SETTING_KEY, merged)
        self.last_error = None

        self.stop()
        if merged["enabled"] and self._has_required_credentials(merged):
            self.start()
        return self.get_status()

    # ------------------------------------------------------------------
    # Synchronous IMAP Operations (executed via `asyncio.to_thread`)
    # ------------------------------------------------------------------

    def _open_connection(self, cfg: Dict[str, Any]) -> Any:
        host = cfg["imap_host"]
        port = int(cfg["imap_port"])
        if self._imap_factory is not None:
            return self._imap_factory(host, port)
        if cfg.get("use_ssl", True):
            return imaplib.IMAP4_SSL(
                host,
                port,
                ssl_context=get_shared_ssl_context(),
                timeout=20,
            )
        return imaplib.IMAP4(host, port, timeout=20)

    @staticmethod
    def _select_folder(conn: Any, folder: str) -> None:
        try:
            sel_res = conn.select(folder, readonly=True)
        except TypeError:
            sel_res = conn.select(folder)
        if isinstance(sel_res, tuple) and str(sel_res[0]).upper() != "OK":
            raise RuntimeError(f"无法打开邮箱文件夹 '{folder}': {sel_res[1]}")

    def _poll_sync(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        conn: Any = None
        try:
            conn = self._open_connection(cfg)
            conn.login(cfg["email_address"], cfg["email_password"])
            _send_imap_client_id(conn)
            self._select_folder(conn, cfg["folder"])

            typ_s, search_data = conn.uid("SEARCH", None, "ALL")
            if str(typ_s).upper() != "OK":
                raise RuntimeError(f"查询收件箱邮件列表失败: {search_data}")

            uids = _parse_uid_search_response(search_data)
            last_seen_uid = int(cfg.get("last_seen_uid") or 0)

            # Iron Rule B: First run establishes baseline without pushing old emails
            if last_seen_uid <= 0:
                max_uid = uids[-1] if uids else 0
                return {
                    "baseline_only": True,
                    "max_uid": max_uid,
                    "messages": [],
                }

            new_uids = [u for u in uids if u > last_seen_uid]
            if not new_uids:
                return {
                    "baseline_only": False,
                    "max_uid": last_seen_uid,
                    "messages": [],
                }

            max_uid = new_uids[-1]
            fetch_uids = new_uids[-MAX_IMAP_FETCH_PER_CYCLE:]
            kw_filters = [
                kw.lower()
                for kw in (cfg.get("keyword_filters") or [])
                if str(kw).strip()
            ]
            extract_images = bool(cfg.get("extract_images", True))

            parsed_msgs: List[Dict[str, Any]] = []
            for uid in fetch_uids:
                typ_f, fetch_data = conn.uid("FETCH", str(uid), "(RFC822)")
                if str(typ_f).upper() != "OK":
                    continue
                raw_bytes = _extract_rfc822_bytes(fetch_data)
                if not raw_bytes:
                    continue

                email_msg = email.message_from_bytes(raw_bytes)
                subject = _decode_mime_header(email_msg.get("Subject")) or "(无主题邮件)"
                sender = _decode_mime_header(email_msg.get("From")) or "(未知发件人)"
                date_str = _decode_mime_header(email_msg.get("Date"))

                if kw_filters:
                    probe = f"{subject} {sender}".lower()
                    if not any(kw in probe for kw in kw_filters):
                        continue

                body, images = _extract_email_body_and_images(
                    email_msg, extract_images=extract_images
                )
                parsed_msgs.append(
                    {
                        "uid": uid,
                        "subject": subject,
                        "sender": sender,
                        "date": date_str,
                        "body": body,
                        "images": images,
                    }
                )

            return {
                "baseline_only": False,
                "max_uid": max_uid,
                "messages": parsed_msgs,
            }
        finally:
            _close_imap_safely(conn)

    def _test_connection_sync(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        conn: Any = None
        try:
            conn = self._open_connection(cfg)
            conn.login(cfg["email_address"], cfg["email_password"])
            _send_imap_client_id(conn)
            self._select_folder(conn, cfg["folder"])

            typ_s, search_data = conn.uid("SEARCH", None, "ALL")
            if str(typ_s).upper() != "OK":
                raise RuntimeError(f"查询邮件列表失败: {search_data}")

            uids = _parse_uid_search_response(search_data)
            max_uid = uids[-1] if uids else 0
            latest_subject = ""
            latest_from = ""

            if max_uid > 0:
                typ_f, fetch_data = conn.uid("FETCH", str(max_uid), "(RFC822)")
                if str(typ_f).upper() == "OK":
                    raw_bytes = _extract_rfc822_bytes(fetch_data)
                    if raw_bytes:
                        email_msg = email.message_from_bytes(raw_bytes)
                        latest_subject = _decode_mime_header(email_msg.get("Subject"))
                        latest_from = _decode_mime_header(email_msg.get("From"))

            return {
                "ok": True,
                "total_messages": len(uids),
                "max_uid": max_uid,
                "latest_subject": latest_subject,
                "latest_from": latest_from,
                "folder": cfg["folder"],
            }
        finally:
            _close_imap_safely(conn)

    # ------------------------------------------------------------------
    # Optional AI Summarization (graceful fallback if unconfigured/error)
    # ------------------------------------------------------------------

    async def _summarize_email_if_configured(
        self, subject: str, sender: str, body: str
    ) -> Optional[str]:
        try:
            agent_cfg: AgentConfig = (
                self.agent_orchestrator.get_config()
                if self.agent_orchestrator is not None
                and hasattr(self.agent_orchestrator, "get_config")
                else load_agent_config(self.storage)
            )
            llm_client: Optional[httpx.AsyncClient] = (
                getattr(self.agent_orchestrator, "http_client", None)
                if self.agent_orchestrator is not None
                else None
            ) or self._http_client

            llm_ready = bool(
                agent_cfg.agent_api_key.strip()
                or is_local_keyless_llm_url(agent_cfg.agent_base_url)
                or (
                    llm_client is not None
                    and agent_cfg.agent_base_url.strip() != "https://api.openai.com/v1"
                )
            )
            if not llm_ready:
                return None

            endpoint = f"{agent_cfg.agent_base_url.rstrip('/')}/chat/completions"
            api_key = agent_cfg.agent_api_key.strip() or (
                "ollama" if is_local_keyless_llm_url(agent_cfg.agent_base_url) else "none"
            )
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            req_body = {
                "model": agent_cfg.agent_model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "你是邮件精简摘要助手。请把收到的长邮件提炼成不超过 3 句的中文核心重点，"
                            "突出关键数字、时间、待办事项或结果，不要多余客套。"
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"标题：{subject}\n发件人：{sender}\n\n邮件正文：\n{body[:2500]}",
                    },
                ],
                "temperature": 0.2,
            }
            timeout_sec = max(2.0, min(15.0, float(agent_cfg.agent_timeout)))

            if llm_client is not None:
                resp = await asyncio.wait_for(
                    llm_client.post(endpoint, headers=headers, json=req_body),
                    timeout=timeout_sec,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=timeout_sec,
                    verify=get_shared_ssl_context(),
                ) as local_client:
                    resp = await asyncio.wait_for(
                        local_client.post(endpoint, headers=headers, json=req_body),
                        timeout=timeout_sec,
                    )

            if resp.status_code >= 400:
                return None
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                return None
            summary = str((choices[0].get("message") or {}).get("content") or "").strip()
            return summary or None
        except Exception as exc:
            logger.debug(f"Email AI summarize fallback to original body: {exc}")
            return None

    # ------------------------------------------------------------------
    # Async Poll, Test & Background Loop
    # ------------------------------------------------------------------

    async def poll_once(self) -> List[PushDispatchReport]:
        cfg = self.get_config(mask_secret=False)
        if not self._has_required_credentials(cfg):
            return []

        result = await asyncio.to_thread(self._poll_sync, cfg)
        self._connected = True
        self.last_error = None
        self._last_poll_at = utc_now_iso()

        new_max_uid = int(result.get("max_uid") or 0)
        if new_max_uid > int(cfg.get("last_seen_uid") or 0):
            latest_cfg = self.get_config(mask_secret=False)
            if (
                latest_cfg["email_address"].strip().lower()
                == cfg["email_address"].strip().lower()
            ):
                latest_cfg["last_seen_uid"] = new_max_uid
                self.storage.set_setting(IMAP_INBOX_SETTING_KEY, latest_cfg)

        if result.get("baseline_only"):
            return []

        reports: List[PushDispatchReport] = []
        for item in result.get("messages") or []:
            subject = str(item.get("subject") or "(无主题邮件)")
            sender = str(item.get("sender") or "(未知发件人)")
            date_str = str(item.get("date") or "")
            body = str(item.get("body") or "").strip() or "(空邮件正文)"

            ai_summary: Optional[str] = None
            if cfg.get("ai_summarize") and len(body) > 200:
                ai_summary = await self._summarize_email_if_configured(
                    subject, sender, body
                )

            lines: List[str] = [f"- **发件人**: {sender}"]
            if date_str:
                lines.append(f"- **时间**: {date_str}")
            if ai_summary:
                lines.extend(
                    [
                        "",
                        "### ✨ AI 重点提炼",
                        ai_summary,
                        "",
                        "### 原始正文摘录",
                        body[:600],
                    ]
                )
            else:
                lines.extend(["", body])

            attachments = [
                MediaAttachment(
                    kind="image",
                    filename=str(img.get("filename") or "email_image.png"),
                    mime_type=str(img.get("mime_type") or "image/png"),
                    base64_data=str(img.get("base64_data") or ""),
                )
                for img in (item.get("images") or [])
                if img.get("base64_data")
            ]

            push_msg = PushMessage(
                title=f"📧 {subject}",
                content="\n".join(lines),
                format=MessageFormat.MARKDOWN,
                level=MessageLevel.INFO,
                source="imap_email",
                profile=cfg.get("default_profile"),
                attachments=attachments,
                tags=["imap_email"],
                extra={"email_uid": item.get("uid"), "email_from": sender},
            )
            report = await self.engine.dispatch(push_msg)
            self._received_count += 1
            reports.append(report)

        return reports

    async def test_connection(
        self, override_cfg: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        stored = self.get_config(mask_secret=False)
        merged = copy.deepcopy(stored)
        if isinstance(override_cfg, dict):
            for key in ImapEmailReceiver.DEFAULT_CONFIG.keys():
                if key not in override_cfg:
                    continue
                val = override_cfg[key]
                if key == "email_password":
                    if val == SECRET_MASK or (
                        str(val or "").strip() == "" and stored.get("email_password")
                    ):
                        continue
                    merged["email_password"] = str(val or "").strip()
                elif val is not None:
                    merged[key] = val

        merged = self._normalize_config(merged)
        if not self._has_required_credentials(merged):
            raise ValueError("请先填写邮箱服务器、邮箱账号和邮箱授权码。")

        return await asyncio.to_thread(self._test_connection_sync, merged)

    async def _run_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                cfg = self.get_config(mask_secret=False)
                if not cfg.get("enabled") or not self._has_required_credentials(cfg):
                    break

                try:
                    await self.poll_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._connected = False
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(f"ImapEmailReceiver poll error: {self.last_error}")

                if self._stop_event.is_set():
                    break
                interval = max(15, int(cfg.get("poll_interval_seconds") or 45))
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
                    break
                except asyncio.TimeoutError:
                    continue
        except asyncio.CancelledError:
            raise
        finally:
            self._connected = False

    def start(self) -> bool:
        cfg = self.get_config(mask_secret=False)
        if not cfg.get("enabled") or not self._has_required_credentials(cfg):
            return False
        if self.is_running:
            return True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False

        self._stop_event = asyncio.Event()
        self._task = loop.create_task(
            self._run_loop(), name="omnipush-inbox-imap-email"
        )
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._connected = False
        if self._task is not None:
            task = self._task
            self._task = None
            if not task.done():
                task.cancel()
                self._closing_tasks.add(task)
                task.add_done_callback(self._closing_tasks.discard)

    async def shutdown(self) -> None:
        self.stop()
        if self._closing_tasks:
            await asyncio.gather(*list(self._closing_tasks), return_exceptions=True)
            self._closing_tasks.clear()


# ---------------------------------------------------------------------------
# C. InboxManager (Unified Lifecycle & External Reachability Diagnostics)
# ---------------------------------------------------------------------------


class InboxManager:
    """Coordinates NAT-free inbound receivers (`CloudMailboxReceiver` & `ImapEmailReceiver`)."""

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        http_client: Optional[httpx.AsyncClient] = None,
        imap_factory: Optional[Callable[..., Any]] = None,
        agent_orchestrator: Optional[Any] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.cloud_mailbox = CloudMailboxReceiver(
            storage=storage,
            engine=engine,
            http_client=http_client,
        )
        self.imap_email = ImapEmailReceiver(
            storage=storage,
            engine=engine,
            imap_factory=imap_factory,
            agent_orchestrator=agent_orchestrator,
            http_client=http_client,
        )

    def get_status(self, candidate_base_url: str = "") -> Dict[str, Any]:
        public_base_url = str(
            self.storage.get_setting("public_base_url", "") or ""
        ).strip()
        effective_external = resolve_external_base_url(
            self.storage, candidate_base_url
        )
        lan_ip = detect_lan_ipv4()
        relay_enabled = bool(
            self.storage.get_setting("media_cloud_relay_enabled", False)
        )
        relay_provider = str(
            self.storage.get_setting("media_cloud_relay_provider", "ntfy_temp")
            or "ntfy_temp"
        ).strip()

        return {
            "cloud_mailbox": self.cloud_mailbox.get_status(),
            "imap": self.imap_email.get_status(),
            "external_reachability": {
                "public_base_url": public_base_url,
                "effective_external_base_url": effective_external,
                "has_external_url": bool(effective_external),
                "lan_ipv4": lan_ip,
                "media_cloud_relay_enabled": relay_enabled,
                "media_cloud_relay_provider": relay_provider,
                "can_deliver_remote_images": bool(effective_external or relay_enabled),
            },
        }

    def start(self) -> Dict[str, bool]:
        return {
            "cloud_mailbox": self.cloud_mailbox.start(),
            "imap": self.imap_email.start(),
        }

    async def shutdown(self) -> None:
        await asyncio.gather(
            self.cloud_mailbox.shutdown(),
            self.imap_email.shutdown(),
            return_exceptions=True,
        )


__all__ = [
    "CLOUD_MAILBOX_SEEN_IDS_KEY",
    "CLOUD_MAILBOX_SETTING_KEY",
    "CloudMailboxReceiver",
    "IMAP_INBOX_SETTING_KEY",
    "ImapEmailReceiver",
    "InboxManager",
    "SECRET_MASK",
]
