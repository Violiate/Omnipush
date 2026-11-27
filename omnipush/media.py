from __future__ import annotations

import base64
import logging
import mimetypes
import re
import secrets
import urllib.parse
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple, Union

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.media")

from omnipush.formatter import is_safe_url
from omnipush.models import MediaAttachment, PushMessage
from omnipush.net_utils import is_loopback_url, is_valid_external_http_url
from omnipush.storage import OmniPushStorage

_DATA_URI_RE = re.compile(r"^data:([^;,\s]+);base64,(.*)$", re.IGNORECASE | re.DOTALL)
_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,10}$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")


def _is_within_dir(path: Path, directory: Path) -> bool:
    """Return True if resolved `path` is strictly inside resolved `directory`."""
    try:
        resolved_path = path.resolve()
        resolved_dir = directory.resolve()
        return resolved_path != resolved_dir and resolved_path.is_relative_to(resolved_dir)
    except (OSError, ValueError):
        return False


def _sanitize_filename(filename: Optional[str], fallback: str = "attachment.bin") -> str:
    """Strip directory traversal components and control characters from a filename."""
    raw = str(filename or "").replace("\x00", "").replace("\\", "/").strip()
    base = Path(raw).name if raw else ""
    base = re.sub(r"[\r\n\t<>:\"|?*]+", "_", base).strip(" .")
    if not base or base in (".", ".."):
        return fallback
    return base[:180]


