from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import re
import secrets
import time
import urllib.parse
import uuid
from typing import Any, ClassVar, Dict, List, Optional, Tuple

import httpx

from omnipush.channels.base import BaseChannel, register_channel
from omnipush.formatter import (
    append_media_fallback_links,
    build_feishu_card,
    is_safe_url,
    markdown_to_html,
    markdown_to_plain_text,
    render_markdown_fragment,
)
from omnipush.media import resolve_attachment_bytes
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelSpec,
    ConfigFieldSpec,
    MediaAttachment,
    MessageFormat,
    PushMessage,
)
from omnipush.net_utils import is_loopback_url

_INLINE_HTML_IMAGE_MAX_BYTES = 120 * 1024


def _has_external_http_url(att: MediaAttachment) -> bool:
    """Return True if attachment already carries a valid external non-loopback http(s) URL."""
    for candidate in (att.preview_url, att.url):
        cand_str = str(candidate or "").strip()
        if (
            cand_str.lower().startswith(("http://", "https://"))
            and is_safe_url(cand_str)
            and not is_loopback_url(cand_str)
        ):
            return True
    return False


def _partition_inline_html_images(
    attachments: Optional[List[MediaAttachment]],
) -> Tuple[List[Tuple[bytes, str, str]], List[MediaAttachment]]:
    """
    Split attachments into:
      1. Small (<= 120KB) local/base64 images lacking an external non-loopback http(s) URL
         (eligible for inline `data:...;base64,...` HTML embedding).
      2. All remaining attachments to be handled via `append_media_fallback_links`.
    """
    inline_images: List[Tuple[bytes, str, str]] = []
    remaining: List[MediaAttachment] = []
    for att in attachments or []:
        if not _has_external_http_url(att):
            resolved = resolve_attachment_bytes(att)
            if resolved is not None:
                raw_bytes, fname, mtype = resolved
                if (
                    (att.kind == "image" or str(mtype).lower().startswith("image/"))
                    and len(raw_bytes) <= _INLINE_HTML_IMAGE_MAX_BYTES
                ):
                    inline_images.append((raw_bytes, fname, mtype))
                    continue
        remaining.append(att)
    return inline_images, remaining


def _build_inline_data_uri_images_html(
    inline_images: List[Tuple[bytes, str, str]],
) -> str:
    """Render inline Base64 data-URI `<img>` elements for WeChat HTML push viewers."""
    tags: List[str] = []
    for raw_bytes, fname, mtype in inline_images:
        safe_mtype = (
            re.sub(r"[^a-zA-Z0-9/+.-]", "", str(mtype or "image/png")) or "image/png"
        )
        b64_str = base64.b64encode(raw_bytes).decode("ascii")
        safe_alt = html.escape(fname or "image", quote=True)
        tags.append(
            f'<img src="data:{safe_mtype};base64,{b64_str}" '
            f'alt="{safe_alt}" '
            'style="max-width:100%;height:auto;border-radius:8px;margin-top:8px;" />'
        )
    return "\n".join(tags)


