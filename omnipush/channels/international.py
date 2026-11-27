from __future__ import annotations

import html
import json
import re
import urllib.parse
from typing import Any, ClassVar, Dict, List, Optional, Tuple

import httpx

from omnipush.channels.base import BaseChannel, register_channel
from omnipush.formatter import (
    append_media_fallback_links,
    build_discord_embed,
    get_level_theme,
    is_safe_url,
    markdown_to_plain_text,
    markdown_to_telegram_html,
)
from omnipush.media import resolve_attachment_bytes
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelSpec,
    ConfigFieldSpec,
    MediaAttachment,
    MessageFormat,
    MessageLevel,
    PushMessage,
)
from omnipush.net_utils import is_loopback_url


def _is_ascii_header_safe(value: str) -> bool:
    """Return True if value is non-empty printable ASCII safe for HTTP headers."""
    return bool(value) and all(32 <= ord(ch) <= 126 for ch in value)


def _ascii_safe_filename(filename: str) -> str:
    """Keep pure ASCII printable filenames intact; URL-encode non-ASCII names safely."""
    cleaned = str(filename or "").strip() or "attachment.bin"
    if _is_ascii_header_safe(cleaned):
        return cleaned
    return urllib.parse.quote(cleaned, safe=".-_")


@register_channel
class BarkChannel(BaseChannel):
    """Bark (iOS / Apple 生态) 推送渠道。"""

    BARK_LEVEL_MAP: ClassVar[Dict[MessageLevel, str]] = {
        MessageLevel.DEBUG: "passive",
        MessageLevel.INFO: "active",
        MessageLevel.SUCCESS: "active",
        MessageLevel.WARNING: "timeSensitive",
        MessageLevel.ERROR: "timeSensitive",
        MessageLevel.CRITICAL: "critical",
    }

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="bark",
        display_name="Bark (iOS)",
        aliases=[],
        category="international",
        description="iOS 端 APNs 轻量级自建/官方极速推送，自动映射通知紧急度与响铃中断级别。",
        supports_markdown=False,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(
                key="token",
                label="Bark 设备码 (Device Key)",
                field_type="password",
                required=True,
                placeholder="打开手机 Bark App 首页，复制网址中间那串设备密钥",
            ),
            ConfigFieldSpec(key="server", label="Bark 服务端", field_type="text", default="https://api.day.app"),
            ConfigFieldSpec(key="group", label="通知分组", field_type="text", default="OmniPush"),
            ConfigFieldSpec(key="icon", label="自定义图标 URL", field_type="text", required=False),
            ConfigFieldSpec(key="sound", label="自定义提示音", field_type="text", required=False),
            ConfigFieldSpec(
                key="level",
                label="通知中断级别",
                field_type="select",
                default="auto",
                options=[
                    {"label": "跟随消息等级自动映射 (Auto)", "value": "auto"},
                    {"label": "静默通知 (passive)", "value": "passive"},
                    {"label": "默认亮屏 (active)", "value": "active"},
                    {"label": "时效性通知 (timeSensitive)", "value": "timeSensitive"},
                    {"label": "重要警告穿透静音 (critical)", "value": "critical"},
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
        token = str(
            config.get("token")
            or config.get("device_key")
            or config.get("bark_token")
            or ""
        ).strip().strip("/")
        if not token:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Bark device key / token",
            )

        server = str(
            config.get("server") or config.get("bark_server") or "https://api.day.app"
        ).rstrip("/")
        cfg_level = str(config.get("level") or config.get("bark_level") or "auto").strip()
        if cfg_level in ("passive", "active", "timeSensitive", "critical"):
            bark_level = cfg_level
        else:
            bark_level = self.BARK_LEVEL_MAP.get(msg.level, "active")

        effective_content = (
            append_media_fallback_links(msg.content, msg.attachments)
            if msg.attachments
            else msg.content
        )
        plain_body = markdown_to_plain_text(effective_content)
        payload: Dict[str, Any] = {
            "title": msg.title or "系统通知",
            "body": plain_body,
            "level": bark_level,
            "badge": 1,
            "group": str(config.get("group") or config.get("bark_group") or "OmniPush"),
            "isArchive": 1,
        }

        icon = str(config.get("icon") or config.get("bark_icon") or "").strip()
        if icon:
            payload["icon"] = icon

        sound = str(config.get("sound") or config.get("bark_sound") or "").strip()
        if sound:
            payload["sound"] = sound

        click_url = msg.url or config.get("url") or config.get("bark_url")
        if click_url:
            payload["url"] = str(click_url).strip()
        elif msg.attachments:
            for att in msg.attachments:
                if (att.kind or "").lower() != "image":
                    continue
                for candidate in (att.preview_url, att.url):
                    cand_str = str(candidate or "").strip()
                    if (
                        cand_str.lower().startswith(("http://", "https://"))
                        and is_safe_url(cand_str)
                        and not is_loopback_url(cand_str)
                    ):
                        payload["url"] = cand_str
                        break
                if "url" in payload:
                    break

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(f"{server}/{token}", json=payload)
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
                error=None if ok else f"Bark API error: {body}",
                raw_response=body,
            )


