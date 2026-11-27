from __future__ import annotations

import asyncio
import base64
from collections import defaultdict, deque
from datetime import datetime, timezone
import email
import email.header
import email.headerregistry
import email.message
import email.policy
from email.mime.text import MIMEText
import email.utils
import hashlib
import hmac
import ipaddress
import logging
from pathlib import Path
import re
import secrets
import smtplib
import socket
import sqlite3
import ssl
import threading
import time
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Optional,
    Set,
    Tuple,
)

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.smtp_relay")

from omnipush.channels.base import get_shared_ssl_context
from omnipush.inboxes import (
    _decode_bytes_safely,
    _decode_mime_header,
    _extract_email_body_and_images,
    _html_to_clean_text,
)
from omnipush.models import (
    MediaAttachment,
    MessageFormat,
    MessageLevel,
    PushMessage,
    SmtpRelayAccount,
    SmtpRelayConfig,
    SmtpRelayLog,
    SmtpRelayUpstream,
    utc_now_iso,
)
from omnipush.net_utils import detect_lan_ipv4
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.engine import OmniPushEngine

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SMTP_RELAY_CONFIG_KEY = "smtp_relay_config"
SECRET_MASK = "********"

PBKDF2_HASH_NAME = "sha256"
PBKDF2_ITERATIONS = 60000

MAX_COMMAND_LINE_BYTES = 8192
IDLE_COMMAND_TIMEOUT_SECONDS = 30.0
DATA_TIMEOUT_SECONDS = 60.0
DATA_TOTAL_TIMEOUT_SECONDS = 180.0
MAX_COMMANDS_PER_CONNECTION = 100
MAX_AUTH_FAILS_PER_CONN = 3
AUTH_FAIL_WINDOW_SECONDS = 300.0
MAX_CONNECTIONS_PER_IP = 16
MAX_OVERSIZE_DRAIN_BYTES = 4 * 1024 * 1024
MAX_RELAY_HOPS = 3
RELAY_HOP_HEADER = "X-OmniPush-Relay-Hops"

_USERNAME_RE = re.compile(r"^[a-z0-9._@+-]{1,64}$")
_EMAIL_ADDR_RE = re.compile(r"^[^\s@<>]+@[^\s@<>]+$")
_EHLO_SAFE_RE = re.compile(r"[^A-Za-z0-9.\-:\[\]_]+")
_LOOPBACK_HOSTS: frozenset[str] = frozenset(
    {"", "127.0.0.1", "localhost", "::1", "0.0.0.0", "::", "::ffff:127.0.0.1"}
)

# Pre-computed dummy credentials for constant-time auth verification on unknown users.
_DUMMY_SALT = "00112233445566778899aabbccddeeff"
_DUMMY_HASH = hashlib.pbkdf2_hmac(
    PBKDF2_HASH_NAME,
    b"omnipush-smtp-relay-timing-guard",
    bytes.fromhex(_DUMMY_SALT),
    PBKDF2_ITERATIONS,
).hex()


# ---------------------------------------------------------------------------
# Password Security & Serialization Helpers
# ---------------------------------------------------------------------------


def generate_relay_password() -> str:
    """Generate a high-entropy SMTP Relay sub-account password (~192 bits)."""
    return f"smr_{secrets.token_urlsafe(24)}"


def hash_relay_password(
    password: str, salt: Optional[str] = None
) -> Tuple[str, str]:
    """Hash an SMTP Relay sub-account password with PBKDF2-HMAC-SHA256 (60,000 iterations)."""
    if salt is None or not str(salt).strip():
        salt_bytes = secrets.token_bytes(16)
        salt_hex = salt_bytes.hex()
    else:
        salt_hex = str(salt).strip().lower()
        try:
            salt_bytes = bytes.fromhex(salt_hex)
        except ValueError:
            salt_bytes = salt_hex.encode("utf-8")

    dk = hashlib.pbkdf2_hmac(
        PBKDF2_HASH_NAME,
        str(password).encode("utf-8"),
        salt_bytes,
        PBKDF2_ITERATIONS,
    )
    return dk.hex(), salt_hex


def verify_relay_password(
    password: str, password_hash: str, password_salt: str
) -> bool:
    """
    Verify an SMTP Relay sub-account password in constant time.
    Always runs PBKDF2 even when inputs are missing to prevent timing-based enumeration.
    """
    if (
        not isinstance(password, str)
        or not password
        or not password_hash
        or not password_salt
    ):
        hash_relay_password(str(password or ""), _DUMMY_SALT)
        return False
    computed, _ = hash_relay_password(password, password_salt)
    return hmac.compare_digest(computed, str(password_hash).strip().lower())


def make_password_hint(password: str) -> str:
    """Build a non-sensitive masked preview of a generated relay password."""
    raw = str(password or "")
    if len(raw) >= 6:
        return f"smr_****{raw[-4:]}"
    return "smr_****"


def serialize_account(account: SmtpRelayAccount) -> Dict[str, Any]:
    """Serialize an SmtpRelayAccount while unconditionally stripping hash and salt."""
    data = account.model_dump(mode="json")
    data.pop("password_hash", None)
    data.pop("password_salt", None)
    return data


def serialize_upstream(
    upstream: SmtpRelayUpstream, reveal_secrets: bool = False
) -> Dict[str, Any]:
    """Serialize an SmtpRelayUpstream, masking non-empty passwords unless reveal_secrets=True."""
    data = upstream.model_dump(mode="json")
    if not reveal_secrets and data.get("password"):
        data["password"] = SECRET_MASK
    return data


# ---------------------------------------------------------------------------
# Validation, Allowlist, Loop Guard, and MIME Helpers
# ---------------------------------------------------------------------------


def _utc_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _contains_forbidden_ctrl(value: Any) -> bool:
    s = str(value or "")
    return ("\r" in s) or ("\n" in s) or ("\x00" in s)


def _assert_no_ctrl(value: Any, field_label: str) -> None:
    if _contains_forbidden_ctrl(value):
        raise ValueError(f"{field_label} 不能包含回车、换行或空字符。")


def _strip_ctrl_chars(value: str) -> str:
    return str(value or "").replace("\r", "").replace("\n", "").replace("\x00", "")