def _sniff_mime_from_bytes(data: bytes) -> Optional[str]:
    """Best-effort magic-byte MIME detection for common image and document types."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"BM"):
        return "image/bmp"
    return None


def _guess_mime_type(filename: str, data: Optional[bytes] = None, explicit: Optional[str] = None) -> str:
    if explicit and str(explicit).strip():
        return str(explicit).strip().lower()
    if data:
        sniffed = _sniff_mime_from_bytes(data)
        if sniffed:
            return sniffed
    guessed, _ = mimetypes.guess_type(filename)
    if guessed:
        return guessed.lower()
    return "application/octet-stream"


def _resolve_safe_extension(filename: str, mime_type: str) -> str:
    ext = Path(filename).suffix.lower()
    if _SAFE_EXT_RE.match(ext):
        return ext
    guessed_ext = mimetypes.guess_extension(mime_type or "") or ""
    if guessed_ext == ".jpe":
        guessed_ext = ".jpg"
    if _SAFE_EXT_RE.match(guessed_ext.lower()):
        return guessed_ext.lower()
    return ".bin"


def _decode_base64_str(b64_str: str) -> Tuple[bytes, Optional[str]]:
    """Decode base64 string (with optional data-URI prefix) into `(raw_bytes, detected_mime)`."""
    if not isinstance(b64_str, str) or not b64_str.strip():
        raise ValueError("Empty base64 payload")
    cleaned = b64_str.strip()
    detected_mime: Optional[str] = None
    match = _DATA_URI_RE.match(cleaned)
    if match:
        detected_mime = match.group(1).strip().lower()
        cleaned = match.group(2)
    compact = re.sub(r"\s+", "", cleaned)
    try:
        raw_bytes = base64.b64decode(compact, validate=True)
    except Exception as exc:
        raise ValueError(f"Invalid base64 media payload: {exc}") from exc
    return raw_bytes, detected_mime


def _parse_iso_utc(ts_str: str) -> Optional[datetime]:
    if not ts_str:
        return None
    try:
        raw = str(ts_str).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def _extract_dot_path(data: Any, path: str) -> Any:
    """Traverse nested dicts and lists using a dot-separated path (e.g., `data.url` or `items.0.url`)."""
    clean_path = str(path or "").strip()
    if not clean_path:
        return data
    current = data
    for segment in clean_path.split("."):
        seg = segment.strip()
        if not seg:
            continue
        if isinstance(current, dict):
            if seg in current:
                current = current[seg]
            else:
                return None
        elif isinstance(current, (list, tuple)):
            try:
                idx = int(seg)
            except ValueError:
                return None
            if -len(current) <= idx < len(current):
                current = current[idx]
            else:
                return None
        else:
            return None
    return current


def _make_ascii_safe_filename(
    filename: Optional[str], fallback: str = "attachment.bin"
) -> str:
    """Produce an ASCII-safe HTTP header filename preserving extension whenever possible."""
    clean = _sanitize_filename(filename, fallback=fallback)
    clean = re.sub(r"\s+", "_", clean)
    try:
        clean.encode("ascii")
        return clean[:120]
    except UnicodeEncodeError:
        quoted = urllib.parse.quote(clean, safe="._-")
        if len(quoted) <= 120:
            return quoted
        ext = Path(clean).suffix
        try:
            ext.encode("ascii")
        except UnicodeEncodeError:
            ext = ""
        if not _SAFE_EXT_RE.match(ext.lower()):
            ext = ".bin"
        return f"attachment{ext}"


class MediaManager:
    """
    Secure local media warehouse for multimodal attachments (images and files).

    Stores uploaded bytes or authorized local files under `media_dir`, issues
    24-byte unguessable preview tokens (`/media/{token}`), enforces strict size
    limits and path-traversal protection, and supports TTL expiration cleanup.
    """

    DEFAULT_MEDIA_DIR = Path("data/media")
    DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024
    DEFAULT_TTL_HOURS = 72

    def __init__(
        self,
        storage: Optional[OmniPushStorage] = None,
        media_dir: Optional[Union[str, Path]] = None,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        default_ttl_hours: int = DEFAULT_TTL_HOURS,
    ) -> None:
        self.storage = storage
        if media_dir is not None:
            resolved_dir = Path(media_dir).resolve()
        elif (
            storage is not None
            and getattr(storage, "db_path", None)
            and str(storage.db_path) != ":memory:"
        ):
            resolved_dir = (Path(str(storage.db_path)).parent / "media").resolve()
        else:
            resolved_dir = self.DEFAULT_MEDIA_DIR.resolve()
        self.media_dir = resolved_dir
        self.max_file_bytes = int(max_file_bytes)
        self.default_ttl_hours = int(default_ttl_hours)
        # In-memory index used only when no SQLite storage is attached
        self._memory_index: Dict[str, Dict[str, Any]] = {}

    def _effective_max_bytes(self) -> int:
        if self.storage is not None:
            configured = self.storage.get_setting("media_max_bytes")
            if configured is not None:
                try:
                    val = int(configured)
                    if val > 0:
                        return val
                except (TypeError, ValueError):
                    pass
        return self.max_file_bytes

    def _effective_ttl_hours(self, ttl_hours: Optional[int]) -> int:
        if ttl_hours is not None:
            return max(1, int(ttl_hours))
        if self.storage is not None:
            configured = self.storage.get_setting("media_ttl_hours")
            if configured is not None:
                try:
                    val = int(configured)
                    if val > 0:
                        return val
                except (TypeError, ValueError):
                    pass
        return max(1, self.default_ttl_hours)

    def _get_allowed_dirs(
        self, allowed_dirs: Optional[List[Union[str, Path]]]
    ) -> List[Path]:
        raw_dirs: Any = allowed_dirs
        if raw_dirs is None and self.storage is not None:
            raw_dirs = self.storage.get_setting("media_allowed_dirs", [])
        if raw_dirs is None:
            return []
        if isinstance(raw_dirs, (str, Path)):
            parts = [p.strip() for p in re.split(r"[,;\r\n]+", str(raw_dirs)) if p.strip()]
        elif isinstance(raw_dirs, (list, tuple, set)):
            parts = [str(p).strip() for p in raw_dirs if str(p).strip()]
        else:
            parts = []

        resolved: List[Path] = []
        for item in parts:
            try:
                resolved.append(Path(item).expanduser().resolve())
            except OSError:
                continue
        return resolved

    def save_bytes(
        self,
        data: bytes,
        filename: str,
        mime_type: Optional[str] = None,
        ttl_hours: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Persist raw bytes into `media_dir` and record token metadata."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("Media data must be bytes")
        raw = bytes(data)

        max_bytes = self._effective_max_bytes()
        if len(raw) > max_bytes:
            raise ValueError(
                f"Media file size ({len(raw)} bytes) exceeds max limit ({max_bytes} bytes)"
            )

        safe_filename = _sanitize_filename(filename, fallback="attachment.bin")
        resolved_mime = _guess_mime_type(safe_filename, data=raw, explicit=mime_type)
        ext = _resolve_safe_extension(safe_filename, resolved_mime)

        token = secrets.token_urlsafe(24)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        target_path = (self.media_dir / f"{token}{ext}").resolve()
        if not _is_within_dir(target_path, self.media_dir):
            raise PermissionError("Resolved media target path escapes media_dir")

        target_path.write_bytes(raw)

        now_dt = datetime.now(timezone.utc)
        created_at = now_dt.isoformat()
        expires_at = (
            now_dt + timedelta(hours=self._effective_ttl_hours(ttl_hours))
        ).isoformat()

        record: Dict[str, Any] = {
            "token": token,
            "filename": safe_filename,
            "mime_type": resolved_mime,
            "file_path": str(target_path),
            "size_bytes": len(raw),
            "expires_at": expires_at,
            "created_at": created_at,
        }
        if self.storage is not None:
            self.storage.save_media_blob(
                token=token,
                filename=safe_filename,
                mime_type=resolved_mime,
                file_path=str(target_path),
                expires_at=expires_at,
                created_at=created_at,
            )
        else:
            self._memory_index[token] = dict(record)
        return record

    def save_base64(
        self,
        b64_str: str,
        filename: str = "attachment.png",
        mime_type: Optional[str] = None,
        ttl_hours: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Decode base64 string (stripping optional data-URI prefix) and store in media warehouse."""
        max_bytes = self._effective_max_bytes()
        if isinstance(b64_str, str) and len(b64_str) > int(max_bytes * 1.5) + 256:
            _, body_part = (
                b64_str.split(",", 1)
                if b64_str.lstrip().lower().startswith("data:") and "," in b64_str
                else ("", b64_str)
            )
            compact_len = len(re.sub(r"\s+", "", body_part))
            estimated_bytes = (compact_len * 3) // 4
            if estimated_bytes > max_bytes:
                raise ValueError(
                    f"Base64 media payload (~{estimated_bytes} bytes) exceeds max limit ({max_bytes} bytes)"
                )

        raw_bytes, detected_mime = _decode_base64_str(b64_str)
        effective_mime = mime_type or detected_mime
        return self.save_bytes(
            raw_bytes,
            filename=filename,
            mime_type=effective_mime,
            ttl_hours=ttl_hours,
        )

    def save_local_file(
        self,
        local_path: Union[str, Path],
        *,
        trusted_local: bool = False,
        allowed_dirs: Optional[List[Union[str, Path]]] = None,
        filename: Optional[str] = None,
        mime_type: Optional[str] = None,
        ttl_hours: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Ingest a local file into the media warehouse.

        Security rule: Only allowed when `trusted_local=True` (local SDK/CLI) OR when the
        resolved file path resides strictly inside one of `allowed_dirs` (or SQLite setting
        `media_allowed_dirs`). All other paths raise `PermissionError`.
        """
        if not local_path or not str(local_path).strip():
            raise ValueError("local_path must not be empty")

        raw_str = str(local_path).strip()
        if "\x00" in raw_str:
            raise PermissionError("Invalid NUL byte in local_path")

        src_path = Path(raw_str).expanduser().resolve()

        if not trusted_local:
            permitted_dirs = self._get_allowed_dirs(allowed_dirs)
            if not permitted_dirs or not any(
                _is_within_dir(src_path, allowed_dir) for allowed_dir in permitted_dirs
            ):
                raise PermissionError(
                    f"Access denied for local_path '{local_path}': not in media_allowed_dirs"
                )

        if not src_path.exists() or not src_path.is_file():
            raise FileNotFoundError(f"Local media file not found: {src_path}")

        max_bytes = self._effective_max_bytes()
        file_size = src_path.stat().st_size
        if file_size > max_bytes:
            raise ValueError(
                f"Local media file size ({file_size} bytes) exceeds max limit ({max_bytes} bytes)"
            )

        data = src_path.read_bytes()
        effective_name = filename or src_path.name
        return self.save_bytes(
            data,
            filename=effective_name,
            mime_type=mime_type,
            ttl_hours=ttl_hours,
        )

    def materialize_attachments(
        self,
        msg: PushMessage,
        *,
        trusted_local: bool = False,
        base_url: str = "",
    ) -> PushMessage:
        """
        Persist inline `base64_data` or authorized `local_path` attachments into the media
        warehouse and return a copy of `msg` with populated `token`, `preview_url`, and
        normalized raw `base64_data` (without data-URI prefix) for direct channel upload.
        """
        if not msg.attachments:
            return msg

        clean_base = str(base_url or "").strip().rstrip("/")
        if (
            not clean_base.lower().startswith(("http://", "https://"))
            or is_loopback_url(clean_base)
        ):
            clean_base = ""
        updated_attachments: List[MediaAttachment] = []

        for att in msg.attachments:
            att_copy = att.model_copy(deep=True)

            if att.base64_data:
                raw_bytes, detected_mime = _decode_base64_str(att.base64_data)
                explicit_mime = (
                    detected_mime
                    if detected_mime and (not att.mime_type or att.mime_type == "image/png")
                    else (att.mime_type or detected_mime)
                )
                meta = self.save_bytes(
                    raw_bytes,
                    filename=att.filename or "attachment.png",
                    mime_type=explicit_mime,
                )
                token = meta["token"]
                att_copy.token = token
                att_copy.filename = meta["filename"]
                att_copy.mime_type = meta["mime_type"]
                att_copy.preview_url = (
                    f"{clean_base}/media/{token}" if clean_base else f"/media/{token}"
                )
                att_copy.base64_data = base64.b64encode(raw_bytes).decode("ascii")

            elif att.local_path:
                src_name = Path(str(att.local_path).replace("\\", "/")).name
                effective_filename = (
                    src_name
                    if src_name and (not att.filename or att.filename == "attachment.png")
                    else (att.filename or src_name or "attachment.bin")
                )
                guessed_from_src, _ = mimetypes.guess_type(effective_filename)
                effective_mime: Optional[str] = att.mime_type
                if (not effective_mime or effective_mime == "image/png") and guessed_from_src:
                    effective_mime = guessed_from_src

                # Raises PermissionError immediately if remote and outside media_allowed_dirs
                meta = self.save_local_file(
                    att.local_path,
                    trusted_local=trusted_local,
                    filename=effective_filename,
                    mime_type=effective_mime,
                )
                token = meta["token"]
                stored_bytes = Path(meta["file_path"]).read_bytes()
                att_copy.token = token
                att_copy.filename = meta["filename"]
                att_copy.mime_type = meta["mime_type"]
                att_copy.preview_url = (
                    f"{clean_base}/media/{token}" if clean_base else f"/media/{token}"
                )
                att_copy.base64_data = base64.b64encode(stored_bytes).decode("ascii")

            elif att.token:
                if not att_copy.preview_url or is_loopback_url(att_copy.preview_url):
                    att_copy.preview_url = (
                        f"{clean_base}/media/{att.token}"
                        if clean_base
                        else f"/media/{att.token}"
                    )
                if not att_copy.base64_data:
                    existing = self.get_media_file(att.token)
                    if existing is not None:
                        file_path, fname, mtype = existing
                        raw_bytes = file_path.read_bytes()
                        att_copy.filename = att_copy.filename or fname
                        att_copy.mime_type = att_copy.mime_type or mtype
                        att_copy.base64_data = base64.b64encode(raw_bytes).decode("ascii")

            elif (
                att.url
                and not att_copy.preview_url
                and is_safe_url(att.url)
                and is_valid_external_http_url(att.url)
            ):
                att_copy.preview_url = att.url.strip()

            updated_attachments.append(att_copy)

        return msg.model_copy(update={"attachments": updated_attachments})

    async def relay_public_urls_if_needed(
        self,
        msg: PushMessage,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> PushMessage:
        """
        When `media_cloud_relay_enabled` is enabled in storage, upload attachments that
        do not yet have an external non-loopback `http(s)://` URL to the configured
        temporary cloud relay (`ntfy_temp` or `custom_http`) and store the public URL
        on `att.preview_url`. Errors are logged and never block text push delivery.
        """
        if not msg.attachments or self.storage is None:
            return msg

        if not _as_bool(
            self.storage.get_setting("media_cloud_relay_enabled", False),
            default=False,
        ):
            return msg

        provider = (
            str(
                self.storage.get_setting("media_cloud_relay_provider", "ntfy_temp")
                or "ntfy_temp"
            )
            .strip()
            .lower()
        )
        relay_server = (
            str(
                self.storage.get_setting(
                    "media_cloud_relay_server", "https://ntfy.sh"
                )
                or "https://ntfy.sh"
            )
            .strip()
            .rstrip("/")
        )
        custom_url = str(
            self.storage.get_setting("media_cloud_relay_custom_url", "") or ""
        ).strip()
        custom_token = str(
            self.storage.get_setting("media_cloud_relay_token", "") or ""
        ).strip()
        json_path = str(
            self.storage.get_setting("media_cloud_relay_json_path", "data.url")
            or "data.url"
        ).strip()

        needs_relay = any(
            not (
                is_valid_external_http_url(att.preview_url)
                or is_valid_external_http_url(att.url)
            )
            for att in msg.attachments
        )
        if not needs_relay:
            return msg

        @asynccontextmanager
        async def _borrow_client() -> AsyncIterator[httpx.AsyncClient]:
            if http_client is not None:
                yield http_client
                return
            from omnipush.channels.base import get_shared_ssl_context

            async with httpx.AsyncClient(
                timeout=20.0,
                verify=get_shared_ssl_context(),
            ) as local_client:
                yield local_client

        updated_attachments: List[MediaAttachment] = []
        changed = False

        async with _borrow_client() as client:
            for att in msg.attachments:
                att_copy = att.model_copy(deep=True)
                if is_valid_external_http_url(
                    att_copy.preview_url
                ) or is_valid_external_http_url(att_copy.url):
                    updated_attachments.append(att_copy)
                    continue

                resolved = resolve_attachment_bytes(att_copy, self)
                if resolved is None:
                    updated_attachments.append(att_copy)
                    continue

                raw_bytes, fname, mtype = resolved
                safe_ascii_name = _make_ascii_safe_filename(fname)

                try:
                    relayed_url: Optional[str] = None
                    if provider == "custom_http":
                        if custom_url:
                            headers: Dict[str, str] = {}
                            if custom_token:
                                headers["Authorization"] = f"Bearer {custom_token}"
                            resp = await client.post(
                                custom_url,
                                files={"file": (fname, raw_bytes, mtype)},
                                headers=headers,
                            )
                            if 200 <= resp.status_code < 300:
                                body = resp.json()
                                extracted = _extract_dot_path(body, json_path)
                                if isinstance(
                                    extracted, str
                                ) and is_valid_external_http_url(extracted):
                                    relayed_url = extracted.strip()
                            else:
                                logger.warning(
                                    f"Media cloud relay (custom_http) returned HTTP {resp.status_code}"
                                )
                    else:
                        if relay_server and relay_server.lower().startswith(
                            ("http://", "https://")
                        ):
                            upload_url = (
                                f"{relay_server}/op_media_{secrets.token_hex(12)}"
                            )
                            resp = await client.put(
                                upload_url,
                                content=raw_bytes,
                                headers={"Filename": safe_ascii_name},
                            )
                            if 200 <= resp.status_code < 300:
                                body = resp.json()
                                extracted = (
                                    body.get("attachment", {}).get("url")
                                    if isinstance(body, dict)
                                    and isinstance(body.get("attachment"), dict)
                                    else None
                                )
                                if isinstance(
                                    extracted, str
                                ) and is_valid_external_http_url(extracted):
                                    relayed_url = extracted.strip()
                            else:
                                logger.warning(
                                    f"Media cloud relay (ntfy_temp) returned HTTP {resp.status_code}"
                                )

                    if relayed_url:
                        att_copy.preview_url = relayed_url
                        changed = True
                except Exception as exc:
                    logger.warning(
                        f"Media cloud relay upload failed for '{fname}' ({provider}): {exc}"
                    )

                updated_attachments.append(att_copy)

        if not changed:
            return msg
        return msg.model_copy(update={"attachments": updated_attachments})

    def get_media_file(self, token: str) -> Optional[Tuple[Path, str, str]]:
        """
        Validate token, verify non-expiration and directory containment, and return
        `(resolved_path, filename, mime_type)` or `None`.
        """
        if not token or not isinstance(token, str):
            return None
        cleaned = token.strip()
        if (
            "/" in cleaned
            or "\\" in cleaned
            or ".." in cleaned
            or "\x00" in cleaned
            or not _SAFE_TOKEN_RE.match(cleaned)
        ):
            return None

        if self.storage is not None:
            record = self.storage.get_media_blob(cleaned)
        else:
            record = self._memory_index.get(cleaned)

        if not record:
            return None

        expires_dt = _parse_iso_utc(str(record.get("expires_at") or ""))
        if expires_dt is not None and expires_dt <= datetime.now(timezone.utc):
            return None

        file_path_str = str(record.get("file_path") or "").strip()
        if not file_path_str:
            return None

        try:
            file_path = Path(file_path_str).resolve()
        except OSError:
            return None

        if not _is_within_dir(file_path, self.media_dir):
            return None
        if not file_path.is_file():
            return None

        return (
            file_path,
            str(record.get("filename") or file_path.name),
            str(record.get("mime_type") or "application/octet-stream"),
        )

    def cleanup_expired(self) -> int:
        """Delete expired media records and unlink their underlying files safely."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        removed = 0

        if self.storage is not None:
            expired_rows = self.storage.list_expired_media_blobs(now_iso=now_iso)
            for row in expired_rows:
                token = str(row.get("token") or "")
                file_path_str = str(row.get("file_path") or "")
                if file_path_str:
                    try:
                        p = Path(file_path_str).resolve()
                        if _is_within_dir(p, self.media_dir) and p.is_file():
                            p.unlink(missing_ok=True)
                    except OSError:
                        pass
                if token and self.storage.delete_media_blob(token):
                    removed += 1
        else:
            expired_tokens: List[str] = []
            for token, row in list(self._memory_index.items()):
                expires_dt = _parse_iso_utc(str(row.get("expires_at") or ""))
                if expires_dt is not None and expires_dt <= now_dt:
                    expired_tokens.append(token)
            for token in expired_tokens:
                row = self._memory_index.pop(token, None)
                if not row:
                    continue
                file_path_str = str(row.get("file_path") or "")
                if file_path_str:
                    try:
                        p = Path(file_path_str).resolve()
                        if _is_within_dir(p, self.media_dir) and p.is_file():
                            p.unlink(missing_ok=True)
                    except OSError:
                        pass
                removed += 1

        return removed


def resolve_attachment_bytes(
    att: MediaAttachment,
    media_manager: Optional[MediaManager] = None,
) -> Optional[Tuple[bytes, str, str]]:
    """
    Resolve raw binary content for a `MediaAttachment` from inline `base64_data`
    (stripping optional data-URI prefix) or from `media_manager` using `att.token`.

    Returns `(raw_bytes, filename, mime_type)` or `None` if unavailable.
    """
    if att.base64_data:
        try:
            raw_bytes, detected_mime = _decode_base64_str(att.base64_data)
        except ValueError:
            return None
        filename = _sanitize_filename(att.filename, fallback="attachment.bin")
        mime_type = (
            detected_mime
            if detected_mime and (not att.mime_type or att.mime_type == "image/png")
            else _guess_mime_type(filename, data=raw_bytes, explicit=att.mime_type or detected_mime)
        )
        return raw_bytes, filename, mime_type

    if att.token and media_manager is not None:
        located = media_manager.get_media_file(att.token)
        if located is not None:
            file_path, fname, mtype = located
            try:
                raw_bytes = file_path.read_bytes()
            except OSError:
                return None
            return (
                raw_bytes,
                fname or _sanitize_filename(att.filename, fallback="attachment.bin"),
                mtype or att.mime_type or "application/octet-stream",
            )

    return None


__all__ = [
    "MediaManager",
    "resolve_attachment_bytes",
]
