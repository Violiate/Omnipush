from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, Union

import httpx
import websockets

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.bridges.feishu_ws")

from omnipush.bridges.base import BaseInteractiveBridge, build_ws_connect_kwargs
from omnipush.engine import OmniPushEngine
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.bridges.chatops import ChatOpsRouter
    from omnipush.server.approvals import ApprovalManager

FEISHU_WS_SETTING_KEY = "feishu_ws_bridge"
DEFAULT_FEISHU_API_BASE = "https://open.feishu.cn"

_FEISHU_MENTION_RE = re.compile(r"@_user_\d+\s*")


# ---------------------------------------------------------------------------
# Pure-Python Zero-Dependency `pbbp2` Protobuf Wire Codec
# ---------------------------------------------------------------------------
# Exact pbbp2.Frame schema:
#   1: uint64 SeqID
#   2: uint64 LogID
#   3: int32  service
#   4: int32  method        (0 = control frame, 1 = data frame)
#   5: repeated Header headers   (message Header { 1: string key; 2: string value; })
#   6: string payloadEncoding
#   7: string payloadType
#   8: bytes  payload
#   9: string LogIDNew


def _encode_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _decode_varint(buf: bytes, pos: int) -> Tuple[int, int]:
    result = 0
    shift = 0
    length = len(buf)
    while pos < length:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift >= 70:
            raise ValueError("Malformed protobuf varint (exceeds 64 bits).")
    raise ValueError("Truncated protobuf varint.")


def _encode_tag(field_number: int, wire_type: int) -> bytes:
    return _encode_varint((field_number << 3) | wire_type)


def _encode_bytes_field(field_number: int, data: bytes) -> bytes:
    if not data:
        return b""
    return _encode_tag(field_number, 2) + _encode_varint(len(data)) + data


def _encode_string_field(field_number: int, text: str) -> bytes:
    if not text:
        return b""
    raw = text.encode("utf-8")
    return _encode_tag(field_number, 2) + _encode_varint(len(raw)) + raw


def _encode_header_entry(key: str, value: str) -> bytes:
    inner = _encode_string_field(1, key) + _encode_string_field(2, value)
    return _encode_tag(5, 2) + _encode_varint(len(inner)) + inner


def _decode_header_entry(data: bytes) -> Tuple[str, str]:
    pos = 0
    length = len(data)
    key = ""
    val = ""
    while pos < length:
        tag, pos = _decode_varint(data, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 2:
            sub_len, pos = _decode_varint(data, pos)
            chunk = data[pos : pos + sub_len]
            pos += sub_len
            if field_num == 1:
                key = chunk.decode("utf-8", errors="replace")
            elif field_num == 2:
                val = chunk.decode("utf-8", errors="replace")
        elif wire_type == 0:
            _, pos = _decode_varint(data, pos)
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type in Header: {wire_type}")
    return key, val


def _to_signed_int32(val: int) -> int:
    val &= 0xFFFFFFFF
    return val - 0x100000000 if val >= 0x80000000 else val


@dataclass
class Pbbp2Frame:
    """Feishu WebSocket binary `pbbp2.Frame` message."""

    seq_id: int = 0
    log_id: int = 0
    service: int = 0
    method: int = 0
    headers: Dict[str, str] = field(default_factory=dict)
    payload_encoding: str = ""
    payload_type: str = ""
    payload: bytes = b""
    log_id_new: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.headers, list):
            normalized: Dict[str, str] = {}
            for item in self.headers:
                if isinstance(item, (tuple, list)) and len(item) == 2:
                    normalized[str(item[0])] = str(item[1])
                elif isinstance(item, dict) and "key" in item:
                    normalized[str(item["key"])] = str(item.get("value", ""))
            self.headers = normalized
        elif self.headers is None:
            self.headers = {}


