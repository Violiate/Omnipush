from __future__ import annotations

import asyncio
import json
import re
import smtplib
import sys
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any, ClassVar, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

import httpx

from omnipush.channels.base import BaseChannel, register_channel
from omnipush.formatter import (
    markdown_to_html,
    markdown_to_plain_text,
)
from omnipush.models import (
    ChannelDeliveryResult,
    ChannelSpec,
    ConfigFieldSpec,
    MessageFormat,
    PushMessage,
)


@register_channel
class SmtpChannel(BaseChannel):
    """SMTP 邮件推送渠道（异步线程包装 + MIMEMultipart alternative 纯文本与响应式 HTML 双格式）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="smtp",
        display_name="SMTP 电子邮件 (Email)",
        aliases=["email"],
        category="system",
        description="标准 SMTP 邮件推送，支持 SSL(465) / STARTTLS(587) 及纯文本+精美 HTML 卡片双格式。",
        supports_markdown=True,
        supports_rich_card=True,
        config_fields=[
            ConfigFieldSpec(key="host", label="发件邮箱服务器 (SMTP)", field_type="text", required=True, placeholder="QQ邮箱填 smtp.qq.com，163邮箱填 smtp.163.com"),
            ConfigFieldSpec(key="port", label="服务器端口", field_type="number", default=465),
            ConfigFieldSpec(key="use_ssl", label="启用 SSL 加密连接", field_type="boolean", default=True),
            ConfigFieldSpec(key="user", label="发件邮箱账号", field_type="text", required=True, placeholder="例如 123456@qq.com"),
            ConfigFieldSpec(key="password", label="邮箱客户端授权码（不是登录密码）", field_type="password", required=True, placeholder="在邮箱网页端「设置 → 账户」里生成的客户端授权码"),
            ConfigFieldSpec(key="sender", label="自定义发件人显示邮箱", field_type="text", required=False, placeholder="留空默认与发件邮箱账号一致"),
            ConfigFieldSpec(key="receivers", label="接收通知的邮箱地址", field_type="textarea", required=True, placeholder="填收信邮箱，多个邮箱之间用英文逗号分隔"),
        ],
    )

    @staticmethod
    def build_mime_message(
        msg: PushMessage,
        sender: str,
        receivers: List[str],
    ) -> MIMEMultipart:
        mime_root = MIMEMultipart("alternative")
        mime_root["Subject"] = Header(msg.title or "系统通知", "utf-8")
        mime_root["From"] = formataddr(("OmniPush", sender))
        mime_root["To"] = ", ".join(receivers)

        plain_body = markdown_to_plain_text(msg.content)
        if msg.url:
            plain_body = f"{plain_body}\n\n查看详情: {msg.url}"

        if msg.format == MessageFormat.HTML:
            html_body = msg.content
        else:
            html_body = markdown_to_html(
                title=msg.title or "系统通知",
                md_text=msg.content,
                level=msg.level,
                url=msg.url,
            )

        # RFC 2046: attach plain text first, rich HTML second
        mime_root.attach(MIMEText(plain_body, "plain", "utf-8"))
        mime_root.attach(MIMEText(html_body, "html", "utf-8"))
        return mime_root

    @staticmethod
    def _send_smtp_sync(
        host: str,
        port: int,
        use_ssl: bool,
        user: str,
        password: str,
        sender: str,
        receivers: List[str],
        raw_mime: str,
        timeout: float,
    ) -> None:
        smtp_obj: Optional[smtplib.SMTP] = None
        try:
            if use_ssl:
                smtp_obj = smtplib.SMTP_SSL(host, port, timeout=timeout)
            else:
                smtp_obj = smtplib.SMTP(host, port, timeout=timeout)
                if port == 587:
                    smtp_obj.starttls()

            if user and password:
                smtp_obj.login(user, password)
            smtp_obj.sendmail(sender, receivers, raw_mime)
        finally:
            if smtp_obj is not None:
                try:
                    smtp_obj.quit()
                except Exception:
                    pass

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        host = str(
            config.get("host")
            or config.get("mail_host")
            or config.get("smtp_mail_host")
            or ""
        ).strip()
        raw_port = (
            config.get("port")
            or config.get("mail_port")
            or config.get("smtp_mail_port")
            or 465
        )
        port = int(raw_port)

        if "use_ssl" in config and config["use_ssl"] is not None:
            use_ssl = bool(config["use_ssl"])
        elif "smtp_use_ssl" in config and config["smtp_use_ssl"] is not None:
            use_ssl = bool(config["smtp_use_ssl"])
        else:
            use_ssl = port == 465

        user = str(
            config.get("user")
            or config.get("mail_user")
            or config.get("smtp_mail_user")
            or ""
        ).strip()
        password = str(
            config.get("password")
            or config.get("mail_pass")
            or config.get("smtp_mail_pass")
            or ""
        ).strip()
        sender = str(
            config.get("sender")
            or config.get("smtp_sender")
            or user
        ).strip()

        raw_receivers = config.get("receivers") or config.get("smtp_receivers")
        receivers = list(dict.fromkeys(self.parse_str_list(raw_receivers)))

        if not (host and sender and receivers):
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing SMTP host, sender, or receivers",
            )

        mime_msg = self.build_mime_message(msg, sender, receivers)
        timeout = float(config.get("timeout", 15.0))

        await asyncio.to_thread(
            self._send_smtp_sync,
            host,
            port,
            use_ssl,
            user,
            password,
            sender,
            receivers,
            mime_msg.as_string(),
            timeout,
        )
        return ChannelDeliveryResult(
            channel_id=channel_id,
            channel_type=self.channel_type,
            success=True,
            status_code=250,
            raw_response={"receivers": receivers, "host": host, "port": port},
        )


@register_channel
class DesktopToastChannel(BaseChannel):
    """Windows 原生桌面系统通知渠道（WinRT Toast XML 安全转义 + 异步超时保护 + 非 Windows 优雅降级）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="desktop_toast",
        display_name="桌面原生通知 (Desktop Toast)",
        aliases=["toast", "windows_toast"],
        category="system",
        description="Windows WinRT 系统通知中心原生弹窗，内置 XML 防注入、超时保护及跨平台降级。",
        supports_markdown=False,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="app_id", label="应用标识 (AppId)", field_type="text", default="OmniPush"),
            ConfigFieldSpec(key="sound", label="播放提示音", field_type="boolean", default=True),
            ConfigFieldSpec(key="timeout_seconds", label="执行超时秒数", field_type="number", default=5),
            ConfigFieldSpec(key="dry_run", label="演练模式 (Dry Run)", field_type="boolean", default=False),
        ],
    )

    @staticmethod
    def escape_xml_strict(val: str) -> str:
        """Escape &, <, >, ", ' for strict WinRT Toast XML safety."""
        return xml_escape(
            str(val or ""),
            entities={'"': "&quot;", "'": "&apos;"},
        )

    @classmethod
    def build_toast_xml(cls, title: str, body: str, sound: bool = True) -> str:
        safe_title = cls.escape_xml_strict(title or "OmniPush")[:128]
        safe_body = cls.escape_xml_strict(body)[:512]
        audio_node = (
            '<audio src="ms-winsoundevent:Notification.Default"/>'
            if sound
            else '<audio silent="true"/>'
        )
        return (
            "<toast>"
            "<visual><binding template=\"ToastGeneric\">"
            f"<text>{safe_title}</text>"
            f"<text>{safe_body}</text>"
            "</binding></visual>"
            f"{audio_node}"
            "</toast>"
        )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        app_id_raw = str(config.get("app_id") or "OmniPush").strip()
        # Safe single-quote escaping for PowerShell literal
        safe_app_id = app_id_raw.replace("'", "''")
        sound = bool(config.get("sound", True))
        dry_run = bool(config.get("dry_run", False))
        timeout_seconds = float(config.get("timeout_seconds", 5.0))

        plain_body = markdown_to_plain_text(msg.content)
        toast_xml = self.build_toast_xml(msg.title, plain_body, sound=sound)

        if dry_run:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=True,
                status_code=200,
                raw_response={"dry_run": True, "toast_xml": toast_xml},
            )

        if sys.platform != "win32":
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=True,
                status_code=200,
                raw_response={
                    "degraded": True,
                    "platform": sys.platform,
                    "toast_xml": toast_xml,
                },
            )

        # Note: `toast_xml` already replaces all `'` with `&apos;`, so embedding inside
        # a single-quoted PowerShell literal `'...'` prevents any variable/command expansion.
        ps_safe_xml = toast_xml.replace("'", "''")
        ps_script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; "
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
            f"$xml.LoadXml('{ps_safe_xml}'); "
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{safe_app_id}').Show($toast);"
        )

        proc = await asyncio.create_subprocess_exec(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            ps_script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_seconds
            )
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error=f"Desktop toast timed out after {timeout_seconds}s",
            )

        ok = proc.returncode == 0
        err_msg = stderr.decode("utf-8", errors="replace").strip()
        out_msg = stdout.decode("utf-8", errors="replace").strip()
        return ChannelDeliveryResult(
            channel_id=channel_id,
            channel_type=self.channel_type,
            success=ok,
            status_code=200 if ok else 500,
            error=None if ok else f"PowerShell toast failed ({proc.returncode}): {err_msg}",
            raw_response={"returncode": proc.returncode, "stdout": out_msg, "toast_xml": toast_xml},
        )