@register_channel
class DingTalkChannel(BaseChannel):
    """钉钉群自定义机器人推送渠道（支持加签、Markdown、Text、ActionCard 及 @群成员）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="dingtalk",
        display_name="钉钉机器人 (DingTalk)",
        aliases=["dingding"],
        category="domestic",
        description="阿里钉钉群自定义 Webhook 机器人，支持 HMAC-SHA256 URL 加签与 Markdown 卡片。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(
                key="token",
                label="钉钉机器人 Webhook 网址（或 Token）",
                field_type="password",
                required=True,
                placeholder="直接粘贴 https://oapi.dingtalk.com/robot/send?access_token=... 完整网址即可",
            ),
            ConfigFieldSpec(
                key="secret",
                label="加签密钥（没开加签就留空）",
                field_type="password",
                required=False,
                placeholder="SEC 开头的加签密钥（群机器人未勾选加签可不填）",
            ),
            ConfigFieldSpec(
                key="msg_type",
                label="消息类型",
                field_type="select",
                default="markdown",
                options=[
                    {"label": "Markdown", "value": "markdown"},
                    {"label": "纯文本 (Text)", "value": "text"},
                    {"label": "跳转卡片 (ActionCard)", "value": "actionCard"},
                ],
            ),
            ConfigFieldSpec(
                key="at_mobiles",
                label="@手机号列表",
                field_type="text",
                placeholder="多个手机号用英文逗号分隔",
            ),
            ConfigFieldSpec(
                key="is_at_all",
                label="@所有人",
                field_type="boolean",
                default=False,
            ),
        ],
    )

    @staticmethod
    def build_signed_url(base_url: str, secret: str, timestamp_ms: Optional[int] = None) -> str:
        ts = str(timestamp_ms if timestamp_ms is not None else round(time.time() * 1000))
        string_to_sign = f"{ts}\n{secret}"
        hmac_code = hmac.new(
            secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        sep = "&" if "?" in base_url else "?"
        return f"{base_url}{sep}timestamp={ts}&sign={sign}"

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        raw_token = str(
            config.get("token")
            or config.get("dingding_token")
            or config.get("webhook_url")
            or ""
        ).strip()
        if not raw_token:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing DingTalk token or webhook URL",
            )

        if raw_token.startswith(("http://", "https://")):
            url = raw_token
        else:
            url = f"https://oapi.dingtalk.com/robot/send?access_token={raw_token}"

        secret = str(config.get("secret") or config.get("dingding_secret") or "").strip()
        if secret:
            url = self.build_signed_url(url, secret)

        msg_type = str(config.get("msg_type") or "").strip()
        if not msg_type:
            msg_type = "text" if msg.format == MessageFormat.TEXT else "markdown"

        at_mobiles = self.parse_str_list(config.get("at_mobiles"))
        is_at_all = bool(config.get("is_at_all", False))
        at_block = {"atMobiles": at_mobiles, "isAtAll": is_at_all}

        effective_content = (
            append_media_fallback_links(
                msg.content,
                msg.attachments,
                embed_markdown_image=(msg_type != "text"),
            )
            if msg.attachments
            else msg.content
        )

        if msg_type == "actionCard":
            md_body = f"### {msg.title}\n\n{effective_content}"
            payload: Dict[str, Any] = {
                "msgtype": "actionCard",
                "actionCard": {
                    "title": msg.title,
                    "text": md_body,
                    "singleTitle": "查看详情",
                    "singleURL": msg.url or "https://dingtalk.com",
                },
            }
        elif msg_type == "markdown":
            at_suffix = (
                "\n\n" + " ".join(f"@{m}" for m in at_mobiles) if at_mobiles else ""
            )
            url_suffix = f"\n\n[查看详情]({msg.url})" if is_safe_url(msg.url) else ""
            payload = {
                "msgtype": "markdown",
                "markdown": {
                    "title": msg.title or "系统通知",
                    "text": f"### {msg.title}\n\n{effective_content}{url_suffix}{at_suffix}",
                },
                "at": at_block,
            }
        else:
            plain = markdown_to_plain_text(effective_content)
            full_text = f"【{msg.title}】\n{plain}" if msg.title else plain
            if msg.url:
                full_text = f"{full_text}\n{msg.url}"
            payload = {
                "msgtype": "text",
                "text": {"content": full_text},
                "at": at_block,
            }

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(url, json=payload)
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("errcode") == 0
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"DingTalk API error: {body}",
                raw_response=body,
            )


@register_channel
class FeishuChannel(BaseChannel):
    """飞书 / Lark 自定义机器人渠道（严格遵循飞书秒级 timestamp + body sign 签名规范）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="feishu",
        display_name="飞书机器人 (Feishu / Lark)",
        aliases=["lark"],
        category="domestic",
        description="飞书群自定义机器人，支持交互式彩色卡片、跳转按钮及官方 HMAC-SHA256 签名。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(
                key="token",
                label="飞书机器人 Webhook 网址（或 Token）",
                field_type="password",
                required=True,
                placeholder="直接粘贴 https://open.feishu.cn/open-apis/bot/v2/hook/... 完整网址即可",
            ),
            ConfigFieldSpec(
                key="secret",
                label="签名校验密钥（没开签名就留空）",
                field_type="password",
                required=False,
                placeholder="开启签名校验时才需要填的密钥",
            ),
            ConfigFieldSpec(
                key="msg_type",
                label="消息模式",
                field_type="select",
                default="interactive",
                options=[
                    {"label": "交互式富文本卡片 (Interactive)", "value": "interactive"},
                    {"label": "纯文本 (Text)", "value": "text"},
                ],
            ),
            ConfigFieldSpec(
                key="app_id",
                label="飞书应用 App ID（选填，用于免公网直传卡片大图）",
                field_type="text",
                required=False,
                placeholder="cli_xxx（选填；已配飞书回消息桥时会自动复用）",
            ),
            ConfigFieldSpec(
                key="app_secret",
                label="飞书应用 App Secret（选填）",
                field_type="password",
                required=False,
                placeholder="选填，填写后可直接把原图显示在飞书卡片里",
            ),
        ],
    )

    @staticmethod
    def compute_sign(secret: str, timestamp_sec: Optional[int] = None) -> Tuple[str, str]:
        """
        Official Feishu custom bot signature algorithm:
        string_to_sign = f"{timestamp}\\n{secret}"
        hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        sign = base64.b64encode(hmac_code).decode("utf-8")
        """
        ts = str(timestamp_sec if timestamp_sec is not None else int(time.time()))
        string_to_sign = f"{ts}\n{secret}"
        hmac_code = hmac.new(
            string_to_sign.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()
        sign = base64.b64encode(hmac_code).decode("utf-8")
        return ts, sign

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        raw_token = str(
            config.get("token")
            or config.get("feishu_token")
            or config.get("lark_token")
            or config.get("webhook_url")
            or ""
        ).strip()
        if not raw_token:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Feishu token or webhook URL",
            )

        if raw_token.startswith(("http://", "https://")):
            url = raw_token
        else:
            url = f"https://open.feishu.cn/open-apis/bot/v2/hook/{raw_token}"

        msg_type = str(config.get("msg_type") or "interactive").strip().lower()

        extra = msg.extra if isinstance(msg.extra, dict) else {}
        injected_creds = extra.get("_feishu_app_creds")
        if not isinstance(injected_creds, dict):
            injected_creds = {}

        app_id = str(
            config.get("app_id")
            or config.get("feishu_app_id")
            or injected_creds.get("app_id")
            or ""
        ).strip()
        app_secret = str(
            config.get("app_secret")
            or config.get("feishu_app_secret")
            or injected_creds.get("app_secret")
            or ""
        ).strip()
        if app_secret == "********":
            app_secret = ""
        api_base = str(
            config.get("api_base")
            or config.get("feishu_api_base")
            or injected_creds.get("api_base")
            or "https://open.feishu.cn"
        ).strip().rstrip("/")

        upload_candidates: List[Tuple[int, bytes, str, str]] = []
        if msg_type != "text" and app_id and app_secret and msg.attachments:
            for idx, att in enumerate(msg.attachments):
                resolved = resolve_attachment_bytes(att)
                if resolved is not None:
                    raw_bytes, fname, mtype = resolved
                    if att.kind == "image" or str(mtype).lower().startswith("image/"):
                        upload_candidates.append((idx, raw_bytes, fname, mtype))

        secret = str(
            config.get("secret")
            or config.get("feishu_secret")
            or config.get("lark_secret")
            or ""
        ).strip()

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            uploaded_images: List[Tuple[str, str]] = []
            uploaded_indices: set[int] = set()

            if upload_candidates:
                try:
                    tok_resp = await http.post(
                        f"{api_base}/open-apis/auth/v3/tenant_access_token/internal",
                        json={"app_id": app_id, "app_secret": app_secret},
                    )
                    tok_body = self.safe_json(tok_resp)
                    tenant_token = (
                        str(tok_body.get("tenant_access_token") or "").strip()
                        if (
                            tok_resp.status_code == 200
                            and isinstance(tok_body, dict)
                            and tok_body.get("code", 0) == 0
                        )
                        else ""
                    )
                    if tenant_token:
                        for idx, raw_bytes, fname, mtype in upload_candidates:
                            try:
                                img_resp = await http.post(
                                    f"{api_base}/open-apis/im/v1/images",
                                    headers={"Authorization": f"Bearer {tenant_token}"},
                                    data={"image_type": "message"},
                                    files={"image": (fname, raw_bytes, mtype)},
                                )
                                img_body = self.safe_json(img_resp)
                                if (
                                    img_resp.status_code == 200
                                    and isinstance(img_body, dict)
                                    and img_body.get("code", 0) == 0
                                ):
                                    data_obj = img_body.get("data")
                                    image_key = (
                                        str(data_obj.get("image_key") or "").strip()
                                        if isinstance(data_obj, dict)
                                        else ""
                                    )
                                    if image_key:
                                        uploaded_images.append((image_key, fname))
                                        uploaded_indices.add(idx)
                            except Exception:
                                continue
                except Exception:
                    pass

            fallback_attachments = [
                att
                for idx, att in enumerate(msg.attachments or [])
                if idx not in uploaded_indices
            ]
            effective_content = (
                append_media_fallback_links(msg.content, fallback_attachments)
                if fallback_attachments
                else msg.content
            )

            if msg_type == "text":
                plain = markdown_to_plain_text(effective_content)
                text_body = f"【{msg.title}】\n{plain}" if msg.title else plain
                if msg.url:
                    text_body = f"{text_body}\n{msg.url}"
                payload: Dict[str, Any] = {
                    "msg_type": "text",
                    "content": {"text": text_body},
                }
            else:
                card_msg = (
                    msg.model_copy(update={"content": effective_content})
                    if effective_content != msg.content
                    else msg
                )
                card = build_feishu_card(card_msg)
                if uploaded_images:
                    img_elements = [
                        {
                            "tag": "img",
                            "img_key": img_key,
                            "alt": {"tag": "plain_text", "content": fname},
                        }
                        for img_key, fname in uploaded_images
                    ]
                    elements = card.get("elements")
                    if isinstance(elements, list):
                        insert_pos = (
                            1
                            if elements and elements[0].get("tag") == "markdown"
                            else 0
                        )
                        elements[insert_pos:insert_pos] = img_elements
                payload = {
                    "msg_type": "interactive",
                    "card": card,
                }

            if secret:
                ts, sign = self.compute_sign(secret)
                payload["timestamp"] = ts
                payload["sign"] = sign

            resp = await http.post(url, json=payload)
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and (body.get("code") == 0 or body.get("StatusCode") == 0)
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"Feishu API error: {body}",
                raw_response=body,
            )


