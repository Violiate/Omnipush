from __future__ import annotations

import html
import re
from typing import Any, Dict, List, Optional, Tuple, Union

from omnipush.models import MediaAttachment, MessageFormat, MessageLevel, PushMessage
from omnipush.net_utils import is_loopback_url

LEVEL_THEMES: Dict[str, Dict[str, Any]] = {
    MessageLevel.DEBUG.value: {
        "badge": "DEBUG",
        "hex": "#64748b",
        "bg": "#f1f5f9",
        "discord": 0x64748B,
        "feishu": "grey",
    },
    MessageLevel.INFO.value: {
        "badge": "INFO",
        "hex": "#2563eb",
        "bg": "#eff6ff",
        "discord": 0x2563EB,
        "feishu": "blue",
    },
    MessageLevel.SUCCESS.value: {
        "badge": "SUCCESS",
        "hex": "#16a34a",
        "bg": "#f0fdf4",
        "discord": 0x16A34A,
        "feishu": "green",
    },
    MessageLevel.WARNING.value: {
        "badge": "WARNING",
        "hex": "#d97706",
        "bg": "#fffbeb",
        "discord": 0xD97706,
        "feishu": "orange",
    },
    MessageLevel.ERROR.value: {
        "badge": "ERROR",
        "hex": "#dc2626",
        "bg": "#fef2f2",
        "discord": 0xDC2626,
        "feishu": "red",
    },
    MessageLevel.CRITICAL.value: {
        "badge": "CRITICAL",
        "hex": "#be123c",
        "bg": "#fff1f2",
        "discord": 0xBE123C,
        "feishu": "carmine",
    },
}


def get_level_theme(level: Union[str, MessageLevel]) -> Dict[str, Any]:
    """Return color/badge metadata for a message severity level."""
    key = level.value if isinstance(level, MessageLevel) else str(level).lower()
    return LEVEL_THEMES.get(key, LEVEL_THEMES[MessageLevel.INFO.value])


def is_safe_url(url: Optional[str]) -> bool:
    """Validate that a URL uses an explicitly safe protocol scheme."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip().lower()
    return cleaned.startswith(("http://", "https://", "mailto:"))


def _is_safe_media_link(url: Optional[str]) -> bool:
    """Allow safe absolute URLs or local relative `/media/{token}` paths without traversal."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if is_safe_url(cleaned):
        return True
    if cleaned.startswith("/media/") and ".." not in cleaned and "\\" not in cleaned:
        return True
    return False


