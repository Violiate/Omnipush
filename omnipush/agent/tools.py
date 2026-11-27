from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import platform
import shutil
import socket
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.agent.tools")

from omnipush.channels.base import get_shared_ssl_context
from omnipush.storage import OmniPushStorage

MAX_LOG_READ_BYTES = 16 * 1024  # 16 KB tail cap

_ALWAYS_BLOCKED_METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "169.254.169.254",
        "100.100.100.200",
        "fd00:ec2::254",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.com",
        "0.0.0.0",
    }
)

_LOOPBACK_HOSTS: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
    }
)

BLOCKED_METADATA_HOSTS: frozenset[str] = (
    _ALWAYS_BLOCKED_METADATA_HOSTS | _LOOPBACK_HOSTS
)

_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_AWS_V6_METADATA_NET = ipaddress.ip_network("fd00:ec2::/32")
_THIS_V4_NETWORK = ipaddress.ip_network("0.0.0.0/8")
_RFC1918_NETWORKS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_ULA_V6_NETWORK = ipaddress.ip_network("fc00::/7")


def _is_blocked_ip(
    addr: Union[ipaddress.IPv4Address, ipaddress.IPv6Address],
    allow_lan: bool = False,
) -> Tuple[bool, str]:
    """
    Return `(is_blocked, reason)` for cloud metadata, loopback, link-local, or private IPs.
    When `allow_lan=True`, RFC1918 / IPv6 ULA private LAN ranges and loopback (`127.0.0.0/8`, `::1`)
    are permitted, while cloud metadata (`169.254.169.254`, `100.64.0.0/10`, `fd00:ec2::/32`),
    link-local, multicast, unspecified, and reserved ranges remain strictly blocked.
    """
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return _is_blocked_ip(addr.ipv4_mapped, allow_lan=allow_lan)

    if addr.is_link_local:
        return True, f"Link-local / cloud metadata IP '{addr}' is forbidden."
    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
        return True, f"Carrier-grade NAT / cloud metadata IP '{addr}' is forbidden."
    if isinstance(addr, ipaddress.IPv6Address) and addr in _AWS_V6_METADATA_NET:
        return True, f"Cloud metadata IPv6 '{addr}' is forbidden."
    if (
        addr.is_multicast
        or addr.is_unspecified
        or (isinstance(addr, ipaddress.IPv4Address) and addr in _THIS_V4_NETWORK)
    ):
        return True, f"Reserved/non-routable IP '{addr}' is forbidden."

    if addr.is_loopback:
        if allow_lan:
            return False, ""
        return True, f"Loopback IP '{addr}' is forbidden."

    if addr.is_reserved:
        return True, f"Reserved/non-routable IP '{addr}' is forbidden."

    if addr.is_private:
        if allow_lan:
            if isinstance(addr, ipaddress.IPv4Address) and any(
                addr in net for net in _RFC1918_NETWORKS
            ):
                return False, ""
            if isinstance(addr, ipaddress.IPv6Address) and addr in _ULA_V6_NETWORK:
                return False, ""
        return True, f"Private internal network IP '{addr}' is forbidden."

    return False, ""


def _try_parse_ip_literal(host: str) -> Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]]:
    cleaned = host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    # Catch octal/hex/integer IPv4 representations (e.g. 0xa9fea9fe or 2852039166)
    if cleaned.isdigit() or cleaned.lower().startswith("0x") or all(
        part.isdigit() for part in cleaned.split(".")
    ):
        try:
            packed = socket.inet_aton(cleaned)
            return ipaddress.IPv4Address(packed)
        except OSError:
            pass
    return None