@register_channel
class WeComWebhookChannel(BaseChannel):
    """企业微信群机器人 Webhook 渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="wecom_webhook",
        display_name="企业微信群机器人 (WeCom Bot)",
        aliases=["wx", "wecom_bot"],
        category="domestic",
        description="企业微信群自定义 Webhook 机器人，支持 Markdown 与纯文本。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(
                key="token",
                label="企业微信群机器人 Webhook 网址（或 Key）",
                field_type="password",
                required=True,
                placeholder="直接粘贴 https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=... 完整网址即可",
            ),
            ConfigFieldSpec(
                key="msg_type",
                label="消息格式",
                field_type="select",
                default="markdown",
                options=[
                    {"label": "Markdown", "value": "markdown"},
                    {"label": "纯文本 (Text)", "value": "text"},
                ],
            ),
            ConfigFieldSpec(
                key="mentioned_mobile_list",
                label="@手机号列表",
                field_type="text",
                placeholder="可选，多个手机号用逗号分隔，@all 表示所有人",
            ),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        raw_token = str(
            config.get("token")
            or config.get("wx_token")
            or config.get("key")
            or config.get("webhook_url")
            or ""
        ).strip()
        if not raw_token:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing WeCom webhook key or URL",
            )

        if raw_token.startswith(("http://", "https://")):
            url = raw_token
        else:
            url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={raw_token}"

        msg_type = str(config.get("msg_type") or "").strip().lower()
        if not msg_type:
            msg_type = "text" if msg.format == MessageFormat.TEXT else "markdown"

        image_payloads: List[Dict[str, Any]] = []
        fallback_attachments: List[MediaAttachment] = []
        for att in msg.attachments or []:
            if att.kind == "image":
                resolved = resolve_attachment_bytes(att)
                if resolved is not None:
                    raw_bytes, _, _ = resolved
                    b64_str = base64.b64encode(raw_bytes).decode("ascii")
                    md5_hex = hashlib.md5(raw_bytes).hexdigest()
                    image_payloads.append(
                        {
                            "msgtype": "image",
                            "image": {
                                "base64": b64_str,
                                "md5": md5_hex,
                            },
                        }
                    )
                    continue
            fallback_attachments.append(att)

        effective_content = (
            append_media_fallback_links(msg.content, fallback_attachments)
            if fallback_attachments
            else msg.content
        )

        if msg_type == "markdown":
            md_content = f"### {msg.title}\n{effective_content}" if msg.title else effective_content
            if is_safe_url(msg.url):
                md_content += f"\n\n> [查看详情]({msg.url})"
            payload: Dict[str, Any] = {
                "msgtype": "markdown",
                "markdown": {"content": md_content},
            }
        else:
            plain = markdown_to_plain_text(effective_content)
            full_text = f"【{msg.title}】\n{plain}" if msg.title else plain
            if msg.url:
                full_text += f"\n{msg.url}"
            text_obj: Dict[str, Any] = {"content": full_text}
            mobiles = self.parse_str_list(config.get("mentioned_mobile_list"))
            if mobiles:
                text_obj["mentioned_mobile_list"] = mobiles
            payload = {"msgtype": "text", "text": text_obj}

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(url, json=payload)
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("errcode") == 0
            )
            if not image_payloads:
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"WeCom Webhook error: {body}",
                    raw_response=body,
                )

            responses: List[Any] = [body]
            all_ok = ok
            last_status = resp.status_code
            for img_payload in image_payloads:
                img_resp = await http.post(url, json=img_payload)
                last_status = img_resp.status_code
                img_body = self.safe_json(img_resp)
                responses.append(img_body)
                img_ok = (
                    img_resp.status_code == 200
                    and isinstance(img_body, dict)
                    and img_body.get("errcode") == 0
                )
                if not img_ok:
                    all_ok = False

            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=all_ok,
                status_code=last_status,
                error=None if all_ok else f"WeCom Webhook error: {responses}",
                raw_response=responses,
            )


@register_channel
class WeComAppChannel(BaseChannel):
    """企业微信自建应用推送渠道（带内置 access_token 缓存与过期余量自动刷新）。"""

    _token_cache: ClassVar[Dict[Tuple[str, str, str], Tuple[str, float]]] = {}
    _cache_lock: ClassVar[Optional[asyncio.Lock]] = None

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="wecom_app",
        display_name="企业微信自建应用 (WeCom App)",
        aliases=[],
        category="domestic",
        description="企业微信自建应用消息推送，内置 access_token 缓存及反向代理域名支持。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(key="corpid", label="企业 ID (CorpID)", field_type="text", required=True),
            ConfigFieldSpec(key="corpsecret", label="应用密钥 (Secret)", field_type="password", required=True),
            ConfigFieldSpec(key="agentid", label="应用 AgentId", field_type="number", required=True),
            ConfigFieldSpec(key="touser", label="接收成员 (ToUser)", field_type="text", default="@all", placeholder="默认 @all，多个用 | 分隔"),
            ConfigFieldSpec(key="base_url", label="API 代理地址", field_type="text", default="https://qyapi.weixin.qq.com"),
            ConfigFieldSpec(
                key="msg_type",
                label="消息类型",
                field_type="select",
                default="text",
                options=[
                    {"label": "纯文本 (Text)", "value": "text"},
                    {"label": "Markdown", "value": "markdown"},
                    {"label": "文本卡片 (TextCard)", "value": "textcard"},
                ],
            ),
        ],
    )

    @classmethod
    def clear_token_cache(cls) -> None:
        cls._token_cache.clear()

    @classmethod
    def _get_lock(cls) -> asyncio.Lock:
        if cls._cache_lock is None:
            cls._cache_lock = asyncio.Lock()
        return cls._cache_lock

    async def _get_access_token(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        corpid: str,
        corpsecret: str,
        force_refresh: bool = False,
    ) -> str:
        cache_key = (base_url, corpid, corpsecret)
        now = time.monotonic()

        if not force_refresh:
            cached = self._token_cache.get(cache_key)
            if cached and cached[1] > now:
                return cached[0]

        async with self._get_lock():
            if not force_refresh:
                cached = self._token_cache.get(cache_key)
                if cached and cached[1] > time.monotonic():
                    return cached[0]

            resp = await http.get(
                f"{base_url}/cgi-bin/gettoken",
                params={"corpid": corpid, "corpsecret": corpsecret},
            )
            body = self.safe_json(resp)
            if (
                resp.status_code != 200
                or not isinstance(body, dict)
                or body.get("errcode", -1) != 0
                or not body.get("access_token")
            ):
                raise RuntimeError(f"Failed to acquire WeCom access_token: {body}")

            token = str(body["access_token"])
            expires_in = int(body.get("expires_in", 7200))
            # Safety margin of 240s so token never expires mid-flight
            ttl = max(60, expires_in - 240)
            self._token_cache[cache_key] = (token, time.monotonic() + ttl)
            return token

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        corpid = str(config.get("corpid") or config.get("wecom_corpid") or "").strip()
        corpsecret = str(
            config.get("corpsecret") or config.get("wecom_corpsecret") or ""
        ).strip()
        raw_agentid = config.get("agentid") or config.get("wecom_agentid")
        if not (corpid and corpsecret and raw_agentid is not None and str(raw_agentid).strip()):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing WeCom App corpid, corpsecret, or agentid",
            )

        try:
            agentid: Any = int(str(raw_agentid).strip())
        except ValueError:
            agentid = str(raw_agentid).strip()

        touser = str(config.get("touser") or config.get("wecom_touser") or "@all").strip()
        toparty = str(config.get("toparty") or config.get("wecom_toparty") or "").strip()
        totag = str(config.get("totag") or config.get("wecom_totag") or "").strip()
        base_url = str(
            config.get("base_url")
            or config.get("wecom_base_url")
            or "https://qyapi.weixin.qq.com"
        ).rstrip("/")
        msg_type = str(config.get("msg_type") or "text").strip().lower()

        native_images: List[Tuple[bytes, str, str]] = []
        fallback_attachments: List[MediaAttachment] = []
        for att in msg.attachments or []:
            resolved = resolve_attachment_bytes(att)
            if resolved is not None:
                raw_bytes, fname, mtype = resolved
                if att.kind == "image" or str(mtype).lower().startswith("image/"):
                    native_images.append((raw_bytes, fname, mtype))
                    continue
            fallback_attachments.append(att)

        effective_content = (
            append_media_fallback_links(msg.content, fallback_attachments)
            if fallback_attachments
            else msg.content
        )

        if msg_type == "markdown":
            md_body = f"### {msg.title}\n{effective_content}" if msg.title else effective_content
            if is_safe_url(msg.url):
                md_body += f"\n[查看详情]({msg.url})"
            payload: Dict[str, Any] = {
                "touser": touser,
                "msgtype": "markdown",
                "agentid": agentid,
                "markdown": {"content": md_body},
            }
        elif msg_type == "textcard":
            payload = {
                "touser": touser,
                "msgtype": "textcard",
                "agentid": agentid,
                "textcard": {
                    "title": msg.title or "系统通知",
                    "description": markdown_to_plain_text(effective_content)[:512],
                    "url": msg.url or "https://work.weixin.qq.com",
                    "btntxt": "详情",
                },
            }
        else:
            plain = markdown_to_plain_text(effective_content)
            full_text = f"【{msg.title}】\n{plain}" if msg.title else plain
            if msg.url:
                full_text += f"\n{msg.url}"
            payload = {
                "touser": touser,
                "msgtype": "text",
                "agentid": agentid,
                "text": {"content": full_text},
            }

        if toparty:
            payload["toparty"] = toparty
        if totag:
            payload["totag"] = totag

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            access_token = await self._get_access_token(http, base_url, corpid, corpsecret)
            resp = await http.post(
                f"{base_url}/cgi-bin/message/send",
                params={"access_token": access_token},
                json=payload,
            )
            body = self.safe_json(resp)
            # Automatic token refresh if expired/invalidated server-side
            if isinstance(body, dict) and body.get("errcode") in (40014, 42001):
                access_token = await self._get_access_token(
                    http, base_url, corpid, corpsecret, force_refresh=True
                )
                resp = await http.post(
                    f"{base_url}/cgi-bin/message/send",
                    params={"access_token": access_token},
                    json=payload,
                )
                body = self.safe_json(resp)

            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("errcode") == 0
            )
            if not native_images:
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"WeCom App API error: {body}",
                    raw_response=body,
                )

            responses: List[Any] = [body]
            all_ok = ok
            last_status = resp.status_code

            for raw_bytes, fname, mtype in native_images:
                up_resp = await http.post(
                    f"{base_url}/cgi-bin/media/upload",
                    params={"access_token": access_token, "type": "image"},
                    files={"media": (fname, raw_bytes, mtype)},
                )
                up_body = self.safe_json(up_resp)
                if isinstance(up_body, dict) and up_body.get("errcode") in (40014, 42001):
                    access_token = await self._get_access_token(
                        http, base_url, corpid, corpsecret, force_refresh=True
                    )
                    up_resp = await http.post(
                        f"{base_url}/cgi-bin/media/upload",
                        params={"access_token": access_token, "type": "image"},
                        files={"media": (fname, raw_bytes, mtype)},
                    )
                    up_body = self.safe_json(up_resp)

                responses.append(up_body)
                last_status = up_resp.status_code
                media_id = (
                    str(up_body.get("media_id") or "").strip()
                    if isinstance(up_body, dict) and up_body.get("errcode", 0) == 0
                    else ""
                )
                if not (up_resp.status_code == 200 and media_id):
                    all_ok = False
                    continue

                img_payload: Dict[str, Any] = {
                    "touser": touser,
                    "msgtype": "image",
                    "agentid": agentid,
                    "image": {"media_id": media_id},
                }
                if toparty:
                    img_payload["toparty"] = toparty
                if totag:
                    img_payload["totag"] = totag

                img_resp = await http.post(
                    f"{base_url}/cgi-bin/message/send",
                    params={"access_token": access_token},
                    json=img_payload,
                )
                img_body = self.safe_json(img_resp)
                if isinstance(img_body, dict) and img_body.get("errcode") in (40014, 42001):
                    access_token = await self._get_access_token(
                        http, base_url, corpid, corpsecret, force_refresh=True
                    )
                    img_resp = await http.post(
                        f"{base_url}/cgi-bin/message/send",
                        params={"access_token": access_token},
                        json=img_payload,
                    )
                    img_body = self.safe_json(img_resp)

                responses.append(img_body)
                last_status = img_resp.status_code
                img_ok = (
                    img_resp.status_code == 200
                    and isinstance(img_body, dict)
                    and img_body.get("errcode") == 0
                )
                if not img_ok:
                    all_ok = False

            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=all_ok,
                status_code=last_status,
                error=None if all_ok else f"WeCom App API error: {responses}",
                raw_response=responses,
            )


@register_channel
class PushPlusChannel(BaseChannel):
    """PushPlus (推送加) 微信推送渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="pushplus",
        display_name="PushPlus (推送加)",
        aliases=[],
        category="domestic",
        description="PushPlus 微信公众号一对一及群组消息推送，支持 Markdown / HTML / 纯文本。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(
                key="token",
                label="PushPlus 个人密钥 (Token)",
                field_type="password",
                required=True,
                placeholder="在 pushplus.plus 微信扫码登录后复制的那串密钥",
            ),
            ConfigFieldSpec(key="topic", label="群组编码 (Topic)", field_type="text", required=False, placeholder="一对多推送时填入群组编码"),
            ConfigFieldSpec(
                key="template",
                label="内容模板",
                field_type="select",
                default="markdown",
                options=[
                    {"label": "Markdown", "value": "markdown"},
                    {"label": "HTML", "value": "html"},
                    {"label": "纯文本 (txt)", "value": "txt"},
                ],
            ),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        token = str(config.get("token") or config.get("pushplus_token") or "").strip()
        if not token:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing PushPlus token",
            )

        inline_images, remaining_attachments = _partition_inline_html_images(
            msg.attachments
        )
        effective_content = (
            append_media_fallback_links(msg.content, remaining_attachments)
            if remaining_attachments
            else msg.content
        )
        template = str(config.get("template") or "markdown").strip().lower()
        if inline_images:
            template = "html"
            html_body = (
                effective_content
                if msg.format == MessageFormat.HTML
                else render_markdown_fragment(effective_content)
            )
            if is_safe_url(msg.url):
                safe_href = html.escape(str(msg.url).strip(), quote=True)
                html_body = (
                    f'{html_body}\n<p style="margin-top:12px;">'
                    f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer">查看详情</a></p>'
                )
            img_html = _build_inline_data_uri_images_html(inline_images)
            content = f"{html_body}\n{img_html}" if html_body else img_html
        elif template == "html":
            content = (
                effective_content
                if msg.format == MessageFormat.HTML
                else markdown_to_html(msg.title, effective_content, level=msg.level, url=msg.url)
            )
        elif template == "txt":
            content = markdown_to_plain_text(effective_content)
        else:
            content = effective_content
            if is_safe_url(msg.url):
                content = f"{content}\n\n[查看详情]({msg.url})"

        payload: Dict[str, Any] = {
            "token": token,
            "title": msg.title,
            "content": content,
            "template": template,
        }
        topic = str(config.get("topic") or config.get("pushplus_topic") or "").strip()
        if topic:
            payload["topic"] = topic

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post("https://www.pushplus.plus/send", json=payload)
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("code") == 200
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"PushPlus API error: {body}",
                raw_response=body,
            )