def encode_pbbp2_frame(frame: Pbbp2Frame) -> bytes:
    """Serialize a `Pbbp2Frame` into standard Protobuf Wire binary bytes."""
    parts: List[bytes] = []
    if frame.seq_id:
        parts.append(_encode_tag(1, 0) + _encode_varint(int(frame.seq_id)))
    if frame.log_id:
        parts.append(_encode_tag(2, 0) + _encode_varint(int(frame.log_id)))
    if frame.service:
        parts.append(_encode_tag(3, 0) + _encode_varint(int(frame.service)))
    if frame.method:
        parts.append(_encode_tag(4, 0) + _encode_varint(int(frame.method)))

    if isinstance(frame.headers, dict):
        for hk, hv in frame.headers.items():
            parts.append(_encode_header_entry(str(hk), str(hv)))
    elif isinstance(frame.headers, list):
        for entry in frame.headers:
            if isinstance(entry, (tuple, list)) and len(entry) == 2:
                parts.append(_encode_header_entry(str(entry[0]), str(entry[1])))

    if frame.payload_encoding:
        parts.append(_encode_string_field(6, frame.payload_encoding))
    if frame.payload_type:
        parts.append(_encode_string_field(7, frame.payload_type))
    if frame.payload:
        parts.append(_encode_bytes_field(8, bytes(frame.payload)))
    if frame.log_id_new:
        parts.append(_encode_string_field(9, frame.log_id_new))

    return b"".join(parts)


def decode_pbbp2_frame(data: bytes) -> Pbbp2Frame:
    """Deserialize Protobuf Wire binary bytes into a `Pbbp2Frame`."""
    buf = bytes(data)
    pos = 0
    length = len(buf)
    frame = Pbbp2Frame()

    while pos < length:
        tag, pos = _decode_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07

        if wire_type == 0:
            val, pos = _decode_varint(buf, pos)
            if field_num == 1:
                frame.seq_id = val
            elif field_num == 2:
                frame.log_id = val
            elif field_num == 3:
                frame.service = _to_signed_int32(val)
            elif field_num == 4:
                frame.method = _to_signed_int32(val)
        elif wire_type == 2:
            sub_len, pos = _decode_varint(buf, pos)
            if pos + sub_len > length:
                raise ValueError("Truncated length-delimited field in Pbbp2Frame.")
            chunk = buf[pos : pos + sub_len]
            pos += sub_len
            if field_num == 5:
                hk, hv = _decode_header_entry(chunk)
                frame.headers[hk] = hv
            elif field_num == 6:
                frame.payload_encoding = chunk.decode("utf-8", errors="replace")
            elif field_num == 7:
                frame.payload_type = chunk.decode("utf-8", errors="replace")
            elif field_num == 8:
                frame.payload = chunk
            elif field_num == 9:
                frame.log_id_new = chunk.decode("utf-8", errors="replace")
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type in Pbbp2Frame: {wire_type}")

    return frame


# ---------------------------------------------------------------------------
# Feishu WebSocket Long-Connection Bridge
# ---------------------------------------------------------------------------