async def validate_safe_probe_url(
    url: str,
    resolve_dns: bool = True,
    allow_lan: bool = False,
) -> Tuple[bool, str]:
    """
    Validate that `url` uses `http://` or `https://` and does NOT target cloud metadata
    (`169.254.169.254`, `metadata.google.internal`, `100.100.100.200`, etc.) or private internal subnets.
    When `allow_lan=True`, opt-in private RFC1918 LAN and loopback addresses are permitted while
    all cloud metadata, link-local, CGNAT, multicast, unspecified, and reserved targets remain blocked.
    """
    raw = str(url or "").strip()
    if not raw:
        return False, "URL must not be empty."

    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError as exc:
        return False, f"Invalid URL syntax: {exc}"

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"Unsupported URL scheme '{parsed.scheme}': only http:// and https:// are permitted."

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return False, "URL is missing a valid hostname."

    if (
        hostname in _ALWAYS_BLOCKED_METADATA_HOSTS
        or hostname.endswith(".google.internal")
    ):
        return False, f"Security policy blocked sensitive/metadata host: '{hostname}'."

    if not allow_lan and (
        hostname in _LOOPBACK_HOSTS or hostname.endswith(".localhost")
    ):
        return False, f"Security policy blocked sensitive/metadata host: '{hostname}'."

    ip_obj = _try_parse_ip_literal(hostname)
    if ip_obj is not None:
        blocked, reason = _is_blocked_ip(ip_obj, allow_lan=allow_lan)
        if blocked:
            return False, f"Security policy blocked target IP: {reason}"
        return True, ""

    if resolve_dns:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            addr_infos = await asyncio.to_thread(
                socket.getaddrinfo, hostname, port, type=socket.SOCK_STREAM
            )
        except socket.gaierror as exc:
            return False, f"DNS resolution failed for '{hostname}': {exc}"

        for info in addr_infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            resolved_ip_str = str(sockaddr[0]).split("%")[0]
            try:
                resolved_ip = ipaddress.ip_address(resolved_ip_str)
            except ValueError:
                continue
            blocked, reason = _is_blocked_ip(resolved_ip, allow_lan=allow_lan)
            if blocked:
                return (
                    False,
                    f"Security policy blocked host '{hostname}' resolving to restricted IP: {reason}",
                )

    return True, ""


