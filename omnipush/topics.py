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


_BRAND_MARK_SVG = (
    '<svg class="brand-mark" width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
    '<rect x="1.5" y="1.5" width="21" height="21" rx="6" fill="rgba(255,255,255,0.08)" '
    'stroke="rgba(255,255,255,0.16)" stroke-width="1.2"/>'
    '<circle cx="10.2" cy="13.8" r="2.1" fill="#f4f4f6"/>'
    '<path d="M10.2 9.2A4.6 4.6 0 0 1 14.8 13.8" stroke="#f4f4f6" stroke-width="1.6" stroke-linecap="round"/>'
    '<path d="M10.2 6A7.8 7.8 0 0 1 18 13.8" stroke="rgba(244,244,246,0.48)" stroke-width="1.4" stroke-linecap="round"/>'
    '<circle cx="17" cy="7" r="1.7" fill="#10b981"/>'
    "</svg>"
)

_MOBILE_THEME_CSS = """    :root {
      color-scheme: light dark;
      --bg: #f5f5f7;
      --surface: #ffffff;
      --surface-2: #fafafa;
      --surface-3: #f0f0f3;
      --border: rgba(9, 9, 11, 0.09);
      --border-strong: rgba(9, 9, 11, 0.18);
      --text-primary: #09090b;
      --text-secondary: #52525b;
      --text-tertiary: #71717a;
      --cta-bg: #18181b;
      --cta-hover: #27272a;
      --cta-text: #fafafa;
      --code-bg: #f0f0f3;
      --code-fg: #09090b;
      --code-border: rgba(9, 9, 11, 0.07);
      --header-bg: #111114;
      --header-fg: #f4f4f6;
      --link-fg: #4f46e5;
      --focus-ring: rgba(139, 124, 250, 0.18);
      --focus-border: #6366f1;
      --shadow: 0 1px 2px rgba(9, 9, 11, 0.04), 0 8px 28px rgba(9, 9, 11, 0.06);
      --ok-bg: #ecfdf5;
      --ok-fg: #047857;
      --ok-bd: #a7f3d0;
      --warn-bg: #fffbeb;
      --warn-fg: #b45309;
      --warn-bd: #fde68a;
      --err-bg: #fef2f2;
      --err-fg: #b91c1c;
      --err-bd: #fecaca;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #09090b;
        --surface: #111114;
        --surface-2: #16161a;
        --surface-3: #1e1e24;
        --border: rgba(255, 255, 255, 0.09);
        --border-strong: rgba(255, 255, 255, 0.18);
        --text-primary: #f4f4f6;
        --text-secondary: #a1a1aa;
        --text-tertiary: #71717a;
        --cta-bg: #f4f4f6;
        --cta-hover: #ffffff;
        --cta-text: #09090b;
        --code-bg: #1e1e24;
        --code-fg: #e4e4e7;
        --code-border: rgba(255, 255, 255, 0.08);
        --header-bg: #16161a;
        --header-fg: #f4f4f6;
        --link-fg: #a5b4fc;
        --focus-ring: rgba(139, 124, 250, 0.26);
        --focus-border: #8b7cfa;
        --shadow: 0 1px 2px rgba(0, 0, 0, 0.45), 0 12px 32px rgba(0, 0, 0, 0.5);
        --ok-bg: rgba(16, 185, 129, 0.14);
        --ok-fg: #34d399;
        --ok-bd: rgba(16, 185, 129, 0.3);
        --warn-bg: rgba(245, 158, 11, 0.14);
        --warn-fg: #fbbf24;
        --warn-bd: rgba(245, 158, 11, 0.3);
        --err-bg: rgba(239, 68, 68, 0.14);
        --err-fg: #f87171;
        --err-bd: rgba(239, 68, 68, 0.32);
      }
    }"""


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
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <meta name="color-scheme" content="light dark"/>
  <title>订阅频道不存在 - OmniPush</title>
  <style>
{_MOBILE_THEME_CSS}
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:24px 16px;background:var(--bg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:var(--text-primary);display:flex;justify-content:center;align-items:center;min-height:85vh;-webkit-font-smoothing:antialiased;}}
    .card{{max-width:420px;width:100%;background:var(--surface);border-radius:16px;padding:32px 24px;text-align:center;box-shadow:var(--shadow);border:1px solid var(--border);}}
    .icon-ring{{width:46px;height:46px;margin:0 auto 14px;border-radius:12px;background:var(--surface-3);border:1px solid var(--border);display:flex;align-items:center;justify-content:center;color:var(--text-secondary);}}
    h1{{font-size:17px;font-weight:640;letter-spacing:-0.015em;margin:0 0 8px;color:var(--text-primary);}}
    p{{font-size:13.5px;color:var(--text-secondary);margin:0;line-height:1.6;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon-ring">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/></svg>
    </div>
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
        icon_svg = (
            '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><line x1="10" y1="9" x2="10" y2="15"/><line x1="14" y1="9" x2="14" y2="15"/></svg>'
            if not topic.enabled
            else '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>'
        )
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <meta name="color-scheme" content="light dark"/>
  <title>{safe_title} - OmniPush 频道订阅</title>
  <style>
{_MOBILE_THEME_CSS}
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:24px 16px;background:var(--bg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:var(--text-primary);display:flex;justify-content:center;align-items:center;min-height:85vh;-webkit-font-smoothing:antialiased;}}
    .card{{max-width:440px;width:100%;background:var(--surface);border-radius:16px;padding:30px 24px;text-align:center;box-shadow:var(--shadow);border:1px solid var(--border);}}
    .icon-ring{{width:46px;height:46px;margin:0 auto 14px;border-radius:12px;background:var(--surface-3);border:1px solid var(--border);display:flex;align-items:center;justify-content:center;color:var(--text-secondary);}}
    .slug-tag{{display:inline-block;margin-bottom:10px;font-family:ui-monospace,SFMono-Regular,Consolas,Menlo,monospace;font-size:11.5px;padding:2.5px 9px;border-radius:999px;background:var(--code-bg);color:var(--text-secondary);border:1px solid var(--code-border);}}
    h1{{font-size:18px;font-weight:640;letter-spacing:-0.015em;margin:0 0 8px;color:var(--text-primary);}}
    p{{font-size:13.5px;color:var(--text-secondary);margin:0;line-height:1.6;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon-ring">{icon_svg}</div>
    <div class="slug-tag">#{safe_slug}</div>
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
            '<div class="banner-msg banner-ok">'
            '<div class="banner-head">'
            '<svg class="ico" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>'
            f'<strong>{html.escape(success_msg, quote=True)}</strong>'
            f"</div>{unsub_part}</div>"
        )
    if error_msg:
        banners.append(
            '<div class="banner-msg banner-err">'
            '<div class="banner-head">'
            '<svg class="ico" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/></svg>'
            f'<strong>{html.escape(error_msg, quote=True)}</strong>'
            "</div></div>"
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
  <meta name="color-scheme" content="light dark"/>
  <title>订阅「{safe_title}」 - OmniPush</title>
  <style>
{_MOBILE_THEME_CSS}
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:20px 14px 44px;background:var(--bg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:var(--text-primary);-webkit-font-smoothing:antialiased;}}
    .container{{max-width:480px;margin:0 auto;background:var(--surface);border-radius:16px;overflow:hidden;box-shadow:var(--shadow);border:1px solid var(--border);}}
    .header{{padding:14px 20px;background:var(--header-bg);color:var(--header-fg);display:flex;justify-content:space-between;align-items:center;gap:12px;border-bottom:1px solid rgba(255,255,255,0.06);}}
    .brand{{display:inline-flex;align-items:center;gap:8px;font-size:12.5px;font-weight:580;letter-spacing:0.01em;color:rgba(244,244,246,0.78);}}
    .brand-mark{{flex-shrink:0;display:block;}}
    .slug-pill{{font-family:ui-monospace,SFMono-Regular,Consolas,Menlo,monospace;font-size:11.5px;padding:3px 9.5px;border-radius:999px;background:rgba(255,255,255,0.1);border:1px solid rgba(255,255,255,0.14);color:#f4f4f6;white-space:nowrap;}}
    .content{{padding:22px 20px;}}
    .title{{font-size:18.5px;font-weight:650;letter-spacing:-0.018em;margin:0 0 8px;line-height:1.38;color:var(--text-primary);}}
    .desc{{font-size:13.5px;color:var(--text-secondary);margin:0 0 18px;line-height:1.65;}}
    .banner-msg{{border-radius:10px;padding:12px 14px;font-size:13px;line-height:1.6;margin-bottom:16px;word-break:break-all;}}
    .banner-head{{display:flex;align-items:flex-start;gap:8px;}}
    .banner-head .ico{{flex-shrink:0;margin-top:2px;}}
    .banner-ok{{background:var(--ok-bg);border:1px solid var(--ok-bd);color:var(--ok-fg);}}
    .banner-err{{background:var(--err-bg);border:1px solid var(--err-bd);color:var(--err-fg);}}
    .unsub-hint{{margin-top:7px;padding-left:24px;font-size:12px;color:var(--text-secondary);}}
    .unsub-hint a{{color:var(--ok-fg);text-decoration:underline;text-underline-offset:2px;}}
    .field-group{{margin-bottom:15px;}}
    .field-group label{{display:block;font-size:13px;font-weight:580;color:var(--text-primary);margin-bottom:6px;}}
    .opt-tag{{color:var(--text-tertiary);font-weight:400;font-size:12px;margin-left:4px;}}
    .req{{color:var(--err-fg);margin-left:2px;}}
    input,select{{width:100%;border:1px solid var(--border-strong);border-radius:9px;padding:10.5px 12px;font-size:15px;line-height:1.45;font-family:inherit;background-color:var(--surface);color:var(--text-primary);outline:none;transition:border-color 0.15s ease,box-shadow 0.15s ease,background-color 0.15s ease;}}
    input::placeholder{{color:var(--text-tertiary);}}
    input:focus,select:focus,input:focus-visible,select:focus-visible{{border-color:var(--focus-border);box-shadow:0 0 0 3px var(--focus-ring);}}
    select{{appearance:none;-webkit-appearance:none;padding-right:36px;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%2371717a' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='6 9 12 15 18 9'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 11px center;background-size:16px 16px;cursor:pointer;}}
    .hint{{font-size:12px;color:var(--text-tertiary);margin-top:10px;line-height:1.5;text-align:center;}}
    .channel-panel{{display:none;background:var(--surface-2);border:1px solid var(--border);border-radius:11px;padding:14px;margin-bottom:16px;}}
    .channel-panel.active{{display:block;}}
    .btn-submit{{width:100%;padding:12px 16px;border-radius:9px;border:1px solid transparent;background:var(--cta-bg);color:var(--cta-text);font-size:15px;font-weight:590;letter-spacing:-0.005em;cursor:pointer;transition:transform 0.08s ease,background-color 0.15s ease,box-shadow 0.15s ease;}}
    .btn-submit:hover{{background:var(--cta-hover);}}
    .btn-submit:active{{transform:scale(0.992);}}
    .btn-submit:focus-visible{{outline:none;box-shadow:0 0 0 3px var(--focus-ring);}}
    .footer{{padding:12px 20px;background:var(--surface-2);border-top:1px solid var(--border);font-size:11.5px;color:var(--text-tertiary);text-align:center;}}
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div class="brand">{_BRAND_MARK_SVG}<span>OmniPush &middot; 频道订阅</span></div>
      <div class="slug-pill">#{safe_slug}</div>
    </div>
    <div class="content">
      <h1 class="title">{safe_title}</h1>
      <p class="desc">{safe_desc}</p>
      {banners_html}
      <form method="post" action="/subscribe/{safe_slug}" id="subscribe-form">
        <div class="field-group">
          <label for="subscriber_name">你的称呼 / 备注<span class="opt-tag">（选填）</span></label>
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
            <label for="bark_server">Bark 服务器地址<span class="opt-tag">（一般不用改）</span></label>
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
            <label for="feishu_secret">签名密钥<span class="opt-tag">（选填）</span></label>
            <input id="feishu_secret" name="secret" type="password" placeholder="开启签名校验时填写"/>
          </div>
        </div>

        <div class="channel-panel" data-panel="dingtalk">
          <div class="field-group">
            <label for="dingtalk_token">钉钉机器人密钥 (Token) <span class="req">*</span></label>
            <input id="dingtalk_token" name="token" type="text" placeholder="粘贴钉钉群机器人的 access_token"/>
          </div>
          <div class="field-group" style="margin-bottom:0;">
            <label for="dingtalk_secret">加签密钥<span class="opt-tag">（选填）</span></label>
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
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0"/>
  <meta name="color-scheme" content="light dark"/>
  <title>退订链接无效 - OmniPush</title>
  <style>
{_MOBILE_THEME_CSS}
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:24px 16px;background:var(--bg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:var(--text-primary);display:flex;justify-content:center;align-items:center;min-height:85vh;-webkit-font-smoothing:antialiased;}}
    .card{{max-width:420px;width:100%;background:var(--surface);border-radius:16px;padding:32px 24px;text-align:center;box-shadow:var(--shadow);border:1px solid var(--border);}}
    .icon-ring{{width:46px;height:46px;margin:0 auto 14px;border-radius:12px;background:var(--surface-3);border:1px solid var(--border);display:flex;align-items:center;justify-content:center;color:var(--text-secondary);}}
    h1{{font-size:17px;font-weight:640;letter-spacing:-0.015em;margin:0 0 8px;color:var(--text-primary);}}
    p{{font-size:13.5px;color:var(--text-secondary);margin:0;line-height:1.6;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon-ring">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/></svg>
    </div>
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
  <meta name="color-scheme" content="light dark"/>
  <title>已退订「{safe_slug}」 - OmniPush</title>
  <style>
{_MOBILE_THEME_CSS}
    *{{box-sizing:border-box;}}
    body{{margin:0;padding:24px 16px;background:var(--bg);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;color:var(--text-primary);display:flex;justify-content:center;align-items:center;min-height:85vh;-webkit-font-smoothing:antialiased;}}
    .card{{max-width:440px;width:100%;background:var(--surface);border-radius:16px;padding:30px 24px;text-align:center;box-shadow:var(--shadow);border:1px solid var(--border);}}
    .icon-ring{{display:inline-flex;align-items:center;justify-content:center;width:48px;height:48px;border-radius:13px;background:var(--ok-bg);color:var(--ok-fg);border:1px solid var(--ok-bd);margin-bottom:14px;}}
    h1{{font-size:18px;font-weight:650;letter-spacing:-0.015em;margin:0 0 8px;color:var(--text-primary);}}
    p{{font-size:13.5px;color:var(--text-secondary);margin:0 0 18px;line-height:1.6;}}
    .meta-grid{{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;padding:12px 14px;font-size:12.5px;color:var(--text-secondary);text-align:left;display:grid;gap:8px;}}
    .meta-row{{display:flex;justify-content:space-between;align-items:center;gap:12px;word-break:break-all;}}
    .meta-row strong{{color:var(--text-primary);font-weight:580;}}
    .meta-label{{color:var(--text-tertiary);flex-shrink:0;}}
    code{{font-family:ui-monospace,SFMono-Regular,Consolas,Menlo,monospace;font-size:12px;background:var(--code-bg);color:var(--code-fg);border:1px solid var(--code-border);padding:1.5px 5.5px;border-radius:5px;}}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon-ring">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>
    </div>
    <h1>已成功退订主题</h1>
    <p>你的订阅已取消，之后不会再收到频道 <code>{safe_slug}</code> 的通知。</p>
    <div class="meta-grid">
      <div class="meta-row"><span class="meta-label">订阅频道</span><code>{safe_slug}</code></div>
      <div class="meta-row"><span class="meta-label">你的备注</span><strong>{safe_name}</strong></div>
      <div class="meta-row"><span class="meta-label">接收方式</span><code>{safe_type}</code></div>
    </div>
  </div>
</body>
</html>"""


__all__ = [
    "TopicManager",
    "render_subscribe_html",
    "render_unsubscribe_html",
]