def _is_external_http_link(url: Optional[str]) -> bool:
    """Return True iff `url` is a safe external `http(s)://` URL (never loopback or relative)."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned.lower().startswith(("http://", "https://")):
        return False
    return is_safe_url(cleaned) and not is_loopback_url(cleaned)


def append_media_fallback_links(
    content: str,
    attachments: List[MediaAttachment],
    base_url: str = "",
    embed_markdown_image: bool = False,
) -> str:
    """
    Idempotently append Markdown preview links for multimodal attachments onto
    plain/card-based channel bodies that cannot upload raw binary streams directly.

    Dead-link guard: never outputs loopback (`127.0.0.1` / `localhost`) or bare
    relative `/media/...` links; emits a friendly guidance notice instead.
    """
    base_content = content or ""
    if not attachments:
        return base_content

    clean_base = str(base_url or "").strip().rstrip("/")
    has_external_base = _is_external_http_link(clean_base)
    valid_external_links: List[Tuple[str, str, str]] = []
    unlinked_labels: List[str] = []

    for att in attachments:
        raw_label = str(att.filename or "attachment").strip() or "attachment"
        safe_label = re.sub(r"[\[\]\r\n]+", "_", raw_label)

        link: Optional[str] = None
        if att.preview_url:
            raw_preview = str(att.preview_url).strip()
            if raw_preview.startswith("/media/") and has_external_base:
                raw_preview = f"{clean_base}{raw_preview}"
            if _is_external_http_link(raw_preview):
                link = raw_preview
        if not link and att.url:
            raw_url = str(att.url).strip()
            if _is_external_http_link(raw_url):
                link = raw_url
        if not link and att.token:
            tok = str(att.token).strip()
            if (
                tok
                and "/" not in tok
                and "\\" not in tok
                and ".." not in tok
                and has_external_base
            ):
                raw_tok_link = f"{clean_base}/media/{tok}"
                if _is_external_http_link(raw_tok_link):
                    link = raw_tok_link

        if link and _is_external_http_link(link):
            valid_external_links.append(
                (safe_label, link, str(att.kind or "image").lower())
            )
        else:
            unlinked_labels.append(safe_label)

    # Idempotency: skip any link already present in the body
    new_links: List[Tuple[str, str, str]] = []
    seen_urls: set[str] = set()
    for label, link, kind in valid_external_links:
        if link in base_content or link in seen_urls:
            continue
        seen_urls.add(link)
        new_links.append((label, link, kind))

    notice_lines: List[str] = []
    seen_notices: set[str] = set()
    for label in unlinked_labels:
        notice = (
            f"📎 附带了图片/文件「{label}」（当前未开启外网地址或免公网发图，"
            "手机暂无法远程加载图片；可在软件「发消息 -> 没公网IP收发设置」一键开启）"
        )
        if notice in base_content or notice in seen_notices:
            continue
        seen_notices.add(notice)
        notice_lines.append(notice)

    if not new_links and not notice_lines:
        return base_content

    link_lines: List[str] = []
    for label, link, kind in new_links:
        line = f"- [{label}]({link})"
        if embed_markdown_image and kind == "image":
            line = f"{line}\n![{label}]({link})"
        link_lines.append(line)

    result = base_content
    if link_lines:
        bullet_lines = "\n".join(link_lines)
        header_marker = "📎 **附件预览**："
        if header_marker in result:
            result = f"{result}\n{bullet_lines}"
        elif result:
            result = f"{result}\n\n---\n{header_marker}\n{bullet_lines}"
        else:
            result = f"{header_marker}\n{bullet_lines}"

    if notice_lines:
        notices_block = "\n".join(notice_lines)
        if link_lines:
            result = f"{result}\n{notices_block}"
        elif result:
            result = f"{result}\n\n---\n{notices_block}"
        else:
            result = notices_block

    return result


def _apply_inline_markdown(escaped_text: str) -> str:
    """Apply bold, italic, and strikethrough formatting to already HTML-escaped text."""
    text = re.sub(
        r"\*\*(.+?)\*\*",
        r'<strong style="font-weight:600;color:var(--text-primary, #09090b);">\1</strong>',
        escaped_text,
    )
    text = re.sub(
        r"__(.+?)__",
        r'<strong style="font-weight:600;color:var(--text-primary, #09090b);">\1</strong>',
        text,
    )
    text = re.sub(
        r"~~(.+?)~~",
        r'<del style="color:var(--text-tertiary, #71717a);">\1</del>',
        text,
    )
    text = re.sub(
        r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)",
        r"<em>\1</em>",
        text,
    )
    return text


def render_markdown_fragment(md_text: str) -> str:
    """Convert Markdown text into XSS-safe HTML body fragment with inline styles."""
    if not md_text:
        return ""

    text = str(md_text).replace("\r\n", "\n").replace("\r", "\n")
    placeholders: List[Tuple[str, str]] = []

    def _store(rendered_html: str) -> str:
        token = f"\x00OMNIPUSHTOKEN{len(placeholders)}END\x00"
        placeholders.append((token, rendered_html))
        return token

    # 1. Extract fenced code blocks first
    def _replace_code_block(match: re.Match[str]) -> str:
        lang = html.escape((match.group(1) or "").strip(), quote=True)
        code_raw = match.group(2)
        if code_raw.endswith("\n"):
            code_raw = code_raw[:-1]
        escaped_code = html.escape(code_raw, quote=True)
        lang_badge = (
            '<div style="font-size:10.5px;letter-spacing:0.06em;text-transform:uppercase;'
            'color:#a1a1aa;margin-bottom:6px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;">'
            f"{lang}</div>"
            if lang
            else ""
        )
        block_html = (
            '<div style="background:#0c0c0f;color:#e4e4e7;padding:12px 14px;'
            'border-radius:9px;margin:10px 0;overflow-x:auto;border:1px solid rgba(255,255,255,0.08);">'
            f"{lang_badge}"
            '<pre style="margin:0;background:transparent;color:inherit;'
            'font-family:ui-monospace,SFMono-Regular,Consolas,Monaco,monospace;font-size:12.5px;'
            'line-height:1.55;white-space:pre-wrap;word-break:break-word;">'
            '<code style="background:transparent;color:inherit;padding:0;border:none;'
            f'font-family:inherit;font-size:inherit;">{escaped_code}</code></pre>'
            "</div>"
        )
        return _store(block_html)

    text = re.sub(
        r"```([a-zA-Z0-9_+-]*)[ \t]*\n(.*?)```",
        _replace_code_block,
        text,
        flags=re.DOTALL,
    )
    # Single-line fenced code fallback
    text = re.sub(
        r"```(.*?)```",
        lambda m: _store(
            '<pre style="background:#0c0c0f;color:#e4e4e7;padding:12px 14px;border-radius:9px;'
            'margin:10px 0;border:1px solid rgba(255,255,255,0.08);'
            'font-family:ui-monospace,SFMono-Regular,Consolas,Monaco,monospace;font-size:12.5px;'
            'line-height:1.55;overflow-x:auto;">'
            '<code style="background:transparent;color:inherit;padding:0;border:none;'
            f'font-family:inherit;font-size:inherit;">{html.escape(m.group(1), quote=True)}</code></pre>'
        ),
        text,
        flags=re.DOTALL,
    )

    # 2. Extract inline code spans
    def _replace_inline_code(match: re.Match[str]) -> str:
        escaped_code = html.escape(match.group(1), quote=True)
        return _store(
            '<code class="md-inline-code" style="background:var(--code-bg, #f1f5f9);'
            'color:var(--code-fg, #0f172a);border:1px solid var(--code-border, rgba(9,9,11,0.08));'
            'padding:1.5px 5.5px;border-radius:5px;'
            'font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:0.88em;">'
            f"{escaped_code}</code>"
        )

    text = re.sub(r"`([^`\n]+)`", _replace_inline_code, text)

    # 3. Extract Markdown links safely (guarding against javascript:/data: XSS)
    def _replace_link(match: re.Match[str]) -> str:
        raw_label = match.group(1)
        raw_url = match.group(2).strip()
        escaped_label = html.escape(raw_label, quote=True)
        if is_safe_url(raw_url):
            escaped_url = html.escape(raw_url, quote=True)
            return _store(
                f'<a href="{escaped_url}" target="_blank" rel="noopener noreferrer" '
                'style="color:var(--link-fg, #2563eb);text-decoration:underline;text-underline-offset:2px;">'
                f"{escaped_label}</a>"
            )
        return escaped_label

    text = re.sub(r"(?<!!)\[([^\]\n]+)\]\(([^)\n]+)\)", _replace_link, text)

    # 4. Escape all remaining raw HTML characters to neutralize XSS
    escaped = html.escape(text, quote=True)

    # 5. Process block-level Markdown lines
    lines = escaped.split("\n")
    out_blocks: List[str] = []
    in_ul = False
    in_ol = False
    quote_buffer: List[str] = []
    para_buffer: List[str] = []

    def _flush_para() -> None:
        if para_buffer:
            joined = "<br/>".join(_apply_inline_markdown(line) for line in para_buffer)
            out_blocks.append(
                f'<p style="margin:8px 0;line-height:1.65;color:var(--text-secondary, #334155);">{joined}</p>'
            )
            para_buffer.clear()

    def _flush_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out_blocks.append("</ul>")
            in_ul = False
        if in_ol:
            out_blocks.append("</ol>")
            in_ol = False

    def _flush_quote() -> None:
        if quote_buffer:
            joined = "<br/>".join(_apply_inline_markdown(line) for line in quote_buffer)
            out_blocks.append(
                '<blockquote style="margin:10px 0;padding:8px 14px;border-left:3px solid var(--border-strong, #cbd5e1);'
                f'background:var(--surface-2, #f8fafc);color:var(--text-secondary, #475569);border-radius:0 6px 6px 0;">{joined}</blockquote>'
            )
            quote_buffer.clear()

    for raw_line in lines:
        stripped = raw_line.strip()

        if not stripped:
            _flush_para()
            _flush_lists()
            _flush_quote()
            continue

        # Standalone code block placeholder
        if stripped.startswith("\x00OMNIPUSHTOKEN") and stripped.endswith("END\x00") and len(stripped) < 40:
            _flush_para()
            _flush_lists()
            _flush_quote()
            out_blocks.append(stripped)
            continue

        # Horizontal rule
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            _flush_para()
            _flush_lists()
            _flush_quote()
            out_blocks.append(
                '<hr style="border:none;border-top:1px solid var(--border, #e2e8f0);margin:14px 0;"/>'
            )
            continue

        # Headings (# ~ ######)
        heading_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if heading_match:
            _flush_para()
            _flush_lists()
            _flush_quote()
            h_level = len(heading_match.group(1))
            font_sizes = {1: "20px", 2: "18px", 3: "16px", 4: "15px", 5: "14px", 6: "13px"}
            h_content = _apply_inline_markdown(heading_match.group(2))
            out_blocks.append(
                f'<h{h_level} style="margin:14px 0 8px 0;font-size:{font_sizes[h_level]};'
                f'font-weight:650;color:var(--text-primary, #09090b);line-height:1.35;">{h_content}</h{h_level}>'
            )
            continue

        # Blockquote (note '>' became '&gt;' after html.escape)
        quote_match = re.match(r"^&gt;\s?(.*)$", stripped)
        if quote_match:
            _flush_para()
            _flush_lists()
            quote_buffer.append(quote_match.group(1))
            continue
        else:
            _flush_quote()

        # Unordered list
        ul_match = re.match(r"^[-*+]\s+(.+)$", stripped)
        if ul_match:
            _flush_para()
            if in_ol:
                out_blocks.append("</ol>")
                in_ol = False
            if not in_ul:
                out_blocks.append(
                    '<ul style="margin:8px 0;padding-left:20px;color:var(--text-secondary, #334155);line-height:1.6;">'
                )
                in_ul = True
            out_blocks.append(
                f'<li style="margin:4px 0;">{_apply_inline_markdown(ul_match.group(1))}</li>'
            )
            continue

        # Ordered list
        ol_match = re.match(r"^\d+\.\s+(.+)$", stripped)
        if ol_match:
            _flush_para()
            if in_ul:
                out_blocks.append("</ul>")
                in_ul = False
            if not in_ol:
                out_blocks.append(
                    '<ol style="margin:8px 0;padding-left:20px;color:var(--text-secondary, #334155);line-height:1.6;">'
                )
                in_ol = True
            out_blocks.append(
                f'<li style="margin:4px 0;">{_apply_inline_markdown(ol_match.group(1))}</li>'
            )
            continue

        _flush_lists()
        para_buffer.append(raw_line)

    _flush_para()
    _flush_lists()
    _flush_quote()

    rendered = "\n".join(out_blocks)
    # Restore placeholders in reverse order so nested tokens resolve cleanly
    for token, fragment in reversed(placeholders):
        rendered = rendered.replace(token, fragment)
    return rendered


def markdown_to_html(
    title: str,
    md_text: str,
    level: Union[str, MessageLevel] = "info",
    url: Optional[str] = None,
    embedded_cids: Optional[List[Tuple[str, str]]] = None,
) -> str:
    """
    Convert Markdown message into a responsive, inline-CSS HTML email card
    with XSS protection, level-colored banner, and optional CID-embedded images.
    """
    theme = get_level_theme(level)
    safe_title = html.escape(title or "系统通知", quote=True)
    body_html = render_markdown_fragment(md_text)

    cid_block = ""
    if embedded_cids:
        img_cards: List[str] = []
        for raw_cid, raw_filename in embedded_cids:
            clean_cid = str(raw_cid or "").strip()
            if clean_cid.lower().startswith("cid:"):
                clean_cid = clean_cid[4:].strip()
            if not clean_cid:
                continue
            safe_cid = html.escape(clean_cid, quote=True)
            safe_alt = html.escape(str(raw_filename or "image"), quote=True)
            img_cards.append(
                '<div style="margin:12px 0;">'
                f'<img src="cid:{safe_cid}" alt="{safe_alt}" '
                'style="max-width:100%;height:auto;border-radius:8px;'
                'border:1px solid #e2e8f0;display:block;"/>'
                f'<div style="font-size:12px;color:#64748b;margin-top:4px;">{safe_alt}</div>'
                "</div>"
            )
        if img_cards:
            cid_block = (
                '<div style="margin-top:16px;padding-top:12px;border-top:1px solid #e2e8f0;">'
                + "".join(img_cards)
                + "</div>"
            )

    cta_block = ""
    if is_safe_url(url):
        safe_url = html.escape(str(url).strip(), quote=True)
        cta_block = (
            '<div style="margin-top:20px;padding-top:16px;border-top:1px solid #e2e8f0;">'
            f'<a href="{safe_url}" target="_blank" rel="noopener noreferrer" '
            f'style="display:inline-block;background:{theme["hex"]};color:#ffffff;'
            'text-decoration:none;padding:9px 18px;border-radius:6px;font-size:14px;'
            'font-weight:600;">查看详情 &rarr;</a>'
            "</div>"
        )

    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width,initial-scale=1.0"/></head>'
        '<body style="margin:0;padding:20px 12px;background:#f8fafc;'
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;\">"
        '<div style="max-width:640px;margin:0 auto;background:#ffffff;border-radius:12px;'
        'overflow:hidden;border:1px solid #e2e8f0;box-shadow:0 4px 12px rgba(15,23,42,0.05);">'
        f'<div style="background:{theme["hex"]};padding:16px 22px;color:#ffffff;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:0.08em;opacity:0.9;margin-bottom:4px;">'
        f'OMNIPUSH &bull; {theme["badge"]}</div>'
        f'<div style="font-size:18px;font-weight:700;line-height:1.4;">{safe_title}</div>'
        "</div>"
        f'<div style="padding:20px 22px;font-size:14px;color:#334155;">{body_html}{cid_block}{cta_block}</div>'
        '<div style="background:#f8fafc;padding:10px 22px;border-top:1px solid #e2e8f0;'
        'font-size:12px;color:#94a3b8;">Powered by OmniPush Notification Hub</div>'
        "</div></body></html>"
    )


def markdown_to_plain_text(md_text: str) -> str:
    """Smoothly strip Markdown syntax while preserving clean visual hierarchy and URLs."""
    if not md_text:
        return ""

    text = str(md_text).replace("\r\n", "\n").replace("\r", "\n")

    # Strip fenced code markers while preserving code body
    text = re.sub(r"```[a-zA-Z0-9_+-]*[ \t]*\n(.*?)```", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"```(.*?)```", r"\1", text, flags=re.DOTALL)

    # Inline code
    text = re.sub(r"`([^`\n]+)`", r"\1", text)

    # Images ![alt](url) -> alt (url) or url
    def _plain_img(match: re.Match[str]) -> str:
        alt, link = match.group(1).strip(), match.group(2).strip()
        return f"{alt} ({link})" if alt else link

    text = re.sub(r"!\[([^\]\n]*)\]\(([^)\n]+)\)", _plain_img, text)

    # Links [label](url) -> label (url) or url if identical
    def _plain_link(match: re.Match[str]) -> str:
        label, link = match.group(1).strip(), match.group(2).strip()
        if not label or label == link:
            return link
        return f"{label} ({link})"

    text = re.sub(r"\[([^\]\n]+)\]\(([^)\n]+)\)", _plain_link, text)

    # Line-by-line cleanup for headings, blockquotes, lists, rules
    cleaned_lines: List[str] = []
    for line in text.split("\n"):
        if re.match(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", line):
            cleaned_lines.append("────────────────────")
            continue
        line = re.sub(r"^\s*#{1,6}\s+", "", line)
        line = re.sub(r"^\s*>\s?", "│ ", line)
        line = re.sub(r"^(\s*)[-*+]\s+", r"\1• ", line)
        # Bold / italic / strikethrough
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        line = re.sub(r"__(.+?)__", r"\1", line)
        line = re.sub(r"~~(.+?)~~", r"\1", line)
        line = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"\1", line)
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()


def markdown_to_telegram_html(md_text: str) -> str:
    """Convert Markdown to Telegram-compatible HTML subset (<b>, <i>, <code>, <pre>, <a>)."""
    if not md_text:
        return ""

    text = str(md_text).replace("\r\n", "\n").replace("\r", "\n")
    placeholders: List[Tuple[str, str]] = []

    def _store(val: str) -> str:
        token = f"\x00TGTOKEN{len(placeholders)}END\x00"
        placeholders.append((token, val))
        return token

    text = re.sub(
        r"```[a-zA-Z0-9_+-]*[ \t]*\n(.*?)```",
        lambda m: _store(f"<pre>{html.escape(m.group(1), quote=True)}</pre>"),
        text,
        flags=re.DOTALL,
    )
    text = re.sub(
        r"`([^`\n]+)`",
        lambda m: _store(f"<code>{html.escape(m.group(1), quote=True)}</code>"),
        text,
    )

    def _tg_link(match: re.Match[str]) -> str:
        label = html.escape(match.group(1), quote=True)
        href = match.group(2).strip()
        if is_safe_url(href):
            return _store(f'<a href="{html.escape(href, quote=True)}">{label}</a>')
        return label

    text = re.sub(r"\[([^\]\n]+)\]\(([^)\n]+)\)", _tg_link, text)
    escaped = html.escape(text, quote=True)
    escaped = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", escaped, flags=re.MULTILINE)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"__(.+?)__", r"<b>\1</b>", escaped)
    escaped = re.sub(r"~~(.+?)~~", r"<s>\1</s>", escaped)
    escaped = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", escaped)

    for token, fragment in reversed(placeholders):
        escaped = escaped.replace(token, fragment)
    return escaped


def build_discord_embed(msg: PushMessage) -> Dict[str, Any]:
    """Build a level-colored Discord Webhook Embed object."""
    theme = get_level_theme(msg.level)
    description = (
        markdown_to_plain_text(msg.content)
        if msg.format == MessageFormat.HTML
        else msg.content
    )
    if len(description) > 4096:
        description = description[:4093] + "..."

    embed: Dict[str, Any] = {
        "title": (msg.title or "系统通知")[:256],
        "description": description,
        "color": theme["discord"],
        "timestamp": msg.created_at,
        "footer": {
            "text": f"OmniPush • {theme['badge']} • {msg.source}",
        },
    }
    if is_safe_url(msg.url):
        embed["url"] = str(msg.url).strip()
    if msg.tags:
        embed["fields"] = [
            {
                "name": "Tags",
                "value": ", ".join(f"`{t}`" for t in msg.tags),
                "inline": True,
            }
        ]
    return embed


def build_feishu_card(msg: PushMessage) -> Dict[str, Any]:
    """Build a Feishu interactive message card with level-colored header and optional action button."""
    theme = get_level_theme(msg.level)
    body_md = (
        markdown_to_plain_text(msg.content)
        if msg.format == MessageFormat.HTML
        else msg.content
    )

    elements: List[Dict[str, Any]] = [
        {
            "tag": "markdown",
            "content": body_md,
        }
    ]

    if is_safe_url(msg.url):
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {
                            "tag": "plain_text",
                            "content": "查看详情",
                        },
                        "type": "primary",
                        "url": str(msg.url).strip(),
                    }
                ],
            }
        )

    note_parts = [f"级别: {theme['badge']}", f"来源: {msg.source}"]
    if msg.tags:
        note_parts.append("标签: " + ", ".join(msg.tags))

    elements.append(
        {
            "tag": "hr",
        }
    )
    elements.append(
        {
            "tag": "note",
            "elements": [
                {
                    "tag": "plain_text",
                    "content": " | ".join(note_parts),
                }
            ],
        }
    )

    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": True,
        },
        "header": {
            "template": theme["feishu"],
            "title": {
                "tag": "plain_text",
                "content": f"[{theme['badge']}] {msg.title or '系统通知'}",
            },
        },
        "elements": elements,
    }