OPENAI_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_similar_alerts",
            "description": (
                "检索 OmniPush 历史告警库中的相似报错记录及过往 AI 诊断结论，"
                "辅助定位复发性故障根因。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词（如错误码、服务名、异常类名）",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "最大返回条数（1~20，默认 5）",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_log_tail",
            "description": (
                "只读查看白名单日志目录下指定日志文件的末尾若干行内容（最大 16KB）。"
                "仅当文件路径位于安全白名单目录内时才允许读取。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "目标日志文件的路径",
                    },
                    "max_lines": {
                        "type": "integer",
                        "description": "读取末尾的最大行数（默认 80，上限 300）",
                        "default": 80,
                    },
                },
                "required": ["file_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "probe_http_endpoint",
            "description": (
                "向外部公开 HTTP/HTTPS 服务端点发起只读 GET 连通性探测，"
                "返回 HTTP 状态码、响应耗时与响应头摘要（严禁探测内网与云元数据地址）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "待探测的 http:// 或 https:// 完整地址",
                    },
                    "timeout": {
                        "type": "number",
                        "description": "请求超时时间（秒，默认 5.0）",
                        "default": 5.0,
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_snapshot",
            "description": (
                "获取当前宿主机的安全只读运行环境快照（操作系统、Python 版本、"
                "磁盘剩余空间、OmniPush 近期推送成功率与告警统计）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
]


class DiagnosticToolkit:
    """
    Sandboxed read-only diagnostic toolbox exposed to the AI Agent via OpenAI Function Calling.
    """

    def __init__(
        self,
        storage: Optional[OmniPushStorage] = None,
        allowed_log_dirs: Optional[List[str]] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        current_message_id: Optional[str] = None,
    ) -> None:
        self.storage = storage
        self.allowed_log_dirs: List[str] = [
            str(d).strip() for d in (allowed_log_dirs or []) if str(d).strip()
        ]
        self.http_client = http_client
        self.current_message_id = current_message_id

    @staticmethod
    def get_openai_tools_schema() -> List[Dict[str, Any]]:
        return OPENAI_TOOLS_SCHEMA

    def search_similar_alerts(self, query: str, limit: int = 5) -> Dict[str, Any]:
        clean_query = str(query or "").strip()
        safe_limit = max(1, min(int(limit or 5), 20))
        if self.storage is None:
            return {"ok": True, "query": clean_query, "matches": [], "note": "Storage unavailable."}

        rows = self.storage.list_history(
            search=clean_query or None,
            limit=safe_limit + 1,
        )
        matches: List[Dict[str, Any]] = []
        for item in rows:
            if self.current_message_id and item.get("message_id") == self.current_message_id:
                continue
            matches.append(
                {
                    "message_id": item.get("message_id"),
                    "title": item.get("title"),
                    "level": item.get("level"),
                    "content": str(item.get("content") or "")[:500],
                    "agent_analysis": (
                        str(item["agent_analysis"])[:600]
                        if item.get("agent_analysis")
                        else None
                    ),
                    "overall_success": item.get("overall_success"),
                    "created_at": item.get("created_at"),
                }
            )
            if len(matches) >= safe_limit:
                break

        return {
            "ok": True,
            "query": clean_query,
            "count": len(matches),
            "matches": matches,
        }

    def read_log_tail(self, file_path: str, max_lines: int = 80) -> Dict[str, Any]:
        raw_path = str(file_path or "").strip()
        if not raw_path:
            return {
                "ok": False,
                "error": "Parameter 'file_path' must not be empty.",
            }

        if not self.allowed_log_dirs:
            return {
                "ok": False,
                "error": (
                    "安全拒绝：未配置白名单日志目录 (agent_allowed_log_dirs 为空)，"
                    "禁止读取任何本地文件。"
                ),
            }

        try:
            resolved_target = Path(raw_path).expanduser().resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            return {
                "ok": False,
                "error": f"安全拒绝：无法解析目标路径 '{raw_path}' ({exc})。",
            }

        allowed_bases: List[Path] = []
        for raw_dir in self.allowed_log_dirs:
            try:
                base_resolved = Path(raw_dir).expanduser().resolve(strict=False)
                allowed_bases.append(base_resolved)
            except (OSError, RuntimeError, ValueError):
                continue

        in_whitelist = any(
            resolved_target.is_relative_to(base_dir) for base_dir in allowed_bases
        )
        if not in_whitelist:
            return {
                "ok": False,
                "error": (
                    f"安全拒绝：路径 '{raw_path}' 不在允许的日志白名单目录内（已拦截潜在越权或路径穿越访问）。"
                ),
            }

        if not resolved_target.exists() or not resolved_target.is_file():
            return {
                "ok": False,
                "error": f"目标日志文件不存在或不是普通文件：'{raw_path}'。",
            }

        safe_lines = max(1, min(int(max_lines or 80), 300))
        try:
            file_size = resolved_target.stat().st_size
            offset = max(0, file_size - MAX_LOG_READ_BYTES)
            with resolved_target.open("rb") as fh:
                if offset > 0:
                    fh.seek(offset)
                raw_bytes = fh.read(MAX_LOG_READ_BYTES)

            decoded = raw_bytes.decode("utf-8", errors="replace")
            all_lines = decoded.splitlines()
            # If we sought into the middle of a line, drop the partial leading fragment when plenty of lines exist
            if offset > 0 and len(all_lines) > 1:
                all_lines = all_lines[1:]
            tail_lines = all_lines[-safe_lines:]
            return {
                "ok": True,
                "file_path": str(resolved_target),
                "lines_returned": len(tail_lines),
                "truncated_bytes": offset > 0,
                "content": "\n".join(tail_lines),
            }
        except OSError as exc:
            return {
                "ok": False,
                "error": f"读取日志文件失败：{exc}",
            }

    async def probe_http_endpoint(
        self, url: str, timeout: float = 5.0
    ) -> Dict[str, Any]:
        clean_url = str(url or "").strip()
        # Resolve DNS for real network requests; skip live DNS only when an injected test/mock client is supplied
        allowed, deny_reason = await validate_safe_probe_url(
            clean_url,
            resolve_dns=(self.http_client is None),
        )
        if not allowed:
            return {
                "ok": False,
                "blocked": True,
                "url": clean_url,
                "error": deny_reason,
            }

        safe_timeout = max(0.5, min(float(timeout or 5.0), 15.0))
        start = time.perf_counter()

        try:
            if self.http_client is not None:
                resp = await self.http_client.get(
                    clean_url,
                    timeout=safe_timeout,
                    follow_redirects=False,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=safe_timeout,
                    verify=get_shared_ssl_context(),
                    follow_redirects=False,
                ) as client:
                    resp = await client.get(clean_url)

            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            interesting_headers = {
                k: v
                for k, v in resp.headers.items()
                if k.lower()
                in {
                    "content-type",
                    "server",
                    "date",
                    "location",
                    "x-request-id",
                    "cache-control",
                }
            }
            return {
                "ok": True,
                "url": clean_url,
                "status_code": resp.status_code,
                "latency_ms": elapsed_ms,
                "headers": interesting_headers,
                "body_preview": resp.text[:400],
            }
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return {
                "ok": False,
                "url": clean_url,
                "latency_ms": elapsed_ms,
                "error": f"{type(exc).__name__}: {exc}",
            }

    def get_system_snapshot(self) -> Dict[str, Any]:
        disk_info: Dict[str, Any] = {}
        try:
            usage = shutil.disk_usage(Path.cwd())
            gb = 1024**3
            disk_info = {
                "total_gb": round(usage.total / gb, 2),
                "used_gb": round(usage.used / gb, 2),
                "free_gb": round(usage.free / gb, 2),
                "free_percent": (
                    round((usage.free / usage.total) * 100.0, 2)
                    if usage.total > 0
                    else 0.0
                ),
            }
        except OSError as exc:  # pragma: no cover
            disk_info = {"error": str(exc)}

        push_overview: Dict[str, Any] = {}
        if self.storage is not None:
            total = self.storage.count_history()
            ok_cnt = self.storage.count_history(overall_success=True)
            err_cnt = self.storage.count_history(level="error") + self.storage.count_history(
                level="critical"
            )
            push_overview = {
                "total_pushes": total,
                "success_pushes": ok_cnt,
                "failed_pushes": max(0, total - ok_cnt),
                "success_rate_percent": (
                    round((ok_cnt / total) * 100.0, 2) if total > 0 else 100.0
                ),
                "error_and_critical_alerts": err_cnt,
                "dnd_queued_count": self.storage.count_dnd_queue(),
            }

        return {
            "ok": True,
            "os": platform.platform(),
            "sys_platform": sys.platform,
            "architecture": platform.machine(),
            "python_version": platform.python_version(),
            "disk_usage": disk_info,
            "omnipush_overview": push_overview,
        }

    async def execute_tool(
        self,
        name: str,
        arguments: Union[str, Dict[str, Any], None] = None,
    ) -> Dict[str, Any]:
        parsed_args: Dict[str, Any] = {}
        if isinstance(arguments, dict):
            parsed_args = arguments
        elif isinstance(arguments, str) and arguments.strip():
            try:
                loaded = json.loads(arguments)
                if isinstance(loaded, dict):
                    parsed_args = loaded
            except json.JSONDecodeError as exc:
                return {
                    "ok": False,
                    "error": f"Invalid JSON tool arguments: {exc}",
                }

        try:
            if name == "search_similar_alerts":
                return self.search_similar_alerts(
                    query=str(parsed_args.get("query") or ""),
                    limit=int(parsed_args.get("limit") or 5),
                )
            if name == "read_log_tail":
                return self.read_log_tail(
                    file_path=str(parsed_args.get("file_path") or ""),
                    max_lines=int(parsed_args.get("max_lines") or 80),
                )
            if name == "probe_http_endpoint":
                return await self.probe_http_endpoint(
                    url=str(parsed_args.get("url") or ""),
                    timeout=float(parsed_args.get("timeout") or 5.0),
                )
            if name == "get_system_snapshot":
                return self.get_system_snapshot()

            return {
                "ok": False,
                "error": f"Unknown diagnostic tool: '{name}'.",
            }
        except Exception as exc:
            logger.warning(f"Diagnostic tool '{name}' execution error: {exc}")
            return {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