@register_channel
class TelegramChannel(BaseChannel):
    """Telegram Bot 推送渠道（支持 HTML 安全转译、自定义反代 API Base 与 HTTP/SOCKS 代理）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="telegram",
        display_name="Telegram Bot",
        aliases=["tg"],
        category="international",
        description="Telegram 官方机器人推送，内置 HTML 富文本转译、反代域名及代理支持。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="bot_token", label="Bot Token", field_type="password", required=True),
            ConfigFieldSpec(key="chat_id", label="Chat ID", field_type="text", required=True, placeholder="个人 ID 或群组/频道 -100xxx"),
            ConfigFieldSpec(key="api_base", label="API Base 地址", field_type="text", default="https://api.telegram.org"),
            ConfigFieldSpec(key="proxy", label="网络代理 (Proxy)", field_type="text", required=False, placeholder="例如 http://127.0.0.1:7890"),
            ConfigFieldSpec(
                key="parse_mode",
                label="解析模式",
                field_type="select",
                default="HTML",
                options=[
                    {"label": "安全富文本 (HTML)", "value": "HTML"},
                    {"label": "纯文本 (Plain)", "value": "plain"},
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
        bot_token = str(
            config.get("bot_token")
            or config.get("telegram_bot_token")
            or config.get("tg_bot_token")
            or config.get("token")
            or ""
        ).strip()
        chat_id = str(
            config.get("chat_id")
            or config.get("telegram_chat_id")
            or config.get("tg_chat_id")
            or ""
        ).strip()
        if not (bot_token and chat_id):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Telegram bot_token or chat_id",
            )

        api_base = str(
            config.get("api_base")
            or config.get("telegram_api_base")
            or "https://api.telegram.org"
        ).rstrip("/")
        proxy = str(
            config.get("proxy") or config.get("telegram_proxy") or ""
        ).strip() or None
        parse_mode = str(config.get("parse_mode") or "HTML").strip()

        binary_attachments: List[Tuple[MediaAttachment, bytes, str, str]] = []
        link_only_attachments: List[MediaAttachment] = []
        for att in msg.attachments or []:
            resolved = resolve_attachment_bytes(att)
            if resolved is not None:
                raw_bytes, fname, mtype = resolved
                binary_attachments.append((att, raw_bytes, fname, mtype))
            else:
                link_only_attachments.append(att)

        effective_content = (
            append_media_fallback_links(msg.content, link_only_attachments)
            if link_only_attachments
            else msg.content
        )

        use_html = parse_mode.upper() == "HTML" and msg.format != MessageFormat.TEXT
        if use_html:
            title_html = html.escape(msg.title or "系统通知", quote=True)
            body_html = markdown_to_telegram_html(effective_content)
            formatted_text = f"<b>{title_html}</b>\n\n{body_html}"
            if is_safe_url(msg.url):
                safe_href = html.escape(str(msg.url).strip(), quote=True)
                formatted_text += f'\n\n🔗 <a href="{safe_href}">查看详情</a>'
        else:
            plain = markdown_to_plain_text(effective_content)
            formatted_text = f"【{msg.title}】\n{plain}" if msg.title else plain
            if msg.url:
                formatted_text += f"\n{msg.url}"

        timeout = float(config.get("timeout", 10.0))

        # No resolvable binary attachments -> keep exact original sendMessage JSON path
        if not binary_attachments:
            url = f"{api_base}/bot{bot_token}/sendMessage"
            payload: Dict[str, Any] = {
                "chat_id": chat_id,
                "disable_web_page_preview": bool(config.get("disable_web_page_preview", False)),
                "text": formatted_text,
            }
            if use_html:
                payload["parse_mode"] = "HTML"

            async with self.get_http_client(client, timeout=timeout, proxy=proxy) as http:
                resp = await http.post(url, json=payload)
                body = self.safe_json(resp)
                ok = (
                    resp.status_code == 200
                    and isinstance(body, dict)
                    and body.get("ok") is True
                )
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"Telegram API error: {body}",
                    raw_response=body,
                )

        # Native multimodal dispatch via sendPhoto / sendDocument
        responses: List[Any] = []
        all_ok = True
        last_status = 200
        sent_text_first = False

        async with self.get_http_client(client, timeout=timeout, proxy=proxy) as http:
            if len(formatted_text) > 1024:
                text_payload: Dict[str, Any] = {
                    "chat_id": chat_id,
                    "disable_web_page_preview": bool(config.get("disable_web_page_preview", False)),
                    "text": formatted_text,
                }
                if use_html:
                    text_payload["parse_mode"] = "HTML"
                txt_resp = await http.post(
                    f"{api_base}/bot{bot_token}/sendMessage", json=text_payload
                )
                last_status = txt_resp.status_code
                txt_body = self.safe_json(txt_resp)
                responses.append(txt_body)
                if not (
                    txt_resp.status_code == 200
                    and isinstance(txt_body, dict)
                    and txt_body.get("ok") is True
                ):
                    all_ok = False
                sent_text_first = True

            for idx, (att, raw_bytes, fname, mtype) in enumerate(binary_attachments):
                is_image = att.kind == "image"
                endpoint = "sendPhoto" if is_image else "sendDocument"
                file_field = "photo" if is_image else "document"
                post_url = f"{api_base}/bot{bot_token}/{endpoint}"

                form_data: Dict[str, Any] = {"chat_id": chat_id}
                if idx == 0 and not sent_text_first:
                    form_data["caption"] = formatted_text[:1024]
                    if use_html:
                        form_data["parse_mode"] = "HTML"
                else:
                    form_data["caption"] = fname[:1024]

                resp = await http.post(
                    post_url,
                    data=form_data,
                    files={file_field: (fname, raw_bytes, mtype)},
                )
                last_status = resp.status_code
                body = self.safe_json(resp)
                responses.append(body)
                item_ok = (
                    resp.status_code == 200
                    and isinstance(body, dict)
                    and body.get("ok") is True
                )
                if not item_ok:
                    all_ok = False

        return ChannelDeliveryResult(
            channel_id=channel_id,
            channel_type=self.channel_type,
            success=all_ok,
            status_code=last_status,
            error=None if all_ok else f"Telegram API error: {responses}",
            raw_response=responses[0] if len(responses) == 1 else responses,
        )


@register_channel
class DiscordChannel(BaseChannel):
    """Discord Webhook Embed 富文本卡片推送渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="discord",
        display_name="Discord Webhook",
        aliases=[],
        category="international",
        description="Discord 频道 Webhook 推送，支持按告警级别自动着色的 Embed 卡片。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(key="webhook_url", label="Webhook URL", field_type="password", required=True),
            ConfigFieldSpec(key="username", label="自定义机器人昵称", field_type="text", required=False),
            ConfigFieldSpec(key="avatar_url", label="自定义头像 URL", field_type="text", required=False),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        webhook_url = str(
            config.get("webhook_url")
            or config.get("discord_webhook")
            or config.get("webhook")
            or config.get("url")
            or ""
        ).strip()
        if not webhook_url:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Discord webhook_url",
            )

        binary_attachments: List[Tuple[bytes, str, str]] = []
        link_only_attachments: List[MediaAttachment] = []
        for att in msg.attachments or []:
            resolved = resolve_attachment_bytes(att)
            if resolved is not None:
                binary_attachments.append(resolved)
            else:
                link_only_attachments.append(att)

        embed_msg = (
            msg.model_copy(
                update={
                    "content": append_media_fallback_links(
                        msg.content, link_only_attachments
                    )
                }
            )
            if link_only_attachments
            else msg
        )

        payload: Dict[str, Any] = {
            "embeds": [build_discord_embed(embed_msg)],
        }
        if config.get("username"):
            payload["username"] = str(config["username"])
        if config.get("avatar_url"):
            payload["avatar_url"] = str(config["avatar_url"])

        proxy = str(config.get("proxy") or "").strip() or None
        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout, proxy=proxy) as http:
            if binary_attachments:
                files_payload = {
                    f"files[{idx}]": (fname, raw_bytes, mtype)
                    for idx, (raw_bytes, fname, mtype) in enumerate(binary_attachments)
                }
                resp = await http.post(
                    webhook_url,
                    data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                    files=files_payload,
                )
            else:
                resp = await http.post(webhook_url, json=payload)
            body = self.safe_json(resp)
            ok = resp.status_code in (200, 204)
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"Discord Webhook error ({resp.status_code}): {body}",
                raw_response=body,
            )


