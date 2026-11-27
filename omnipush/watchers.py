from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import mimetypes
import re
import socket
import ssl
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.watchers")

from omnipush.agent.analyzers import (
    AgentConfig,
    is_local_keyless_llm_url,
    load_agent_config,
)
from omnipush.agent.tools import validate_safe_probe_url
from omnipush.channels.base import get_shared_ssl_context
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    MediaAttachment,
    MessageFormat,
    MessageLevel,
    PushMessage,
    WatcherItem,
)
from omnipush.storage import OmniPushStorage

# ---------------------------------------------------------------------------
# Constants & Helper Utilities
# ---------------------------------------------------------------------------

MAX_HTTP_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB safety cap for webpage/API/RSS
MAX_HTTP_REDIRECTS = 5
DEFAULT_LOG_PATTERN = r"(?i)\b(ERROR|CRITICAL|FATAL|Traceback|OutOfMemoryError)\b"
DEFAULT_LOG_MAX_READ_BYTES = 256 * 1024  # 256 KB per check cycle
DEFAULT_MAX_ATTACH_BYTES = 10 * 1024 * 1024  # 10 MB

_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif"}
)
_IMAGE_MIME_FALLBACK: Dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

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
        "td",
        "th",
        "table",
        "section",
        "article",
        "header",
        "footer",
        "main",
        "aside",
        "nav",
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

_XXE_FORBIDDEN_RE = re.compile(r"<!\s*(ENTITY|DOCTYPE)\b", re.IGNORECASE)
_DRIVE_PREFIX_RE = re.compile(r"^[a-z]:(?=/|$)")
_BRACKET_INDEX_RE = re.compile(r"\[(\-?\d+)\]")
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)

_FORBIDDEN_PATH_PREFIXES: tuple[str, ...] = (
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/passwd",
    "/etc/master.passwd",
    "/etc/sudoers",
    "/etc/sudoers.d",
    "/root/.ssh",
    "/proc",
    "/sys",
    "/dev",
    "/windows/system32/config",
    "/windows/syswow64/config",
    "/windows/repair",
    "/windows/ntds",
)

_FORBIDDEN_PATH_SUBSTRINGS: tuple[str, ...] = (
    "/.ssh/",
    "/.aws/credentials",
    "/.gnupg/",
    ".ssh/id_rsa",
    ".ssh/id_ed25519",
    ".ssh/id_ecdsa",
    ".ssh/id_dsa",
    ".ssh/authorized_keys",
    "windows/system32/config",
    "windows/syswow64/config",
)