class FeishuWSBridge(BaseInteractiveBridge):
    """
    Feishu (Lark) NAT-free binary WebSocket long-connection bridge using built-in
    zero-dependency `pbbp2` Protobuf Wire codec.

    1. `POST {api_base}/callback/ws/endpoint` -> retrieves WSS `URL` & `ClientConfig.PingInterval`.
    2. Maintains binary WS connection with periodic `method=0` (`type=ping`) heartbeats.
    3. On every incoming data frame (`method == 1`), IMMEDIATELY sends an Ack frame
       (`payload=b'{"code":200}'`) so Feishu never times out or re-delivers (>3s SLA),
       then dispatches `im.message.receive_v1` / `card.action.trigger` strictly gated by
       `allowed_user_ids` and replies via Feishu OpenAPI (`tenant_access_token`).
    """

    bridge_name = "feishu_ws"
    setting_key = FEISHU_WS_SETTING_KEY
    secret_fields = ("app_secret",)
    default_config = {
        "enabled": False,
        "api_base": DEFAULT_FEISHU_API_BASE,
        "app_id": "",
        "app_secret": "",
        "allowed_user_ids": [],
    }

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: OmniPushEngine,
        approval_manager: ApprovalManager,
        chatops_router: Optional[ChatOpsRouter] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        ws_connect: Optional[Callable[..., Any]] = None,
    ) -> None:
        super().__init__(
            storage=storage,
            engine=engine,
            approval_manager=approval_manager,
            chatops_router=chatops_router,
            http_client=http_client,
        )
        self._ws_connect = ws_connect or websockets.connect
        self._tenant_token: str = ""
        self._tenant_token_expire_at: float = 0.0

    def _normalize_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        cfg["api_base"] = (
            str(cfg.get("api_base") or DEFAULT_FEISHU_API_BASE).strip().rstrip("/")
            or DEFAULT_FEISHU_API_BASE
        )
        cfg["app_id"] = str(cfg.get("app_id") or "").strip()
        return cfg

    def _has_required_credentials(self, cfg: Dict[str, Any]) -> bool:
        return bool(str(cfg.get("app_id") or "").strip()) and bool(
            str(cfg.get("app_secret") or "").strip()
        )

    async def fetch_ws_endpoint(
        self, client: Optional[httpx.AsyncClient] = None
    ) -> Dict[str, Any]:
        """Step 1: Obtain dynamic Feishu binary WebSocket endpoint URL and ping interval."""
        cfg = self.get_config(mask_secret=False)
        url = f"{cfg['api_base']}/callback/ws/endpoint"
        async with self._borrow_client(explicit_client=client, timeout=15.0) as http:
            resp = await http.post(
                url,
                headers={"locale": "zh"},
                json={"AppID": cfg["app_id"], "AppSecret": cfg["app_secret"]},
            )
            if resp.status_code != 200:
                raise RuntimeError(
                    f"Feishu ws/endpoint HTTP {resp.status_code}: {resp.text[:200]}"
                )
            body = resp.json() if resp.content else {}
            data = body.get("data") if isinstance(body.get("data"), dict) else body
            ws_url = str(data.get("URL") or data.get("url") or "").strip()
            if not ws_url:
                raise RuntimeError(f"Feishu ws/endpoint missing URL: {body}")

            client_cfg = data.get("ClientConfig") or {}
            try:
                ping_interval = int(client_cfg.get("PingInterval") or 120)
            except (TypeError, ValueError):
                ping_interval = 120
            ping_interval = max(10, min(600, ping_interval))

            parsed = urllib.parse.urlparse(ws_url)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                service_id = int((qs.get("service_id") or ["0"])[0])
            except ValueError:
                service_id = 0

            return {
                "url": ws_url,
                "ping_interval": ping_interval,
                "service_id": service_id,
            }

    async def _get_tenant_access_token(
        self, client: Optional[httpx.AsyncClient] = None
    ) -> Optional[str]:
        now = time.monotonic()
        if self._tenant_token and now < self._tenant_token_expire_at:
            return self._tenant_token

        cfg = self.get_config(mask_secret=False)
        if not self._has_required_credentials(cfg):
            return None

        url = f"{cfg['api_base']}/open-apis/auth/v3/tenant_access_token/internal"
        async with self._borrow_client(explicit_client=client, timeout=12.0) as http:
            resp = await http.post(
                url,
                json={"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]},
            )
            if resp.status_code != 200:
                return None
            data = resp.json() if resp.content else {}
            token = str(data.get("tenant_access_token") or "").strip()
            if not token:
                return None
            expire = int(data.get("expire") or 7200)
            self._tenant_token = token
            self._tenant_token_expire_at = now + max(60, expire - 120)
            return token

    async def send_feishu_text(
        self,
        receive_id: str,
        text: str,
        receive_id_type: str = "open_id",
        client: Optional[httpx.AsyncClient] = None,
    ) -> bool:
        """Send a plain-text reply via Feishu OpenAPI `/open-apis/im/v1/messages`."""
        rid = str(receive_id or "").strip()
        if not rid:
            return False
        token = await self._get_tenant_access_token(client=client)
        if not token:
            return False

        cfg = self.get_config(mask_secret=False)
        url = f"{cfg['api_base']}/open-apis/im/v1/messages"
        payload = {
            "receive_id": rid,
            "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False),
        }
        try:
            async with self._borrow_client(explicit_client=client, timeout=12.0) as http:
                resp = await http.post(
                    url,
                    params={"receive_id_type": receive_id_type},
                    headers={"Authorization": f"Bearer {token}"},
                    json=payload,
                )
                return 200 <= resp.status_code < 300
        except Exception as exc:
            self.last_error = f"Feishu send message failed: {exc}"
            logger.warning(self.last_error)
            return False

    async def handle_binary_frame(
        self,
        raw_bytes: bytes,
        ws: Any,
        client: Optional[httpx.AsyncClient] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Decode an incoming binary `pbbp2` frame:
        - Control frame (`method == 0`): ignored/logged (e.g. `pong`).
        - Data frame (`method == 1`): IMMEDIATELY sends encoded `{"code":200}` Ack frame,
          then processes `im.message.receive_v1` or `card.action.trigger`.
        """
        frame = decode_pbbp2_frame(raw_bytes)
        if frame.method == 0:
            return {"kind": "control", "type": frame.headers.get("type", ""), "frame": frame}

        if frame.method != 1:
            return {"kind": "unknown", "method": frame.method}

        # Step 1: Send binary Ack IMMEDIATELY (< 3s Feishu SLA)
        ack_frame = Pbbp2Frame(
            seq_id=frame.seq_id,
            log_id=frame.log_id,
            service=frame.service,
            method=1,
            headers=dict(frame.headers),
            payload_encoding=frame.payload_encoding,
            payload_type=frame.payload_type,
            payload=b'{"code":200}',
            log_id_new=frame.log_id_new,
        )
        await ws.send(encode_pbbp2_frame(ack_frame))

        if not frame.payload:
            return {"kind": "data", "acked": True}

        try:
            event_data = json.loads(frame.payload.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return {"kind": "data", "acked": True, "error": "invalid_json"}

        if not isinstance(event_data, dict):
            return {"kind": "data", "acked": True}

        header = event_data.get("header") or {}
        event_type = str(
            header.get("event_type")
            or event_data.get("type")
            or frame.headers.get("type")
            or ""
        ).strip()

        # Case A: Text message `im.message.receive_v1`
        if event_type == "im.message.receive_v1":
            ev = event_data.get("event") or {}
            sender_obj = ev.get("sender") if isinstance(ev.get("sender"), dict) else {}
            sender_ids = sender_obj.get("sender_id") or {}
            open_id = str(sender_ids.get("open_id") or "").strip()
            user_id = str(sender_ids.get("user_id") or "").strip()
            union_id = str(sender_ids.get("union_id") or "").strip()

            msg_obj = ev.get("message") or {}
            chat_id = str(msg_obj.get("chat_id") or "").strip()

            raw_content = msg_obj.get("content") or ""
            text = ""
            if isinstance(raw_content, str):
                try:
                    c_obj = json.loads(raw_content)
                    if isinstance(c_obj, dict):
                        text = str(c_obj.get("text") or "")
                    else:
                        text = raw_content
                except json.JSONDecodeError:
                    text = raw_content
            elif isinstance(raw_content, dict):
                text = str(raw_content.get("text") or "")

            text = _FEISHU_MENTION_RE.sub("", text).strip()

            extra_ids = [x for x in (user_id, union_id, chat_id) if x]
            if not self.is_sender_authorized(open_id, extra_ids=extra_ids):
                sender_name = str(
                    sender_obj.get("sender_name")
                    or sender_obj.get("name")
                    or ""
                ).strip()
                self.record_unverified_sender(
                    sender_id=open_id or user_id or union_id,
                    sender_name=sender_name,
                    sample_text=text,
                )
                logger.debug(
                    f"FeishuWSBridge blocked unauthorized sender open_id={open_id!r}"
                )
                return {"kind": "im.message.receive_v1", "acked": True, "authorized": False}
            reply: Optional[str] = None
            if text and self.chatops_router is not None:
                reply = await self.chatops_router.handle_text(
                    text,
                    sender_id=open_id or user_id,
                    source="feishu_ws",
                )

            replied = False
            if reply:
                if chat_id:
                    replied = await self.send_feishu_text(
                        chat_id, reply, receive_id_type="chat_id", client=client
                    )
                elif open_id:
                    replied = await self.send_feishu_text(
                        open_id, reply, receive_id_type="open_id", client=client
                    )
            return {
                "kind": "im.message.receive_v1",
                "acked": True,
                "authorized": True,
                "reply": reply,
                "replied": replied,
            }

        # Case B: Interactive Card button click `card.action.trigger`
        if event_type == "card.action.trigger" or "action" in (event_data.get("event") or event_data):
            ev = event_data.get("event") if isinstance(event_data.get("event"), dict) else event_data
            operator = ev.get("operator") or {}
            open_id = str(operator.get("open_id") or "").strip()
            user_id = str(operator.get("user_id") or "").strip()
            if not self.is_sender_authorized(open_id, extra_ids=[user_id] if user_id else None):
                sender_name = str(operator.get("name") or "").strip()
                self.record_unverified_sender(
                    sender_id=open_id or user_id,
                    sender_name=sender_name,
                    sample_text="[卡片点击]",
                )
                return {"kind": "card.action.trigger", "acked": True, "authorized": False}

            action = ev.get("action") or {}
            val = action.get("value") or {}
            if isinstance(val, str):
                try:
                    val = json.loads(val)
                except json.JSONDecodeError:
                    val = {}
            if not isinstance(val, dict):
                val = {}

            apr_id = str(val.get("approval_id") or "").strip()
            decision = str(val.get("decision") or "").strip()
            comment = val.get("comment")
            input_values = val.get("input_values") or action.get("form_value")

            decided_ok = False
            if apr_id and decision:
                try:
                    await self.approval_manager.decide(
                        apr_id,
                        decision=decision,
                        comment=comment or "通过飞书交互卡片批复",
                        input_values=input_values if isinstance(input_values, dict) else None,
                    )
                    decided_ok = True
                    if open_id:
                        await self.send_feishu_text(
                            open_id,
                            f"✅ 飞书卡片批复已生效：`{apr_id}` → {decision}",
                            receive_id_type="open_id",
                            client=client,
                        )
                except (RuntimeError, ValueError) as exc:
                    if open_id:
                        await self.send_feishu_text(
                            open_id,
                            f"⚠️ 审批处理提示：{exc}",
                            receive_id_type="open_id",
                            client=client,
                        )
            return {
                "kind": "card.action.trigger",
                "acked": True,
                "authorized": True,
                "decided": decided_ok,
            }

        return {"kind": "data", "event_type": event_type, "acked": True}

    async def _heartbeat_loop(
        self, ws: Any, service_id: int, ping_interval: float
    ) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=max(5.0, ping_interval)
                )
                break
            except asyncio.TimeoutError:
                pass
            ping_frame = Pbbp2Frame(
                seq_id=0,
                log_id=0,
                service=service_id,
                method=0,
                headers={"type": "ping"},
            )
            await ws.send(encode_pbbp2_frame(ping_frame))

    async def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            cfg = self.get_config(mask_secret=False)
            if not cfg.get("enabled") or not self._has_required_credentials(cfg):
                break

            hb_task: Optional[asyncio.Task[None]] = None
            try:
                ep = await self.fetch_ws_endpoint()
                ws_url = ep["url"]
                ping_interval = float(ep["ping_interval"])
                service_id = int(ep["service_id"])

                connect_kwargs = build_ws_connect_kwargs(self._ws_connect, ws_url)
                async with self._ws_connect(ws_url, **connect_kwargs) as ws:
                    self._connected = True
                    self.last_error = None
                    backoff = 1.0
                    hb_task = asyncio.create_task(
                        self._heartbeat_loop(ws, service_id, ping_interval)
                    )
                    async for raw_msg in ws:
                        if self._stop_event.is_set():
                            break
                        if isinstance(raw_msg, (bytes, bytearray)):
                            await self.handle_binary_frame(bytes(raw_msg), ws)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connected = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning(f"FeishuWSBridge error: {self.last_error}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(30.0, backoff * 2.0)
            finally:
                self._connected = False
                if hb_task is not None:
                    hb_task.cancel()
                    await asyncio.gather(hb_task, return_exceptions=True)


__all__ = [
    "FEISHU_WS_SETTING_KEY",
    "DEFAULT_FEISHU_API_BASE",
    "Pbbp2Frame",
    "encode_pbbp2_frame",
    "decode_pbbp2_frame",
    "FeishuWSBridge",
]
