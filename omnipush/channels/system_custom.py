from __future__ import annotations

import asyncio
import base64
import html
import json
import os
import re
import smtplib
import subprocess
import sys
from email import encoders
from email.header import Header
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, Set, Tuple
from xml.sax.saxutils import escape as xml_escape

import httpx

from omnipush.channels.base import BaseChannel, register_channel
from omnipush.formatter import (
    append_media_fallback_links,
    markdown_to_html,
    markdown_to_plain_text,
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
        embedded_images: List[Tuple[str, bytes, str, str]] = []
        file_attachments: List[Tuple[bytes, str, str]] = []
        link_only_attachments: List[MediaAttachment] = []

        for idx, att in enumerate(msg.attachments or []):
            resolved = resolve_attachment_bytes(att)
            if resolved is None:
                link_only_attachments.append(att)
                continue
            raw_bytes, fname, mtype = resolved
            if att.kind == "image":
                safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", att.id or f"img{idx}")
                cid = f"cid_{idx}_{safe_id}@omnipush"
                embedded_images.append((cid, raw_bytes, fname, mtype))
            else:
                file_attachments.append((raw_bytes, fname, mtype))

        effective_content = (
            append_media_fallback_links(msg.content, link_only_attachments)
            if link_only_attachments
            else msg.content
        )

        plain_body = markdown_to_plain_text(effective_content)
        if msg.url:
            plain_body = f"{plain_body}\n\n查看详情: {msg.url}"

        embedded_cids = [(cid, fname) for cid, _, fname, _ in embedded_images]

        if msg.format == MessageFormat.HTML:
            html_body = effective_content
            if embedded_cids:
                cid_imgs = "".join(
                    f'<div style="margin:12px 0;"><img src="cid:{html.escape(cid, quote=True)}" '
                    f'alt="{html.escape(fname, quote=True)}" style="max-width:100%;height:auto;"/></div>'
                    for cid, fname in embedded_cids
                )
                html_body = f"{html_body}{cid_imgs}"
        else:
            html_body = markdown_to_html(
                title=msg.title or "系统通知",
                md_text=effective_content,
                level=msg.level,
                url=msg.url,
                embedded_cids=embedded_cids or None,
            )

        # No binary attachments -> preserve exact multipart/alternative structure
        if not embedded_images and not file_attachments:
            mime_root = MIMEMultipart("alternative")
            mime_root["Subject"] = Header(msg.title or "系统通知", "utf-8")
            mime_root["From"] = formataddr(("OmniPush", sender))
            mime_root["To"] = ", ".join(receivers)
            # RFC 2046: attach plain text first, rich HTML second
            mime_root.attach(MIMEText(plain_body, "plain", "utf-8"))
            mime_root.attach(MIMEText(html_body, "html", "utf-8"))
            return mime_root

        alt_part = MIMEMultipart("alternative")
        alt_part.attach(MIMEText(plain_body, "plain", "utf-8"))
        alt_part.attach(MIMEText(html_body, "html", "utf-8"))

        def _attach_cid_images(container: MIMEMultipart) -> None:
            for cid, raw_bytes, fname, mtype in embedded_images:
                subtype = "png"
                if "/" in mtype and mtype.lower().startswith("image/"):
                    candidate = mtype.split("/", 1)[1].split(";", 1)[0].strip().lower()
                    if candidate:
                        subtype = candidate
                img_part = MIMEImage(raw_bytes, _subtype=subtype)
                img_part.add_header("Content-ID", f"<{cid}>")
                img_part.add_header("Content-Disposition", "inline", filename=fname)
                container.attach(img_part)

        if embedded_images and not file_attachments:
            mime_root = MIMEMultipart("related")
            mime_root.attach(alt_part)
            _attach_cid_images(mime_root)
        else:
            mime_root = MIMEMultipart("mixed")
            if embedded_images:
                related_part = MIMEMultipart("related")
                related_part.attach(alt_part)
                _attach_cid_images(related_part)
                mime_root.attach(related_part)
            else:
                mime_root.attach(alt_part)

            for raw_bytes, fname, mtype in file_attachments:
                if "/" in mtype:
                    maintype, subtype = mtype.split("/", 1)
                    maintype = maintype.strip() or "application"
                    subtype = subtype.split(";", 1)[0].strip() or "octet-stream"
                else:
                    maintype, subtype = "application", "octet-stream"
                file_part = MIMEBase(maintype, subtype)
                file_part.set_payload(raw_bytes)
                encoders.encode_base64(file_part)
                file_part.add_header("Content-Disposition", "attachment", filename=fname)
                mime_root.attach(file_part)

        mime_root["Subject"] = Header(msg.title or "系统通知", "utf-8")
        mime_root["From"] = formataddr(("OmniPush", sender))
        mime_root["To"] = ", ".join(receivers)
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
    """Windows 原生桌面系统通知渠道（自动注册 HKCU AppUserModelId + WinRT Toast XML 防注入 + UTF-16LE 安全执行 + 非 Windows 优雅降级）。"""

    # Self-contained 32x32 RGBA rounded OmniPush PNG icon for Windows Toast Action Center registration
    _OMNIPUSH_ICON_PNG_B64: ClassVar[str] = (
        "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAADiUlEQVR42u3XXQcVWwDH4T7FmFljXszMtveMeTEvpr7SEYlEIpFIJBKJRCKR"
        "Pl+3nce5PGbvPsA5i+fqf7F+i7mZO3f+P/86+1+/fm+sLMxMjAz0dLRcOHOioaaipCAnIyWQcPPyu/d//d7ZWFmYmRgZ6OlouXDmRENNRUlB"
        "TkZKICG+fyXi3oNfv++ys7GyMDMxMtDT0XLhzImGmoqSgpyMlEBCTPTgIOLeQwHsbKwszEyMDPR0tFw4c6KhpqKkICcjJZAQEz08CngkgJ2N"
        "lYWZiZGBno6WC2dOXDuZLSWQEBM9Ogp4LICdjZWFmYmRgZ6Olgvnx9cv/yfAnhJIiIkeHwU8EcDOxsrCzMTIQE9Hy4Xzk+sBuS0jJZAQEz05"
        "CngqgJ2NlYWZiZGBno6Wy9Pbr8/tGSmBhJjo6VHAMwHsbKwszEyMDPR0tFyeXQ8obDkZKYGEmOjZUcBzAexsrCzMTIwM9HS0XJ7fCLDlZKQE"
        "EmKi50cBLwSws7GyMDMxMtDT0b64fnlpK8jJSAkkxEQvjgJeCmBnY2VhZmJkoKejfXkjwFaQk5ESSIiJXh4FvBLAzsbKwszEyEBP9+r2x1fa"
        "C3IyUgIJMdGro4DXAtjZWFmYmRgZ6OleXw+obCUFORkpgYSY6PVRwBsB7GysLMxMjAz0b26/vrKXFORkpAQSYqI3RwFvBbCzsbIwMzEy0L+9"
        "HlDbKkoKcjJSAgkx0dujgHcC2NlYWZiZGBne3X59ba8oKcjJSAkkxETvjgLeC2BnY2VhZmJkeH89oLHVVJQU5GSkBBJiovdHAR8EsLOxsjAz"
        "MTJ8uBFgq6koKcjJSAkkxEQfjgI+CmBnY2VhZmL8eP3yk62hpqKkICcjJZAQE308CvgkgJ2NlYWZifHTjQBbQ01FSUFORkogISb6dBTwWQA7"
        "GysLM9Pn2x/fyd5QU1FSkJOREkiIiT4fBXwRwM7GysLM9OV6wNl2oqGmoqQgJyMlkBATfTkK+CqAnY2Vhfnr7def7ScaaipKCnIyUgIJMdHX"
        "o4BvAtjZWFmYmRgZ6OlouXDmRENNRUlBTkZKICEm+nYU8F0AOxsrCzMTIwM9HS0XzpxoqKkoKcjJSAkkxETfr/wb3P0hgI2VhZmJkYGejpYL"
        "Z0401FSUFORkpAQS4h9/+DvafwpgZWFmYmSgp6PlwpkTDTUVJQU5GSmB5OcfLv9Pnr8BxLGpCMufW5UAAAAASUVORK5CYII="
    )
    _REGISTERED_AUMIDS: ClassVar[Set[str]] = set()
    _XML_ILLEGAL_CTRL_RE: ClassVar[re.Pattern[str]] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="desktop_toast",
        display_name="桌面原生通知 (Desktop Toast)",
        aliases=["toast", "windows_toast"],
        category="system",
        description="Windows WinRT 系统通知中心原生弹窗，自动注册应用通知标识，内置 XML 防注入、超时保护及跨平台降级。",
        supports_markdown=False,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(key="app_id", label="应用标识 (AppId)", field_type="text", default="OmniPush"),
            ConfigFieldSpec(key="sound", label="播放提示音", field_type="boolean", default=True),
            ConfigFieldSpec(key="timeout_seconds", label="执行超时秒数", field_type="number", default=12),
            ConfigFieldSpec(key="dry_run", label="演练模式 (Dry Run)", field_type="boolean", default=False),
        ],
    )

    @classmethod
    def escape_xml_strict(cls, val: str) -> str:
        """Strip XML-illegal control chars and escape &, <, >, ", ' for strict WinRT Toast XML safety."""
        cleaned = cls._XML_ILLEGAL_CTRL_RE.sub("", str(val or ""))
        return xml_escape(
            cleaned,
            entities={'"': "&quot;", "'": "&apos;"},
        )

    @classmethod
    def build_toast_xml(
        cls,
        title: str,
        body: str,
        sound: bool = True,
        url: Optional[str] = None,
    ) -> str:
        safe_title = cls.escape_xml_strict(title or "OmniPush")[:128]
        safe_body = cls.escape_xml_strict(body)[:512]
        audio_node = (
            '<audio src="ms-winsoundevent:Notification.Default"/>'
            if sound
            else '<audio silent="true"/>'
        )
        toast_open = "<toast>"
        raw_url = str(url or "").strip()
        if raw_url.lower().startswith(("http://", "https://")):
            safe_url = cls.escape_xml_strict(raw_url)
            toast_open = f'<toast activationType="protocol" launch="{safe_url}">'
        return (
            f"{toast_open}"
            "<visual><binding template=\"ToastGeneric\">"
            f"<text>{safe_title}</text>"
            f"<text>{safe_body}</text>"
            "</binding></visual>"
            f"{audio_node}"
            "</toast>"
        )

    @classmethod
    def ensure_windows_aumid_registered(cls, app_id: str) -> Optional[str]:
        """Register HKCU\\Software\\Classes\\AppUserModelId\\<app_id> on Windows 10/11.

        Windows 10 (1903+) and Windows 11 silently drop WinRT toast banners from
        unpackaged Win32 processes whose AUMID is neither registered in HKCU
        AppUserModelId nor backed by a Start Menu shortcut. Registering under HKCU
        requires no admin privileges and enables banners + Action Center immediately.
        """
        cleaned_id = str(app_id or "OmniPush").strip() or "OmniPush"
        if cleaned_id in cls._REGISTERED_AUMIDS:
            return None
        # Skip registry creation for path-like/built-in AUMIDs (e.g. {GUID}\...\powershell.exe)
        if any(ch in cleaned_id for ch in ("\\", "/", "\x00")):
            return None
        try:
            import winreg  # type: ignore[import-not-found]
        except ImportError:
            return None

        icon_path_str = ""
        try:
            base_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "OmniPush"
            base_dir.mkdir(parents=True, exist_ok=True)
            icon_file = base_dir / "omnipush.png"
            if not icon_file.is_file() or icon_file.stat().st_size == 0:
                icon_file.write_bytes(base64.b64decode(cls._OMNIPUSH_ICON_PNG_B64))
            icon_path_str = str(icon_file)
        except OSError:
            icon_path_str = ""

        display_name = "OmniPush" if cleaned_id in ("OmniPush", "io.omnipush.desktop") else cleaned_id
        reg_subkey = rf"Software\Classes\AppUserModelId\{cleaned_id}"
        try:
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                reg_subkey,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, display_name)
                if icon_path_str:
                    winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, icon_path_str)
                winreg.SetValueEx(key, "IconBackgroundColor", 0, winreg.REG_SZ, "FF18181B")
                winreg.SetValueEx(key, "ShowInSettings", 0, winreg.REG_DWORD, 1)
            cls._REGISTERED_AUMIDS.add(cleaned_id)
        except OSError:
            return None
        return icon_path_str or None

    @staticmethod
    def build_powershell_script(toast_xml: str, app_id: str) -> str:
        """Build an injection-proof PowerShell WinRT toast script using UTF-8 Base64 payloads."""
        xml_b64 = base64.b64encode(toast_xml.encode("utf-8")).decode("ascii")
        app_b64 = base64.b64encode(app_id.encode("utf-8")).decode("ascii")
        return (
            "$ErrorActionPreference = 'Stop'; "
            "$ProgressPreference = 'SilentlyContinue'; "
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; "
            f"$xmlText = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{xml_b64}')); "
            f"$appId = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{app_b64}')); "
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
            "$xml.LoadXml($xmlText); "
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
            "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId); "
            "$setting = [string]$notifier.Setting; "
            "Write-Output ('OMNIPUSH_TOAST_SETTING=' + $setting); "
            "if ($setting -and $setting -ne 'Enabled') { exit 2 }; "
            "$notifier.Show($toast); "
            "Start-Sleep -Milliseconds 150;"
        )

    @staticmethod
    def _explain_windows_setting(setting: str) -> str:
        explanations = {
            "DisabledForUser": "Windows 系统全局通知已关闭，请打开「Windows 设置 → 系统 → 通知和操作」开启“获取来自应用和其他发送者的通知”",
            "DisabledForApplication": "Windows 已关闭 OmniPush 的单独通知权限，请在「Windows 设置 → 系统 → 通知和操作 → OmniPush」中重新开启",
            "DisabledByGroupPolicy": "当前 Windows 组策略禁止弹出桌面通知",
            "DisabledByManifest": "当前应用清单禁用了桌面通知",
        }
        return explanations.get(
            setting,
            f"Windows 通知服务当前拒绝弹出桌面提醒（状态：{setting}）",
        )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        app_id_raw = str(config.get("app_id") or "OmniPush").strip() or "OmniPush"
        sound = bool(config.get("sound", True))
        dry_run = bool(config.get("dry_run", False))
        raw_timeout = config.get("timeout_seconds", 12.0)
        try:
            timeout_seconds = max(0.5, float(raw_timeout if raw_timeout not in (None, "") else 12.0))
        except (TypeError, ValueError):
            timeout_seconds = 12.0

        plain_body = markdown_to_plain_text(msg.content)
        toast_xml = self.build_toast_xml(msg.title, plain_body, sound=sound, url=msg.url)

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

        # Ensure AUMID is registered in HKCU so Windows 10/11 actually shows the banner
        self.ensure_windows_aumid_registered(app_id_raw)

        ps_script = self.build_powershell_script(toast_xml, app_id_raw)
        encoded_cmd = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")

        exec_kwargs: Dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }
        if os.name == "nt":
            create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if create_no_window:
                exec_kwargs["creationflags"] = create_no_window

        proc = await asyncio.create_subprocess_exec(
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded_cmd,
            **exec_kwargs,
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

        err_msg = stderr.decode("utf-8", errors="replace").strip()
        out_msg = stdout.decode("utf-8", errors="replace").strip()
        if err_msg.startswith("#< CLIXML"):
            err_msg = ""

        toast_setting = ""
        for line in out_msg.splitlines():
            if line.startswith("OMNIPUSH_TOAST_SETTING="):
                toast_setting = line.split("=", 1)[1].strip()
                break

        if toast_setting and toast_setting != "Enabled":
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                status_code=403,
                error=self._explain_windows_setting(toast_setting),
                raw_response={
                    "returncode": proc.returncode,
                    "stdout": out_msg,
                    "toast_setting": toast_setting,
                    "toast_xml": toast_xml,
                },
            )

        ok = proc.returncode == 0
        return ChannelDeliveryResult(
            channel_id=channel_id,
            channel_type=self.channel_type,
            success=ok,
            status_code=200 if ok else 500,
            error=None if ok else f"PowerShell toast failed ({proc.returncode}): {err_msg or out_msg}",
            raw_response={
                "returncode": proc.returncode,
                "stdout": out_msg,
                "toast_setting": toast_setting or "Enabled",
                "toast_xml": toast_xml,
            },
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
                    "extra": {
                        k: v
                        for k, v in (msg.extra or {}).items()
                        if not str(k).startswith("_")
                    },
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


@register_channel
class VoiceSmsWebhookChannel(BaseChannel):
    """强触达语音电话 / 短信 Webhook 渠道（内置 Spug、PushPlus 语音、Twilio、SmsForwarder 及自定义模板预设）。"""

    spec: ClassVar[ChannelSpec] = ChannelSpec(
        channel_type="voice_sms_webhook",
        display_name="语音电话 / 短信 Webhook (Voice & SMS)",
        aliases=["voice_sms", "phone_call", "sms_webhook", "spug_voice"],
        category="system",
        description="可选强触达语音电话与短信 Webhook 通道，纯 HTTP 对接 Spug 语音、PushPlus 语音、Twilio、SmsForwarder 或自定义模板。",
        supports_markdown=False,
        supports_rich_card=False,
        config_fields=[
            ConfigFieldSpec(
                key="preset",
                label="供应商预设 (Preset)",
                field_type="select",
                required=True,
                default="spug_voice",
                options=[
                    {"label": "Spug 语音/短信助手 (spug_voice)", "value": "spug_voice"},
                    {"label": "PushPlus 语音电话 (pushplus_voice)", "value": "pushplus_voice"},
                    {"label": "Twilio 语音/短信 (twilio_call)", "value": "twilio_call"},
                    {"label": "SmsForwarder 短信转发器 (sms_forwarder)", "value": "sms_forwarder"},
                    {"label": "自定义模板 (custom_template)", "value": "custom_template"},
                ],
            ),
            ConfigFieldSpec(
                key="url",
                label="Webhook / 接口地址 (URL)",
                field_type="text",
                required=False,
                placeholder="例如 https://push.spug.cc/send/xxx（pushplus_voice/twilio_call 可留空使用官方地址）",
            ),
            ConfigFieldSpec(
                key="token",
                label="鉴权密钥 / Token / Auth Token",
                field_type="password",
                required=False,
            ),
            ConfigFieldSpec(
                key="phone",
                label="接收手机号 (Phone)",
                field_type="text",
                required=False,
                placeholder="例如 13800138000 或 +8613800138000",
            ),
            ConfigFieldSpec(
                key="account_sid",
                label="Twilio Account SID（仅 Twilio 需要）",
                field_type="text",
                required=False,
            ),
            ConfigFieldSpec(
                key="from_number",
                label="Twilio 主叫号码 From（仅 Twilio 需要）",
                field_type="text",
                required=False,
                placeholder="例如 +15017122661",
            ),
            ConfigFieldSpec(
                key="template",
                label="自定义请求模板（仅 custom_template 使用）",
                field_type="textarea",
                required=False,
                placeholder='支持 {title} {content} {phone} {level}，例如 {"phone": "{phone}", "title": "{title}", "content": "{content}"}',
            ),
        ],
    )

    @staticmethod
    def render_template(
        template: str,
        *,
        title: str,
        content: str,
        phone: str,
        level: str,
        url: str = "",
        json_escape: bool = True,
    ) -> str:
        variables = {
            "title": title,
            "content": content,
            "message": content,
            "phone": phone,
            "level": level,
            "url": url,
        }

        def _replacer(match: re.Match[str]) -> str:
            var_name = (match.group(1) or match.group(2) or "").strip()
            if var_name not in variables:
                return match.group(0)
            raw_val = str(variables[var_name])
            if json_escape:
                return json.dumps(raw_val, ensure_ascii=False)[1:-1]
            return raw_val

        return re.sub(
            r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}|\{\s*([a-zA-Z0-9_]+)\s*\}",
            _replacer,
            template,
        )

    async def _do_send(
        self,
        msg: PushMessage,
        config: Dict[str, Any],
        client: Optional[httpx.AsyncClient],
        channel_id: str,
    ) -> ChannelDeliveryResult:
        preset = str(config.get("preset") or "spug_voice").strip().lower()
        url = str(config.get("url") or config.get("webhook_url") or "").strip()
        token = str(config.get("token") or "").strip()
        phone = str(config.get("phone") or "").strip()
        title = msg.title or "紧急告警"

        effective_content = (
            append_media_fallback_links(msg.content, msg.attachments)
            if msg.attachments
            else msg.content
        )
        plain_content = markdown_to_plain_text(effective_content)
        timeout = float(config.get("timeout", 15.0))

        async with self.get_http_client(client, timeout=timeout) as http:
            if preset == "spug_voice":
                if not url:
                    return ChannelDeliveryResult(
                        channel_id=channel_id,
                        channel_type=self.channel_type,
                        success=False,
                        error="Missing Spug voice webhook URL",
                    )
                payload: Dict[str, Any] = {
                    "title": title,
                    "content": plain_content,
                }
                if phone:
                    payload["targets"] = phone
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                resp = await http.post(url, json=payload, headers=headers)
                body = self.safe_json(resp)
                ok = 200 <= resp.status_code < 300 and (
                    not isinstance(body, dict)
                    or body.get("code", 200) in (0, 200)
                )
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"Spug voice webhook error: {body}",
                    raw_response=body,
                )

            if preset == "pushplus_voice":
                if not token:
                    return ChannelDeliveryResult(
                        channel_id=channel_id,
                        channel_type=self.channel_type,
                        success=False,
                        error="Missing PushPlus token for pushplus_voice preset",
                    )
                target_url = url or "https://www.pushplus.plus/send"
                payload = {
                    "token": token,
                    "title": title,
                    "content": plain_content,
                    "channel": "voice",
                }
                if phone:
                    payload["phone"] = phone
                resp = await http.post(target_url, json=payload)
                body = self.safe_json(resp)
                ok = resp.status_code == 200 and (
                    not isinstance(body, dict) or body.get("code", 200) == 200
                )
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"PushPlus voice error: {body}",
                    raw_response=body,
                )

            if preset == "twilio_call":
                account_sid = str(config.get("account_sid") or "").strip()
                from_number = str(config.get("from_number") or "").strip()
                if not (account_sid and token and phone and from_number):
                    return ChannelDeliveryResult(
                        channel_id=channel_id,
                        channel_type=self.channel_type,
                        success=False,
                        error="Missing Twilio account_sid, token, phone, or from_number",
                    )
                target_url = (
                    url
                    or f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Calls.json"
                )
                if "/messages" in target_url.lower():
                    form_data = {
                        "To": phone,
                        "From": from_number,
                        "Body": f"【{title}】{plain_content}",
                    }
                else:
                    say_text = xml_escape(f"{title}。{plain_content}"[:500])
                    form_data = {
                        "To": phone,
                        "From": from_number,
                        "Twiml": f'<Response><Say language="zh-CN">{say_text}</Say></Response>',
                    }
                resp = await http.post(
                    target_url,
                    data=form_data,
                    auth=httpx.BasicAuth(account_sid, token),
                )
                body = self.safe_json(resp)
                ok = 200 <= resp.status_code < 300
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"Twilio API error ({resp.status_code}): {body}",
                    raw_response=body,
                )

            if preset == "sms_forwarder":
                if not url:
                    return ChannelDeliveryResult(
                        channel_id=channel_id,
                        channel_type=self.channel_type,
                        success=False,
                        error="Missing SmsForwarder webhook URL",
                    )
                sim_slot = int(config.get("sim_slot", 1))
                payload = {
                    "data": {
                        "sim_slot": sim_slot,
                        "phone_numbers": phone,
                        "msg_content": f"【{title}】{plain_content}",
                    }
                }
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                resp = await http.post(url, json=payload, headers=headers)
                body = self.safe_json(resp)
                ok = 200 <= resp.status_code < 300 and (
                    not isinstance(body, dict)
                    or body.get("code", 200) in (0, 200)
                )
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"SmsForwarder webhook error: {body}",
                    raw_response=body,
                )

            if preset == "custom_template":
                if not url:
                    return ChannelDeliveryResult(
                        channel_id=channel_id,
                        channel_type=self.channel_type,
                        success=False,
                        error="Missing custom voice/SMS webhook URL",
                    )
                template = str(config.get("template") or "").strip()
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                if template:
                    is_json_tpl = template.startswith(("{", "["))
                    rendered = self.render_template(
                        template,
                        title=title,
                        content=plain_content,
                        phone=phone,
                        level=msg.level.value,
                        url=msg.url or "",
                        json_escape=is_json_tpl,
                    )
                    if is_json_tpl:
                        headers["Content-Type"] = "application/json; charset=utf-8"
                    else:
                        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=utf-8"
                    resp = await http.post(
                        url, content=rendered.encode("utf-8"), headers=headers
                    )
                else:
                    default_payload = {
                        "title": title,
                        "content": plain_content,
                        "phone": phone,
                        "level": msg.level.value,
                    }
                    resp = await http.post(url, json=default_payload, headers=headers)

                body = self.safe_json(resp)
                ok = 200 <= resp.status_code < 300
                return ChannelDeliveryResult(
                    channel_id=channel_id,
                    channel_type=self.channel_type,
                    success=ok,
                    status_code=resp.status_code,
                    error=None if ok else f"Voice/SMS custom webhook error ({resp.status_code}): {body}",
                    raw_response=body,
                )

            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type=self.channel_type,
                success=False,
                error=f"Unsupported voice_sms_webhook preset: {preset}",
            )