@register_channel
class SlackChannel(BaseChannel):
    """Slack Incoming Webhook (Block Kit / mrkdwn) 推送渠道。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="slack",
        display_name="Slack Webhook",
        aliases=[],
        category="international",
        description="Slack Incoming Webhook 推送，构建原生 Block Kit 与 mrkdwn 卡片。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(key="webhook_url", label="Incoming Webhook URL", field_type="password", required=True),
            ConfigFieldSpec(key="channel", label="覆盖频道名称", field_type="text", required=False, placeholder="可选，例如 #alerts"),
            ConfigFieldSpec(key="username", label="自定义机器人名称", field_type="text", required=False),
        ],
    )

    @staticmethod
    def _to_slack_mrkdwn(md_text: str) -> str:
        # Convert Markdown [label](url) -> <url|label> and **bold** -> *bold*
        txt = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\n]+)\)", r"<\2|\1>", md_text)
        txt = re.sub(r"\*\*(.+?)\*\*", r"*\1*", txt)
        return txt

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        webhook_url = str(
            config.get("webhook_url")
            or config.get("slack_webhook")
            or config.get("webhook")
            or config.get("url")
            or ""
        ).strip()
        if not webhook_url:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Slack webhook_url",
            )

        theme = get_level_theme(msg.level)
        effective_content = (
            append_media_fallback_links(msg.content, msg.attachments)
            if msg.attachments
            else msg.content
        )
        mrkdwn_body = self._to_slack_mrkdwn(effective_content)
        plain_fallback = f"[{theme['badge']}] {msg.title}: {markdown_to_plain_text(effective_content)}"

        blocks: List[Dict[str, Any]] = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"[{theme['badge']}] {msg.title or 'Notification'}"[:150],
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": mrkdwn_body[:3000] if mrkdwn_body else " ",
                },
            },
        ]

        if is_safe_url(msg.url):
            blocks.append(
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "查看详情"},
                            "url": str(msg.url).strip(),
                        }
                    ],
                }
            )

        payload: Dict[str, Any] = {
            "text": plain_fallback,
            "blocks": blocks,
        }
        if config.get("channel"):
            payload["channel"] = str(config["channel"])
        if config.get("username"):
            payload["username"] = str(config["username"])

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(webhook_url, json=payload)
            body = self.safe_json(resp)
            ok = resp.status_code == 200 and (
                body == "ok"
                or (isinstance(body, dict) and body.get("ok") is not False)
                or body is None
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"Slack Webhook error: {body}",
                raw_response=body,
            )


@register_channel
class NtfyChannel(BaseChannel):
    """ntfy.sh 开源推送渠道（采用根路径 JSON POST，原生完美支持中文标题与标签，零 Header 编码坑）。"""

    NTFY_PRIORITY_MAP: ClassVar[Dict[MessageLevel, int]] = {
        MessageLevel.DEBUG: 2,
        MessageLevel.INFO: 3,
        MessageLevel.SUCCESS: 3,
        MessageLevel.WARNING: 4,
        MessageLevel.ERROR: 5,
        MessageLevel.CRITICAL: 5,
    }

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="ntfy",
        display_name="ntfy (开源推送)",
        aliases=[],
        category="international",
        description="ntfy 官方或自建推送服务，采用 JSON 载荷原生支持 UTF-8 中文标题、标签与鉴权。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(
                key="topic",
                label="订阅主题暗号 (Topic)",
                field_type="text",
                required=True,
                placeholder="随便起个别人猜不到的英文数字组合，如 my-alert-8899",
            ),
            ConfigFieldSpec(key="server", label="ntfy 服务端", field_type="text", default="https://ntfy.sh"),
            ConfigFieldSpec(key="token", label="Bearer Access Token", field_type="password", required=False, placeholder="tk_xxx（可选）"),
            ConfigFieldSpec(key="username", label="Basic Auth 用户名", field_type="text", required=False),
            ConfigFieldSpec(key="password", label="Basic Auth 密码", field_type="password", required=False),
            ConfigFieldSpec(key="priority", label="固定优先级 (1-5)", field_type="number", required=False),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        topic = str(config.get("topic") or config.get("ntfy_topic") or "").strip()
        if not topic:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing ntfy topic",
            )

        server = str(
            config.get("server") or config.get("ntfy_server") or "https://ntfy.sh"
        ).rstrip("/")

        raw_prio = config.get("priority") or config.get("ntfy_priority")
        if raw_prio is not None and str(raw_prio).strip():
            priority = max(1, min(5, int(raw_prio)))
        else:
            priority = self.NTFY_PRIORITY_MAP.get(msg.level, 3)

        binary_attachments: List[Tuple[bytes, str, str]] = []
        link_only_attachments: List[MediaAttachment] = []
        for att in msg.attachments or []:
            resolved = resolve_attachment_bytes(att)
            if resolved is not None:
                binary_attachments.append(resolved)
            else:
                link_only_attachments.append(att)

        effective_content = (
            append_media_fallback_links(msg.content, link_only_attachments)
            if link_only_attachments
            else msg.content
        )
        payload: Dict[str, Any] = {
            "topic": topic,
            "title": msg.title or "系统通知",
            "message": effective_content if msg.format == MessageFormat.MARKDOWN else markdown_to_plain_text(effective_content),
            "priority": priority,
        }
        if msg.format == MessageFormat.MARKDOWN:
            payload["markdown"] = True

        tags = self.parse_str_list(config.get("tags")) or list(msg.tags)
        if tags:
            payload["tags"] = tags

        click_url = msg.url or config.get("click")
        if click_url:
            payload["click"] = str(click_url).strip()

        headers: Dict[str, str] = {}
        auth = None
        token = str(config.get("token") or config.get("ntfy_token") or "").strip()
        username = str(config.get("username") or "").strip()
        password = str(config.get("password") or "").strip()

        if token:
            headers["Authorization"] = f"Bearer {token}"
        elif username and password:
            auth = httpx.BasicAuth(username, password)

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            if not binary_attachments:
                resp = await http.post(server, json=payload, headers=headers, auth=auth)
                body = self.safe_json(resp)
                ok = resp.status_code == 200
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"ntfy error ({resp.status_code}): {body}",
                    raw_response=body,
                )

            responses: List[Any] = []
            all_ok = True
            last_status = 200

            if (effective_content or "").strip():
                txt_resp = await http.post(server, json=payload, headers=headers, auth=auth)
                last_status = txt_resp.status_code
                txt_body = self.safe_json(txt_resp)
                responses.append(txt_body)
                if txt_resp.status_code != 200:
                    all_ok = False

            encoded_topic = urllib.parse.quote(topic, safe="")
            ascii_tags = [
                t for t in tags if _is_ascii_header_safe(t) and "," not in t
            ]
            for raw_bytes, fname, _mtype in binary_attachments:
                safe_fname = _ascii_safe_filename(fname)
                encoded_title = urllib.parse.quote(msg.title or fname or "系统通知", safe="")
                upload_url = f"{server}/{encoded_topic}?title={encoded_title}"

                put_headers: Dict[str, str] = dict(headers)
                put_headers["Filename"] = safe_fname
                put_headers["Priority"] = str(priority)
                if ascii_tags:
                    put_headers["Tags"] = ",".join(ascii_tags)

                put_resp = await http.put(
                    upload_url,
                    content=raw_bytes,
                    headers=put_headers,
                    auth=auth,
                )
                last_status = put_resp.status_code
                put_body = self.safe_json(put_resp)
                responses.append(put_body)
                if put_resp.status_code not in (200, 201):
                    all_ok = False

            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=all_ok,
                status_code=last_status,
                error=None if all_ok else f"ntfy error ({last_status}): {responses}",
                raw_response=responses[0] if len(responses) == 1 else responses,
            )


@register_channel
class GotifyChannel(BaseChannel):
    """Gotify 自托管实时消息服务渠道。"""

    GOTIFY_PRIORITY_MAP: ClassVar[Dict[MessageLevel, int]] = {
        MessageLevel.DEBUG: 2,
        MessageLevel.INFO: 5,
        MessageLevel.SUCCESS: 5,
        MessageLevel.WARNING: 7,
        MessageLevel.ERROR: 9,
        MessageLevel.CRITICAL: 10,
    }

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="gotify",
        display_name="Gotify",
        aliases=[],
        category="international",
        description="Gotify 自托管推送服务器，开启 client::display Markdown 渲染与分级优先级。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="server", label="Gotify 服务地址", field_type="text", required=True, placeholder="例如 https://gotify.example.com"),
            ConfigFieldSpec(key="token", label="Application Token", field_type="password", required=True),
            ConfigFieldSpec(key="priority", label="消息优先级 (0-10)", field_type="number", required=False),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        server = str(
            config.get("server")
            or config.get("url")
            or config.get("gotify_url")
            or ""
        ).strip().rstrip("/")
        token = str(config.get("token") or config.get("gotify_token") or "").strip()
        if not (server and token):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Gotify server URL or application token",
            )

        raw_prio = config.get("priority") or config.get("gotify_priority")
        priority = (
            int(raw_prio)
            if raw_prio is not None and str(raw_prio).strip()
            else self.GOTIFY_PRIORITY_MAP.get(msg.level, 5)
        )

        extras: Dict[str, Any] = {
            "client::display": {
                "contentType": "text/markdown"
                if msg.format != MessageFormat.TEXT
                else "text/plain"
            }
        }
        if is_safe_url(msg.url):
            extras["client::notification"] = {"click": {"url": str(msg.url).strip()}}

        effective_content = (
            append_media_fallback_links(msg.content, msg.attachments)
            if msg.attachments
            else msg.content
        )
        payload: Dict[str, Any] = {
            "title": msg.title or "系统通知",
            "message": effective_content,
            "priority": priority,
            "extras": extras,
        }

        headers = {"X-Gotify-Key": token}
        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(f"{server}/message", json=payload, headers=headers)
            body = self.safe_json(resp)
            ok = resp.status_code in (200, 201) and (
                not isinstance(body, dict) or "error" not in body
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"Gotify error: {body}",
                raw_response=body,
            )


@register_channel
class PushoverChannel(BaseChannel):
    """Pushover 跨平台高可靠推送渠道。"""

    PUSHOVER_PRIORITY_MAP: ClassVar[Dict[MessageLevel, int]] = {
        MessageLevel.DEBUG: -1,
        MessageLevel.INFO: 0,
        MessageLevel.SUCCESS: 0,
        MessageLevel.WARNING: 1,
        MessageLevel.ERROR: 1,
        MessageLevel.CRITICAL: 1,
    }

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="pushover",
        display_name="Pushover",
        aliases=[],
        category="international",
        description="Pushover 跨 iOS / Android / Desktop 即时告警推送，支持 HTML 与优先级提示音。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="token", label="API Token / Key", field_type="password", required=True),
            ConfigFieldSpec(key="user", label="User / Group Key", field_type="password", required=True),
            ConfigFieldSpec(key="device", label="指定设备名称", field_type="text", required=False),
            ConfigFieldSpec(key="sound", label="提示音效", field_type="text", required=False),
            ConfigFieldSpec(key="priority", label="优先级 (-2 ~ 2)", field_type="number", required=False),
        ],
    )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        token = str(config.get("token") or config.get("pushover_token") or "").strip()
        user = str(config.get("user") or config.get("pushover_user") or "").strip()
        if not (token and user):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Pushover API token or user key",
            )

        raw_prio = config.get("priority") if config.get("priority") is not None else config.get("pushover_priority")
        priority = (
            int(raw_prio)
            if raw_prio is not None and str(raw_prio).strip() != ""
            else self.PUSHOVER_PRIORITY_MAP.get(msg.level, 0)
        )

        effective_content = (
            append_media_fallback_links(msg.content, msg.attachments)
            if msg.attachments
            else msg.content
        )
        use_html = bool(config.get("html", True)) and msg.format != MessageFormat.TEXT
        message_body = (
            markdown_to_telegram_html(effective_content)
            if use_html
            else markdown_to_plain_text(effective_content)
        )

        payload: Dict[str, Any] = {
            "token": token,
            "user": user,
            "title": msg.title or "系统通知",
            "message": message_body,
            "priority": priority,
            "html": 1 if use_html else 0,
        }
        if priority == 2:
            # Pushover emergency priority=2 mandates retry (>=30s) and expire (<=10800s)
            payload["retry"] = int(config.get("retry", 60))
            payload["expire"] = int(config.get("expire", 3600))

        if config.get("device"):
            payload["device"] = str(config["device"])
        sound = config.get("sound") or config.get("pushover_sound")
        if sound:
            payload["sound"] = str(sound)
        if msg.url:
            payload["url"] = str(msg.url).strip()

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            resp = await http.post(
                "https://api.pushover.net/1/messages.json", json=payload
            )
            body = self.safe_json(resp)
            ok = (
                resp.status_code == 200
                and isinstance(body, dict)
                and body.get("status") == 1
            )
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"Pushover API error: {body}",
                raw_response=body,
            )