def _normalize_crlf(data: bytes) -> bytes:
    """Normalize any bare CR or bare LF line endings to strict RFC 5322 CRLF."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")


def _sanitize_error_text(
    text: str, secrets_to_mask: Iterable[str] = (), max_len: int = 500
) -> str:
    cleaned = _strip_ctrl_chars(str(text or "")).strip()
    for sec in secrets_to_mask:
        if sec and len(sec) >= 3:
            cleaned = cleaned.replace(sec, SECRET_MASK)
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    return cleaned


def normalize_recipient_patterns(raw: Any) -> List[str]:
    """Normalize comma/newline/semicolon-separated recipient allowlist entries."""
    if raw is None or raw == "":
        return []
    tokens: List[str] = []
    items = raw if isinstance(raw, (list, tuple, set)) else [raw]
    for item in items:
        s = str(item or "")
        if "\x00" in s:
            raise ValueError("收件人白名单条目不能包含空字符。")
        for part in re.split(r"[,，;\r\n]+", s):
            cleaned = part.strip().lower()
            if cleaned:
                tokens.append(cleaned)
    out: List[str] = []
    seen: Set[str] = set()
    for tok in tokens:
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def match_recipient_allowlist(
    recipient: str, allowed_recipients: List[str]
) -> bool:
    """
    Evaluate whether `recipient` matches the account's `allowed_recipients` allowlist.

    An empty allowlist permits all recipients. Supported patterns (case-insensitive):
    - Exact email address: `alice@example.com`
    - Domain with `@` prefix: `@example.com` (also accepts `*@example.com`)
    - Wildcard subdomain: `*.example.com` (matches `sub.example.com`, not `example.com`)
    - Bare domain: `example.com`
    """
    patterns = normalize_recipient_patterns(allowed_recipients)
    if not patterns:
        return True

    rcpt = str(recipient or "").strip().lower()
    if not rcpt or _contains_forbidden_ctrl(rcpt) or "@" not in rcpt:
        return False
    _, rcpt_domain = rcpt.rsplit("@", 1)
    if not rcpt_domain:
        return False

    for pat in patterns:
        if pat.startswith("*@*."):
            base = pat[4:]
            if base and rcpt_domain.endswith("." + base) and len(rcpt_domain) > len(base) + 1:
                return True
        elif pat.startswith("*@"):
            dom = pat[2:]
            if dom and rcpt_domain == dom:
                return True
        elif pat.startswith("@"):
            dom = pat[1:]
            if dom and rcpt_domain == dom:
                return True
        elif pat.startswith("*."):
            base = pat[2:]
            if base and rcpt_domain.endswith("." + base) and len(rcpt_domain) > len(base) + 1:
                return True
        elif "@" in pat:
            if rcpt == pat:
                return True
        else:
            if rcpt_domain == pat:
                return True
    return False


def _is_loopback_or_unspecified_host(host: str) -> bool:
    cleaned = str(host or "").strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1].strip()
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0].strip()
    cleaned = cleaned.rstrip(".")
    if cleaned in _LOOPBACK_HOSTS or cleaned.startswith("127."):
        return True
    try:
        ip_obj = ipaddress.ip_address(cleaned)
        if ip_obj.is_loopback or ip_obj.is_unspecified:
            return True
        ipv4_mapped = getattr(ip_obj, "ipv4_mapped", None)
        if ipv4_mapped is not None and (
            ipv4_mapped.is_loopback or ipv4_mapped.is_unspecified
        ):
            return True
    except ValueError:
        pass
    return False


def _check_upstream_self_loop(
    upstream_host: str,
    upstream_port: int,
    config: SmtpRelayConfig,
    bound_port: int = 0,
) -> None:
    """
    Prevent pointing an upstream SMTP server at the local SMTP Relay listener
    (which would create an infinite mail relay loop).
    """
    target_ports: Set[int] = set()
    if int(config.listen_port or 0) > 0:
        target_ports.add(int(config.listen_port))
    if int(bound_port or 0) > 0:
        target_ports.add(int(bound_port))

    if not target_ports or int(upstream_port) not in target_ports:
        return

    up_host = str(upstream_host or "").strip().lower()
    if up_host.startswith("[") and up_host.endswith("]"):
        up_host = up_host[1:-1].strip()
    listen_host = str(config.listen_host or "127.0.0.1").strip().lower()
    if listen_host.startswith("[") and listen_host.endswith("]"):
        listen_host = listen_host[1:-1].strip()

    is_self = False
    if _is_loopback_or_unspecified_host(up_host):
        is_self = True
    elif listen_host and up_host == listen_host:
        is_self = True
    elif listen_host in ("0.0.0.0", "::", ""):
        lan_ip = detect_lan_ipv4()
        if lan_ip and up_host == lan_ip.lower():
            is_self = True
        hint = str(config.public_host_hint or "").strip().lower()
        if hint and up_host == hint:
            is_self = True

    if is_self:
        raise ValueError(
            "上游 SMTP 服务器不能指向本机中继自身的监听地址和端口，否则会造成邮件死循环。"
        )


def _build_server_ssl_context(
    cert_path: str, key_path: str
) -> ssl.SSLContext:
    cert_str = str(cert_path or "").strip()
    key_str = str(key_path or "").strip()
    if not cert_str or not key_str:
        raise ValueError("启用 STARTTLS 或 SSL 模式时必须填写证书路径和私钥路径。")
    _assert_no_ctrl(cert_str, "TLS 证书路径")
    _assert_no_ctrl(key_str, "TLS 私钥路径")

    c_path = Path(cert_str)
    k_path = Path(key_str)
    if not c_path.is_file():
        raise ValueError(f"TLS 证书文件不存在或不可读：{cert_str}")
    if not k_path.is_file():
        raise ValueError(f"TLS 私钥文件不存在或不可读：{key_str}")

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if hasattr(ssl, "OP_NO_COMPRESSION"):
        ctx.options |= ssl.OP_NO_COMPRESSION
    try:
        ctx.load_cert_chain(certfile=str(c_path), keyfile=str(k_path))
    except Exception as exc:
        raise ValueError(f"加载 TLS 证书或私钥失败：{exc}") from exc
    return ctx


def _parse_mime_bytes(raw_bytes: bytes) -> Tuple[email.message.Message, bool]:
    """
    Parse raw MIME bytes using modern `policy.default` (returning `(msg, True)`),
    falling back to `compat32` (`(msg, False)`) for legacy/malformed payloads.
    """
    try:
        msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
        return msg, True
    except Exception:
        msg = email.message_from_bytes(raw_bytes, policy=email.policy.compat32)
        return msg, False


def _extract_relay_hop_count(msg: email.message.Message) -> int:
    headers = msg.get_all(RELAY_HOP_HEADER) or []
    max_val = 0
    for val in headers:
        try:
            parsed = int(str(val).strip())
            if parsed > max_val:
                max_val = parsed
        except (TypeError, ValueError):
            continue
    return max(max_val, len(headers))


def _format_header_addr_modern(display_name: str, addr: str) -> str:
    clean_name = _strip_ctrl_chars(display_name).strip()
    clean_addr = _strip_ctrl_chars(addr).strip()
    if not clean_name:
        return clean_addr
    if "@" in clean_addr:
        try:
            return str(
                email.headerregistry.Address(
                    display_name=clean_name, addr_spec=clean_addr
                )
            )
        except Exception:
            pass
    return email.utils.formataddr((clean_name, clean_addr))


def _format_header_addr_compat(display_name: str, addr: str) -> str:
    clean_name = _strip_ctrl_chars(display_name).strip()
    clean_addr = _strip_ctrl_chars(addr).strip()
    if not clean_name:
        return clean_addr
    encoded_name = email.header.Header(clean_name, "utf-8").encode()
    return email.utils.formataddr((encoded_name, clean_addr))


def rewrite_mime_message(
    raw_bytes: bytes,
    mail_from: str,
    upstream_sender: str,
    upstream_sender_name: str = "",
    account_name: str = "",
    sender_rewrite_mode: str = "rewrite_preserve_name",
    subject_prefix: str = "",
    next_hop: int = 1,
) -> Tuple[str, bytes, str]:
    """
    Rewrite envelope sender, MIME `From` / `Reply-To` / `Subject` headers, and hop counter
    while preserving all original HTML, plain text, CID images, and binary attachments.

    Returns `(effective_envelope_from, outbound_crlf_mime_bytes, effective_subject)`.
    """
    clean_mail_from = _strip_ctrl_chars(mail_from).strip()
    clean_upstream_sender = _strip_ctrl_chars(upstream_sender).strip()
    clean_upstream_name = _strip_ctrl_chars(upstream_sender_name).strip()
    clean_account_name = _strip_ctrl_chars(account_name).strip()
    clean_prefix = _strip_ctrl_chars(subject_prefix)

    msg, is_modern = _parse_mime_bytes(raw_bytes)

    raw_subject_header = msg.get("Subject")
    decoded_subject = _strip_ctrl_chars(_decode_mime_header(raw_subject_header))
    effective_subject = decoded_subject
    should_update_subject = False
    if clean_prefix and not decoded_subject.startswith(clean_prefix):
        effective_subject = f"{clean_prefix}{decoded_subject}"
        should_update_subject = True

    def _apply_mutations(target_msg: email.message.Message, modern: bool) -> str:
        raw_from = target_msg.get("From")
        orig_dname, orig_header_addr = email.utils.parseaddr(str(raw_from or ""))
        orig_dname = _strip_ctrl_chars(_decode_mime_header(orig_dname)).strip()
        orig_addr = _strip_ctrl_chars(orig_header_addr or clean_mail_from).strip()

        fmt_addr = _format_header_addr_modern if modern else _format_header_addr_compat

        if sender_rewrite_mode == "passthrough":
            envelope_from = clean_mail_from or clean_upstream_sender
        elif sender_rewrite_mode == "rewrite_strict":
            envelope_from = clean_upstream_sender or clean_mail_from
            display_name = clean_upstream_name or clean_account_name
            if envelope_from:
                del target_msg["From"]
                target_msg["From"] = fmt_addr(display_name, envelope_from)
        else:
            # Default: "rewrite_preserve_name"
            envelope_from = clean_upstream_sender or clean_mail_from
            display_name = orig_dname or clean_upstream_name or clean_account_name
            if envelope_from:
                del target_msg["From"]
                target_msg["From"] = fmt_addr(display_name, envelope_from)
                if (
                    orig_addr
                    and orig_addr.lower() != envelope_from.lower()
                    and not target_msg.get("Reply-To")
                ):
                    target_msg["Reply-To"] = fmt_addr(orig_dname, orig_addr)

        if should_update_subject:
            del target_msg["Subject"]
            if modern:
                target_msg["Subject"] = effective_subject
            else:
                target_msg["Subject"] = email.header.Header(
                    effective_subject, "utf-8"
                ).encode()

        del target_msg[RELAY_HOP_HEADER]
        target_msg[RELAY_HOP_HEADER] = str(max(1, int(next_hop)))
        return envelope_from

    envelope_from = _apply_mutations(msg, is_modern)

    out_bytes: bytes
    try:
        if is_modern:
            out_bytes = msg.as_bytes(policy=email.policy.SMTP)
        else:
            out_bytes = msg.as_bytes()
    except Exception:
        # Fallback to compat32 if an unusual header tripped strict SMTP policy serialization
        fallback_msg = email.message_from_bytes(
            raw_bytes, policy=email.policy.compat32
        )
        envelope_from = _apply_mutations(fallback_msg, False)
        out_bytes = fallback_msg.as_bytes()

    return envelope_from, _normalize_crlf(out_bytes), effective_subject


def _translate_upstream_error(
    exc: Exception, upstream: SmtpRelayUpstream
) -> str:
    raw = _sanitize_error_text(str(exc), secrets_to_mask=(upstream.password,))
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        code = getattr(exc, "smtp_code", 535)
        return (
            f"认证失败（{code}）：请检查发件邮箱账号与客户端授权码"
            "（QQ/163/Gmail 等需使用独立授权码而非登录密码）。"
        )
    if isinstance(exc, ssl.SSLError):
        return (
            f"SSL/TLS 握手失败：请检查端口与加密方式是否匹配"
            f"（465 通常选 SSL，587 通常选 STARTTLS，25 通常选明文）。详情：{raw}"
        )
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return f"连接上游 SMTP 服务器（{upstream.host}:{upstream.port}）超时，请检查地址、端口及网络连通性。"
    if isinstance(exc, socket.gaierror):
        return f"无法解析上游 SMTP 域名（{upstream.host}），请检查服务器地址拼写和 DNS 设置。"
    if isinstance(exc, ConnectionRefusedError):
        return f"上游 SMTP 服务器（{upstream.host}:{upstream.port}）拒绝连接，请检查端口或服务状态。"
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return (
            "上游 SMTP 服务器意外断开连接：请检查端口与加密方式是否匹配"
            "（例如 465 端口需选择 SSL，587 端口需选择 STARTTLS）。"
        )
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return f"发件人地址被上游服务器拒收（请确认发件人邮箱与认证账号一致）：{raw}"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return f"收件人地址被上游服务器拒收：{raw}"
    if isinstance(exc, smtplib.SMTPResponseException):
        return f"上游 SMTP 返回错误（{exc.smtp_code}）：{raw}"
    return f"上游 SMTP 错误（{type(exc).__name__}）：{raw}"


def _translate_bind_error(exc: Exception, cfg: SmtpRelayConfig) -> str:
    if isinstance(exc, PermissionError):
        return (
            f"无权限监听端口 {cfg.listen_host}:{cfg.listen_port}"
            "（1024 以下特权端口可能需要管理员权限，建议改用 2525 等高位端口）。"
        )
    if isinstance(exc, OSError):
        return f"无法启动 SMTP 中继监听 {cfg.listen_host}:{cfg.listen_port}：{exc}"
    return f"启动 SMTP 中继失败：{exc}"


# ---------------------------------------------------------------------------
# Stream STARTTLS Upgrade Helper (Python 3.10 / 3.11 / 3.12 Compatible)
# ---------------------------------------------------------------------------


async def _upgrade_stream_starttls(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    ssl_ctx: ssl.SSLContext,
    handshake_timeout: float = 15.0,
) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """
    Upgrade an existing asyncio StreamReader/StreamWriter to server-side TLS.
    Uses `StreamWriter.start_tls` on Python 3.11+ and `BaseEventLoop.start_tls`
    fallback on Python 3.10.
    """
    await writer.drain()
    if hasattr(writer, "start_tls"):
        await writer.start_tls(
            ssl_ctx, ssl_handshake_timeout=handshake_timeout
        )
        if hasattr(reader, "_transport"):
            reader._transport = writer.transport  # type: ignore[attr-defined]
        return reader, writer

    # Python 3.10 fallback
    loop = asyncio.get_running_loop()
    protocol = writer._protocol  # type: ignore[attr-defined]
    new_transport = await loop.start_tls(
        writer.transport,
        protocol,
        ssl_ctx,
        server_side=True,
        ssl_handshake_timeout=handshake_timeout,
    )
    writer._transport = new_transport  # type: ignore[attr-defined]
    protocol._transport = new_transport  # type: ignore[attr-defined]
    protocol._over_ssl = True  # type: ignore[attr-defined]
    if hasattr(reader, "_transport"):
        reader._transport = new_transport  # type: ignore[attr-defined]
    return reader, writer


# ---------------------------------------------------------------------------
# Protocol Framing Exceptions & Address Parsers
# ---------------------------------------------------------------------------


class _BareCrlfError(Exception):
    def __init__(self, fatal: bool = False) -> None:
        super().__init__("Bare CR or LF in SMTP command")
        self.fatal = fatal


class _LineTooLongError(Exception):
    pass


class _NullByteError(Exception):
    pass


def _parse_mail_from_arg(
    arg: str,
) -> Tuple[Optional[str], Dict[str, str], Optional[Tuple[int, str]]]:
    """
    Parse `MAIL` argument (`FROM:<addr> [params...]`).
    Returns `(addr_or_none, params_dict, error_tuple_or_none)`.
    Note: empty `<>` bounce sender returns `addr = ""` (not `None`).
    """
    if _contains_forbidden_ctrl(arg):
        return None, {}, (501, "5.1.7 Invalid control character in sender")

    m = re.match(r"(?i)^FROM\s*:\s*(.*)$", arg.strip())
    if not m:
        return None, {}, (501, "5.5.4 Syntax: MAIL FROM:<address>")
    rest = m.group(1).strip()
    if not rest:
        return None, {}, (501, "5.1.7 Bad sender address syntax")

    if rest.startswith("<"):
        close_idx = rest.find(">")
        if close_idx == -1:
            return None, {}, (501, "5.1.7 Missing closing angle bracket in MAIL FROM")
        addr = rest[1:close_idx].strip()
        tail = rest[close_idx + 1 :].strip()
    else:
        parts = rest.split(None, 1)
        addr = parts[0].strip()
        tail = parts[1].strip() if len(parts) > 1 else ""

    if "<" in addr or ">" in addr or _contains_forbidden_ctrl(addr):
        return None, {}, (501, "5.1.7 Bad sender address syntax")
    if addr != "" and not _EMAIL_ADDR_RE.match(addr):
        return None, {}, (501, "5.1.7 Bad sender address syntax")

    params: Dict[str, str] = {}
    if tail:
        for tok in tail.split():
            if "=" in tok:
                k, v = tok.split("=", 1)
                params[k.upper()] = v
            else:
                params[tok.upper()] = ""

    return addr, params, None


def _parse_rcpt_to_arg(
    arg: str,
) -> Tuple[Optional[str], Optional[Tuple[int, str]]]:
    """
    Parse `RCPT` argument (`TO:<addr> [params...]`).
    Returns `(addr_or_none, error_tuple_or_none)`.
    """
    if _contains_forbidden_ctrl(arg):
        return None, (501, "5.1.3 Invalid control character in recipient")

    m = re.match(r"(?i)^TO\s*:\s*(.*)$", arg.strip())
    if not m:
        return None, (501, "5.5.4 Syntax: RCPT TO:<address>")
    rest = m.group(1).strip()
    if not rest:
        return None, (501, "5.1.3 Bad recipient address syntax")

    if rest.startswith("<"):
        close_idx = rest.find(">")
        if close_idx == -1:
            return None, (501, "5.1.3 Missing closing angle bracket in RCPT TO")
        addr = rest[1:close_idx].strip()
    else:
        addr = rest.split(None, 1)[0].strip()

    if not addr or "<" in addr or ">" in addr or _contains_forbidden_ctrl(addr):
        return None, (501, "5.1.3 Bad recipient address syntax")
    if not _EMAIL_ADDR_RE.match(addr):
        return None, (501, "5.1.3 Bad recipient address syntax")

    return addr, None


# ---------------------------------------------------------------------------
# RFC 5321 / 4954 / 3207 Asyncio SMTP Session Handler
# ---------------------------------------------------------------------------


class _SmtpRelaySession:
    """Single TCP client SMTP protocol session with strict RFC & security enforcement."""

    def __init__(
        self,
        manager: "SmtpRelayManager",
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        client_ip: str,
        ssl_ctx: Optional[ssl.SSLContext],
        config: SmtpRelayConfig,
    ) -> None:
        self.manager = manager
        self.reader = reader
        self.writer = writer
        self.client_ip = client_ip
        self.ssl_ctx = ssl_ctx
        self.config = config

        self.is_tls: bool = writer.get_extra_info("ssl_object") is not None
        self.helo_domain: Optional[str] = None
        self.authenticated_account_id: Optional[str] = None
        self.authenticated_username: Optional[str] = None
        self.authenticated_password_hash: Optional[str] = None
        self.mail_from: Optional[str] = None
        self.rcpt_to: List[str] = []
        self.mail_size_declared: Optional[int] = None

        self._buf = bytearray()
        self._auth_fails_in_conn: int = 0
        self._bare_crlf_errors: int = 0
        self._command_count: int = 0

    @property
    def _max_message_bytes(self) -> int:
        return max(1, int(self.config.max_message_size_mb or 10)) * 1024 * 1024

    @property
    def _banner_host(self) -> str:
        raw = _strip_ctrl_chars(self.config.banner_hostname).strip()
        safe = _EHLO_SAFE_RE.sub("", raw)[:128]
        return safe or "omnipush.local"

    def _clear_auth(self) -> None:
        self.authenticated_account_id = None
        self.authenticated_username = None
        self.authenticated_password_hash = None
        self._reset_transaction()

    def _load_active_authenticated_account(self) -> Optional[SmtpRelayAccount]:
        """Re-verify that the authenticated account still exists, is enabled, and was not rotated."""
        if not self.authenticated_account_id or not self.authenticated_password_hash:
            return None
        account = self.manager.storage.get_smtp_relay_account(
            self.authenticated_account_id
        )
        if (
            account is None
            or not account.enabled
            or not account.password_hash
            or not hmac.compare_digest(
                account.password_hash, self.authenticated_password_hash
            )
        ):
            self._clear_auth()
            return None
        return account

    def _reset_transaction(self) -> None:
        self.mail_from = None
        self.rcpt_to = []
        self.mail_size_declared = None

    async def _send_reply(self, code: int, message: str) -> None:
        safe_msg = _strip_ctrl_chars(message)
        self.writer.write(f"{code} {safe_msg}\r\n".encode("utf-8", errors="replace"))
        await self.writer.drain()

    async def _send_multiline(self, code: int, lines: List[str]) -> None:
        if not lines:
            await self._send_reply(code, "OK")
            return
        chunks: List[bytes] = []
        last_idx = len(lines) - 1
        for idx, line in enumerate(lines):
            sep = " " if idx == last_idx else "-"
            safe_line = _strip_ctrl_chars(line)
            chunks.append(
                f"{code}{sep}{safe_line}\r\n".encode("utf-8", errors="replace")
            )
        self.writer.write(b"".join(chunks))
        await self.writer.drain()

    async def _read_command_line(
        self, timeout: float = IDLE_COMMAND_TIMEOUT_SECONDS
    ) -> Optional[bytes]:
        """
        Incrementally read a single SMTP command line strictly terminated by `\\r\\n`.
        Enforces `MAX_COMMAND_LINE_BYTES` and rejects bare `\\r`, bare `\\n`, and `\\x00`.
        """
        while True:
            idx_lf = self._buf.find(b"\n")
            if idx_lf != -1:
                if idx_lf + 1 > MAX_COMMAND_LINE_BYTES:
                    self._buf.clear()
                    raise _LineTooLongError()
                if idx_lf == 0 or self._buf[idx_lf - 1] != 0x0D:
                    del self._buf[: idx_lf + 1]
                    raise _BareCrlfError(fatal=False)
                if b"\r" in self._buf[: idx_lf - 1]:
                    del self._buf[: idx_lf + 1]
                    raise _BareCrlfError(fatal=False)
                line = bytes(self._buf[: idx_lf - 1])
                del self._buf[: idx_lf + 1]
                if b"\x00" in line:
                    raise _NullByteError()
                return line

            # No LF yet; reject bare CR followed by any non-LF byte immediately
            if len(self._buf) >= 2 and b"\r" in self._buf[:-1]:
                self._buf.clear()
                raise _BareCrlfError(fatal=True)

            if len(self._buf) > MAX_COMMAND_LINE_BYTES:
                self._buf.clear()
                raise _LineTooLongError()

            chunk = await asyncio.wait_for(self.reader.read(4096), timeout=timeout)
            if not chunk:
                if self._buf and b"\r" in self._buf:
                    self._buf.clear()
                    raise _BareCrlfError(fatal=True)
                return None
            self._buf.extend(chunk)

    async def _read_data_payload(
        self,
        max_bytes: int,
        timeout: float = DATA_TIMEOUT_SECONDS,
        total_timeout: float = DATA_TOTAL_TIMEOUT_SECONDS,
    ) -> Tuple[Optional[bytes], bool, bool]:
        """
        Stream SMTP DATA body until strict `\\r\\n.\\r\\n` (or initial `.\\r\\n`).
        Rejects SMTP smuggling terminators (bare `\\n.\\n`, `\\r.\\n`, `\\n.\\r\\n`),
        performs RFC 5321 §4.5.2 dot-unstuffing, enforces `max_bytes` incrementally
        without buffering oversized payloads in RAM, and enforces both per-chunk
        and total-transfer deadlines to defeat DATA Slowloris attacks.

        Returns `(payload_bytes_or_none, exceeded_limit, force_close)`.
        If EOF occurs before end-of-DATA, returns `(None, False, True)`.
        """
        out = bytearray()
        total_bytes = 0
        exceeded = False
        pending_seg_len = 0
        drained_after_exceed = 0
        deadline = time.monotonic() + max(1.0, float(total_timeout))

        while True:
            while True:
                idx = self._buf.find(b"\r\n")
                if idx == -1:
                    break
                seg = bytes(self._buf[:idx])
                del self._buf[: idx + 2]

                if seg == b"." and pending_seg_len == 0:
                    if exceeded:
                        return None, True, False
                    return bytes(out), False, False

                if pending_seg_len == 0:
                    if seg.startswith(b"."):
                        seg = seg[1:]
                    seg_size = len(seg) + 2
                    total_bytes += seg_size
                    if total_bytes > max_bytes:
                        if not exceeded:
                            exceeded = True
                            out.clear()
                        drained_after_exceed += seg_size
                        if drained_after_exceed > MAX_OVERSIZE_DRAIN_BYTES:
                            return None, True, True
                    elif not exceeded:
                        out.extend(seg)
                        out.extend(b"\r\n")
                else:
                    seg_size = len(seg) + 2
                    total_bytes += seg_size
                    pending_seg_len = 0
                    if exceeded:
                        drained_after_exceed += seg_size
                        if drained_after_exceed > MAX_OVERSIZE_DRAIN_BYTES:
                            return None, True, True

            # No CRLF currently in buffer; enforce RAM cap for long/unbroken chunks
            if not exceeded and (total_bytes + len(self._buf) > max_bytes):
                exceeded = True
                out.clear()

            if exceeded and len(self._buf) > 1:
                discard_len = len(self._buf) - 1
                del self._buf[:discard_len]
                pending_seg_len += discard_len
                total_bytes += discard_len
                drained_after_exceed += discard_len
                if drained_after_exceed > MAX_OVERSIZE_DRAIN_BYTES:
                    return None, True, True

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError("DATA total transfer timeout")
            chunk = await asyncio.wait_for(
                self.reader.read(8192), timeout=min(timeout, remaining)
            )
            if not chunk:
                return None, exceeded, True
            self._buf.extend(chunk)

    async def run(self) -> None:
        await self._send_reply(
            220, f"{self._banner_host} ESMTP OmniPush Relay Ready"
        )

        while True:
            try:
                raw_line = await self._read_command_line(IDLE_COMMAND_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                await self._send_reply(421, "4.4.2 Connection timed out")
                return
            except _BareCrlfError as exc:
                self._command_count += 1
                self._bare_crlf_errors += 1
                await self._send_reply(
                    500, "5.5.2 Bare CR or LF not permitted in command"
                )
                if (
                    exc.fatal
                    or self._bare_crlf_errors >= 3
                    or self._command_count > MAX_COMMANDS_PER_CONNECTION
                ):
                    return
                continue
            except _LineTooLongError:
                await self._send_reply(500, "5.5.2 Line too long")
                return
            except _NullByteError:
                await self._send_reply(500, "5.5.2 Null byte not permitted in command")
                return

            if raw_line is None:
                return

            self._command_count += 1
            if self._command_count > MAX_COMMANDS_PER_CONNECTION:
                await self._send_reply(421, "4.7.0 Too many commands in this session")
                return

            line_str = raw_line.decode("utf-8", errors="replace")
            if not line_str.strip():
                await self._send_reply(500, "5.5.2 Empty command")
                continue

            verb_raw, _, arg_raw = line_str.partition(" ")
            verb = verb_raw.strip().upper()

            if verb == "EHLO":
                await self._cmd_ehlo(arg_raw)
            elif verb == "HELO":
                await self._cmd_helo(arg_raw)
            elif verb == "STARTTLS":
                should_close = await self._cmd_starttls(arg_raw)
                if should_close:
                    return
            elif verb == "AUTH":
                should_close = await self._cmd_auth(arg_raw)
                if should_close:
                    return
            elif verb == "MAIL":
                await self._cmd_mail(arg_raw)
            elif verb == "RCPT":
                await self._cmd_rcpt(arg_raw)
            elif verb == "DATA":
                should_close = await self._cmd_data(arg_raw)
                if should_close:
                    return
            elif verb == "RSET":
                self._reset_transaction()
                await self._send_reply(250, "2.0.0 OK")
            elif verb == "NOOP":
                await self._send_reply(250, "2.0.0 OK")
            elif verb == "QUIT":
                await self._send_reply(221, "2.0.0 Bye")
                return
            elif verb == "VRFY":
                await self._send_reply(252, "2.5.2 Cannot VRFY user")
            elif verb == "EXPN":
                await self._send_reply(502, "5.5.1 Command not implemented")
            elif verb == "HELP":
                await self._send_reply(
                    214,
                    "2.0.0 Commands: EHLO HELO STARTTLS AUTH MAIL RCPT DATA RSET NOOP QUIT",
                )
            else:
                await self._send_reply(502, "5.5.1 Command not implemented")

    async def _cmd_ehlo(self, arg: str) -> None:
        domain = arg.strip()
        if not domain:
            await self._send_reply(501, "5.5.4 Syntax: EHLO hostname")
            return
        self.helo_domain = domain
        self._reset_transaction()
        safe_client = _EHLO_SAFE_RE.sub("", domain)[:128] or "client"

        caps: List[str] = [
            f"{self._banner_host} Hello {safe_client}",
            f"SIZE {self._max_message_bytes}",
            "8BITMIME",
            "SMTPUTF8",
        ]
        if (
            self.config.tls_mode == "starttls"
            and not self.is_tls
            and self.ssl_ctx is not None
        ):
            caps.append("STARTTLS")

        auth_blocked_by_tls = (
            self.config.tls_mode == "starttls"
            and self.config.require_tls_for_auth
            and not self.is_tls
        )
        if not auth_blocked_by_tls:
            caps.append("AUTH PLAIN LOGIN")

        await self._send_multiline(250, caps)

    async def _cmd_helo(self, arg: str) -> None:
        domain = arg.strip()
        if not domain:
            await self._send_reply(501, "5.5.4 Syntax: HELO hostname")
            return
        self.helo_domain = domain
        self._reset_transaction()
        safe_client = _EHLO_SAFE_RE.sub("", domain)[:128] or "client"
        await self._send_reply(250, f"{self._banner_host} Hello {safe_client}")

    async def _cmd_starttls(self, arg: str) -> bool:
        if arg.strip():
            await self._send_reply(501, "5.5.4 Syntax: STARTTLS (no parameters)")
            return False
        if self.is_tls:
            await self._send_reply(503, "5.5.1 TLS already active")
            return False
        if self.config.tls_mode != "starttls" or self.ssl_ctx is None:
            await self._send_reply(454, "4.7.0 TLS not available")
            return False
        # CVE-2011-0411: reject pipelined plaintext bytes buffered after STARTTLS
        if len(self._buf) > 0:
            await self._send_reply(
                501, "5.5.4 Cannot pipeline commands after STARTTLS"
            )
            return True

        await self._send_reply(220, "2.0.0 Ready to start TLS")
        try:
            self.reader, self.writer = await _upgrade_stream_starttls(
                self.reader, self.writer, self.ssl_ctx
            )
        except Exception as exc:
            logger.debug(f"SMTP Relay STARTTLS handshake failed from {self.client_ip}: {exc}")
            return True

        # RFC 3207 §4.2: discard prior protocol state after TLS upgrade
        self.is_tls = True
        self.helo_domain = None
        self._clear_auth()
        self._buf.clear()
        return False

    async def _record_failed_auth(
        self, code: int = 535, msg: str = "5.7.8 Authentication credentials invalid"
    ) -> bool:
        """Record a failed AUTH attempt; returns True if the connection should be closed."""
        self._auth_fails_in_conn += 1
        ip_blocked = self.manager._record_ip_auth_failure(
            self.client_ip, int(self.config.auth_fail_max_attempts or 10)
        )
        if ip_blocked:
            await self._send_reply(
                421, "4.7.0 Too many authentication failures, try again later"
            )
            return True
        await self._send_reply(code, msg)
        return self._auth_fails_in_conn >= MAX_AUTH_FAILS_PER_CONN

    async def _read_sasl_continuation(self) -> Tuple[Optional[str], bool]:
        """Read a SASL continuation line. Returns `(line_or_none, cancelled_or_error)`."""
        try:
            raw = await self._read_command_line(IDLE_COMMAND_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            await self._send_reply(421, "4.4.2 Authentication timeout")
            return None, True
        except _BareCrlfError:
            await self._send_reply(500, "5.5.2 Bare CR or LF not permitted")
            return None, True
        except _LineTooLongError:
            await self._send_reply(500, "5.5.2 Line too long")
            return None, True
        except _NullByteError:
            await self._send_reply(500, "5.5.2 Null byte not permitted")
            return None, True

        if raw is None:
            return None, True
        text = raw.decode("utf-8", errors="replace").strip()
        if text == "*":
            await self._send_reply(501, "5.7.0 Authentication cancelled")
            return "*", False
        return text, False

    async def _cmd_auth(self, arg: str) -> bool:
        if self.authenticated_account_id is not None:
            await self._send_reply(503, "5.5.1 Already authenticated")
            return False
        if self.mail_from is not None:
            await self._send_reply(
                503, "5.5.1 AUTH not permitted during mail transaction"
            )
            return False
        if (
            self.config.tls_mode == "starttls"
            and self.config.require_tls_for_auth
            and not self.is_tls
        ):
            await self._send_reply(530, "5.7.0 Must issue a STARTTLS command first")
            return False
        if self.manager._is_ip_auth_blocked(
            self.client_ip, int(self.config.auth_fail_max_attempts or 10)
        ):
            await self._send_reply(
                421, "4.7.0 Too many authentication failures, try again later"
            )
            return True

        parts = arg.strip().split(None, 1)
        if not parts:
            await self._send_reply(501, "5.5.4 Syntax: AUTH mechanism [initial-response]")
            return False
        mech = parts[0].upper()
        initial = parts[1].strip() if len(parts) > 1 else None

        username = ""
        password = ""
        authzid = ""

        if mech == "PLAIN":
            if initial is None:
                self.writer.write(b"334 \r\n")
                await self.writer.drain()
                cont, err = await self._read_sasl_continuation()
                if err:
                    return True
                if cont == "*":
                    return False
                b64_payload = cont or ""
            else:
                b64_payload = "" if initial == "=" else initial

            try:
                decoded = base64.b64decode(b64_payload.encode("ascii"), validate=True)
            except Exception:
                return await self._record_failed_auth(
                    501, "5.5.2 Invalid base64 encoding"
                )

            segments = decoded.split(b"\x00")
            if len(segments) != 3:
                return await self._record_failed_auth(
                    501, "5.5.2 Invalid PLAIN authentication payload"
                )
            try:
                authzid = segments[0].decode("utf-8")
                username = segments[1].decode("utf-8")
                password = segments[2].decode("utf-8")
            except UnicodeDecodeError:
                return await self._record_failed_auth()

            if authzid and authzid.strip().lower() != username.strip().lower():
                await asyncio.to_thread(
                    verify_relay_password, password, _DUMMY_HASH, _DUMMY_SALT
                )
                return await self._record_failed_auth()

        elif mech == "LOGIN":
            if initial is not None:
                user_b64 = "" if initial == "=" else initial
            else:
                await self._send_reply(334, "VXNlcm5hbWU6")
                cont, err = await self._read_sasl_continuation()
                if err:
                    return True
                if cont == "*":
                    return False
                user_b64 = cont or ""

            try:
                username = base64.b64decode(
                    user_b64.encode("ascii"), validate=True
                ).decode("utf-8")
            except Exception:
                return await self._record_failed_auth(
                    501, "5.5.2 Invalid base64 encoding"
                )

            await self._send_reply(334, "UGFzc3dvcmQ6")
            cont_pw, err_pw = await self._read_sasl_continuation()
            if err_pw:
                return True
            if cont_pw == "*":
                return False
            pass_b64 = cont_pw or ""

            try:
                password = base64.b64decode(
                    pass_b64.encode("ascii"), validate=True
                ).decode("utf-8")
            except Exception:
                return await self._record_failed_auth(
                    501, "5.5.2 Invalid base64 encoding"
                )
        else:
            await self._send_reply(504, "5.5.4 Unrecognized authentication type")
            return False

        # Reject embedded control characters in decoded username without leaking timing
        if not username.strip() or _contains_forbidden_ctrl(username):
            await asyncio.to_thread(
                verify_relay_password, password, _DUMMY_HASH, _DUMMY_SALT
            )
            return await self._record_failed_auth()

        account = self.manager.storage.get_smtp_relay_account_by_username(username)
        if account is None:
            await asyncio.to_thread(
                verify_relay_password, password, _DUMMY_HASH, _DUMMY_SALT
            )
            return await self._record_failed_auth()

        ok = await asyncio.to_thread(
            verify_relay_password,
            password,
            account.password_hash,
            account.password_salt,
        )
        if not ok or not account.enabled:
            return await self._record_failed_auth()

        self.authenticated_account_id = account.id
        self.authenticated_username = account.username
        self.authenticated_password_hash = account.password_hash
        await self._send_reply(235, "2.7.0 Authentication successful")
        return False

    async def _cmd_mail(self, arg: str) -> None:
        if self.authenticated_account_id is None:
            await self._send_reply(530, "5.7.0 Authentication required")
            return
        if self._load_active_authenticated_account() is None:
            await self._send_reply(
                530, "5.7.0 Credentials revoked or account disabled"
            )
            return
        if self.mail_from is not None:
            await self._send_reply(503, "5.5.1 Nested MAIL command")
            return

        addr, params, err = _parse_mail_from_arg(arg)
        if err is not None or addr is None:
            code, msg = err or (501, "5.1.7 Bad sender address syntax")
            await self._send_reply(code, msg)
            return

        declared_size: Optional[int] = None
        if "SIZE" in params:
            try:
                declared_size = int(params["SIZE"])
                if declared_size < 0:
                    raise ValueError("negative")
            except ValueError:
                await self._send_reply(501, "5.5.4 Invalid SIZE parameter")
                return
            if declared_size > self._max_message_bytes:
                await self._send_reply(
                    552, "5.3.4 Message size exceeds fixed limit"
                )
                return

        self.mail_from = addr
        self.rcpt_to = []
        self.mail_size_declared = declared_size
        await self._send_reply(250, "2.1.0 OK")

    async def _cmd_rcpt(self, arg: str) -> None:
        if self.authenticated_account_id is None:
            await self._send_reply(530, "5.7.0 Authentication required")
            return
        if self.mail_from is None:
            await self._send_reply(503, "5.5.1 Need MAIL command")
            return

        addr, err = _parse_rcpt_to_arg(arg)
        if err is not None or not addr:
            code, msg = err or (501, "5.1.3 Bad recipient address syntax")
            await self._send_reply(code, msg)
            return

        account = self._load_active_authenticated_account()
        if account is None:
            await self._send_reply(
                530, "5.7.0 Credentials revoked or account disabled"
            )
            return

        if len(self.rcpt_to) >= int(account.max_recipients_per_mail or 10):
            self.manager._record_policy_rejection(
                account=account,
                client_ip=self.client_ip,
                mail_from=self.mail_from,
                rcpt_to=[*self.rcpt_to, addr],
                error_message="超出单封邮件最大收件人数限制",
            )
            await self._send_reply(452, "4.5.3 Too many recipients")
            return

        if not match_recipient_allowlist(addr, account.allowed_recipients):
            self.manager._record_policy_rejection(
                account=account,
                client_ip=self.client_ip,
                mail_from=self.mail_from,
                rcpt_to=[addr],
                error_message=f"收件人不在白名单范围内: {addr}",
            )
            await self._send_reply(
                550, "5.7.1 Recipient not permitted by relay policy"
            )
            return

        if addr.lower() not in {r.lower() for r in self.rcpt_to}:
            self.rcpt_to.append(addr)
        await self._send_reply(250, "2.1.5 OK")

    async def _cmd_data(self, arg: str) -> bool:
        if arg.strip():
            await self._send_reply(501, "5.5.4 Syntax: DATA (no parameters)")
            return False
        if self.authenticated_account_id is None:
            await self._send_reply(530, "5.7.0 Authentication required")
            return False
        if self.mail_from is None:
            await self._send_reply(503, "5.5.1 Need MAIL command")
            return False
        if not self.rcpt_to:
            await self._send_reply(503, "5.5.1 Need RCPT command")
            return False

        account = self._load_active_authenticated_account()
        if account is None:
            await self._send_reply(
                530, "5.7.0 Credentials revoked or account disabled"
            )
            return False

        # Enforce daily quota and per-minute rate limit before accepting payload,
        # reserving an in-flight slot atomically to prevent concurrent TOCTOU overshoot.
        quota_err = self.manager._check_and_consume_account_quota(
            account=account,
            client_ip=self.client_ip,
            mail_from=self.mail_from,
            rcpt_to=list(self.rcpt_to),
        )
        if quota_err is not None:
            code, msg = quota_err
            self._reset_transaction()
            await self._send_reply(code, msg)
            return False

        try:
            await self._send_reply(354, "End data with <CR><LF>.<CR><LF>")

            try:
                payload, exceeded, force_close = await self._read_data_payload(
                    self._max_message_bytes, DATA_TIMEOUT_SECONDS
                )
            except asyncio.TimeoutError:
                self._reset_transaction()
                await self._send_reply(421, "4.4.2 Data timeout")
                return True

            mail_from = self.mail_from
            rcpt_to = list(self.rcpt_to)
            self._reset_transaction()

            if exceeded:
                self.manager._record_policy_rejection(
                    account=account,
                    client_ip=self.client_ip,
                    mail_from=mail_from,
                    rcpt_to=rcpt_to,
                    error_message=f"邮件体积超出上限 ({self.config.max_message_size_mb} MB)",
                )
                await self._send_reply(552, "5.3.4 Message size exceeds fixed limit")
                return force_close

            if payload is None:
                # Peer disconnected mid-DATA before terminating CRLF.CRLF
                return True

            # Re-verify account wasn't disabled or rotated while DATA was streaming
            fresh_account = self._load_active_authenticated_account()
            if fresh_account is None:
                await self._send_reply(
                    530, "5.7.0 Credentials revoked or account disabled"
                )
                return True

            code, reply_msg = await self.manager._handle_relayed_message(
                account=fresh_account,
                client_ip=self.client_ip,
                mail_from=mail_from,
                rcpt_to=rcpt_to,
                raw_bytes=payload,
            )
            await self._send_reply(code, reply_msg)
            return False
        finally:
            self.manager._release_account_inflight(account.id)


# ---------------------------------------------------------------------------
# SmtpRelayManager (Server Lifecycle, Routing, Push Bridge & CRUD)
# ---------------------------------------------------------------------------


class SmtpRelayManager:
    """
    Security-hardened pure-Python asyncio SMTP Relay server and control-plane manager.
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: Optional["OmniPushEngine"] = None,
        upstream_sender_fn: Optional[
            Callable[[SmtpRelayUpstream, str, List[str], bytes], None]
        ] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self._upstream_sender_fn = upstream_sender_fn or self._send_via_upstream_sync

        self._server: Optional[asyncio.base_events.Server] = None
        self._ssl_ctx: Optional[ssl.SSLContext] = None
        self._bound_host: str = ""
        self._bound_port: int = 0
        self._last_error: Optional[str] = None

        self._lifecycle_lock: Optional[asyncio.Lock] = None
        self._lifecycle_lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self._startup_task: Optional[asyncio.Task[Any]] = None

        self._active_tasks: Set[asyncio.Task[Any]] = set()
        self._active_writers: Set[asyncio.StreamWriter] = set()
        self._active_connections: int = 0
        self._per_ip_connections: Dict[str, int] = defaultdict(int)
        self._auth_failures: Dict[str, deque[float]] = defaultdict(deque)
        self._account_rate_windows: Dict[str, deque[float]] = defaultdict(deque)
        self._account_inflight: Dict[str, int] = defaultdict(int)
        self._upstream_inflight: Dict[str, int] = defaultdict(int)
        self._rr_counters: Dict[str, int] = {}
        self._state_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._server is not None and self._server.is_serving()

    @property
    def bound_host(self) -> str:
        return self._bound_host if self.running else ""

    @property
    def bound_port(self) -> int:
        return self._bound_port if self.running else 0

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    def _get_lifecycle_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lifecycle_lock is None or self._lifecycle_lock_loop is not loop:
            self._lifecycle_lock = asyncio.Lock()
            self._lifecycle_lock_loop = loop
        return self._lifecycle_lock

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Schedule asynchronous SMTP Relay startup if enabled and an event loop is running."""
        cfg = self.get_config()
        if not cfg.enabled:
            return
        if self.running:
            return
        if self._startup_task is not None and not self._startup_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        task = loop.create_task(
            self.ensure_started(), name="omnipush-smtp-relay-start"
        )
        self._startup_task = task

        def _on_done(fut: asyncio.Task[Any]) -> None:
            if self._startup_task is fut:
                self._startup_task = None
            if not fut.cancelled():
                exc = fut.exception()
                if exc is not None:
                    self._last_error = str(exc)
                    logger.warning(f"SMTP Relay startup failed: {exc}")

        task.add_done_callback(_on_done)

    async def ensure_started(self) -> Dict[str, Any]:
        """Bind immediately if enabled, or ensure stopped if disabled."""
        async with self._get_lifecycle_lock():
            cfg = self.get_config()
            if not cfg.enabled:
                await self._stop_server_locked()
                self._last_error = None
                return self.get_status()
            if self.running:
                return self.get_status()
            await self._start_server_locked(cfg)
            return self.get_status()

    async def reload(self) -> Dict[str, Any]:
        """Cleanly stop any existing listener and rebind using the latest persisted config."""
        async with self._get_lifecycle_lock():
            await self._stop_server_locked()
            cfg = self.get_config()
            if cfg.enabled:
                await self._start_server_locked(cfg)
            else:
                self._last_error = None
            return self.get_status()

    async def shutdown(self) -> None:
        """Stop the listening server and terminate all active client tasks promptly."""
        if self._startup_task is not None and not self._startup_task.done():
            self._startup_task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.gather(self._startup_task, return_exceptions=True),
                    timeout=1.0,
                )
            except asyncio.TimeoutError:
                pass
            self._startup_task = None

        async with self._get_lifecycle_lock():
            await self._stop_server_locked()

    async def _start_server_locked(self, cfg: SmtpRelayConfig) -> None:
        ssl_ctx: Optional[ssl.SSLContext] = None
        try:
            if cfg.tls_mode in ("starttls", "ssl"):
                ssl_ctx = _build_server_ssl_context(
                    cfg.tls_cert_path, cfg.tls_key_path
                )

            server = await asyncio.start_server(
                self._handle_client,
                host=cfg.listen_host,
                port=int(cfg.listen_port),
                ssl=(ssl_ctx if cfg.tls_mode == "ssl" else None),
                backlog=128,
            )
            bound_host = cfg.listen_host
            bound_port = int(cfg.listen_port)
            if server.sockets:
                sockname = server.sockets[0].getsockname()
                if len(sockname) >= 2:
                    bound_host = str(sockname[0])
                    bound_port = int(sockname[1])

            self._server = server
            self._ssl_ctx = ssl_ctx
            self._bound_host = bound_host
            self._bound_port = bound_port
            self._last_error = None
            logger.info(
                f"SMTP Relay listening on {bound_host}:{bound_port} (tls_mode={cfg.tls_mode})"
            )
        except Exception as exc:
            self._server = None
            self._ssl_ctx = None
            self._bound_host = ""
            self._bound_port = 0
            self._last_error = _translate_bind_error(exc, cfg)
            logger.warning(f"SMTP Relay failed to bind: {self._last_error}")

    async def _stop_server_locked(self) -> None:
        server = self._server
        self._server = None
        self._ssl_ctx = None
        self._bound_host = ""
        self._bound_port = 0

        if server is not None:
            server.close()

        # Close active writers so blocked reads unblock immediately
        for writer in list(self._active_writers):
            try:
                writer.close()
            except Exception:
                pass

        tasks = [t for t in list(self._active_tasks) if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=2.0,
                )
            except asyncio.TimeoutError:
                pass

        if server is not None:
            try:
                await asyncio.wait_for(server.wait_closed(), timeout=2.0)
            except (asyncio.TimeoutError, Exception):
                pass

        self._active_tasks.clear()
        self._active_writers.clear()
        with self._state_lock:
            self._active_connections = 0
            self._per_ip_connections.clear()

    # ------------------------------------------------------------------
    # Connection Handling & Security Rate/Connection Accounting
    # ------------------------------------------------------------------

    def _try_acquire_connection(self, client_ip: str, max_total: int) -> bool:
        with self._state_lock:
            if self._active_connections >= max(1, int(max_total)):
                return False
            if self._per_ip_connections[client_ip] >= MAX_CONNECTIONS_PER_IP:
                return False
            self._active_connections += 1
            self._per_ip_connections[client_ip] += 1
            return True

    def _release_connection(self, client_ip: str) -> None:
        with self._state_lock:
            self._active_connections = max(0, self._active_connections - 1)
            cur = self._per_ip_connections.get(client_ip, 0) - 1
            if cur <= 0:
                self._per_ip_connections.pop(client_ip, None)
            else:
                self._per_ip_connections[client_ip] = cur

    def _prune_auth_failures_locked(self, now: float) -> None:
        cutoff = now - AUTH_FAIL_WINDOW_SECONDS
        stale_ips: List[str] = []
        for ip, dq in self._auth_failures.items():
            while dq and dq[0] < cutoff:
                dq.popleft()
            if not dq:
                stale_ips.append(ip)
        for ip in stale_ips:
            self._auth_failures.pop(ip, None)

    def _is_ip_auth_blocked(self, client_ip: str, max_attempts: int) -> bool:
        now = time.monotonic()
        cutoff = now - AUTH_FAIL_WINDOW_SECONDS
        with self._state_lock:
            dq = self._auth_failures.get(client_ip)
            if not dq:
                return False
            while dq and dq[0] < cutoff:
                dq.popleft()
            if not dq:
                self._auth_failures.pop(client_ip, None)
                return False
            return len(dq) >= max(1, int(max_attempts))

    def _record_ip_auth_failure(self, client_ip: str, max_attempts: int) -> bool:
        now = time.monotonic()
        cutoff = now - AUTH_FAIL_WINDOW_SECONDS
        with self._state_lock:
            if len(self._auth_failures) > 1024:
                self._prune_auth_failures_locked(now)
            dq = self._auth_failures[client_ip]
            while dq and dq[0] < cutoff:
                dq.popleft()
            dq.append(now)
            return len(dq) >= max(1, int(max_attempts))

    def _release_account_inflight(self, account_id: str) -> None:
        with self._state_lock:
            cur = self._account_inflight.get(account_id, 0) - 1
            if cur <= 0:
                self._account_inflight.pop(account_id, None)
            else:
                self._account_inflight[account_id] = cur

    def _try_acquire_upstream_slot(self, upstream: SmtpRelayUpstream) -> bool:
        today = _utc_today_str()
        with self._state_lock:
            fresh = self.storage.get_smtp_relay_upstream(upstream.id)
            if fresh is None or not fresh.enabled:
                return False
            used_today = fresh.sent_today if fresh.sent_today_date == today else 0
            inflight = self._upstream_inflight.get(upstream.id, 0)
            if fresh.daily_limit > 0 and (used_today + inflight) >= fresh.daily_limit:
                return False
            self._upstream_inflight[upstream.id] = inflight + 1
            return True

    def _release_upstream_slot(self, upstream_id: str) -> None:
        with self._state_lock:
            cur = self._upstream_inflight.get(upstream_id, 0) - 1
            if cur <= 0:
                self._upstream_inflight.pop(upstream_id, None)
            else:
                self._upstream_inflight[upstream_id] = cur

    def _check_and_consume_account_quota(
        self,
        account: SmtpRelayAccount,
        client_ip: str,
        mail_from: str,
        rcpt_to: List[str],
    ) -> Optional[Tuple[int, str]]:
        today = _utc_today_str()
        now = time.monotonic()
        cutoff = now - 60.0

        daily_exceeded = False
        rate_exceeded = False
        with self._state_lock:
            fresh = self.storage.get_smtp_relay_account(account.id) or account
            used_today = fresh.sent_today if fresh.sent_today_date == today else 0
            inflight = self._account_inflight.get(account.id, 0)
            if fresh.daily_limit > 0 and (used_today + inflight) >= fresh.daily_limit:
                daily_exceeded = True
            elif fresh.rate_limit_per_minute > 0:
                dq = self._account_rate_windows[account.id]
                while dq and dq[0] < cutoff:
                    dq.popleft()
                if len(dq) >= fresh.rate_limit_per_minute:
                    rate_exceeded = True
                else:
                    dq.append(now)
                    self._account_inflight[account.id] = inflight + 1
            else:
                self._account_inflight[account.id] = inflight + 1

        if daily_exceeded:
            self._record_policy_rejection(
                account=account,
                client_ip=client_ip,
                mail_from=mail_from,
                rcpt_to=rcpt_to,
                error_message=f"已达到每日发信限额 ({account.daily_limit})",
            )
            return (451, "4.7.1 Daily sending quota exceeded")

        if rate_exceeded:
            self._record_policy_rejection(
                account=account,
                client_ip=client_ip,
                mail_from=mail_from,
                rcpt_to=rcpt_to,
                error_message=f"已触发每分钟发信频率限制 ({account.rate_limit_per_minute}/min)",
            )
            return (451, "4.7.1 Rate limit exceeded")

        return None

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        client_ip = str(peer[0]) if isinstance(peer, (tuple, list)) and peer else "unknown"
        cfg = self.get_config()

        if not self._try_acquire_connection(client_ip, int(cfg.max_connections or 64)):
            try:
                writer.write(b"421 4.7.0 Too many concurrent connections\r\n")
                await writer.drain()
            except Exception:
                pass
            finally:
                try:
                    writer.close()
                    await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
                except Exception:
                    pass
            return

        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_tasks.add(current_task)
        self._active_writers.add(writer)

        try:
            session = _SmtpRelaySession(
                manager=self,
                reader=reader,
                writer=writer,
                client_ip=client_ip,
                ssl_ctx=self._ssl_ctx,
                config=cfg,
            )
            await session.run()
        except asyncio.CancelledError:
            raise
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass
        except Exception as exc:
            logger.warning(f"SMTP Relay session error from {client_ip}: {exc}")
        finally:
            self._active_writers.discard(writer)
            if current_task is not None:
                self._active_tasks.discard(current_task)
            self._release_connection(client_ip)
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Relayed Message Delivery, Upstream Failover/RR & Push Bridge
    # ------------------------------------------------------------------

    def _record_policy_rejection(
        self,
        account: SmtpRelayAccount,
        client_ip: str,
        mail_from: str,
        rcpt_to: List[str],
        error_message: str,
        subject: str = "",
        size_bytes: int = 0,
    ) -> None:
        try:
            self.storage.add_smtp_relay_log(
                SmtpRelayLog(
                    account_id=account.id,
                    account_name=account.name,
                    username=account.username,
                    client_ip=client_ip,
                    mail_from=mail_from,
                    rcpt_to=list(rcpt_to),
                    subject=subject,
                    size_bytes=size_bytes,
                    delivery_mode=account.delivery_mode,
                    status="rejected",
                    error_message=_sanitize_error_text(error_message),
                    duration_ms=0,
                )
            )
        except Exception as exc:
            logger.debug(f"Failed to record SMTP relay rejection log: {exc}")

    def _select_candidate_upstreams(
        self, account: SmtpRelayAccount
    ) -> List[SmtpRelayUpstream]:
        all_upstreams = self.storage.list_smtp_relay_upstreams(enabled_only=False)
        enabled_map = {u.id: u for u in all_upstreams if u.enabled}

        ordered: List[SmtpRelayUpstream] = []
        if account.upstream_ids:
            seen: Set[str] = set()
            for uid in account.upstream_ids:
                if uid in enabled_map and uid not in seen:
                    seen.add(uid)
                    ordered.append(enabled_map[uid])
        else:
            ordered = [u for u in all_upstreams if u.enabled]

        today = _utc_today_str()
        candidates: List[SmtpRelayUpstream] = []
        with self._state_lock:
            for u in ordered:
                used_today = u.sent_today if u.sent_today_date == today else 0
                inflight = self._upstream_inflight.get(u.id, 0)
                if u.daily_limit > 0 and (used_today + inflight) >= u.daily_limit:
                    continue
                candidates.append(u)

        if account.routing_strategy == "round_robin" and len(candidates) > 1:
            with self._state_lock:
                idx = self._rr_counters.get(account.id, 0)
                self._rr_counters[account.id] = (idx + 1) % 1_000_000_000
            start = idx % len(candidates)
            candidates = candidates[start:] + candidates[:start]

        return candidates

    @staticmethod
    def _send_via_upstream_sync(
        upstream: SmtpRelayUpstream,
        envelope_from: str,
        rcpt_to: List[str],
        mime_bytes: bytes,
    ) -> None:
        timeout = max(3.0, float(upstream.timeout_seconds or 20))
        smtp_obj: Optional[smtplib.SMTP] = None
        try:
            if upstream.security == "ssl":
                smtp_obj = smtplib.SMTP_SSL(
                    upstream.host,
                    int(upstream.port),
                    timeout=timeout,
                    context=get_shared_ssl_context(),
                )
            else:
                smtp_obj = smtplib.SMTP(
                    upstream.host,
                    int(upstream.port),
                    timeout=timeout,
                )
                smtp_obj.ehlo()
                if upstream.security == "starttls":
                    smtp_obj.starttls(context=get_shared_ssl_context())
                    smtp_obj.ehlo()

            if upstream.user and upstream.password:
                smtp_obj.login(upstream.user, upstream.password)

            has_utf8_addr = not envelope_from.isascii() or any(
                not r.isascii() for r in rcpt_to
            )
            mail_opts = ["SMTPUTF8"] if has_utf8_addr else []
            refused = smtp_obj.sendmail(
                envelope_from, rcpt_to, mime_bytes, mail_options=mail_opts
            )
            if refused and len(refused) >= len(rcpt_to):
                raise smtplib.SMTPRecipientsRefused(refused)
        finally:
            if smtp_obj is not None:
                try:
                    smtp_obj.quit()
                except Exception:
                    try:
                        smtp_obj.close()
                    except Exception:
                        pass

    async def _dispatch_to_push_engine(
        self,
        account: SmtpRelayAccount,
        msg: email.message.Message,
        mail_from: str,
        rcpt_to: List[str],
        effective_subject: str,
    ) -> Tuple[bool, str]:
        if self.engine is None:
            return False, "推送引擎未初始化"

        body_text, images = _extract_email_body_and_images(msg, extract_images=True)
        # Ensure HTML fallback if `_extract_email_body_and_images` saw non-standard part
        if not body_text and not msg.is_multipart():
            raw_payload = msg.get_payload(decode=True)
            if isinstance(raw_payload, (bytes, bytearray)):
                decoded = _decode_bytes_safely(
                    bytes(raw_payload), msg.get_content_charset()
                )
                if (msg.get_content_type() or "").lower() == "text/html":
                    body_text = _html_to_clean_text(decoded)
                else:
                    body_text = decoded.strip()

        from_display = (
            _strip_ctrl_chars(_decode_mime_header(msg.get("From")))
            or mail_from
            or "(未知发件人)"
        )
        rcpt_display = ", ".join(rcpt_to)
        content_lines = [
            f"- **来源账号**: {account.name} (`{account.username}`)",
            f"- **发件人**: {from_display}",
            f"- **收件人**: {rcpt_display}",
            "",
            body_text.strip() or "(空邮件正文)",
        ]

        attachments = [
            MediaAttachment(
                kind="image",
                filename=str(img.get("filename") or "email_image.png"),
                mime_type=str(img.get("mime_type") or "image/png"),
                base64_data=str(img.get("base64_data") or ""),
            )
            for img in images
            if img.get("base64_data")
        ]

        push_msg = PushMessage(
            title=effective_subject or "(无主题邮件)",
            content="\n".join(content_lines),
            format=MessageFormat.MARKDOWN,
            level=MessageLevel.INFO,
            source=f"smtp_relay:{account.username}",
            profile=account.push_profile or None,
            channels=list(account.push_channels) if account.push_channels else None,
            attachments=attachments,
            tags=["smtp_relay", account.username],
            extra={
                "smtp_relay_account_id": account.id,
                "smtp_relay_username": account.username,
                "mail_from": mail_from,
                "rcpt_to": list(rcpt_to),
            },
        )
        report = await self.engine.dispatch(push_msg)
        accepted = bool(
            getattr(report, "overall_success", False)
            or getattr(report, "suppressed_by_dedup", False)
            or getattr(report, "queued_by_dnd", False)
            or getattr(report, "storm_buffered", False)
            or getattr(report, "suppressed_by_rule", None)
        )
        if accepted:
            return True, ""

        results = getattr(report, "results", None) or {}
        if not results:
            return False, "没有配置可用的 OmniPush 推送渠道"
        err_msgs = [
            f"{cid}: {getattr(r, 'error', 'failed')}"
            for cid, r in results.items()
            if not getattr(r, "success", False)
        ]
        return False, "; ".join(err_msgs)[:400] or "OmniPush 推送分发失败"

    async def _handle_relayed_message(
        self,
        account: SmtpRelayAccount,
        client_ip: str,
        mail_from: str,
        rcpt_to: List[str],
        raw_bytes: bytes,
    ) -> Tuple[int, str]:
        started = time.perf_counter()
        today = _utc_today_str()
        size_bytes = len(raw_bytes)

        msg, _ = _parse_mime_bytes(raw_bytes)
        raw_subject = _strip_ctrl_chars(_decode_mime_header(msg.get("Subject")))
        clean_prefix = _strip_ctrl_chars(account.subject_prefix)
        effective_subject = (
            f"{clean_prefix}{raw_subject}"
            if (clean_prefix and not raw_subject.startswith(clean_prefix))
            else raw_subject
        )

        # Mail loop detection
        hop_count = _extract_relay_hop_count(msg)
        if hop_count >= MAX_RELAY_HOPS:
            self._record_policy_rejection(
                account=account,
                client_ip=client_ip,
                mail_from=mail_from,
                rcpt_to=rcpt_to,
                subject=effective_subject,
                size_bytes=size_bytes,
                error_message=f"检测到邮件循环转发（hops={hop_count}）",
            )
            return (554, "5.4.6 Too many hops (mail loop detected)")

        next_hop = hop_count + 1
        mode = account.delivery_mode

        # --------------------------------------------------------------
        # Mode 1: push_only
        # --------------------------------------------------------------
        if mode == "push_only":
            try:
                push_ok, push_err = await self._dispatch_to_push_engine(
                    account=account,
                    msg=msg,
                    mail_from=mail_from,
                    rcpt_to=rcpt_to,
                    effective_subject=effective_subject,
                )
            except Exception as exc:
                push_ok = False
                push_err = _sanitize_error_text(str(exc))

            duration_ms = int((time.perf_counter() - started) * 1000)
            self.storage.record_smtp_relay_account_result(
                account.id, success=push_ok, today_str=today
            )
            self.storage.add_smtp_relay_log(
                SmtpRelayLog(
                    account_id=account.id,
                    account_name=account.name,
                    username=account.username,
                    client_ip=client_ip,
                    mail_from=mail_from,
                    rcpt_to=list(rcpt_to),
                    subject=effective_subject,
                    size_bytes=size_bytes,
                    delivery_mode=mode,
                    status="sent" if push_ok else "failed",
                    error_message="" if push_ok else push_err,
                    duration_ms=duration_ms,
                )
            )
            if push_ok:
                return (250, "2.0.0 Message accepted for push delivery")
            return (451, "4.4.1 Push notification delivery failed")

        # --------------------------------------------------------------
        # Mode 2 & 3: smtp_only / both
        # --------------------------------------------------------------
        candidates = self._select_candidate_upstreams(account)
        smtp_ok = False
        used_upstream: Optional[SmtpRelayUpstream] = None
        upstream_errors: List[str] = []

        if not candidates:
            upstream_errors.append("没有可用的上游 SMTP 通道（均已禁用或达到每日上限）")
        else:
            for upstream in candidates:
                if not self._try_acquire_upstream_slot(upstream):
                    continue
                upstream_sender = (upstream.sender or upstream.user or "").strip()
                envelope_from, outbound_bytes, rewritten_subject = rewrite_mime_message(
                    raw_bytes=raw_bytes,
                    mail_from=mail_from,
                    upstream_sender=upstream_sender,
                    upstream_sender_name=upstream.sender_name,
                    account_name=account.name,
                    sender_rewrite_mode=account.sender_rewrite_mode,
                    subject_prefix=account.subject_prefix,
                    next_hop=next_hop,
                )
                effective_subject = rewritten_subject
                try:
                    await asyncio.to_thread(
                        self._upstream_sender_fn,
                        upstream,
                        envelope_from,
                        list(rcpt_to),
                        outbound_bytes,
                    )
                    self.storage.record_smtp_relay_upstream_result(
                        upstream.id, success=True, today_str=today
                    )
                    smtp_ok = True
                    used_upstream = upstream
                    break
                except Exception as exc:
                    friendly_err = _translate_upstream_error(exc, upstream)
                    self.storage.record_smtp_relay_upstream_result(
                        upstream.id,
                        success=False,
                        error=friendly_err,
                        today_str=today,
                    )
                    upstream_errors.append(f"[{upstream.name}] {friendly_err}")
                    logger.warning(
                        f"SMTP Relay upstream '{upstream.name}' failed for account '{account.username}': {friendly_err}"
                    )
                finally:
                    self._release_upstream_slot(upstream.id)
            if not smtp_ok and not upstream_errors:
                upstream_errors.append("没有可用的上游 SMTP 通道（均已禁用或达到每日上限）")

        # If mode == "both", also dispatch to OmniPush notification engine without breaking SMTP 250
        push_warning = ""
        if mode == "both":
            try:
                push_ok, push_err = await self._dispatch_to_push_engine(
                    account=account,
                    msg=msg,
                    mail_from=mail_from,
                    rcpt_to=rcpt_to,
                    effective_subject=effective_subject,
                )
                if not push_ok and push_err:
                    push_warning = f"Push 镜像告警: {push_err}"
                    logger.warning(
                        f"SMTP Relay push mirror warning for '{account.username}': {push_err}"
                    )
            except Exception as exc:
                push_warning = f"Push 镜像异常: {_sanitize_error_text(str(exc))}"
                logger.warning(
                    f"SMTP Relay push mirror exception for '{account.username}': {push_warning}"
                )

        duration_ms = int((time.perf_counter() - started) * 1000)
        self.storage.record_smtp_relay_account_result(
            account.id, success=smtp_ok, today_str=today
        )

        if smtp_ok:
            log_err = push_warning
        else:
            log_err = " | ".join(upstream_errors)
            if push_warning:
                log_err = f"{log_err} | {push_warning}" if log_err else push_warning

        self.storage.add_smtp_relay_log(
            SmtpRelayLog(
                account_id=account.id,
                account_name=account.name,
                username=account.username,
                client_ip=client_ip,
                mail_from=mail_from,
                rcpt_to=list(rcpt_to),
                subject=effective_subject,
                size_bytes=size_bytes,
                delivery_mode=mode,
                upstream_id=used_upstream.id if used_upstream else None,
                upstream_name=used_upstream.name if used_upstream else "",
                status="sent" if smtp_ok else "failed",
                error_message=_sanitize_error_text(log_err),
                duration_ms=duration_ms,
            )
        )

        if smtp_ok:
            return (250, "2.0.0 Message accepted for delivery")
        if not candidates:
            return (451, "4.4.1 No available upstream SMTP server")
        return (451, "4.4.1 Upstream SMTP delivery failed, please retry later")

    # ------------------------------------------------------------------
    # Status & Global Config API
    # ------------------------------------------------------------------

    def get_config(self) -> SmtpRelayConfig:
        raw = self.storage.get_setting(SMTP_RELAY_CONFIG_KEY, default=None)
        if isinstance(raw, dict):
            try:
                return SmtpRelayConfig.model_validate(raw)
            except Exception as exc:
                logger.warning(f"Invalid smtp_relay_config in storage, using defaults: {exc}")
        return SmtpRelayConfig()

    async def update_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("配置参数必须是 JSON 对象。")

        current = self.get_config().model_dump(mode="json")
        merged = dict(current)
        for key in SmtpRelayConfig.model_fields.keys():
            if key in payload and payload[key] is not None:
                merged[key] = payload[key]

        for field_key, label in (
            ("listen_host", "监听地址"),
            ("banner_hostname", "Banner 主机名"),
            ("public_host_hint", "对外访问地址提示"),
            ("tls_cert_path", "TLS 证书路径"),
            ("tls_key_path", "TLS 私钥路径"),
        ):
            val = str(merged.get(field_key) or "")
            _assert_no_ctrl(val, label)
            merged[field_key] = val.strip()

        if not merged["listen_host"]:
            merged["listen_host"] = "127.0.0.1"
        if not merged["banner_hostname"]:
            merged["banner_hostname"] = "omnipush.local"

        try:
            cfg = SmtpRelayConfig.model_validate(merged)
        except Exception as exc:
            raise ValueError(f"SMTP 中继配置参数无效：{exc}") from exc

        if cfg.tls_mode != "plain":
            _build_server_ssl_context(cfg.tls_cert_path, cfg.tls_key_path)

        # Ensure new listen_host/listen_port will not collide with any existing upstream
        if cfg.listen_port > 0:
            for upstream in self.storage.list_smtp_relay_upstreams():
                _check_upstream_self_loop(upstream.host, upstream.port, cfg)

        self.storage.set_setting(SMTP_RELAY_CONFIG_KEY, cfg.model_dump(mode="json"))
        return await self.reload()

    def get_status(self) -> Dict[str, Any]:
        cfg = self.get_config()
        upstreams = self.storage.list_smtp_relay_upstreams()
        accounts = self.storage.list_smtp_relay_accounts()
        today = _utc_today_str()

        if cfg.public_host_hint.strip():
            connect_host = cfg.public_host_hint.strip()
        elif cfg.listen_host.strip() in ("0.0.0.0", "::", ""):
            connect_host = detect_lan_ipv4() or "127.0.0.1"
        else:
            connect_host = cfg.listen_host.strip()

        return {
            "config": cfg.model_dump(mode="json"),
            "running": self.running,
            "bound_host": self.bound_host,
            "bound_port": self.bound_port,
            "connect_host": connect_host,
            "last_error": self._last_error,
            "upstreams_count": len(upstreams),
            "enabled_upstreams_count": sum(1 for u in upstreams if u.enabled),
            "accounts_count": len(accounts),
            "enabled_accounts_count": sum(1 for a in accounts if a.enabled),
            "sent_today": sum(
                a.sent_today for a in accounts if a.sent_today_date == today
            ),
            "total_sent": sum(a.total_sent for a in accounts),
            "total_failed": sum(a.total_failed for a in accounts),
        }

    # ------------------------------------------------------------------
    # Upstreams CRUD, Channel Import & Connectivity Test
    # ------------------------------------------------------------------

    def list_upstreams(self, reveal_secrets: bool = False) -> List[Dict[str, Any]]:
        return [
            serialize_upstream(u, reveal_secrets=reveal_secrets)
            for u in self.storage.list_smtp_relay_upstreams()
        ]

    def _validate_and_prepare_upstream_fields(
        self, data: Dict[str, Any]
    ) -> Dict[str, Any]:
        cleaned = dict(data)
        for key, label in (
            ("name", "上游名称"),
            ("host", "上游 SMTP 地址"),
            ("user", "认证账号"),
            ("sender", "发件人邮箱"),
            ("sender_name", "发件人显示名"),
        ):
            val = str(cleaned.get(key) or "")
            _assert_no_ctrl(val, label)
            cleaned[key] = val.strip()

        if not cleaned.get("host"):
            raise ValueError("请填写上游 SMTP 服务器地址。")
        if not cleaned.get("name"):
            cleaned["name"] = cleaned["host"]
        if not cleaned.get("sender") and cleaned.get("user"):
            cleaned["sender"] = cleaned["user"]
        if "password" in cleaned and cleaned["password"] is not None:
            cleaned["password"] = str(cleaned["password"])
            _assert_no_ctrl(cleaned["password"], "上游 SMTP 授权码")

        return cleaned

    def create_upstream(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("上游配置必须是 JSON 对象。")
        raw = {
            k: v
            for k, v in payload.items()
            if k
            in {
                "name",
                "host",
                "port",
                "security",
                "user",
                "password",
                "sender",
                "sender_name",
                "enabled",
                "daily_limit",
                "timeout_seconds",
            }
            and v is not None
        }
        cleaned = self._validate_and_prepare_upstream_fields(raw)
        try:
            upstream = SmtpRelayUpstream.model_validate(cleaned)
        except Exception as exc:
            raise ValueError(f"上游 SMTP 配置无效：{exc}") from exc

        _check_upstream_self_loop(
            upstream.host, upstream.port, self.get_config(), self.bound_port
        )
        saved = self.storage.save_smtp_relay_upstream(upstream)
        return serialize_upstream(saved, reveal_secrets=False)

    def update_upstream(
        self, upstream_id: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        existing = self.storage.get_smtp_relay_upstream(upstream_id)
        if existing is None:
            raise KeyError(f"未找到上游 SMTP 通道: {upstream_id}")
        if not isinstance(payload, dict):
            raise ValueError("上游配置必须是 JSON 对象。")

        merged = existing.model_dump(mode="json")
        allowed_keys = {
            "name",
            "host",
            "port",
            "security",
            "user",
            "password",
            "sender",
            "sender_name",
            "enabled",
            "daily_limit",
            "timeout_seconds",
        }
        for key in allowed_keys:
            if key not in payload:
                continue
            val = payload[key]
            if key == "password":
                if val is None or val == SECRET_MASK:
                    continue
                merged["password"] = str(val)
            elif val is not None:
                merged[key] = val

        cleaned = self._validate_and_prepare_upstream_fields(merged)
        try:
            upstream = SmtpRelayUpstream.model_validate(cleaned)
        except Exception as exc:
            raise ValueError(f"上游 SMTP 配置无效：{exc}") from exc

        _check_upstream_self_loop(
            upstream.host, upstream.port, self.get_config(), self.bound_port
        )
        saved = self.storage.save_smtp_relay_upstream(upstream)
        return serialize_upstream(saved, reveal_secrets=False)

    def delete_upstream(self, upstream_id: str) -> bool:
        deleted = self.storage.delete_smtp_relay_upstream(upstream_id)
        if deleted:
            for acc in self.storage.list_smtp_relay_accounts():
                if upstream_id in acc.upstream_ids:
                    new_ids = [uid for uid in acc.upstream_ids if uid != upstream_id]
                    self.storage.save_smtp_relay_account(
                        acc.model_copy(update={"upstream_ids": new_ids})
                    )
        return deleted

    def import_from_smtp_channels(self) -> Dict[str, Any]:
        """Import existing `smtp`/`email` notification channels as SMTP Relay upstreams."""
        existing_upstreams = self.storage.list_smtp_relay_upstreams()
        existing_keys: Set[Tuple[str, int, str]] = {
            (u.host.strip().lower(), int(u.port), u.user.strip().lower())
            for u in existing_upstreams
        }
        relay_cfg = self.get_config()

        imported_list: List[Dict[str, Any]] = []
        imported = 0
        skipped = 0

        for ch in self.storage.list_channels():
            if ch.channel_type.strip().lower() not in ("smtp", "email"):
                continue
            cfg = ch.config or {}
            host = str(
                cfg.get("host")
                or cfg.get("mail_host")
                or cfg.get("smtp_mail_host")
                or ""
            ).strip()
            if not host or _contains_forbidden_ctrl(host):
                skipped += 1
                continue

            try:
                port = int(
                    cfg.get("port")
                    or cfg.get("mail_port")
                    or cfg.get("smtp_mail_port")
                    or 465
                )
            except (TypeError, ValueError):
                port = 465
            if not (1 <= port <= 65535):
                skipped += 1
                continue

            def _parse_bool_cfg(val: Any) -> bool:
                if isinstance(val, str):
                    return val.strip().lower() not in ("false", "0", "no", "off", "")
                return bool(val)

            if "use_ssl" in cfg and cfg["use_ssl"] is not None:
                use_ssl = _parse_bool_cfg(cfg["use_ssl"])
            elif "smtp_use_ssl" in cfg and cfg["smtp_use_ssl"] is not None:
                use_ssl = _parse_bool_cfg(cfg["smtp_use_ssl"])
            else:
                use_ssl = port == 465

            if use_ssl:
                security = "ssl"
            elif port == 587:
                security = "starttls"
            else:
                security = "plain"

            user = str(
                cfg.get("user")
                or cfg.get("mail_user")
                or cfg.get("smtp_mail_user")
                or ""
            ).strip()
            raw_pwd = (
                cfg.get("password")
                if cfg.get("password") not in (None, "")
                else cfg.get("mail_pass")
                if cfg.get("mail_pass") not in (None, "")
                else cfg.get("smtp_mail_pass")
            )
            password = str(raw_pwd) if raw_pwd is not None else ""
            sender = str(
                cfg.get("sender") or cfg.get("smtp_sender") or user
            ).strip()
            if any(_contains_forbidden_ctrl(v) for v in (user, password, sender, ch.name)):
                skipped += 1
                continue

            dedupe_key = (host.lower(), port, user.lower())
            if dedupe_key in existing_keys:
                skipped += 1
                continue

            try:
                _check_upstream_self_loop(host, port, relay_cfg, self.bound_port)
                upstream = SmtpRelayUpstream(
                    name=ch.name.strip() or f"{host}:{port}",
                    host=host,
                    port=port,
                    security=security,
                    user=user,
                    password=password,
                    sender=sender,
                    enabled=bool(ch.enabled),
                )
                saved = self.storage.save_smtp_relay_upstream(upstream)
                existing_keys.add(dedupe_key)
                imported_list.append(serialize_upstream(saved, reveal_secrets=False))
                imported += 1
            except Exception as exc:
                logger.debug(f"Skipping SMTP channel '{ch.id}' during import: {exc}")
                skipped += 1

        return {
            "imported": imported,
            "skipped": skipped,
            "upstreams": imported_list,
        }

    def _test_upstream_sync(
        self, upstream: SmtpRelayUpstream, test_recipient: str
    ) -> Dict[str, Any]:
        started = time.perf_counter()
        timeout = max(3.0, float(upstream.timeout_seconds or 20))
        smtp_obj: Optional[smtplib.SMTP] = None
        try:
            if upstream.security == "ssl":
                smtp_obj = smtplib.SMTP_SSL(
                    upstream.host,
                    int(upstream.port),
                    timeout=timeout,
                    context=get_shared_ssl_context(),
                )
            else:
                smtp_obj = smtplib.SMTP(
                    upstream.host,
                    int(upstream.port),
                    timeout=timeout,
                )
                smtp_obj.ehlo()
                if upstream.security == "starttls":
                    smtp_obj.starttls(context=get_shared_ssl_context())
                    smtp_obj.ehlo()

            if upstream.user and upstream.password:
                smtp_obj.login(upstream.user, upstream.password)

            sent_test_mail = False
            if test_recipient:
                envelope_from = (upstream.sender or upstream.user or "").strip()
                if not envelope_from:
                    raise ValueError("发送测试邮件需要填写发件人邮箱或认证账号。")
                mime = MIMEText(
                    f"这是一封来自 OmniPush SMTP 中继的连通性测试邮件。\n"
                    f"上游通道：{upstream.name} ({upstream.host}:{upstream.port})\n"
                    f"测试时间：{utc_now_iso()}\n",
                    "plain",
                    "utf-8",
                )
                mime["Subject"] = email.header.Header(
                    "OmniPush SMTP 中继测试邮件", "utf-8"
                )
                mime["From"] = _format_header_addr_compat(
                    upstream.sender_name or "OmniPush SMTP Relay", envelope_from
                )
                mime["To"] = test_recipient
                mime[RELAY_HOP_HEADER] = "1"
                raw_test = _normalize_crlf(mime.as_bytes())
                smtp_obj.sendmail(envelope_from, [test_recipient], raw_test)
                sent_test_mail = True

            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "sent_test_mail": sent_test_mail,
                "message": (
                    f"上游 SMTP 认证成功，测试邮件已发送至 {test_recipient}。"
                    if sent_test_mail
                    else "上游 SMTP 连接与认证测试成功。"
                ),
            }
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            friendly = (
                str(exc)
                if isinstance(exc, ValueError)
                else _translate_upstream_error(exc, upstream)
            )
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "sent_test_mail": False,
                "error": friendly,
                "message": friendly,
            }
        finally:
            if smtp_obj is not None:
                try:
                    smtp_obj.quit()
                except Exception:
                    try:
                        smtp_obj.close()
                    except Exception:
                        pass

    async def test_upstream(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("测试参数必须是 JSON 对象。")

        upstream_id = str(payload.get("upstream_id") or "").strip()
        base: Dict[str, Any] = {}
        existing: Optional[SmtpRelayUpstream] = None
        existing_pw = ""
        inherited_saved_pw = False
        if upstream_id:
            existing = self.storage.get_smtp_relay_upstream(upstream_id)
            if existing is None:
                raise KeyError(f"未找到上游 SMTP 通道: {upstream_id}")
            base = existing.model_dump(mode="json")
            existing_pw = existing.password
            inherited_saved_pw = bool(existing_pw)

        for key in (
            "name",
            "host",
            "port",
            "security",
            "user",
            "password",
            "sender",
            "sender_name",
            "timeout_seconds",
        ):
            if key not in payload:
                continue
            val = payload[key]
            if key == "password":
                if val is None or val == SECRET_MASK:
                    continue
                base["password"] = str(val)
                inherited_saved_pw = False
            elif val is not None:
                base[key] = val

        # Security guard: never send a saved password to an overridden host/port
        # or over a downgraded plaintext connection without explicit re-entry.
        if existing is not None and inherited_saved_pw:
            target_host = str(base.get("host") or "").strip().lower()
            try:
                target_port = int(base.get("port") or existing.port)
            except (TypeError, ValueError):
                target_port = -1
            target_sec = str(base.get("security") or existing.security).strip().lower()
            host_changed = target_host != existing.host.strip().lower()
            port_changed = target_port != int(existing.port)
            downgraded_plain = existing.security != "plain" and target_sec == "plain"
            if host_changed or port_changed or downgraded_plain:
                raise ValueError(
                    "修改发件服务器地址、端口或切换为不加密模式时，请重新填写邮箱授权码后再测试，以防凭据泄露。"
                )

        if not base.get("name"):
            base["name"] = str(base.get("host") or "test-upstream")

        cleaned = self._validate_and_prepare_upstream_fields(base)
        try:
            upstream = SmtpRelayUpstream.model_validate(cleaned)
        except Exception as exc:
            raise ValueError(f"上游 SMTP 测试参数无效：{exc}") from exc

        _check_upstream_self_loop(
            upstream.host, upstream.port, self.get_config(), self.bound_port
        )

        test_recipient = str(payload.get("test_recipient") or "").strip()
        if test_recipient:
            _assert_no_ctrl(test_recipient, "测试收件人邮箱")
            if not _EMAIL_ADDR_RE.match(test_recipient):
                raise ValueError(f"测试收件人邮箱格式无效：{test_recipient}")

        return await asyncio.to_thread(
            self._test_upstream_sync, upstream, test_recipient
        )

    # ------------------------------------------------------------------
    # Sub-Accounts CRUD & Password Rotation
    # ------------------------------------------------------------------

    def list_accounts(self) -> List[Dict[str, Any]]:
        return [
            serialize_account(a) for a in self.storage.list_smtp_relay_accounts()
        ]

    def _validate_and_prepare_account_fields(
        self, data: Dict[str, Any], exclude_account_id: Optional[str] = None
    ) -> Dict[str, Any]:
        cleaned = dict(data)
        name = str(cleaned.get("name") or "")
        _assert_no_ctrl(name, "账号名称")
        name = name.strip()
        if not name:
            raise ValueError("请填写子账号名称。")
        cleaned["name"] = name

        username_raw = str(cleaned.get("username") or "")
        _assert_no_ctrl(username_raw, "SMTP 用户名")
        username = username_raw.strip().lower()
        if not username or not _USERNAME_RE.match(username):
            raise ValueError(
                "SMTP 用户名只能包含字母、数字和 . _ @ + -（长度 1~64 位）。"
            )
        existing_same = self.storage.get_smtp_relay_account_by_username(username)
        if existing_same is not None and existing_same.id != exclude_account_id:
            raise ValueError(f"SMTP 用户名 '{username}' 已存在，请更换其他名称。")
        cleaned["username"] = username

        # Preserve intentional trailing whitespace in subject_prefix (e.g. "[NAS] ")
        subject_prefix = str(cleaned.get("subject_prefix") or "")
        _assert_no_ctrl(subject_prefix, "邮件主题前缀")
        if len(subject_prefix) > 120:
            raise ValueError("邮件主题前缀长度不能超过 120 个字符。")
        cleaned["subject_prefix"] = subject_prefix

        cleaned["allowed_recipients"] = normalize_recipient_patterns(
            cleaned.get("allowed_recipients")
        )

        raw_upstreams = cleaned.get("upstream_ids")
        if raw_upstreams is None:
            cleaned["upstream_ids"] = []
        elif isinstance(raw_upstreams, (list, tuple, set)):
            seen_u: Set[str] = set()
            uids: List[str] = []
            for item in raw_upstreams:
                uid = str(item or "").strip()
                if uid and uid not in seen_u:
                    seen_u.add(uid)
                    uids.append(uid)
            cleaned["upstream_ids"] = uids
        else:
            cleaned["upstream_ids"] = [
                s.strip()
                for s in re.split(r"[,;\r\n]+", str(raw_upstreams))
                if s.strip()
            ]

        raw_push_ch = cleaned.get("push_channels")
        if raw_push_ch is None:
            cleaned["push_channels"] = []
        elif isinstance(raw_push_ch, (list, tuple, set)):
            cleaned["push_channels"] = [
                str(x).strip() for x in raw_push_ch if str(x).strip()
            ]
        else:
            cleaned["push_channels"] = [
                s.strip()
                for s in re.split(r"[,;\r\n]+", str(raw_push_ch))
                if s.strip()
            ]

        raw_profile = cleaned.get("push_profile")
        cleaned["push_profile"] = (
            str(raw_profile).strip() or None if raw_profile is not None else None
        )
        return cleaned

    def create_account(self, payload: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        if not isinstance(payload, dict):
            raise ValueError("子账号配置必须是 JSON 对象。")
        allowed_keys = {
            "name",
            "username",
            "enabled",
            "upstream_ids",
            "routing_strategy",
            "delivery_mode",
            "push_profile",
            "push_channels",
            "allowed_recipients",
            "rate_limit_per_minute",
            "daily_limit",
            "max_recipients_per_mail",
            "sender_rewrite_mode",
            "subject_prefix",
        }
        raw = {k: payload[k] for k in allowed_keys if k in payload and payload[k] is not None}
        cleaned = self._validate_and_prepare_account_fields(raw)

        plaintext_password = generate_relay_password()
        pw_hash, pw_salt = hash_relay_password(plaintext_password)
        cleaned["password_hash"] = pw_hash
        cleaned["password_salt"] = pw_salt
        cleaned["password_hint"] = make_password_hint(plaintext_password)

        try:
            account = SmtpRelayAccount.model_validate(cleaned)
        except Exception as exc:
            raise ValueError(f"SMTP 子账号参数无效：{exc}") from exc

        try:
            saved = self.storage.save_smtp_relay_account(account)
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                f"SMTP 用户名 '{account.username}' 已存在，请更换其他名称。"
            ) from exc
        return serialize_account(saved), plaintext_password

    def update_account(
        self, account_id: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        existing = self.storage.get_smtp_relay_account(account_id)
        if existing is None:
            raise KeyError(f"未找到 SMTP 中继子账号: {account_id}")
        if not isinstance(payload, dict):
            raise ValueError("子账号配置必须是 JSON 对象。")

        merged = existing.model_dump(mode="json")
        allowed_keys = {
            "name",
            "username",
            "enabled",
            "upstream_ids",
            "routing_strategy",
            "delivery_mode",
            "push_profile",
            "push_channels",
            "allowed_recipients",
            "rate_limit_per_minute",
            "daily_limit",
            "max_recipients_per_mail",
            "sender_rewrite_mode",
            "subject_prefix",
        }
        for key in allowed_keys:
            if key not in payload:
                continue
            val = payload[key]
            if key == "push_profile":
                merged["push_profile"] = val
            elif val is not None:
                merged[key] = val

        cleaned = self._validate_and_prepare_account_fields(
            merged, exclude_account_id=existing.id
        )
        # Preserve stored credentials and runtime counters strictly
        cleaned["id"] = existing.id
        cleaned["password_hash"] = existing.password_hash
        cleaned["password_salt"] = existing.password_salt
        cleaned["password_hint"] = existing.password_hint
        cleaned["created_at"] = existing.created_at

        try:
            account = SmtpRelayAccount.model_validate(cleaned)
        except Exception as exc:
            raise ValueError(f"SMTP 子账号参数无效：{exc}") from exc

        try:
            saved = self.storage.save_smtp_relay_account(account)
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                f"SMTP 用户名 '{account.username}' 已存在，请更换其他名称。"
            ) from exc
        return serialize_account(saved)

    def rotate_account_password(
        self, account_id: str
    ) -> Tuple[Dict[str, Any], str]:
        existing = self.storage.get_smtp_relay_account(account_id)
        if existing is None:
            raise KeyError(f"未找到 SMTP 中继子账号: {account_id}")

        new_password = generate_relay_password()
        pw_hash, pw_salt = hash_relay_password(new_password)
        pw_hint = make_password_hint(new_password)
        saved = self.storage.save_smtp_relay_account(
            existing.model_copy(
                update={
                    "password_hash": pw_hash,
                    "password_salt": pw_salt,
                    "password_hint": pw_hint,
                }
            )
        )
        return serialize_account(saved), new_password

    def delete_account(self, account_id: str) -> bool:
        with self._state_lock:
            self._account_rate_windows.pop(account_id, None)
            self._rr_counters.pop(account_id, None)
        return self.storage.delete_smtp_relay_account(account_id)

    # ------------------------------------------------------------------
    # Audit Logs
    # ------------------------------------------------------------------

    def list_logs(
        self,
        limit: int = 50,
        offset: int = 0,
        account_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        items, total = self.storage.list_smtp_relay_logs(
            limit=safe_limit,
            offset=safe_offset,
            account_id=account_id,
            status=status,
        )
        return {
            "items": [item.model_dump(mode="json") for item in items],
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
        }

    def clear_logs(self) -> int:
        return self.storage.clear_smtp_relay_logs()


__all__ = [
    "SMTP_RELAY_CONFIG_KEY",
    "SECRET_MASK",
    "SmtpRelayManager",
    "generate_relay_password",
    "hash_relay_password",
    "verify_relay_password",
    "make_password_hint",
    "serialize_account",
    "serialize_upstream",
    "match_recipient_allowlist",
    "normalize_recipient_patterns",
    "rewrite_mime_message",
]
