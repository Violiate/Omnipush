from __future__ import annotations

import hmac
import html
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union

from omnipush.channels import resolve_channel_type
from omnipush.models import ChannelInstance, TopicItem, TopicSubscriber
from omnipush.net_utils import (
    detect_lan_ipv4,
    extract_url_port,
    resolve_external_base_url,
)
from omnipush.storage import OmniPushStorage

if TYPE_CHECKING:
    from omnipush.engine import OmniPushEngine

_SLUG_CLEAN_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _normalize_slug(slug: str) -> str:
    cleaned = _SLUG_CLEAN_RE.sub("-", str(slug or "").strip()).strip("-")
    if not cleaned:
        raise ValueError("Topic slug must be a non-empty alphanumeric/dash string.")
    return cleaned


class TopicManager:
    """
    Pub/Sub broadcast topic manager with optional public self-subscription
    and one-click token-based unsubscription.
    """

    DEFAULT_BASE_URL = "http://127.0.0.1:8765"

    def __init__(
        self,
        storage: OmniPushStorage,
        engine: Optional[OmniPushEngine] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine

    def resolve_base_url(self, base_url: str = "") -> str:
        ext = resolve_external_base_url(self.storage, base_url)
        if ext:
            return ext
        lan_ip = detect_lan_ipv4()
        if lan_ip:
            port = extract_url_port(base_url, self.DEFAULT_BASE_URL, default=8765)
            return f"http://{lan_ip}:{port}"
        return ""

    # ------------------------------------------------------------------
    # CRUD Wrappers
    # ------------------------------------------------------------------
    def save_topic(self, topic: Union[TopicItem, Dict[str, Any]]) -> TopicItem:
        item = (
            topic.model_copy(deep=True)
            if isinstance(topic, TopicItem)
            else TopicItem.model_validate(topic)
        )
        normalized_slug = _normalize_slug(item.slug)
        if normalized_slug != item.slug:
            item = item.model_copy(update={"slug": normalized_slug})
        return self.storage.save_topic(item)

    def get_topic(self, slug: str) -> Optional[TopicItem]:
        key = str(slug or "").strip()
        if not key:
            return None
        return self.storage.get_topic(key)

    def list_topics(self) -> List[TopicItem]:
        return self.storage.list_topics()

    def delete_topic(self, slug: str) -> bool:
        key = str(slug or "").strip()
        if not key:
            return False
        return self.storage.delete_topic(key)

    def list_subscribers(
        self, slug: Optional[str] = None, enabled_only: bool = False
    ) -> List[TopicSubscriber]:
        return self.storage.list_topic_subscribers(
            topic_slug=slug, enabled_only=enabled_only
        )

    def get_subscriber(self, sub_id: str) -> Optional[TopicSubscriber]:
        return self.storage.get_topic_subscriber(sub_id)

    def get_subscriber_by_token(self, token: str) -> Optional[TopicSubscriber]:
        return self.storage.get_topic_subscriber_by_token(token)

    def delete_subscriber(self, sub_id: str) -> bool:
        return self.storage.delete_topic_subscriber(sub_id)

    # ------------------------------------------------------------------
    # Subscribe / Unsubscribe / Fan-out Channel Resolution
    # ------------------------------------------------------------------
    def subscribe(
        self,
        slug: str,
        channel_type: str,
        config: Dict[str, Any],
        subscriber_name: str = "",
        invite_code: Optional[str] = None,
        require_public: bool = False,
    ) -> TopicSubscriber:
        """
        Register a new subscriber endpoint under topic `slug`.

        - Verifies topic exists and is enabled.
        - When `require_public=True`, requires `topic.allow_public_subscribe` and checks
          `topic.invite_code` (if configured) using constant-time `hmac.compare_digest`.
        - Normalizes and validates `channel_type` via `resolve_channel_type`.
        """
        topic = self.get_topic(slug)
        if topic is None:
            raise KeyError(f"Topic '{slug}' not found.")
        if not topic.enabled:
            raise PermissionError(f"Topic '{slug}' is disabled.")

        if require_public:
            if not topic.allow_public_subscribe:
                raise PermissionError(
                    f"Public subscription is disabled for topic '{slug}'."
                )
            expected_code = str(topic.invite_code or "").strip()
            if expected_code:
                provided_code = str(invite_code or "").strip()
                if not provided_code or not hmac.compare_digest(
                    provided_code.encode("utf-8"), expected_code.encode("utf-8")
                ):
                    raise PermissionError("Invalid or missing invite code.")

        canonical_type = resolve_channel_type(str(channel_type or "").strip())
        if canonical_type is None:
            raise ValueError(f"Unsupported channel_type: '{channel_type}'")

        clean_config = dict(config) if isinstance(config, dict) else {}
        sub = TopicSubscriber(
            topic_slug=topic.slug,
            subscriber_name=str(subscriber_name or "").strip(),
            channel_type=canonical_type,
            config=clean_config,
            enabled=True,
        )
        return self.storage.save_topic_subscriber(sub)

    def unsubscribe_by_token(self, token: str) -> Optional[TopicSubscriber]:
        """Remove a subscriber by its unique `unsubscribe_token`."""
        cleaned = str(token or "").strip()
        if not cleaned:
            return None
        return self.storage.delete_topic_subscriber_by_token(cleaned)

    def build_subscriber_channels(
        self, slug: str, base_url: str = ""
    ) -> List[Tuple[ChannelInstance, str]]:
        """
        Build temporary `(ChannelInstance, unsubscribe_url)` pairs for all enabled
        subscribers under an enabled topic `slug`.
        """
        topic = self.get_topic(slug)
        if topic is None or not topic.enabled:
            return []

        resolved_base = self.resolve_base_url(base_url)
        subs = self.storage.list_topic_subscribers(topic_slug=topic.slug, enabled_only=True)
        targets: List[Tuple[ChannelInstance, str]] = []
        for sub in subs:
            ch_inst = ChannelInstance(
                id=f"topic_{sub.id}",
                channel_type=sub.channel_type,
                name=sub.subscriber_name or sub.channel_type,
                enabled=True,
                config=dict(sub.config),
            )
            unsub_url = f"{resolved_base}/unsubscribe/{sub.unsubscribe_token}"
            targets.append((ch_inst, unsub_url))
        return targets


def render_subscribe_html(
    topic: Optional[TopicItem],
    success_msg: str = "",
    error_msg: str = "",
    unsub_url: str = "",
) -> str:
    """
    Render a standalone, offline, mobile-friendly public subscription page for `/subscribe/{slug}`.
    Supports Bark, SMTP/Email, Feishu, DingTalk, WeCom Webhook, and Custom Webhook,
    plus optional invite code verification.
    """
    if topic is None:
        return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>订阅频道不存在 - OmniPush</title>
  <style>
    *{box-sizing:border-box;}
    body{margin:0;padding:24px 16px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;display:flex;justify-content:center;align-items:center;min-height:85vh;}
    .card{max-width:420px;width:100%;background:#fff;border-radius:14px;padding:32px 24px;text-align:center;box-shadow:0 2px 10px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}
    h1{font-size:17px;font-weight:620;margin:0 0 8px;}
    p{font-size:13.5px;color:#71717a;margin:0;line-height:1.6;}
  </style>
</head>
<body>
  <div class="card">
    <h1>订阅频道不存在</h1>
    <p>请确认订阅链接是否正确，或联系频道创建者核实。</p>
  </div>
</body>
</html>"""

    safe_slug = html.escape(topic.slug, quote=True)
    safe_title = html.escape(topic.title or topic.slug, quote=True)
    safe_desc = html.escape(topic.description or "订阅后，本频道的最新通知将自动发到你选择的接收方式。", quote=True)

    if not topic.enabled or not topic.allow_public_subscribe:
        reason = (
            "该频道当前已暂停，暂时不能新订阅。"
            if not topic.enabled
            else "该频道未开启公开自助订阅，请联系管理员帮你添加。"
        )
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>{safe_title} - OmniPush 频道订阅</title>
  <style>
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:24px 16px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;display:flex;justify-content:center;align-items:center;min-height:85vh;}}
    .card{{max-width:440px;width:100%;background:#fff;border-radius:14px;padding:28px 24px;text-align:center;box-shadow:0 2px 10px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}}
    h1{{font-size:18px;font-weight:640;margin:0 0 8px;}}
    p{{font-size:13.5px;color:#71717a;margin:0;line-height:1.6;}}
  </style>
</head>
<body>
  <div class="card">
    <h1>{safe_title}</h1>
    <p>{html.escape(reason, quote=True)}</p>
  </div>
</body>
</html>"""

    banners: List[str] = []
    if success_msg:
        unsub_part = ""
        if unsub_url:
            safe_unsub = html.escape(unsub_url, quote=True)
            unsub_part = (
                f'<div class="unsub-hint">专属退订链接（建议收藏）：'
                f'<a href="{safe_unsub}">{safe_unsub}</a></div>'
            )
        banners.append(
            f'<div class="banner-msg banner-ok"><strong>✓ {html.escape(success_msg, quote=True)}</strong>{unsub_part}</div>'
        )
    if error_msg:
        banners.append(
            f'<div class="banner-msg banner-err"><strong>! {html.escape(error_msg, quote=True)}</strong></div>'
        )
    banners_html = "\n      ".join(banners)

    invite_field_html = ""
    if topic.invite_code and str(topic.invite_code).strip():
        invite_field_html = """
        <div class="field-group">
          <label for="invite_code">订阅邀请码 <span class="req">*</span></label>
          <input id="invite_code" name="invite_code" type="text" required placeholder="请输入管理员提供的邀请码"/>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>订阅「{safe_title}」 - OmniPush</title>
  <style>
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:20px 14px 42px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;-webkit-font-smoothing:antialiased;}}
    .container{{max-width:490px;margin:0 auto;background:#ffffff;border-radius:14px;overflow:hidden;box-shadow:0 2px 12px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}}
    .header{{padding:16px 20px;background:#09090b;color:#f4f4f6;display:flex;justify-content:space-between;align-items:center;gap:10px;}}
    .brand{{font-size:12px;font-weight:600;letter-spacing:0.04em;color:#a1a1aa;}}
    .slug-pill{{font-family:Consolas,Menlo,monospace;font-size:11.5px;padding:3px 9px;border-radius:6px;background:rgba(255,255,255,0.12);color:#fafafa;}}
    .content{{padding:22px 20px;}}
    .title{{font-size:19px;font-weight:640;margin:0 0 8px;line-height:1.35;}}
    .desc{{font-size:13.5px;color:#52525b;margin:0 0 18px;line-height:1.6;}}
    .banner-msg{{border-radius:9px;padding:12px 14px;font-size:13px;line-height:1.6;margin-bottom:16px;word-break:break-all;}}
    .banner-ok{{background:#ecfdf5;border:1px solid #a7f3d0;color:#065f46;}}
    .banner-err{{background:#fef2f2;border:1px solid #fecaca;color:#991b1b;}}
    .unsub-hint{{margin-top:6px;font-size:12px;}}
    .unsub-hint a{{color:#047857;text-decoration:underline;}}
    .field-group{{margin-bottom:14px;}}
    .field-group label{{display:block;font-size:12.5px;font-weight:580;color:#3f3f46;margin-bottom:5px;}}
    .req{{color:#dc2626;}}
    input,select{{width:100%;border:1px solid rgba(9,9,11,0.15);border-radius:8px;padding:9.5px 11px;font-size:13.5px;font-family:inherit;background:#fff;color:#09090b;outline:none;transition:border-color 0.14s;}}
    input:focus,select:focus{{border-color:#09090b;}}
    .hint{{font-size:11.5px;color:#71717a;margin-top:4px;line-height:1.45;}}
    .channel-panel{{display:none;background:#fafafa;border:1px solid rgba(9,9,11,0.07);border-radius:10px;padding:14px;margin-bottom:16px;}}
    .channel-panel.active{{display:block;}}
    .btn-submit{{width:100%;padding:12px 16px;border-radius:9px;border:none;background:#09090b;color:#fafafa;font-size:14.5px;font-weight:600;cursor:pointer;transition:background 0.14s;}}
    .btn-submit:hover{{background:#27272a;}}
    .footer{{padding:11px 20px;background:#fafafa;border-top:1px solid rgba(9,9,11,0.06);font-size:11.5px;color:#a1a1aa;text-align:center;}}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div class="brand">OmniPush &bull; 频道订阅</div>
      <div class="slug-pill">#{safe_slug}</div>
    </div>
    <div class="content">
      <h1 class="title">{safe_title}</h1>
      <p class="desc">{safe_desc}</p>
      {banners_html}
      <form method="post" action="/subscribe/{safe_slug}" id="subscribe-form">
        <div class="field-group">
          <label for="subscriber_name">你的称呼 / 备注（选填）</label>
          <input id="subscriber_name" name="subscriber_name" type="text" placeholder="例如：张三的手机"/>
        </div>
        {invite_field_html}
        <div class="field-group">
          <label for="channel_type">选择接收方式 <span class="req">*</span></label>
          <select id="channel_type" name="channel_type" onchange="switchChannelPanel(this.value)">
            <option value="bark">Bark（苹果手机推送）</option>
            <option value="smtp">电子邮箱（SMTP）</option>
            <option value="feishu">飞书群机器人</option>
            <option value="dingtalk">钉钉群机器人</option>
            <option value="wecom_webhook">企业微信群机器人</option>
            <option value="custom_webhook">自定义通知网址 (Webhook)</option>
          </select>
        </div>

        <div class="channel-panel active" data-panel="bark">
          <div class="field-group">
            <label for="bark_key">Bark 推送密钥 (Key) <span class="req">*</span></label>
            <input id="bark_key" name="key" type="text" placeholder="输入 Bark App 里的推送 Key"/>
          </div>
          <div class="field-group" style="margin-bottom:0;">
            <label for="bark_server">Bark 服务器地址（一般不用改）</label>
            <input id="bark_server" name="server" type="text" placeholder="默认 https://api.day.app"/>
          </div>
        </div>

        <div class="channel-panel" data-panel="smtp">
          <div class="field-group">
            <label for="smtp_receivers">收件邮箱 <span class="req">*</span></label>
            <input id="smtp_receivers" name="receivers" type="email" placeholder="you@example.com"/>
          </div>
          <div class="field-group">
            <label for="smtp_host">发件邮箱服务器 <span class="req">*</span></label>
            <input id="smtp_host" name="mail_host" type="text" placeholder="如 smtp.qq.com 或 smtp.gmail.com"/>
          </div>
          <div class="field-group">
            <label for="smtp_port">邮箱端口</label>
            <input id="smtp_port" name="mail_port" type="number" value="465"/>
          </div>
          <div class="field-group">
            <label for="smtp_user">发件人邮箱账号 <span class="req">*</span></label>
            <input id="smtp_user" name="mail_user" type="text" placeholder="bot@example.com"/>
          </div>
          <div class="field-group" style="margin-bottom:0;">
            <label for="smtp_pass">邮箱授权码 / 密码 <span class="req">*</span></label>
            <input id="smtp_pass" name="mail_pass" type="password" placeholder="邮箱授权码"/>
          </div>
        </div>

        <div class="channel-panel" data-panel="feishu">
          <div class="field-group">
            <label for="feishu_token">飞书机器人地址或密钥 <span class="req">*</span></label>
            <input id="feishu_token" name="token" type="text" placeholder="粘贴飞书群机器人地址或密钥"/>
          </div>
          <div class="field-group" style="margin-bottom:0;">
            <label for="feishu_secret">签名密钥（选填）</label>
            <input id="feishu_secret" name="secret" type="password" placeholder="开启签名校验时填写"/>
          </div>
        </div>

        <div class="channel-panel" data-panel="dingtalk">
          <div class="field-group">
            <label for="dingtalk_token">钉钉机器人密钥 (Token) <span class="req">*</span></label>
            <input id="dingtalk_token" name="token" type="text" placeholder="粘贴钉钉群机器人的 access_token"/>
          </div>
          <div class="field-group" style="margin-bottom:0;">
            <label for="dingtalk_secret">加签密钥（选填）</label>
            <input id="dingtalk_secret" name="secret" type="password" placeholder="SEC..."/>
          </div>
        </div>

        <div class="channel-panel" data-panel="wecom_webhook">
          <div class="field-group" style="margin-bottom:0;">
            <label for="wecom_key">企业微信群机器人密钥 (Key) <span class="req">*</span></label>
            <input id="wecom_key" name="key" type="text" placeholder="粘贴企微群机器人的 key"/>
          </div>
        </div>

        <div class="channel-panel" data-panel="custom_webhook">
          <div class="field-group">
            <label for="webhook_url">接收通知的网址 (URL) <span class="req">*</span></label>
            <input id="webhook_url" name="url" type="url" placeholder="https://your-service.example.com/hook"/>
          </div>
          <div class="field-group" style="margin-bottom:0;">
            <label for="webhook_method">请求方式</label>
            <select id="webhook_method" name="method">
              <option value="POST">POST</option>
              <option value="PUT">PUT</option>
            </select>
          </div>
        </div>

        <button type="submit" class="btn-submit">立即订阅本频道</button>
        <div class="hint">每条通知底部都会附带一键退订链接，你可以随时取消订阅。</div>
      </form>
    </div>
    <div class="footer">OmniPush 多人订阅频道</div>
  </div>
  <script>
    function switchChannelPanel(val) {{
      document.querySelectorAll('.channel-panel').forEach(function(panel) {{
        var active = panel.getAttribute('data-panel') === val;
        panel.classList.toggle('active', active);
        panel.querySelectorAll('input, select').forEach(function(el) {{
          el.disabled = !active;
        }});
      }});
    }}
    switchChannelPanel(document.getElementById('channel_type').value);
  </script>
</body>
</html>"""


def render_unsubscribe_html(sub: Optional[TopicSubscriber]) -> str:
    """
    Render a standalone, offline, mobile-friendly unsubscription confirmation page
    for `/unsubscribe/{token}`.
    """
    if sub is None:
        return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>退订链接无效 - OmniPush</title>
  <style>
    *{box-sizing:border-box;}
    body{margin:0;padding:24px 16px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;display:flex;justify-content:center;align-items:center;min-height:85vh;}
    .card{max-width:420px;width:100%;background:#fff;border-radius:14px;padding:32px 24px;text-align:center;box-shadow:0 2px 10px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}
    h1{font-size:17px;font-weight:620;margin:0 0 8px;}
    p{font-size:13.5px;color:#71717a;margin:0;line-height:1.6;}
  </style>
</head>
<body>
  <div class="card">
    <h1>退订链接无效或已完成退订</h1>
    <p>该订阅记录不存在或此前已退订，您不会再收到对应推送。</p>
  </div>
</body>
</html>"""

    safe_slug = html.escape(sub.topic_slug, quote=True)
    safe_name = html.escape(sub.subscriber_name or "订阅者", quote=True)
    safe_type = html.escape(sub.channel_type, quote=True)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <title>已退订「{safe_slug}」 - OmniPush</title>
  <style>
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:24px 16px;background:#f7f7f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:#09090b;display:flex;justify-content:center;align-items:center;min-height:85vh;}}
    .card{{max-width:440px;width:100%;background:#fff;border-radius:14px;padding:30px 24px;text-align:center;box-shadow:0 2px 12px rgba(9,9,11,0.05);border:1px solid rgba(9,9,11,0.08);}}
    .badge{{display:inline-flex;align-items:center;justify-content:center;width:46px;height:46px;border-radius:12px;background:#ecfdf5;color:#047857;font-size:22px;font-weight:700;margin-bottom:14px;}}
    h1{{font-size:18px;font-weight:640;margin:0 0 10px;}}
    p{{font-size:13.5px;color:#52525b;margin:0 0 14px;line-height:1.6;}}
    .meta{{background:#fafafa;border:1px solid rgba(9,9,11,0.07);border-radius:9px;padding:10px 14px;font-size:12.5px;color:#71717a;text-align:left;}}
    .meta div{{margin:4px 0;}}
    code{{font-family:Consolas,Menlo,monospace;font-size:12px;background:#f0f0f3;padding:1px 5px;border-radius:4px;color:#09090b;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="badge">✓</div>
    <h1>已成功退订主题</h1>
    <p>你的订阅已取消，之后不会再收到频道 <code>{safe_slug}</code> 的通知。</p>
    <div class="meta">
      <div>订阅频道：<code>{safe_slug}</code></div>
      <div>你的备注：<strong>{safe_name}</strong></div>
      <div>接收方式：<code>{safe_type}</code></div>
    </div>
  </div>
</body>
</html>"""


__all__ = [
    "TopicManager",
    "render_subscribe_html",
    "render_unsubscribe_html",
]