@register_channel
class CustomWebhookChannel(BaseChannel):
    """自定义通用 Webhook 渠道（支持自定义 HTTP 方法、Headers 与防破坏 JSON 字符串安全模板转义）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="custom_webhook",
        display_name="自定义 Webhook (Custom HTTP)",
        aliases=["webhook"],
        category="system",
        description="高度灵活的自定义 HTTP Webhook，支持 {{title}}/{{content}} 等模板变量与安全 JSON 转义。",
        supports_markdown=True,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="url", label="Webhook URL", field_type="text", required=True),
            ConfigFieldSpec(
                key="method",
                label="HTTP 方法",
                field_type="select",
                default="POST",
                options=[
                    {"label": "POST", "value": "POST"},
                    {"label": "PUT", "value": "PUT"},
                    {"label": "PATCH", "value": "PATCH"},
                    {"label": "GET", "value": "GET"},
                ],
            ),
            ConfigFieldSpec(
                key="headers",
                label="自定义请求头 (JSON)",
                field_type="textarea",
                required=False,
                placeholder='例如 {"Authorization": "Bearer xxx"}',
            ),
            ConfigFieldSpec(
                key="body_template",
                label="自定义请求体模板",
                field_type="textarea",
                required=False,
                placeholder='留空发送标准 JSON；支持 {{title}}, {{content}}, {{message}}, {{level}}, {{url}}, {{timestamp}}',
            ),
        ],
    )

    @staticmethod
    def render_body_template(
        template: str,
        msg: PushMessage,
        json_escape: bool = True,
    ) -> str:
        variables = {
            "id": msg.id,
            "title": msg.title or "",
            "message": msg.content or "",
            "content": msg.content or "",
            "plain_content": markdown_to_plain_text(msg.content),
            "level": msg.level.value,
            "format": msg.format.value,
            "url": msg.url or "",
            "source": msg.source or "",
            "timestamp": msg.created_at or "",
        }

        def _replacer(match: re.Match[str]) -> str:
            var_name = match.group(1).strip()
            raw_val = str(variables.get(var_name, match.group(0)))
            if var_name not in variables:
                return raw_val
            if json_escape:
                # Strip surrounding quotes from json.dumps to safely embed inside JSON strings
                return json.dumps(raw_val, ensure_ascii=False)[1:-1]
            return raw_val

        return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", _replacer, template)

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        url = str(
            config.get("url")
            or config.get("webhook_url")
            or config.get("custom_webhook_url")
            or ""
        ).strip()
        if not url:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error="Missing Custom Webhook URL",
            )

        method = str(
            config.get("method") or config.get("webhook_method") or "POST"
        ).strip().upper()

        raw_headers = config.get("headers") or config.get("webhook_headers")
        headers: Dict[str, str] = {}
        if isinstance(raw_headers, dict):
            headers = {str(k): str(v) for k, v in raw_headers.items()}
        elif isinstance(raw_headers, str) and raw_headers.strip():
            parsed_hdrs = json.loads(raw_headers)
            if isinstance(parsed_hdrs, dict):
                headers = {str(k): str(v) for k, v in parsed_hdrs.items()}

        body_template = str(
            config.get("body_template") or config.get("webhook_body_template") or ""
        )

        timeout = float(config.get("timeout", 10.0))
        async with self.get_http_client(client, timeout=timeout) as http:
            if method == "GET":
                params = {
                    "id": msg.id,
                    "title": msg.title,
                    "message": msg.content,
                    "level": msg.level.value,
                    "url": msg.url or "",
                }
                resp = await http.request("GET", url, params=params, headers=headers)
            elif body_template.strip():
                stripped_tpl = body_template.strip()
                ct_lower = next(
                    (v.lower() for k, v in headers.items() if k.lower() == "content-type"),
                    "",
                )
                is_json_tpl = stripped_tpl.startswith(("{", "[")) or "json" in ct_lower
                rendered_str = self.render_body_template(
                    body_template, msg, json_escape=is_json_tpl
                )
                if is_json_tpl and not ct_lower:
                    headers["Content-Type"] = "application/json; charset=utf-8"
                resp = await http.request(
                    method,
                    url,
                    content=rendered_str.encode("utf-8"),
                    headers=headers,
                )
            else:
                default_payload = {
                    "id": msg.id,
                    "title": msg.title,
                    "message": msg.content,
                    "content": msg.content,
                    "format": msg.format.value,
                    "level": msg.level.value,
                    "url": msg.url or "",
                    "tags": msg.tags,
                    "source": msg.source,
                    "timestamp": msg.created_at,
                    "extra": msg.extra,
                }
                resp = await http.request(
                    method, url, json=default_payload, headers=headers
                )

            body = self.safe_json(resp)
            ok = 200 <= resp.status_code < 300
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=ok,
                status_code=resp.status_code,
                error=None if ok else f"Custom Webhook HTTP {resp.status_code}: {body}",
                raw_response=body,
            )
