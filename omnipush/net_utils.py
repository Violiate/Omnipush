from __future__ import annotations

import ipaddress
import socket
import urllib.parse
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from omnipush.storage import OmniPushStorage

_LOOPBACK_HOSTS: frozenset[str] = frozenset(
    {"", "127.0.0.1", "localhost", "::1", "0.0.0.0", "::", "::ffff:127.0.0.1"}
)


def is_loopback_url(url: Optional[str]) -> bool:
    """
    Return True if `url` has no host or points to a loopback / unspecified local address
    (`127.0.0.0/8`, `localhost`, `::1`, `0.0.0.0`, `::ffff:127.0.0.1`, etc.).

    Non-loopback hostnames such as `"http://testserver"` or LAN IPs return `False`.
    """
    raw = str(url or "").strip()
    if not raw:
        return True
    try:
        parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").strip().lower()
    except ValueError:
        return True

    # Strip optional IPv6 zone identifier (e.g., `fe80::1%eth0`)
    if "%" in host:
        host = host.split("%", 1)[0].strip()

    if host in _LOOPBACK_HOSTS or host.startswith("127."):
        return True

    try:
        ip_obj = ipaddress.ip_address(host)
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


def _is_usable_lan_ipv4(ip: str) -> bool:
    cleaned = str(ip or "").strip()
    if not cleaned or cleaned.startswith(("127.", "169.254.", "0.")):
        return False
    try:
        addr = ipaddress.IPv4Address(cleaned)
    except ValueError:
        return False
    return not (addr.is_loopback or addr.is_link_local or addr.is_unspecified)


def detect_lan_ipv4() -> Optional[str]:
    """
    Best-effort detection of the host's primary LAN IPv4 address using a non-transmitting
    UDP socket route lookup, falling back to `socket.gethostbyname_ex`.
    """
    sock: Optional[socket.socket] = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = str(sock.getsockname()[0] or "").strip()
        if _is_usable_lan_ipv4(ip):
            return ip
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    try:
        _, _, ip_list = socket.gethostbyname_ex(socket.gethostname())
        for candidate in ip_list:
            ip_str = str(candidate or "").strip()
            if _is_usable_lan_ipv4(ip_str):
                return ip_str
    except OSError:
        pass

    return None


def is_valid_external_http_url(url: Optional[str]) -> bool:
    """
    Return True iff `url` is a syntactically valid `http://` or `https://` URL with a
    non-empty hostname that is NOT a loopback/local-only address.
    """
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned.lower().startswith(("http://", "https://")):
        return False
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    if not parsed.netloc or not (parsed.hostname or "").strip():
        return False
    return not is_loopback_url(cleaned)


def extract_url_port(
    url: Optional[str],
    fallback_url: Optional[str] = None,
    default: int = 8765,
) -> int:
    """Extract an explicit TCP port from `url` or `fallback_url`, returning `default` if absent."""
    for candidate in (url, fallback_url):
        if not candidate:
            continue
        try:
            port = urllib.parse.urlparse(str(candidate).strip()).port
            if port:
                return int(port)
        except ValueError:
            continue
    return int(default)


def resolve_external_base_url(
    storage: Optional[OmniPushStorage],
    candidate_base_url: str = "",
) -> str:
    """
    Resolve the highest-priority externally reachable HTTP(S) base URL:
      1. Configured `public_base_url` setting in `storage` (e.g. Tailscale / Cloudflare / custom domain),
         when valid and non-loopback.
      2. Passed `candidate_base_url` (e.g. reverse proxy host or testserver), when valid and non-loopback.
      3. Empty string `""` when no external address is available (never leaks `127.0.0.1`).
    """
    if storage is not None:
        configured = storage.get_setting("public_base_url", "")
        if isinstance(configured, str) and is_valid_external_http_url(configured):
            return configured.strip().rstrip("/")

    if isinstance(candidate_base_url, str) and is_valid_external_http_url(
        candidate_base_url
    ):
        return candidate_base_url.strip().rstrip("/")

    return ""


__all__ = [
    "detect_lan_ipv4",
    "extract_url_port",
    "is_loopback_url",
    "is_valid_external_http_url",
    "resolve_external_base_url",
]