@register_channel
class ServerChanTurboChannel(BaseChannel):
    """Server酱 Turbo 版 (sctapi.ftqq.com) 推送渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="serverchan_turbo",
        display_name="Server酱 Turbo (FTQQ)",
        aliases=["ftqq", "serverchan"],
        category="domestic",
        description="Server酱 Turbo 版微信/企业微信/飞书聚合推送服务。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="token", label="SendKey (SCT...)", field_type="password", required=True),
            ConfigFieldSpec(key="channel", label="指定通道码", field_type="text", required=False, placeholder="可选，如 9|66"),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        token = str(
            config.get("token")
            or config.get("ftqq_token")
            or config.get("sendkey")
            or ""
        ).strip()
        if not token:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing ServerChan Turbo SendKey",
            )

        url = f"https://sctapi.ftqq.com/{token}.send"
        desp = (
            append_media_fallback_links(
                msg.content, msg.attachments, embed_markdown_image=True
            )
            if msg.attachments
            else msg.content
        )
        if is_safe_url(msg.url):
            desp = f"{desp}\n\n[查看详情]({msg.url})"

        payload: Dict[str, Any] = {
            "title": msg.title or "系统通知",
            "desp": desp,
            "noip": 1,
        }
        if config.get("channel"):
            payload["channel"] = str(config["channel"])

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(url, json=payload)
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("code") == 0
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"ServerChan Turbo error: {body}",
                raw_response=body,
            )


@register_channel
class ServerChan3Channel(BaseChannel):
    """Server酱³ (ServerChan 3 / ft07.com) 原生 App 推送渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="serverchan3",
        display_name="Server酱³ (SC3)",
        aliases=["sc3"],
        category="domestic",
        description="Server酱³ 移动端原生推送，自动识别 sctp{uid}t 路由域名并支持标签与摘要。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="sendkey", label="SendKey (sctp...)", field_type="password", required=True),
            ConfigFieldSpec(key="tags", label="默认标签", field_type="text", required=False, placeholder="多个标签用 | 分隔"),
            ConfigFieldSpec(key="short", label="卡片简短描述", field_type="text", required=False),
            ConfigFieldSpec(key="api_url", label="自定义 API 地址", field_type="text", required=False),
        ],
    )

    @staticmethod
    def resolve_endpoint(sendkey: str, api_url: str = "") -> str:
        if api_url.strip():
            return api_url.strip()
        match = re.match(r"^sctp(\d+)t", sendkey.strip(), re.IGNORECASE)
        if match:
            uid = match.group(1)
            return f"https://{uid}.push.ft07.com/send/{sendkey.strip()}.send"
        return f"https://sctapi.ftqq.com/{sendkey.strip()}.send"

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        sendkey = str(
            config.get("sendkey")
            or config.get("sc3_sendkey")
            or config.get("token")
            or ""
        ).strip()
        if not sendkey:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing ServerChan3 sendkey",
            )

        url = self.resolve_endpoint(sendkey, str(config.get("api_url") or ""))
        desp = (
            append_media_fallback_links(
                msg.content, msg.attachments, embed_markdown_image=True
            )
            if msg.attachments
            else msg.content
        )
        if is_safe_url(msg.url):
            desp = f"{desp}\n\n[查看详情]({msg.url})"

        payload: Dict[str, Any] = {
            "title": msg.title or "系统通知",
            "desp": desp,
        }

        tags_list = self.parse_str_list(config.get("tags")) or list(msg.tags)
        if tags_list:
            payload["tags"] = "|".join(tags_list)

        short_desc = str(config.get("short") or "").strip()
        if short_desc:
            payload["short"] = short_desc

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(url, json=payload)
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("code") == 0
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"ServerChan3 error: {body}",
                raw_response=body,
            )