_FORBIDDEN_BASENAMES: frozenset[str] = frozenset(
    {
        "sam",
        "ntds.dit",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "shadow",
        "gshadow",
    }
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_utc(iso_str: Optional[str]) -> Optional[datetime]:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        return _ensure_utc(dt)
    except ValueError:
        return None


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


# ---------------------------------------------------------------------------
# 1. Clean HTML Visible Text Extractor (stdlib html.parser)
# ---------------------------------------------------------------------------


class _CleanHTMLTextParser(HTMLParser):
    """Strips script/style/noscript/svg/iframe/head subtrees and collects visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: List[str] = []
        self._chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        lower = tag.lower()
        if lower in _HTML_SKIP_TAGS:
            self._skip_stack.append(lower)
        elif not self._skip_stack and lower in _HTML_BLOCK_TAGS:
            self._chunks.append(" ")

    def handle_startendtag(
        self, tag: str, attrs: List[Tuple[str, Optional[str]]]
    ) -> None:
        lower = tag.lower()
        if not self._skip_stack and lower in _HTML_BLOCK_TAGS:
            self._chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in _HTML_SKIP_TAGS and self._skip_stack:
            if self._skip_stack[-1] == lower:
                self._skip_stack.pop()
            elif lower in self._skip_stack:
                for idx in range(len(self._skip_stack) - 1, -1, -1):
                    if self._skip_stack[idx] == lower:
                        del self._skip_stack[idx:]
                        break
        elif not self._skip_stack and lower in _HTML_BLOCK_TAGS:
            self._chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip_stack and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        return re.sub(r"\s+", " ", raw).strip()


def _extract_clean_html_text(raw_html: str) -> str:
    """
    Extract normalized visible text from `raw_html`, completely stripping
    `<script>`, `<style>`, `<noscript>`, `<svg>`, `<iframe>`, and `<head>` content.
    """
    if not raw_html:
        return ""
    parser = _CleanHTMLTextParser()
    parser.feed(str(raw_html))
    parser.close()
    return parser.get_text()


# ---------------------------------------------------------------------------
# 2. Safe Local Path Guard
# ---------------------------------------------------------------------------


def _normalize_path_for_guard(path_str: str) -> Tuple[str, str]:
    """Return `(posix_lower, driveless_posix_lower)` for cross-platform safety checks."""
    posix_lower = path_str.replace("\\", "/").strip().lower()
    posix_lower = re.sub(r"/+", "/", posix_lower)
    driveless = _DRIVE_PREFIX_RE.sub("", posix_lower)
    if driveless and not driveless.startswith("/") and posix_lower != driveless:
        driveless = "/" + driveless
    return posix_lower, driveless


def _matches_forbidden_prefix(norm_path: str, prefix: str) -> bool:
    return norm_path == prefix or norm_path.startswith(prefix + "/")


def _validate_watcher_local_path(raw_path: str) -> Path:
    """
    Validate a local filesystem path used by `file_dir` / `log_stream` watchers.
    Rejects empty paths, null bytes, and sensitive OS credential/system paths.
    """
    if not isinstance(raw_path, str):
        raise ValueError("本地监控路径必须为字符串。")
    cleaned = raw_path.strip()
    if not cleaned:
        raise ValueError("本地监控路径不能为空。")
    if "\x00" in cleaned:
        raise ValueError("安全策略拦截：路径包含非法空字节。")

    try:
        resolved = Path(cleaned).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"无法解析本地路径 '{cleaned}': {exc}") from exc

    candidates_raw = [cleaned, str(resolved)]
    for cand in candidates_raw:
        posix_lower, driveless = _normalize_path_for_guard(cand)
        for check_str in (posix_lower, driveless):
            if not check_str:
                continue
            for prefix in _FORBIDDEN_PATH_PREFIXES:
                if _matches_forbidden_prefix(check_str, prefix):
                    raise ValueError(
                        f"安全策略拦截：禁止监控敏感系统目录或凭证文件 '{cleaned}'。"
                    )
            for sub in _FORBIDDEN_PATH_SUBSTRINGS:
                if sub in check_str or check_str.endswith("/.ssh"):
                    raise ValueError(
                        f"安全策略拦截：禁止监控敏感凭证路径 '{cleaned}'。"
                    )

    raw_name = Path(cleaned.replace("\\", "/")).name.lower()
    res_name = resolved.name.lower()
    if raw_name in _FORBIDDEN_BASENAMES or res_name in _FORBIDDEN_BASENAMES:
        raise ValueError(
            f"安全策略拦截：禁止监控敏感系统/密钥文件 '{cleaned}'。"
        )

    return resolved


# ---------------------------------------------------------------------------
# 3. Dot-Path JSON Extractor & Condition Evaluator
# ---------------------------------------------------------------------------


def _extract_json_path(data: Any, path: str) -> Tuple[bool, Any]:
    """
    Extract a nested value from JSON data using dot-separated keys and list integer indices
    (e.g., `data.price`, `items.0.stock`, or `items[0].stock`).
    Returns `(found, value)`.
    """
    clean_path = str(path or "").strip()
    if not clean_path or clean_path == "$":
        return True, data

    # Normalize optional bracket indices (`items[0].stock` -> `items.0.stock`)
    normalized = _BRACKET_INDEX_RE.sub(r".\1", clean_path).strip(".")
    if not normalized:
        return True, data

    segments = [seg for seg in normalized.split(".") if seg != ""]
    current: Any = data
    for seg in segments:
        if isinstance(current, dict):
            if seg in current:
                current = current[seg]
                continue
            return False, None
        if isinstance(current, (list, tuple)):
            try:
                idx = int(seg)
            except ValueError:
                return False, None
            if -len(current) <= idx < len(current):
                current = current[idx]
                continue
            return False, None
        return False, None

    return True, current


def _flatten_json_preview(
    data: Any,
    max_fields: int = 40,
    *,
    _max_depth: int = 10,
) -> List[Dict[str, Any]]:
    """
    Recursively flatten a JSON structure into dot-path leaf preview entries
    (e.g., `{"path": "data.price", "value": 199, "type": "number"}`,
    `{"path": "items.0.stock", "value": 5, "type": "number"}`).
    Lists inspect index `0` only as a representative sample.
    """
    limit = max(1, int(max_fields))
    fields: List[Dict[str, Any]] = []

    def _classify_scalar(val: Any) -> Tuple[Any, str]:
        if val is None:
            return None, "null"
        if isinstance(val, bool):
            return val, "boolean"
        if isinstance(val, (int, float)):
            return val, "number"
        text = str(val)
        if len(text) > 120:
            text = text[:117] + "..."
        return text, "string"

    def _walk(node: Any, prefix: str, depth: int) -> None:
        if len(fields) >= limit or depth > _max_depth:
            return
        if isinstance(node, dict):
            if not node:
                return
            for k, v in node.items():
                if len(fields) >= limit:
                    return
                key_str = str(k)
                child_path = f"{prefix}.{key_str}" if prefix else key_str
                _walk(v, child_path, depth + 1)
        elif isinstance(node, list):
            if not node:
                return
            child_path = f"{prefix}.0" if prefix else "0"
            _walk(node[0], child_path, depth + 1)
        else:
            val_preview, type_name = _classify_scalar(node)
            fields.append(
                {
                    "path": prefix or "$",
                    "value": val_preview,
                    "type": type_name,
                }
            )

    _walk(data, "", 0)
    return fields


def _to_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _values_equal(current: Any, target: Any) -> bool:
    if current == target:
        return True
    if isinstance(current, bool) and isinstance(target, str):
        lower = target.strip().lower()
        if lower in ("true", "false"):
            return current == (lower == "true")
    if isinstance(target, bool) and isinstance(current, str):
        lower = current.strip().lower()
        if lower in ("true", "false"):
            return target == (lower == "true")
    num_cur = _to_number(current)
    num_tgt = _to_number(target)
    if num_cur is not None and num_tgt is not None:
        return num_cur == num_tgt
    if (
        current is not None
        and target is not None
        and not isinstance(current, (dict, list))
        and not isinstance(target, (dict, list))
    ):
        return str(current) == str(target)
    return False


def _eval_condition(operator: str, current: Any, target: Any, previous: Any) -> bool:
    """
    Evaluate watcher comparison conditions:
    `changed`, `<`, `<=`, `>`, `>=`, `==`, `!=`, `contains`.
    """
    op = str(operator or "changed").strip().lower()

    if op == "changed":
        if previous is None:
            return False
        return current != previous

    if op in ("<", "<=", ">", ">="):
        num_cur = _to_number(current)
        num_tgt = _to_number(target)
        if num_cur is not None and num_tgt is not None:
            if op == "<":
                return num_cur < num_tgt
            if op == "<=":
                return num_cur <= num_tgt
            if op == ">":
                return num_cur > num_tgt
            return num_cur >= num_tgt
        if isinstance(current, str) and isinstance(target, str):
            if op == "<":
                return current < target
            if op == "<=":
                return current <= target
            if op == ">":
                return current > target
            return current >= target
        return False

    if op == "==":
        return _values_equal(current, target)

    if op == "!=":
        return not _values_equal(current, target)

    if op == "contains":
        if current is None or target is None:
            return False
        if isinstance(current, (list, tuple, set)):
            return any(_values_equal(item, target) for item in current)
        if isinstance(current, dict):
            target_str = str(target)
            return target_str in current or target_str in json.dumps(
                current, ensure_ascii=False, default=str
            )
        return str(target) in str(current)

    raise ValueError(f"不支持的比较操作符: '{operator}'")


# ---------------------------------------------------------------------------
# 4. Safe RSS 2.0 / Atom XML Parser (XXE / Billion-Laughs Guarded)
# ---------------------------------------------------------------------------


def _local_xml_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _child_text(elem: ET.Element, *tag_names: str) -> str:
    wanted = {name.lower() for name in tag_names}
    for child in elem:
        if _local_xml_tag(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _parse_rss_or_atom(raw_xml: str) -> List[Dict[str, str]]:
    """
    Safely parse RSS 2.0 or Atom XML feeds using stdlib `xml.etree.ElementTree`.
    Explicitly rejects `<!DOCTYPE` and `<!ENTITY` declarations to block XXE/Billion-Laughs attacks.
    """
    text = str(raw_xml or "").strip()
    if not text:
        return []
    if len(text.encode("utf-8", errors="ignore")) > MAX_HTTP_RESPONSE_BYTES:
        raise ValueError("RSS/Atom 响应体积超过 5MB 安全上限。")
    if _XXE_FORBIDDEN_RE.search(text):
        raise ValueError(
            "安全策略拦截：XML 包含禁止的 DOCTYPE/ENTITY 声明（防 XXE 攻击）。"
        )

    root = ET.fromstring(text)
    entries: List[Dict[str, str]] = []

    # RSS 2.0 / RSS 1.0 (<item>)
    rss_items = [el for el in root.iter() if _local_xml_tag(el.tag) == "item"]
    if rss_items:
        for item in rss_items:
            guid = _child_text(item, "guid")
            link = _child_text(item, "link")
            title = _child_text(item, "title")
            desc_raw = _child_text(item, "description", "encoded")
            summary = (
                _extract_clean_html_text(desc_raw)
                if "<" in desc_raw and ">" in desc_raw
                else re.sub(r"\s+", " ", desc_raw).strip()
            )
            published = _child_text(item, "pubdate", "date")
            item_id = guid or link or title or _sha256_text(f"{title}|{summary}")
            entries.append(
                {
                    "id": item_id,
                    "title": title or "(无标题)",
                    "link": link,
                    "summary": summary[:400],
                    "published": published,
                }
            )
        return entries

    # Atom (<entry>)
    atom_entries = [el for el in root.iter() if _local_xml_tag(el.tag) == "entry"]
    for entry in atom_entries:
        entry_id = _child_text(entry, "id")
        title = _child_text(entry, "title")
        link = ""
        fallback_link = ""
        for child in entry:
            if _local_xml_tag(child.tag) == "link":
                href = (child.attrib.get("href") or "").strip()
                rel = (child.attrib.get("rel") or "").strip().lower()
                if href:
                    if not fallback_link:
                        fallback_link = href
                    if rel in ("", "alternate"):
                        link = href
                        break
                elif child.text and child.text.strip():
                    if not fallback_link:
                        fallback_link = child.text.strip()
        if not link:
            link = fallback_link

        summary_raw = _child_text(entry, "summary", "content")
        summary = (
            _extract_clean_html_text(summary_raw)
            if "<" in summary_raw and ">" in summary_raw
            else re.sub(r"\s+", " ", summary_raw).strip()
        )
        published = _child_text(entry, "updated", "published")
        item_id = entry_id or link or title or _sha256_text(f"{title}|{summary}")
        entries.append(
            {
                "id": item_id,
                "title": title or "(无标题)",
                "link": link,
                "summary": summary[:400],
                "published": published,
            }
        )

    return entries


# ---------------------------------------------------------------------------
# 5. SSL Certificate Sync Helper
# ---------------------------------------------------------------------------


def _fetch_ssl_cert_sync(hostname: str, port: int, timeout: float = 10.0) -> Dict[str, Any]:
    ctx = ssl.create_default_context()
    with socket.create_connection((hostname, int(port)), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
            cert = ssock.getpeercert()
            if not cert:
                raise ValueError(f"未能从 {hostname}:{port} 获取到有效的 TLS 证书。")
            return cert


def _parse_ssl_not_after(not_after: str) -> datetime:
    text = str(not_after or "").strip()
    if not text:
        raise ValueError("证书缺少 notAfter 到期时间字段。")
    try:
        ts = ssl.cert_time_to_seconds(text)
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    except ValueError:
        dt = _parse_utc(text)
        if dt is not None:
            return dt
        raise


def _parse_llm_semantic_json(raw_text: str) -> Dict[str, Any]:
    """Robustly parse `{"should_notify": bool, "reason": str, "summary": str}` from LLM text."""
    text = str(raw_text or "").strip()
    candidates: List[str] = [text]

    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        candidates.append(fence_match.group(1).strip())

    brace_match = re.search(r"\{[\s\S]*\}", text)
    if brace_match:
        candidates.append(brace_match.group(0).strip())

    for cand in candidates:
        if not cand:
            continue
        try:
            obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            raw_flag = obj.get("should_notify", False)
            if isinstance(raw_flag, str):
                should_notify = raw_flag.strip().lower() in ("true", "1", "yes")
            else:
                should_notify = bool(raw_flag)
            return {
                "should_notify": should_notify,
                "reason": str(obj.get("reason") or "").strip(),
                "summary": str(obj.get("summary") or "").strip(),
            }

    raise ValueError(f"无法从 LLM 响应中解析语义判断 JSON: {text[:200]}")


# ---------------------------------------------------------------------------
# 6. WatcherManager Core Engine
# ---------------------------------------------------------------------------


class WatcherManager:
    """
    Zero-Code Active Watchers Engine for OmniPush 2.0 (Stage 9).
    Supports 7 lightweight zero-heavy-dependency watcher types:
    `webpage`, `json_api`, `rss`, `gpu_idle`, `file_dir`, `log_stream`, `ssl_cert`.
    All watchers default to `enabled = False` (strict opt-in).
    """

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        agent_orchestrator: Optional[Any] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
        check_interval: float = 5.0,
        subprocess_exec: Optional[Callable[..., Any]] = None,
        llm_evaluator: Optional[Callable[..., Any]] = None,
        cert_fetcher: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.agent_orchestrator = agent_orchestrator
        self.http_client = http_client
        self._now_fn: Callable[[], datetime] = now_fn or (
            lambda: datetime.now(timezone.utc)
        )
        self.check_interval = max(0.1, float(check_interval))
        self._resolve_dns: bool = http_client is None
        self._subprocess_exec = subprocess_exec
        self._llm_evaluator = llm_evaluator
        self._cert_fetcher = cert_fetcher

        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None

    # ------------------------------------------------------------------
    # CRUD Wrappers
    # ------------------------------------------------------------------

    def save_watcher(
        self, watcher: Union[WatcherItem, Dict[str, Any]]
    ) -> WatcherItem:
        validated = (
            watcher.model_copy(deep=True)
            if isinstance(watcher, WatcherItem)
            else WatcherItem.model_validate(watcher)
        )
        if not validated.enabled and validated.status not in ("idle", "paused"):
            validated.status = "paused"
        elif validated.enabled and validated.status == "paused":
            validated.status = "healthy" if validated.last_check_at else "idle"
        return self.storage.save_watcher(validated)

    def get_watcher(self, watcher_id: str) -> Optional[WatcherItem]:
        return self.storage.get_watcher(watcher_id)

    def list_watchers(self, enabled_only: bool = False) -> List[WatcherItem]:
        return self.storage.list_watchers(enabled_only=enabled_only)

    def delete_watcher(self, watcher_id: str) -> bool:
        return self.storage.delete_watcher(watcher_id)

    # ------------------------------------------------------------------
    # Safe HTTP Helper with SSRF & Redirect Protection
    # ------------------------------------------------------------------

    async def _safe_http_get(
        self,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 15.0,
        config: Optional[Dict[str, Any]] = None,
    ) -> httpx.Response:
        clean_url = str(url or "").strip()
        if not clean_url:
            raise ValueError("监控目标 URL 不能为空。")

        allow_lan = bool(self.storage.get_setting("watcher_allow_lan_urls", False))
        injected_client = self.http_client or getattr(self, "_http_client", None)
        resolve_dns = (
            self._resolve_dns
            and injected_client is None
            and not bool((config or {}).get("_skip_dns", False))
        )

        req_headers = {"User-Agent": "OmniPush-Watcher/2.0"}
        if isinstance(headers, dict):
            for k, v in headers.items():
                if k and v is not None:
                    req_headers[str(k)] = str(v)

        safe_timeout = max(1.0, min(float(timeout or 15.0), 60.0))

        async def _perform(client: httpx.AsyncClient) -> httpx.Response:
            current_url = clean_url
            for _ in range(MAX_HTTP_REDIRECTS + 1):
                allowed, deny_reason = await validate_safe_probe_url(
                    current_url,
                    resolve_dns=resolve_dns,
                    allow_lan=allow_lan,
                )
                if not allowed:
                    raise PermissionError(deny_reason)

                resp = await client.get(
                    current_url,
                    headers=req_headers,
                    timeout=safe_timeout,
                    follow_redirects=False,
                )
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if location:
                        current_url = urllib.parse.urljoin(current_url, location)
                        continue
                break
            else:
                raise ValueError(f"HTTP 重定向次数超过上限 ({MAX_HTTP_REDIRECTS})。")

            if resp.status_code >= 400:
                raise RuntimeError(f"目标返回 HTTP {resp.status_code}")
            if len(resp.content) > MAX_HTTP_RESPONSE_BYTES:
                raise ValueError("目标响应体超过 5MB 安全上限。")
            return resp

        if injected_client is not None:
            return await _perform(injected_client)

        async with httpx.AsyncClient(
            timeout=safe_timeout,
            verify=get_shared_ssl_context(),
            follow_redirects=False,
        ) as local_client:
            return await _perform(local_client)

    async def preview_target(
        self,
        watcher_type: str,
        url: str,
    ) -> Dict[str, Any]:
        """
        Fetch and preview a target URL for `webpage`, `json_api`, or `rss` watchers.
        Strictly reuses `_safe_http_get` (including SSRF / `watcher_allow_lan_urls`
        protection and never allowing cloud metadata IP `169.254.169.254`).
        """
        wtype = str(watcher_type or "").strip().lower()
        if wtype not in ("webpage", "json_api", "rss"):
            raise ValueError(
                f"不支持预览该类型 '{watcher_type}'，仅支持 webpage、json_api、rss。"
            )
        clean_url = str(url or "").strip()
        if not clean_url:
            raise ValueError("请先填写要读取的网址（以 http:// 或 https:// 开头）。")
        parsed = urllib.parse.urlparse(clean_url)
        if (parsed.scheme or "").lower() not in ("http", "https") or not parsed.hostname:
            raise ValueError("网址格式无效，请填写以 http:// 或 https:// 开头的完整地址。")

        try:
            resp = await self._safe_http_get(clean_url, timeout=15.0)
        except PermissionError as exc:
            raise ValueError(f"安全限制拦截了该地址：{exc}") from exc

        body_text = resp.text

        if wtype == "json_api":
            try:
                parsed_json = resp.json()
            except Exception as exc:
                raise ValueError(f"该网址返回的不是合法 JSON 数据：{exc}") from exc
            fields = _flatten_json_preview(parsed_json, max_fields=40)
            return {
                "ok": True,
                "watcher_type": "json_api",
                "url": clean_url,
                "fields": fields,
            }

        if wtype == "webpage":
            cleaned = _extract_clean_html_text(body_text)
            return {
                "ok": True,
                "watcher_type": "webpage",
                "url": clean_url,
                "excerpt": cleaned[:300],
                "total_chars": len(cleaned),
            }

        try:
            entries = _parse_rss_or_atom(body_text)
        except Exception as exc:
            raise ValueError(f"该网址返回的不是有效的 RSS/Atom 订阅源：{exc}") from exc
        return {
            "ok": True,
            "watcher_type": "rss",
            "url": clean_url,
            "entries": [
                {"title": e.get("title", ""), "link": e.get("link", "")}
                for e in entries[:3]
            ],
            "total_entries": len(entries),
        }

    # ------------------------------------------------------------------
    # LLM Semantic Filter for `webpage`
    # ------------------------------------------------------------------

    async def _evaluate_semantic_condition(
        self,
        watcher: WatcherItem,
        old_text: str,
        new_text: str,
        url: str,
    ) -> Dict[str, Any]:
        if self._llm_evaluator is not None:
            ret = self._llm_evaluator(
                watcher=watcher,
                old_text=old_text,
                new_text=new_text,
                semantic_prompt=watcher.semantic_prompt,
            )
            if inspect.isawaitable(ret):
                ret = await ret
            if isinstance(ret, dict):
                return {
                    "should_notify": bool(ret.get("should_notify", False)),
                    "reason": str(ret.get("reason") or ""),
                    "summary": str(ret.get("summary") or ""),
                    "llm_called": True,
                }

        cfg: AgentConfig = (
            self.agent_orchestrator.get_config()
            if self.agent_orchestrator is not None
            and hasattr(self.agent_orchestrator, "get_config")
            else load_agent_config(self.storage)
        )
        llm_client: Optional[httpx.AsyncClient] = (
            getattr(self.agent_orchestrator, "http_client", None)
            if self.agent_orchestrator is not None
            else None
        ) or self.http_client

        llm_ready = bool(
            cfg.agent_api_key.strip()
            or is_local_keyless_llm_url(cfg.agent_base_url)
            or llm_client is not None
        )
        if not llm_ready:
            return {
                "should_notify": True,
                "reason": "未配置 AI 模型凭据，已回退为网页内容变更直接通知。",
                "summary": new_text[:200],
                "llm_called": False,
            }

        endpoint = f"{cfg.agent_base_url.rstrip('/')}/chat/completions"
        api_key = cfg.agent_api_key.strip() or (
            "ollama" if is_local_keyless_llm_url(cfg.agent_base_url) else "none"
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        system_prompt = (
            "你是 OmniPush 网页语义盯盘判断助手。请比较网页变更前后的可见正文，判断是否满足用户指定的触发条件。"
            '必须严格仅输出一个合法 JSON 对象，格式为：'
            '{"should_notify": true或false, "reason": "简短中文判断依据", "summary": "一句话中文变更摘要"}。'
        )
        user_prompt = (
            f"监控名称：{watcher.name}\n"
            f"监控网址：{url}\n"
            f"触发条件：{watcher.semantic_prompt}\n\n"
            f"--- 变更前正文摘录 ---\n{(old_text or '(首次基线为空)')[:1500]}\n\n"
            f"--- 最新页面正文 ---\n{new_text[:3000]}"
        )
        req_body = {
            "model": cfg.agent_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.0,
        }
        timeout_sec = max(1.0, float(cfg.agent_timeout))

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
            raise RuntimeError(
                f"语义判断 LLM 接口返回 HTTP {resp.status_code}: {resp.text[:300]}"
            )

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("语义判断 LLM 返回空的 choices。")
        raw_content = str((choices[0].get("message") or {}).get("content") or "").strip()
        parsed = _parse_llm_semantic_json(raw_content)
        parsed["llm_called"] = True
        return parsed

    # ------------------------------------------------------------------
    # Subprocess Runner Helper for `gpu_idle`
    # ------------------------------------------------------------------

    async def _run_nvidia_smi(self) -> Tuple[int, str, str]:
        cmd = [
            "nvidia-smi",
            "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
            "--format=csv,noheader,nounits",
        ]
        if self._subprocess_exec is not None:
            ret = self._subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            if inspect.isawaitable(ret):
                ret = await ret
            if isinstance(ret, str):
                return 0, ret, ""
            if isinstance(ret, bytes):
                return 0, ret.decode("utf-8", errors="replace"), ""
            if isinstance(ret, tuple) and len(ret) >= 2:
                rc = int(ret[0])
                out = (
                    ret[1].decode("utf-8", errors="replace")
                    if isinstance(ret[1], (bytes, bytearray))
                    else str(ret[1] or "")
                )
                err_raw = ret[2] if len(ret) >= 3 else ""
                err = (
                    err_raw.decode("utf-8", errors="replace")
                    if isinstance(err_raw, (bytes, bytearray))
                    else str(err_raw or "")
                )
                return rc, out, err
            if hasattr(ret, "communicate"):
                stdout_b, stderr_b = await asyncio.wait_for(
                    ret.communicate(), timeout=10.0
                )
                rc = int(getattr(ret, "returncode", 0) or 0)
                out = (
                    stdout_b.decode("utf-8", errors="replace")
                    if isinstance(stdout_b, (bytes, bytearray))
                    else str(stdout_b or "")
                )
                err = (
                    stderr_b.decode("utf-8", errors="replace")
                    if isinstance(stderr_b, (bytes, bytearray))
                    else str(stderr_b or "")
                )
                return rc, out, err
            raise RuntimeError("Invalid mock subprocess_exec return value.")

        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if sys.platform == "win32"
            else 0
        )
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=10.0)
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            raise TimeoutError("nvidia-smi 执行超时（> 10 秒）。")

        return (
            int(proc.returncode or 0),
            stdout_b.decode("utf-8", errors="replace"),
            stderr_b.decode("utf-8", errors="replace"),
        )

    @staticmethod
    def _parse_nvidia_smi_csv(stdout_text: str) -> List[Dict[str, Any]]:
        gpus: List[Dict[str, Any]] = []

        def _parse_float(raw: str) -> float:
            cleaned = raw.strip()
            if not cleaned or cleaned.upper() in ("N/A", "[N/A]", "[NOT SUPPORTED]"):
                return 0.0
            return float(cleaned)

        for line in stdout_text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            parts = [p.strip() for p in stripped.split(",")]
            if len(parts) < 6:
                continue
            try:
                idx = int(parts[0])
                name = parts[1]
                util_pct = _parse_float(parts[2])
                mem_used = _parse_float(parts[3])
                mem_total = _parse_float(parts[4])
                temp_c = _parse_float(parts[5])
            except ValueError:
                continue
            mem_pct = round((mem_used / mem_total) * 100.0, 2) if mem_total > 0 else 0.0
            gpus.append(
                {
                    "index": idx,
                    "name": name,
                    "util_pct": util_pct,
                    "mem_used": mem_used,
                    "mem_total": mem_total,
                    "mem_pct": mem_pct,
                    "temp_c": temp_c,
                }
            )
        return gpus

    # ------------------------------------------------------------------
    # Individual Watcher Implementations (7 Types)
    # ------------------------------------------------------------------

    async def _check_webpage(
        self,
        watcher: WatcherItem,
        now_utc: datetime,
        *,
        force_notify: bool,
    ) -> Tuple[bool, bool, str, Dict[str, Any], Optional[PushMessage]]:
        cfg = watcher.config or {}
        url = str(cfg.get("url") or "").strip()
        resp = await self._safe_http_get(
            url,
            headers=cfg.get("headers"),
            timeout=float(cfg.get("timeout", 15.0)),
            config=cfg,
        )
        clean_text = _extract_clean_html_text(resp.text)
        new_fp = _sha256_text(clean_text)
        max_excerpt = max(80, min(int(cfg.get("max_excerpt_chars", 500)), 2000))
        excerpt = clean_text[:max_excerpt]

        old_fp = watcher.last_fingerprint
        old_text = str(watcher.state.get("last_text") or watcher.last_excerpt or "")
        is_first_run = old_fp is None

        watcher.last_fingerprint = new_fp
        watcher.last_excerpt = excerpt
        watcher.state["last_text"] = clean_text[:4000]

        if (
            is_first_run
            and not bool(cfg.get("notify_on_first_check", False))
            and not force_notify
        ):
            return (
                False,
                False,
                excerpt,
                {
                    "url": url,
                    "baseline_initialized": True,
                    "llm_called": False,
                    "text_length": len(clean_text),
                },
                None,
            )

        changed = (not is_first_run) and (new_fp != old_fp)
        if not is_first_run and not changed and not force_notify:
            return (
                False,
                False,
                excerpt,
                {
                    "url": url,
                    "llm_called": False,
                    "reason": "content_unchanged",
                    "text_length": len(clean_text),
                },
                None,
            )

        semantic_prompt = (watcher.semantic_prompt or "").strip()
        detail: Dict[str, Any] = {
            "url": url,
            "llm_called": False,
            "text_length": len(clean_text),
        }

        if semantic_prompt:
            eval_res = await self._evaluate_semantic_condition(
                watcher=watcher,
                old_text=old_text,
                new_text=clean_text,
                url=url,
            )
            detail.update(eval_res)
            if not eval_res.get("should_notify", False) and not force_notify:
                return False, changed, excerpt, detail, None

            summary_line = eval_res.get("summary") or excerpt[:240]
            reason_line = eval_res.get("reason") or "命中语义条件"
            content_lines = [
                f"网页监控 **{watcher.name}** 检测到变更并命中 AI 语义条件！",
                "",
                f"- **变更摘要**: {summary_line}",
                f"- **判断依据**: {reason_line}",
                f"- **触发条件**: `{semantic_prompt}`",
                f"- **监控网址**: {url}",
                "",
                "### 最新正文摘录",
                excerpt or "(空)",
            ]
        else:
            content_lines = [
                f"网页监控 **{watcher.name}** 检测到页面可见正文发生变化！",
                "",
                f"- **监控网址**: {url}",
                "",
                "### 最新正文摘录",
                excerpt or "(空)",
            ]

        msg = self._build_push_message(
            watcher=watcher,
            title=f"🌐 网页变更提醒：{watcher.name}",
            content="\n".join(content_lines),
            url=url,
        )
        return True, (changed or is_first_run), excerpt, detail, msg

    async def _check_json_api(
        self,
        watcher: WatcherItem,
        now_utc: datetime,
        *,
        force_notify: bool,
    ) -> Tuple[bool, bool, str, Dict[str, Any], Optional[PushMessage]]:
        cfg = watcher.config or {}
        url = str(cfg.get("url") or "").strip()
        field_path = str(cfg.get("field_path") or "").strip()
        operator = str(cfg.get("operator") or "changed").strip().lower()
        if "threshold" in cfg:
            target = cfg.get("threshold")
        elif "expected" in cfg:
            target = cfg.get("expected")
        else:
            target = cfg.get("target")

        resp = await self._safe_http_get(
            url,
            headers=cfg.get("headers"),
            timeout=float(cfg.get("timeout", 15.0)),
            config=cfg,
        )
        payload = resp.json()
        found, current_val = _extract_json_path(payload, field_path)
        if not found:
            raise ValueError(f"JSON 字段路径 '{field_path}' 不存在。")

        serialized_val = json.dumps(
            current_val, sort_keys=True, ensure_ascii=False, default=str
        )
        new_fp = _sha256_text(serialized_val)
        excerpt = f"{field_path or '$'}: {current_val}"[:500]

        has_baseline = bool(watcher.state.get("has_baseline", False))
        previous_val = watcher.state.get("last_value")
        last_matched = bool(watcher.state.get("last_matched", False))
        last_notified_fp = watcher.state.get("last_notified_fingerprint")

        changed = has_baseline and (current_val != previous_val)

        if operator == "changed":
            if not has_baseline and not force_notify:
                matched = False
                should_notify = False
            else:
                matched = (
                    (current_val != previous_val)
                    if has_baseline
                    else False
                )
                should_notify = matched or force_notify
        else:
            matched = _eval_condition(operator, current_val, target, previous_val)
            notify_every = bool(cfg.get("notify_every_time", False))
            if matched:
                should_notify = (
                    (not last_matched)
                    or (new_fp != last_notified_fp)
                    or notify_every
                    or force_notify
                )
            else:
                should_notify = force_notify

        watcher.last_fingerprint = new_fp
        watcher.last_excerpt = excerpt
        watcher.state["has_baseline"] = True
        watcher.state["last_value"] = current_val
        watcher.state["last_matched"] = matched
        if matched and should_notify:
            watcher.state["last_notified_fingerprint"] = new_fp
        elif not matched:
            watcher.state["last_notified_fingerprint"] = None

        detail: Dict[str, Any] = {
            "url": url,
            "field_path": field_path or "$",
            "operator": operator,
            "target": target,
            "current_value": current_val,
            "previous_value": previous_val if has_baseline else None,
            "matched": matched,
            "baseline_initialized": (not has_baseline and operator == "changed"),
        }

        if not should_notify:
            return False, changed, excerpt, detail, None

        cond_desc = (
            "数值/内容发生变化"
            if operator == "changed"
            else f"`{operator}` `{target}`"
        )
        lines = [
            f"接口监控 **{watcher.name}** 命中触发条件！",
            "",
            f"- **字段路径**: `{field_path or '$'}`",
            f"- **当前值**: `{current_val}`",
            f"- **触发规则**: {cond_desc}",
        ]
        if has_baseline:
            lines.append(f"- **上次值**: `{previous_val}`")
        lines.append(f"- **接口地址**: {url}")

        msg = self._build_push_message(
            watcher=watcher,
            title=f"📊 API 监控触发：{watcher.name}",
            content="\n".join(lines),
            url=url,
        )
        return True, (changed or matched), excerpt, detail, msg

    async def _check_rss(
        self,
        watcher: WatcherItem,
        now_utc: datetime,
        *,
        force_notify: bool,
    ) -> Tuple[bool, bool, str, Dict[str, Any], Optional[PushMessage]]:
        cfg = watcher.config or {}
        url = str(cfg.get("url") or "").strip()
        max_items_push = max(1, min(int(cfg.get("max_items_per_push", 5)), 20))
        max_seen = max(20, min(int(cfg.get("max_seen_ids", 200)), 2000))

        resp = await self._safe_http_get(
            url,
            headers=cfg.get("headers"),
            timeout=float(cfg.get("timeout", 15.0)),
            config=cfg,
        )
        items = _parse_rss_or_atom(resp.text)
        all_ids = [it["id"] for it in items]
        excerpt = (
            " | ".join(it["title"] for it in items[:3])[:500]
            if items
            else "订阅源当前无条目"
        )
        watcher.last_fingerprint = _sha256_text(json.dumps(all_ids[:20], ensure_ascii=False))
        watcher.last_excerpt = excerpt

        is_first_run = "seen_ids" not in watcher.state
        if (
            is_first_run
            and not bool(cfg.get("notify_on_first_check", False))
            and not force_notify
        ):
            watcher.state["seen_ids"] = all_ids[:max_seen]
            return (
                False,
                False,
                excerpt,
                {
                    "url": url,
                    "baseline_initialized": True,
                    "total_items": len(items),
                    "new_count": 0,
                },
                None,
            )

        seen_list: List[str] = [str(x) for x in (watcher.state.get("seen_ids") or [])]
        seen_set: Set[str] = set(seen_list)
        new_items = [it for it in items if it["id"] not in seen_set]

        # Maintain bounded deduplicated seen_ids preserving newest entries first
        merged_ids: List[str] = []
        merged_set: Set[str] = set()
        for entry_id in [it["id"] for it in new_items] + seen_list:
            if entry_id not in merged_set:
                merged_set.add(entry_id)
                merged_ids.append(entry_id)
            if len(merged_ids) >= max_seen:
                break
        watcher.state["seen_ids"] = merged_ids

        detail: Dict[str, Any] = {
            "url": url,
            "total_items": len(items),
            "new_count": len(new_items),
            "new_items": new_items[:10],
        }

        if not new_items and not force_notify:
            return False, False, excerpt, detail, None

        shown_items = (new_items or items)[:max_items_push]
        lines = [
            f"RSS/Atom 订阅 **{watcher.name}** 发现 **{len(new_items)}** 条新内容：",
            "",
        ]
        for idx, it in enumerate(shown_items, start=1):
            title_part = (
                f"[{it['title']}]({it['link']})" if it.get("link") else f"**{it['title']}**"
            )
            lines.append(f"{idx}. {title_part}")
            if it.get("summary"):
                lines.append(f"   > {it['summary'][:200]}")
        if len(new_items) > len(shown_items):
            lines.append(f"\n...另有 {len(new_items) - len(shown_items)} 条更新。")

        primary_link = (shown_items[0].get("link") if shown_items else None) or url
        msg = self._build_push_message(
            watcher=watcher,
            title=f"📰 订阅更新 ({len(new_items)}条)：{watcher.name}",
            content="\n".join(lines),
            url=primary_link,
        )
        return True, bool(new_items), excerpt, detail, msg

    async def _check_gpu_idle(
        self,
        watcher: WatcherItem,
        now_utc: datetime,
        *,
        force_notify: bool,
    ) -> Tuple[bool, bool, str, Dict[str, Any], Optional[PushMessage]]:
        cfg = watcher.config or {}
        mode = str(cfg.get("mode") or "idle").strip().lower()
        if mode not in ("idle", "overheat"):
            raise ValueError(f"不支持的 GPU 监控模式: '{mode}'（仅支持 idle / overheat）。")

        try:
            rc, stdout_text, stderr_text = await self._run_nvidia_smi()
        except FileNotFoundError as exc:
            raise RuntimeError(
                "未检测到 nvidia-smi 命令（请确认已安装 NVIDIA 显卡驱动）"
            ) from exc

        if rc != 0:
            err_detail = (stderr_text or stdout_text).strip()[:300]
            raise RuntimeError(f"nvidia-smi 执行失败 (exit {rc}): {err_detail}")

        gpus = self._parse_nvidia_smi_csv(stdout_text)
        if not gpus:
            raise RuntimeError("nvidia-smi 未返回可解析的 GPU 状态数据。")

        target_idx = cfg.get("gpu_index")
        if target_idx is not None and str(target_idx).strip() != "":
            want_idx = int(target_idx)
            gpus = [g for g in gpus if g["index"] == want_idx]
            if not gpus:
                raise RuntimeError(f"未检测到索引为 {want_idx} 的 NVIDIA GPU。")

        excerpt_parts = [
            f"GPU {g['index']} ({g['name']}): 显存 {int(g['mem_used'])}/{int(g['mem_total'])} MiB ({g['mem_pct']}%), 算力 {g['util_pct']}%, 温度 {g['temp_c']}°C"
            for g in gpus
        ]
        excerpt = " | ".join(excerpt_parts)[:500]
        watcher.last_excerpt = excerpt
        watcher.last_fingerprint = _sha256_text(excerpt)

        now_ts = now_utc.timestamp()

        if mode == "idle":
            threshold_pct = float(cfg.get("threshold_pct", 15.0))
            util_threshold_raw = cfg.get("util_threshold_pct")
            util_threshold = (
                float(util_threshold_raw)
                if util_threshold_raw is not None and str(util_threshold_raw).strip() != ""
                else None
            )
            idle_minutes = max(0.0, float(cfg.get("idle_minutes", 5.0)))
            required_seconds = idle_minutes * 60.0
            match_all = bool(cfg.get("match_all_gpus", False))

            idle_gpus = [
                g
                for g in gpus
                if g["mem_pct"] < threshold_pct
                and (util_threshold is None or g["util_pct"] < util_threshold)
            ]
            is_idle_now = (
                len(idle_gpus) == len(gpus) if match_all else len(idle_gpus) > 0
            )

            detail: Dict[str, Any] = {
                "mode": "idle",
                "gpus": gpus,
                "idle_gpus": idle_gpus,
                "is_idle_now": is_idle_now,
                "threshold_pct": threshold_pct,
                "idle_minutes": idle_minutes,
            }

            if is_idle_now:
                if watcher.state.get("idle_since_ts") is None:
                    watcher.state["idle_since_ts"] = now_ts
                idle_since_ts = float(watcher.state["idle_since_ts"])
                elapsed_seconds = max(0.0, now_ts - idle_since_ts)
                already_notified = bool(watcher.state.get("notified_idle", False))
                detail["idle_elapsed_seconds"] = round(elapsed_seconds, 1)
                detail["notified_idle"] = already_notified

                if (elapsed_seconds >= required_seconds and not already_notified) or force_notify:
                    watcher.state["notified_idle"] = True
                    detail["notified_idle"] = True
                    lines = [
                        f"显卡看守 **{watcher.name}** 检测到 **显卡已空闲可上机**！",
                        "",
                        f"- **连续空闲时长**: {round(elapsed_seconds / 60.0, 1)} 分钟（阈值 {idle_minutes:g} 分钟）",
                        f"- **空闲显存阈值**: < {threshold_pct:g}%",
                        "",
                        "### 空闲显卡状态",
                    ]
                    for g in idle_gpus:
                        lines.append(
                            f"- **GPU {g['index']} ({g['name']})**：显存 `{int(g['mem_used'])} / {int(g['mem_total'])} MiB ({g['mem_pct']}%)`，算力 `{g['util_pct']}%`，温度 `{g['temp_c']}°C`"
                        )
                    msg = self._build_push_message(
                        watcher=watcher,
                        title=f"🎮 显卡已空闲可上机：{watcher.name}",
                        content="\n".join(lines),
                    )
                    return True, True, excerpt, detail, msg

                return False, False, excerpt, detail, None

            # Busy -> reset idle timer and episode notification flag
            watcher.state["idle_since_ts"] = None
            watcher.state["notified_idle"] = False
            detail["idle_elapsed_seconds"] = 0.0
            detail["notified_idle"] = False
            return False, False, excerpt, detail, None

        # mode == "overheat"
        temp_threshold = float(cfg.get("temp_threshold", 85.0))
        hot_gpus = [g for g in gpus if g["temp_c"] >= temp_threshold]
        is_overheated = len(hot_gpus) > 0
        already_notified_hot = bool(watcher.state.get("notified_overheat", False))

        detail = {
            "mode": "overheat",
            "gpus": gpus,
            "hot_gpus": hot_gpus,
            "temp_threshold": temp_threshold,
            "is_overheated": is_overheated,
        }

        if is_overheated:
            if (not already_notified_hot) or force_notify:
                watcher.state["notified_overheat"] = True
                lines = [
                    f"显卡看守 **{watcher.name}** 检测到 **GPU 温度超过安全阈值**！",
                    "",
                    f"- **告警温度阈值**: >= {temp_threshold:g}°C",
                    "",
                    "### 过热显卡明细",
                ]
                for g in hot_gpus:
                    lines.append(
                        f"- **GPU {g['index']} ({g['name']})**：当前温度 **{g['temp_c']}°C**，显存 `{g['mem_pct']}%`，算力 `{g['util_pct']}%`"
                    )
                alert_level = (
                    MessageLevel.WARNING
                    if watcher.level == MessageLevel.INFO
                    else watcher.level
                )
                msg = self._build_push_message(
                    watcher=watcher,
                    title=f"🔥 GPU 高温预警：{watcher.name}",
                    content="\n".join(lines),
                    level_override=alert_level,
                )
                return True, True, excerpt, detail, msg
            return False, False, excerpt, detail, None

        watcher.state["notified_overheat"] = False
        return False, False, excerpt, detail, None

    async def _check_file_dir(
        self,
        watcher: WatcherItem,
        now_utc: datetime,
        *,
        force_notify: bool,
    ) -> Tuple[bool, bool, str, Dict[str, Any], Optional[PushMessage]]:
        cfg = watcher.config or {}
        raw_dir = str(cfg.get("dir_path") or cfg.get("path") or "").strip()
        base_dir = _validate_watcher_local_path(raw_dir)
        if not base_dir.exists() or not base_dir.is_dir():
            raise FileNotFoundError(f"监控目录不存在或不是有效文件夹: '{raw_dir}'")

        glob_pattern = str(cfg.get("glob_pattern") or "*").strip() or "*"
        recursive = bool(cfg.get("recursive", False))
        attach_image = bool(cfg.get("attach_image", True))
        max_attach_bytes = max(
            1024, int(cfg.get("max_attach_bytes", DEFAULT_MAX_ATTACH_BYTES))
        )
        max_files_push = max(1, min(int(cfg.get("max_files_per_push", 5)), 20))
        require_stable_size = bool(cfg.get("require_stable_size", False))

        iterator = base_dir.rglob(glob_pattern) if recursive else base_dir.glob(glob_pattern)
        current_entries: List[Tuple[str, Path]] = []
        for entry in iterator:
            try:
                if entry.is_file():
                    rel = entry.relative_to(base_dir).as_posix()
                    current_entries.append((rel, entry))
            except OSError:
                continue
        current_entries.sort(key=lambda pair: pair[0])
        current_keys = [rel for rel, _ in current_entries]
        current_key_set = set(current_keys)

        watcher.last_fingerprint = _sha256_text(json.dumps(current_keys, ensure_ascii=False))

        is_first_run = "known_files" not in watcher.state
        if is_first_run and not force_notify:
            watcher.state["known_files"] = current_keys
            watcher.state.pop("pending_sizes", None)
            excerpt = f"已建立目录基线，当前包含 {len(current_keys)} 个文件"
            watcher.last_excerpt = excerpt
            return (
                False,
                False,
                excerpt,
                {
                    "dir_path": str(base_dir),
                    "baseline_initialized": True,
                    "file_count": len(current_keys),
                    "new_files": [],
                },
                None,
            )

        known_set: Set[str] = set(watcher.state.get("known_files") or [])
        added_entries = [(rel, p) for rel, p in current_entries if rel not in known_set]

        ready_entries: List[Tuple[str, Path]] = []
        pending_sizes: Dict[str, int] = dict(watcher.state.get("pending_sizes") or {})
        next_pending: Dict[str, int] = {}

        if require_stable_size:
            for rel, p in added_entries:
                try:
                    sz = p.stat().st_size
                except OSError:
                    continue
                if rel in pending_sizes and pending_sizes[rel] == sz:
                    ready_entries.append((rel, p))
                else:
                    next_pending[rel] = sz
        else:
            ready_entries = added_entries

        pending_keys = set(next_pending.keys())
        # Keep currently existing non-pending files in known_files
        updated_known = sorted(current_key_set - pending_keys)
        watcher.state["known_files"] = updated_known
        if next_pending:
            watcher.state["pending_sizes"] = next_pending
        else:
            watcher.state.pop("pending_sizes", None)

        if not ready_entries and not force_notify:
            excerpt = f"目录无新增文件（当前共 {len(current_keys)} 个）"
            watcher.last_excerpt = excerpt
            return (
                False,
                False,
                excerpt,
                {
                    "dir_path": str(base_dir),
                    "file_count": len(current_keys),
                    "new_files": [],
                    "pending_files": sorted(pending_keys),
                },
                None,
            )

        chosen_entries = (ready_entries or current_entries)[:max_files_push]
        attachments: List[MediaAttachment] = []
        file_lines: List[str] = []

        for rel, p in chosen_entries:
            try:
                size_bytes = p.stat().st_size
            except OSError:
                size_bytes = 0
            size_kb = round(size_bytes / 1024.0, 2)
            file_lines.append(f"- `{rel}` ({size_kb} KB)")

            ext = p.suffix.lower()
            if attach_image and ext in _IMAGE_EXTENSIONS and size_bytes <= max_attach_bytes:
                guessed_mime = mimetypes.guess_type(p.name)[0] or _IMAGE_MIME_FALLBACK.get(
                    ext, "image/png"
                )
                attachments.append(
                    MediaAttachment(
                        kind="image",
                        filename=p.name,
                        mime_type=guessed_mime,
                        local_path=str(p),
                    )
                )

        new_file_names = [rel for rel, _ in ready_entries]
        excerpt = f"检测到 {len(ready_entries)} 个新文件: {', '.join(new_file_names[:5])}"[:500]
        watcher.last_excerpt = excerpt

        lines = [
            f"目录监控 **{watcher.name}** 检测到 **{len(ready_entries)}** 个新文件落盘：",
            "",
            f"- **监控目录**: `{base_dir}`",
            *file_lines,
        ]
        if len(ready_entries) > len(chosen_entries):
            lines.append(f"\n...另有 {len(ready_entries) - len(chosen_entries)} 个新文件。")

        msg = self._build_push_message(
            watcher=watcher,
            title=f"📁 新文件落盘提醒：{watcher.name}",
            content="\n".join(lines),
            attachments=attachments,
            extra_fields={"_trusted_local_media": True},
        )
        detail = {
            "dir_path": str(base_dir),
            "new_files": new_file_names,
            "attachments_count": len(attachments),
        }
        return True, bool(ready_entries), excerpt, detail, msg

    async def _check_log_stream(
        self,
        watcher: WatcherItem,
        now_utc: datetime,
        *,
        force_notify: bool,
    ) -> Tuple[bool, bool, str, Dict[str, Any], Optional[PushMessage]]:
        cfg = watcher.config or {}
        raw_path = str(cfg.get("file_path") or cfg.get("path") or "").strip()
        target_file = _validate_watcher_local_path(raw_path)

        pattern_str = str(cfg.get("pattern") or DEFAULT_LOG_PATTERN)
        try:
            compiled = re.compile(pattern_str)
        except re.error as exc:
            raise ValueError(f"日志监控正则表达式无效 '{pattern_str}': {exc}") from exc

        if not target_file.exists() or not target_file.is_file():
            raise FileNotFoundError(f"日志文件不存在或不是普通文件: '{raw_path}'")

        encoding = str(cfg.get("encoding") or "utf-8")
        context_lines = max(0, min(int(cfg.get("context_lines", 2)), 20))
        max_read_bytes = max(
            1024, int(cfg.get("max_read_bytes", DEFAULT_LOG_MAX_READ_BYTES))
        )
        file_size = target_file.stat().st_size

        is_first_run = "offset" not in watcher.state
        if is_first_run and not force_notify:
            watcher.state["offset"] = file_size
            excerpt = f"已建立日志基线偏移量：{file_size} 字节"
            watcher.last_excerpt = excerpt
            watcher.last_fingerprint = _sha256_text(f"{target_file}:{file_size}")
            return (
                False,
                False,
                excerpt,
                {
                    "file_path": str(target_file),
                    "baseline_initialized": True,
                    "offset": file_size,
                    "rotated": False,
                    "matched_count": 0,
                },
                None,
            )

        offset = int(watcher.state.get("offset", 0))
        rotated = False
        if file_size < offset:
            offset = 0
            rotated = True

        if file_size == offset and not force_notify:
            excerpt = f"日志无新增内容（偏移 {offset} 字节）"
            watcher.last_excerpt = excerpt
            return (
                False,
                False,
                excerpt,
                {
                    "file_path": str(target_file),
                    "offset": offset,
                    "rotated": False,
                    "matched_count": 0,
                },
                None,
            )

        read_start = offset
        truncated_skip = False
        if (file_size - read_start) > max_read_bytes:
            read_start = file_size - max_read_bytes
            truncated_skip = True

        with target_file.open("rb") as fh:
            fh.seek(read_start)
            raw_bytes = fh.read(file_size - read_start)
            new_offset = fh.tell()

        watcher.state["offset"] = new_offset
        decoded = raw_bytes.decode(encoding, errors="replace")
        lines = decoded.splitlines()
        if truncated_skip and len(lines) > 1:
            lines = lines[1:]

        matched_indices: List[int] = [
            idx for idx, line in enumerate(lines) if compiled.search(line)
        ]

        detail: Dict[str, Any] = {
            "file_path": str(target_file),
            "offset": new_offset,
            "rotated": rotated,
            "scanned_lines": len(lines),
            "matched_count": len(matched_indices),
            "pattern": pattern_str,
        }

        if not matched_indices and not force_notify:
            excerpt = f"已扫描新增 {len(lines)} 行日志，未命中异常关键词"
            watcher.last_excerpt = excerpt
            watcher.last_fingerprint = _sha256_text(f"{target_file}:{new_offset}")
            return False, bool(raw_bytes), excerpt, detail, None

        # Collect matched lines + surrounding context lines
        selected_indices: Set[int] = set()
        for m_idx in matched_indices[:10]:
            low = max(0, m_idx - context_lines)
            high = min(len(lines) - 1, m_idx + context_lines)
            for i in range(low, high + 1):
                selected_indices.add(i)

        snippet_lines: List[str] = []
        prev_idx: Optional[int] = None
        for idx in sorted(selected_indices):
            if prev_idx is not None and idx > prev_idx + 1:
                snippet_lines.append("...")
            marker = ">>> " if idx in matched_indices else "    "
            snippet_lines.append(f"{marker}{lines[idx]}")
            prev_idx = idx

        snippet_text = "\n".join(snippet_lines)[:2500]
        matched_samples = [lines[i] for i in matched_indices[:10]]
        detail["matched_lines"] = matched_samples

        excerpt = (matched_samples[0] if matched_samples else snippet_text)[:500]
        watcher.last_excerpt = excerpt
        watcher.last_fingerprint = _sha256_text(snippet_text or str(new_offset))

        rotate_note = "（已自动检测到日志轮转/截断并归零偏移量）" if rotated else ""
        content_parts = [
            f"日志流监控 **{watcher.name}** 捕获到 **{len(matched_indices)}** 行异常日志！{rotate_note}",
            "",
            f"- **日志文件**: `{target_file}`",
            f"- **匹配规则**: `{pattern_str}`",
            "",
            "```text",
            snippet_text or "(无新增匹配内容)",
            "```",
        ]
        trigger_agent = bool(cfg.get("trigger_agent", False))
        alert_level = (
            MessageLevel.ERROR
            if watcher.level == MessageLevel.INFO
            else watcher.level
        )
        msg = self._build_push_message(
            watcher=watcher,
            title=f"🚨 日志异常流告警：{watcher.name}",
            content="\n".join(content_parts),
            level_override=alert_level,
            analyze_override=trigger_agent,
        )
        return True, True, excerpt, detail, msg

    async def _check_ssl_cert(
        self,
        watcher: WatcherItem,
        now_utc: datetime,
        *,
        force_notify: bool,
    ) -> Tuple[bool, bool, str, Dict[str, Any], Optional[PushMessage]]:
        cfg = watcher.config or {}
        raw_host = str(
            cfg.get("hostname") or cfg.get("domain") or cfg.get("host") or cfg.get("url") or ""
        ).strip()
        if not raw_host:
            raise ValueError("SSL 证书监控缺少 hostname（域名）配置。")

        default_port = int(cfg.get("port") or 443)
        if "://" in raw_host:
            parsed = urllib.parse.urlparse(raw_host)
            hostname = (parsed.hostname or "").strip()
            port = int(parsed.port or default_port)
        elif ":" in raw_host and raw_host.count(":") == 1:
            host_part, port_part = raw_host.rsplit(":", 1)
            hostname = host_part.strip()
            port = int(port_part.strip()) if port_part.strip().isdigit() else default_port
        else:
            hostname = raw_host
            port = default_port

        if not hostname or any(ch.isspace() for ch in hostname):
            raise ValueError(f"无效的域名格式: '{raw_host}'")

        warn_days = max(0, int(cfg.get("warn_days", 14)))
        timeout = max(1.0, min(float(cfg.get("timeout", 10.0)), 30.0))

        if self._cert_fetcher is not None:
            cert_ret = self._cert_fetcher(hostname, port)
            if inspect.isawaitable(cert_ret):
                cert = await cert_ret
            else:
                cert = cert_ret
        else:
            cert = await asyncio.to_thread(_fetch_ssl_cert_sync, hostname, port, timeout)

        if not isinstance(cert, dict):
            raise ValueError("证书查询未返回有效的证书字典对象。")

        not_after_raw = str(cert.get("notAfter") or "").strip()
        expire_dt = _parse_ssl_not_after(not_after_raw)
        remaining_days = (expire_dt - now_utc).total_seconds() / 86400.0
        remaining_rounded = round(remaining_days, 2)
        today_str = now_utc.strftime("%Y-%m-%d")

        excerpt = (
            f"{hostname}:{port} 证书到期时间 {expire_dt.strftime('%Y-%m-%d %H:%M UTC')}"
            f"（剩余 {remaining_days:.1f} 天）"
        )
        watcher.last_excerpt = excerpt
        watcher.last_fingerprint = _sha256_text(f"{hostname}:{port}:{not_after_raw}")

        is_expiring = remaining_days <= float(warn_days)
        already_warned_today = watcher.state.get("last_warned_day") == today_str

        detail: Dict[str, Any] = {
            "hostname": hostname,
            "port": port,
            "not_after": not_after_raw,
            "expires_at_utc": expire_dt.isoformat(),
            "remaining_days": remaining_rounded,
            "warn_days": warn_days,
            "already_warned_today": already_warned_today,
        }

        if (is_expiring and not already_warned_today) or force_notify:
            watcher.state["last_warned_day"] = today_str
            detail["warned_day"] = today_str

            if remaining_days <= 3.0:
                alert_level = MessageLevel.CRITICAL
            elif watcher.level == MessageLevel.INFO:
                alert_level = MessageLevel.WARNING
            else:
                alert_level = watcher.level

            status_phrase = (
                f"**已过期 {abs(remaining_days):.1f} 天**"
                if remaining_days <= 0
                else f"仅剩 **{remaining_days:.1f} 天**到期"
            )
            lines = [
                f"域名 HTTPS 证书监控 **{watcher.name}** 预警：`{hostname}:{port}` 证书{status_phrase}！",
                "",
                f"- **目标域名**: `{hostname}:{port}`",
                f"- **到期时间 (UTC)**: `{expire_dt.strftime('%Y-%m-%d %H:%M:%S UTC')}`",
                f"- **预警阈值**: <= {warn_days} 天",
                "",
                "请尽快续签并部署新 SSL/TLS 证书，避免线上 HTTPS 访问中断。",
            ]
            msg = self._build_push_message(
                watcher=watcher,
                title=f"🔒 SSL 证书即将到期：{hostname}",
                content="\n".join(lines),
                level_override=alert_level,
                url=f"https://{hostname}" if port == 443 else f"https://{hostname}:{port}",
            )
            return True, True, excerpt, detail, msg

        if not is_expiring:
            watcher.state.pop("last_warned_day", None)

        return False, False, excerpt, detail, None

    # ------------------------------------------------------------------
    # Message Construction & Main Check Entrypoint
    # ------------------------------------------------------------------

    @staticmethod
    def _build_push_message(
        *,
        watcher: WatcherItem,
        title: str,
        content: str,
        url: Optional[str] = None,
        level_override: Optional[MessageLevel] = None,
        attachments: Optional[List[MediaAttachment]] = None,
        analyze_override: Optional[bool] = None,
        extra_fields: Optional[Dict[str, Any]] = None,
    ) -> PushMessage:
        extra: Dict[str, Any] = {
            "watcher_id": watcher.id,
            "watcher_name": watcher.name,
            "watcher_type": watcher.watcher_type,
            "bypass_dedup": True,
        }
        if extra_fields:
            extra.update(extra_fields)

        analyze_flag = (
            bool(analyze_override)
            if analyze_override is not None
            else bool((watcher.config or {}).get("trigger_agent", False))
        )

        return PushMessage(
            title=title,
            content=content,
            format=MessageFormat.MARKDOWN,
            level=level_override or watcher.level,
            url=url,
            tags=[f"watcher:{watcher.watcher_type}", watcher.id],
            profile=watcher.profile,
            channels=watcher.channels,
            topic=watcher.topic,
            attachments=attachments or [],
            analyze=analyze_flag,
            source="watcher",
            extra=extra,
        )

    async def check_watcher(
        self,
        watcher_or_id: Union[str, WatcherItem],
        *,
        force_notify: bool = False,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Execute a single check cycle for a watcher.
        Updates runtime state/status/timestamps and persists to SQLite unless `dry_run=True`.
        Never raises unhandled runtime exceptions for individual watcher check errors
        (only raises `KeyError` if a string `watcher_id` is not found in storage).
        """
        if isinstance(watcher_or_id, str):
            found = self.storage.get_watcher(watcher_or_id)
            if found is None:
                raise KeyError(f"Watcher '{watcher_or_id}' not found.")
            watcher = found.model_copy(deep=True)
        else:
            watcher = watcher_or_id.model_copy(deep=True)

        now_utc = _ensure_utc(self._now_fn())
        now_iso = now_utc.isoformat()

        triggered = False
        changed = False
        excerpt = watcher.last_excerpt or ""
        detail: Dict[str, Any] = {}
        error_msg: Optional[str] = None
        message_id: Optional[str] = None
        pending_msg: Optional[PushMessage] = None

        try:
            wtype = watcher.watcher_type
            if wtype == "webpage":
                triggered, changed, excerpt, detail, pending_msg = await self._check_webpage(
                    watcher, now_utc, force_notify=force_notify
                )
            elif wtype == "json_api":
                triggered, changed, excerpt, detail, pending_msg = await self._check_json_api(
                    watcher, now_utc, force_notify=force_notify
                )
            elif wtype == "rss":
                triggered, changed, excerpt, detail, pending_msg = await self._check_rss(
                    watcher, now_utc, force_notify=force_notify
                )
            elif wtype == "gpu_idle":
                triggered, changed, excerpt, detail, pending_msg = await self._check_gpu_idle(
                    watcher, now_utc, force_notify=force_notify
                )
            elif wtype == "file_dir":
                triggered, changed, excerpt, detail, pending_msg = await self._check_file_dir(
                    watcher, now_utc, force_notify=force_notify
                )
            elif wtype == "log_stream":
                triggered, changed, excerpt, detail, pending_msg = await self._check_log_stream(
                    watcher, now_utc, force_notify=force_notify
                )
            elif wtype == "ssl_cert":
                triggered, changed, excerpt, detail, pending_msg = await self._check_ssl_cert(
                    watcher, now_utc, force_notify=force_notify
                )
            else:
                raise ValueError(f"未知的监控器类型: '{wtype}'")

            watcher.last_check_at = now_iso
            watcher.last_excerpt = excerpt
            watcher.last_error = None
            if triggered:
                watcher.status = "triggered"
                watcher.last_trigger_at = now_iso
            else:
                watcher.status = "healthy"

        except Exception as exc:
            error_msg = str(exc) or type(exc).__name__
            triggered = False
            changed = False
            pending_msg = None
            watcher.last_check_at = now_iso
            watcher.last_error = error_msg
            watcher.status = "error"
            detail["error_type"] = type(exc).__name__
            logger.warning(
                f"Watcher '{watcher.name}' ({watcher.watcher_type}) check error: {error_msg}"
            )

        if not dry_run:
            saved = self.storage.save_watcher(watcher)
            if triggered and pending_msg is not None and self.engine is not None:
                report = await self.engine.dispatch(pending_msg)
                message_id = report.message_id
                await self.engine._emit_event(
                    "watcher.triggered",
                    {
                        "watcher_id": saved.id,
                        "watcher_name": saved.name,
                        "watcher_type": saved.watcher_type,
                        "message_id": message_id,
                        "excerpt": excerpt,
                    },
                )
            elif error_msg is not None and self.engine is not None:
                await self.engine._emit_event(
                    "watcher.error",
                    {
                        "watcher_id": saved.id,
                        "watcher_name": saved.name,
                        "watcher_type": saved.watcher_type,
                        "error": error_msg,
                    },
                )
        else:
            saved = watcher

        return {
            "watcher": saved.model_dump(mode="json"),
            "triggered": triggered,
            "changed": changed,
            "excerpt": excerpt,
            "detail": detail,
            "error": error_msg,
            "dry_run": dry_run,
            "message_id": message_id,
        }

    # ------------------------------------------------------------------
    # Scheduler Loop
    # ------------------------------------------------------------------

    async def check_due_watchers(
        self, now_dt: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        """
        Check all enabled watchers whose `last_check_at` is `None` or whose elapsed time
        since `last_check_at` has reached `interval_seconds`.
        """
        now_utc = _ensure_utc(now_dt or self._now_fn())
        results: List[Dict[str, Any]] = []
        candidates = self.storage.list_watchers(enabled_only=True)

        for watcher in candidates:
            if not watcher.enabled or watcher.status == "paused":
                continue

            is_due = False
            if watcher.last_check_at is None:
                is_due = True
            else:
                last_dt = _parse_utc(watcher.last_check_at)
                if last_dt is None:
                    is_due = True
                else:
                    elapsed = (now_utc - last_dt).total_seconds()
                    if elapsed >= float(watcher.interval_seconds):
                        is_due = True

            if not is_due:
                continue

            try:
                res = await self.check_watcher(watcher)
                results.append(res)
            except Exception as exc:  # pragma: no cover
                logger.warning(f"Unexpected error checking due watcher '{watcher.id}': {exc}")

        return results

    async def _poll_loop(self, interval_seconds: float) -> None:
        sleep_interval = max(0.1, float(interval_seconds))
        assert self._stop_event is not None
        stop_ev = self._stop_event
        while not stop_ev.is_set():
            try:
                await self.check_due_watchers()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover
                logger.warning(f"WatcherManager background poll loop error: {exc}")

            try:
                await asyncio.wait_for(stop_ev.wait(), timeout=sleep_interval)
            except asyncio.TimeoutError:
                continue

    def start(
        self, poll_interval_seconds: Optional[float] = None
    ) -> Optional[asyncio.Task[None]]:
        """Start the background asyncio watcher scheduler loop."""
        if self._task is not None and not self._task.done():
            return self._task
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover
            logger.warning("WatcherManager.start() called without a running event loop.")
            return None

        interval = (
            self.check_interval
            if poll_interval_seconds is None
            else max(0.1, float(poll_interval_seconds))
        )
        self._stop_event = asyncio.Event()
        self._task = loop.create_task(
            self._poll_loop(interval),
            name="omnipush-watchers-loop",
        )
        return self._task

    async def stop(self) -> None:
        """Stop and await the background asyncio watcher loop cleanly."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            if not self._task.done():
                self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def shutdown(self) -> None:
        """Alias for `stop()` for consistent lifecycle cleanup."""
        await self.stop()