@register_channel
class WxPusherChannel(BaseChannel):
    """WxPusher 微信推送服务渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="wxpusher",
        display_name="WxPusher 微信推送",
        aliases=[],
        category="domestic",
        description="WxPusher 微信公众号实时消息推送，支持 UID 与 Topic 群发及 Markdown/HTML。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(key="app_token", label="AppToken (AT_...)", field_type="password", required=True),
            ConfigFieldSpec(key="uids", label="用户 UID 列表", field_type="text", required=False, placeholder="UID_xxx，多个用逗号分隔"),
            ConfigFieldSpec(key="topic_ids", label="主题 TopicId 列表", field_type="text", required=False, placeholder="数字 ID，多个用逗号分隔"),
            ConfigFieldSpec(
                key="content_type",
                label="内容类型",
                field_type="select",
                default="3",
                options=[
                    {"label": "Markdown (3)", "value": "3"},
                    {"label": "HTML (2)", "value": "2"},
                    {"label": "纯文本 (1)", "value": "1"},
                ],
            ),
            ConfigFieldSpec(key="url", label="默认原文链接", field_type="text", required=False),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        app_token = str(
            config.get("app_token")
            or config.get("wxpusher_token")
            or config.get("token")
            or ""
        ).strip()
        uids = self.parse_str_list(config.get("uids") or config.get("wxpusher_uids"))
        topic_ids = self.parse_int_list(
            config.get("topic_ids") or config.get("wxpusher_topic_ids")
        )
        if not app_token or (not uids and not topic_ids):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing WxPusher app_token or target uids/topic_ids",
            )

        raw_ct = config.get("content_type")
        if raw_ct is not None and str(raw_ct).strip():
            content_type = int(str(raw_ct).strip())
        elif msg.format == MessageFormat.HTML:
            content_type = 2
        elif msg.format == MessageFormat.TEXT:
            content_type = 1
        else:
            content_type = 3

        inline_images, remaining_attachments = _partition_inline_html_images(
            msg.attachments
        )
        effective_content = (
            append_media_fallback_links(msg.content, remaining_attachments)
            if remaining_attachments
            else msg.content
        )
        if inline_images:
            content_type = 2
            html_body = (
                effective_content
                if msg.format == MessageFormat.HTML
                else render_markdown_fragment(effective_content)
            )
            img_html = _build_inline_data_uri_images_html(inline_images)
            final_content = f"{html_body}\n{img_html}" if html_body else img_html
        else:
            final_content = effective_content

        payload: Dict[str, Any] = {
            "appToken": app_token,
            "content": final_content,
            "summary": (msg.title or "系统通知")[:96],
            "contentType": content_type,
        }
        if uids:
            payload["uids"] = uids
        if topic_ids:
            payload["topicIds"] = topic_ids
        click_url = msg.url or config.get("url")
        if click_url:
            payload["url"] = str(click_url)

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(
                "https://wxpusher.zjiecode.com/api/send/message", json=payload
            )
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and (body.get("code") == 1000 or body.get("success") is True)
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"WxPusher API error: {body}",
                raw_response=body,
            )


@register_channel
class PushDeerChannel(BaseChannel):
    """PushDeer 开放源码轻量化推送渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="pushdeer",
        display_name="PushDeer",
        aliases=[],
        category="domestic",
        description="PushDeer 苹果/安卓快应用及自建服务端推送，支持 Markdown。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="pushkey", label="PushKey", field_type="password", required=True),
            ConfigFieldSpec(key="server", label="服务端地址", field_type="text", default="https://api2.pushdeer.com"),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        pushkey = str(
            config.get("pushkey")
            or config.get("pushdeer_key")
            or config.get("key")
            or config.get("token")
            or ""
        ).strip()
        if not pushkey:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing PushDeer pushkey",
            )

        server = str(config.get("server") or "https://api2.pushdeer.com").rstrip("/")
        msg_type = "text" if msg.format == MessageFormat.TEXT else "markdown"
        desp = (
            append_media_fallback_links(
                msg.content,
                msg.attachments,
                embed_markdown_image=(msg_type == "markdown"),
            )
            if msg.attachments
            else msg.content
        )
        if is_safe_url(msg.url):
            desp = f"{desp}\n\n[查看详情]({msg.url})"

        payload = {
            "pushkey": pushkey,
            "text": msg.title or "系统通知",
            "desp": desp,
            "type": msg_type,
        }

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(f"{server}/message/push", json=payload)
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("code") == 0
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"PushDeer API error: {body}",
                raw_response=body,
            )


@register_channel
class OneBotChannel(BaseChannel):
    """OneBot v11 (QQ / NapCat / Lagrange / LLOneBot) HTTP API 推送渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="onebot",
        display_name="OneBot v11 (QQ / NapCat)",
        aliases=["qq", "napcat"],
        category="domestic",
        description="兼容 OneBot v11 协议的 QQ 机器人 HTTP 接口，支持私聊与群聊推送。",
        supports_markdown=False,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(
                key="base_url",
                label="OneBot HTTP 地址",
                field_type="text",
                required=True,
                placeholder="例如 http://127.0.0.1:3000",
            ),
            ConfigFieldSpec(
                key="access_token",
                label="Access Token",
                field_type="password",
                required=False,
                placeholder="Bearer 鉴权密钥（可选）",
            ),
            ConfigFieldSpec(
                key="user_id",
                label="私聊 QQ 号 (user_id)",
                field_type="text",
                required=False,
            ),
            ConfigFieldSpec(
                key="group_id",
                label="群聊号 (group_id)",
                field_type="text",
                required=False,
            ),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        base_url = str(
            config.get("base_url")
            or config.get("url")
            or config.get("onebot_url")
            or ""
        ).strip().rstrip("/")
        user_id = config.get("user_id") or config.get("onebot_user_id")
        group_id = config.get("group_id") or config.get("onebot_group_id")

        if not base_url or (not user_id and not group_id):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing OneBot base_url or target user_id/group_id",
            )

        endpoint = (
            base_url
            if base_url.endswith(("/send_msg", "/send_private_msg", "/send_group_msg"))
            else f"{base_url}/send_msg"
        )

        headers: Dict[str, str] = {}
        access_token = str(
            config.get("access_token")
            or config.get("token")
            or config.get("onebot_token")
            or ""
        ).strip()
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"

        non_image_atts = [att for att in (msg.attachments or []) if att.kind != "image"]
        content_for_text = (
            append_media_fallback_links(msg.content, non_image_atts)
            if non_image_atts
            else msg.content
        )
        plain = markdown_to_plain_text(content_for_text)
        full_text = f"【{msg.title}】\n{plain}" if msg.title else plain
        if msg.url:
            full_text += f"\n🔗 {msg.url}"

        cq_parts: List[str] = []
        for att in msg.attachments or []:
            if att.kind != "image":
                continue
            resolved = resolve_attachment_bytes(att)
            if resolved is not None:
                raw_bytes, _, _ = resolved
                b64_str = base64.b64encode(raw_bytes).decode("ascii")
                cq_parts.append(f"[CQ:image,file=base64://{b64_str}]")
            else:
                img_url = att.url or att.preview_url
                if img_url and is_safe_url(img_url):
                    cq_parts.append(f"[CQ:image,file={img_url.strip()}]")
        if cq_parts:
            full_text = f"{full_text}\n" + "\n".join(cq_parts)

        targets: List[Dict[str, Any]] = []
        if user_id:
            uid_val: Any = int(user_id) if str(user_id).isdigit() else str(user_id)
            targets.append(
                {"message_type": "private", "user_id": uid_val, "message": full_text}
            )
        if group_id:
            gid_val: Any = int(group_id) if str(group_id).isdigit() else str(group_id)
            targets.append(
                {"message_type": "group", "group_id": gid_val, "message": full_text}
            )

        timeout = float(config.get("timeout", 10.0))
        responses: List[Any] = []
        all_ok = True
        last_status = 200

        async with self.get_http_client(client, timeout=timeout) as http:
            for payload in targets:
                resp = await http.post(endpoint, json=payload, headers=headers)
                last_status = resp.status_code
                body = self.safe_json(resp)
                responses.append(body)
                item_ok = resp.status_code == 200 and (
                    not isinstance(body, dict)
                    or body.get("status") in ("ok", None)
                    and body.get("retcode", 0) == 0
                )
                if not item_ok:
                    all_ok = False

        return ChannelDeliveryResult(
            channel_id=channel_id,
            channel_type=self.channel_type,
            success=all_ok,
            status_code=last_status,
            error=None if all_ok else f"OneBot API error: {responses}",
            raw_response=responses[0] if len(responses) == 1 else responses,
        )


@register_channel
class WeChatClawBotChannel(BaseChannel):
    """个人微信官方 ClawBot (ilinkai) 免公网直推渠道（需在会话活跃期内携带有效 context_token）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="wechat_clawbot",
        display_name="个人微信 (WeChat ClawBot)",
        aliases=["clawbot", "wechat_bot"],
        category="domestic",
        description="对接微信内置官方插件「微信 ClawBot」(ilinkai)，在会话活跃期内直接推送至个人微信。",
        supports_markdown=False,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(
                key="bot_token",
                label="Bot Token (ilink_bot_token)",
                field_type="password",
                required=True,
                placeholder="通过微信 ClawBot 扫码登录获取的 bot_token",
            ),
            ConfigFieldSpec(
                key="to_user_id",
                label="接收者微信 ID (to_user_id)",
                field_type="text",
                required=True,
                placeholder="扫码确认后获得的 ilink_user_id",
            ),
            ConfigFieldSpec(
                key="context_token",
                label="会话 Context Token（可选）",
                field_type="password",
                required=False,
                placeholder="留空时可由双向桥或 msg.extra 自动注入",
            ),
            ConfigFieldSpec(
                key="base_url",
                label="ilinkai 接口地址",
                field_type="text",
                required=False,
                default="https://ilinkai.weixin.qq.com",
            ),
        ],
    )

    @staticmethod
    def build_wechat_uin() -> str:
        """Generate random uint32 encoded with Base64 for `X-WECHAT-UIN` header."""
        rand_u32 = str(secrets.randbelow(2**32))
        return base64.b64encode(rand_u32.encode("ascii")).decode("ascii")

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        bot_token = str(
            config.get("bot_token") or config.get("token") or ""
        ).strip()
        extra = msg.extra if isinstance(msg.extra, dict) else {}
        to_user_id = str(
            config.get("to_user_id")
            or config.get("ilink_user_id")
            or extra.get("to_user_id")
            or ""
        ).strip()
        context_token = str(
            config.get("context_token")
            or extra.get("context_token")
            or ""
        ).strip()

        if not (bot_token and to_user_id):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing WeChat ClawBot bot_token or to_user_id",
            )

        if not context_token:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error=(
                    "WeChat ClawBot session is inactive or expired: missing context_token. "
                    "Please message ClawBot on WeChat to wake up the session."
                ),
            )

        base_url = str(
            config.get("base_url")
            or config.get("baseurl")
            or "https://ilinkai.weixin.qq.com"
        ).strip().rstrip("/")

        effective_content = (
            append_media_fallback_links(msg.content, msg.attachments)
            if msg.attachments
            else msg.content
        )
        plain = markdown_to_plain_text(effective_content)
        full_text = f"【{msg.title}】\n{plain}" if msg.title else plain
        if msg.url:
            full_text += f"\n🔗 {msg.url}"

        headers = {
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "Authorization": f"Bearer {bot_token}",
            "X-WECHAT-UIN": self.build_wechat_uin(),
        }
        payload: Dict[str, Any] = {
            "client_id": str(uuid.uuid4()),
            "to_user_id": to_user_id,
            "context_token": context_token,
            "message_type": 2,
            "message_state": 2,
            "item_list": [
                {
                    "type": 1,
                    "text_item": {"text": full_text},
                }
            ],
            "base_info": {"channel_version": "2.4.6"},
        }

        timeout = float(config.get("timeout", 15.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(
                f"{base_url}/ilink/bot/sendmessage",
                json=payload,
                headers=headers,
            )
            body = self.safe_json(resp)
            if isinstance(body, dict) and body.get("ret") == -2:
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=False,
                    status_code=resp.status_code,
                    error=(
                        "WeChat ClawBot session is inactive or expired (ret=-2). "
                        "Please reply to ClawBot on WeChat to refresh context_token."
                    ),
                    raw_response=body,
                )

            ok = resp.status_code == 200 and (
                not isinstance(body, dict)
                or (body.get("ret", 0) == 0 and body.get("errcode", 0) == 0)
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"WeChat ClawBot API error: {body}",
                raw_response=body,
            )
