from __future__ import annotations

import json
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, FastAPI, HTTPException, Request, status

from omnipush.engine import OmniPushEngine
from omnipush.models import MessageFormat, MessageLevel, PushMessage, utc_now_iso
from omnipush.server.auth import (
    extract_request_api_key,
    is_allow_local_no_auth,
    is_loopback_request,
    parse_token_and_target,
    resolve_configured_api_key,
    resolve_target_routing,
)
from omnipush.storage import OmniPushStorage

RESERVED_ROOT_PREFIXES: frozenset[str] = frozenset(
    {
        "api",
        "push",
        "approve",
        "mcp",
        "static",
        "compat",
        "open-apis",
        "cgi-bin",
        "robot",
        "docs",
        "redoc",
        "bark",
        "send",
        "message",
        "media",
        "ack",
        "subscribe",
        "unsubscribe",
        "ping",
    }
)


def _parse_tags_list(raw: Any) -> List[str]:
    """Parse tags from a list or a pipe `|` / comma `,` separated string."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    text = str(raw).strip()
    if not text:
        return []
    tags: List[str] = []
    for chunk in text.split("|"):
        for part in chunk.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in tags:
                tags.append(cleaned)
    return tags


def _parse_csv_list(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [part.strip() for part in str(raw).split(",") if part.strip()]
    return items or None


def _map_bark_level(raw_level: Any) -> MessageLevel:
    """Map Bark V2 `level` (`critical` / `timeSensitive` / `active` / `passive`) to `MessageLevel`."""
    if not raw_level:
        return MessageLevel.INFO
    cleaned = str(raw_level).strip().lower()
    if cleaned == "critical":
        return MessageLevel.CRITICAL
    if cleaned in ("timesensitive", "time_sensitive", "time-sensitive", "warning", "warn"):
        return MessageLevel.WARNING
    if cleaned == "error":
        return MessageLevel.ERROR
    if cleaned == "success":
        return MessageLevel.SUCCESS
    if cleaned == "debug":
        return MessageLevel.DEBUG
    return MessageLevel.INFO


async def _extract_compat_params(request: Request) -> Dict[str, Any]:
    """
    Extract unified dictionary parameters from URL Query, JSON Body, or Form Body.
    Uses cached `await request.body()` first to avoid consuming streams prematurely.
    """
    merged: Dict[str, Any] = {k: v for k, v in request.query_params.items()}

    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        raw_bytes = await request.body()
        content_type = request.headers.get("content-type", "").lower()
        body_data: Dict[str, Any] = {}

        if raw_bytes:
            raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
            if "application/json" in content_type or raw_text.startswith("{"):
                try:
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, dict):
                        body_data = parsed
                except json.JSONDecodeError:
                    pass

            if not body_data and "multipart/form-data" in content_type:
                try:
                    form = await request.form()
                    body_data = {
                        k: v for k, v in form.items() if isinstance(v, str)
                    }
                except Exception:
                    pass

            if not body_data and raw_text and not raw_text.startswith("{"):
                qs = urllib.parse.parse_qs(raw_text, keep_blank_values=True)
                if qs:
                    body_data = {
                        k: (v[0] if len(v) == 1 else v)
                        for k, v in qs.items()
                    }

        for k, v in body_data.items():
            if v is not None:
                merged[k] = v

    return merged


async def _verify_compat_auth_and_routing(
    request: Request,
    explicit_token: Optional[str] = None,
    *,
    allow_telegram_bot_prefix: bool = False,
) -> Tuple[Optional[str], Optional[List[str]]]:
    """
    Enforce OmniPush dual-mode auth on legacy compatibility endpoints and resolve
    optional `key@profile_or_channel` routing selectors.
    """
    storage: Optional[OmniPushStorage] = getattr(request.app.state, "storage", None)
    allow_local = is_allow_local_no_auth(storage)
    bypass = allow_local and is_loopback_request(request)
    configured_key = resolve_configured_api_key(storage)

    token_candidate = str(explicit_token).strip() if explicit_token is not None else ""
    is_valid = False
    target: Optional[str] = None

    if token_candidate:
        is_valid, target = parse_token_and_target(
            token_candidate,
            configured_key,
            bypass_auth=bypass,
        )
        if (
            not is_valid
            and allow_telegram_bot_prefix
            and ":" in token_candidate
        ):
            bot_id, bot_secret = token_candidate.split(":", 1)
            if bot_id.isdigit() and bot_secret:
                is_valid, target = parse_token_and_target(
                    bot_secret,
                    configured_key,
                    bypass_auth=bypass,
                )

    if not is_valid:
        fallback_key = await extract_request_api_key(request)
        if fallback_key or bypass or not configured_key:
            is_valid, fallback_target = parse_token_and_target(
                fallback_key,
                configured_key,
                bypass_auth=bypass,
            )
            if is_valid:
                if not target and token_candidate and "@" in token_candidate:
                    _, extra_t = parse_token_and_target(
                        token_candidate,
                        configured_key,
                        bypass_auth=True,
                    )
                    target = extra_t
                elif not target:
                    target = fallback_target

    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: missing or invalid API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    profile, channels = resolve_target_routing(target, storage)

    if not profile:
        q_prof = request.query_params.get("profile", "").strip()
        if q_prof:
            profile = q_prof
    if not channels:
        q_ch = _parse_csv_list(request.query_params.get("channels"))
        if q_ch:
            channels = q_ch

    return profile, channels


def _parse_dingtalk_payload(
    params: Dict[str, Any],
) -> Tuple[str, str, MessageFormat, Optional[str]]:
    msgtype = str(params.get("msgtype") or "").strip().lower()

    if msgtype == "markdown" or isinstance(params.get("markdown"), dict):
        md = params.get("markdown") if isinstance(params.get("markdown"), dict) else {}
        title = str(md.get("title") or params.get("title") or "钉钉机器人通知").strip()
        text = str(md.get("text") or params.get("content") or title).strip()
        return title or "钉钉机器人通知", text or title, MessageFormat.MARKDOWN, None

    if msgtype == "actioncard" or isinstance(params.get("actionCard"), dict):
        ac = params.get("actionCard") if isinstance(params.get("actionCard"), dict) else {}
        title = str(ac.get("title") or params.get("title") or "钉钉机器人通知").strip()
        text = str(ac.get("text") or params.get("content") or title).strip()
        url = str(ac.get("singleURL") or "").strip() or None
        if not url and isinstance(ac.get("btns"), list) and ac["btns"]:
            first_btn = ac["btns"][0]
            if isinstance(first_btn, dict):
                url = str(first_btn.get("actionURL") or "").strip() or None
        return title or "钉钉机器人通知", text or title, MessageFormat.MARKDOWN, url

    if msgtype == "link" or isinstance(params.get("link"), dict):
        lk = params.get("link") if isinstance(params.get("link"), dict) else {}
        title = str(lk.get("title") or params.get("title") or "钉钉机器人通知").strip()
        text = str(lk.get("text") or params.get("content") or title).strip()
        url = str(lk.get("messageUrl") or "").strip() or None
        return title or "钉钉机器人通知", text or title, MessageFormat.MARKDOWN, url

    if msgtype == "feedcard" or isinstance(params.get("feedCard"), dict):
        fc = params.get("feedCard") if isinstance(params.get("feedCard"), dict) else {}
        links = fc.get("links") if isinstance(fc.get("links"), list) else []
        lines: List[str] = []
        first_title = "钉钉机器人通知"
        first_url: Optional[str] = None
        for idx, item in enumerate(links):
            if not isinstance(item, dict):
                continue
            lt = str(item.get("title") or f"条目 {idx + 1}").strip()
            lu = str(item.get("messageURL") or "").strip()
            if idx == 0:
                first_title = lt or first_title
                first_url = lu or None
            lines.append(f"- [{lt}]({lu})" if lu else f"- {lt}")
        return first_title, "\n".join(lines) or first_title, MessageFormat.MARKDOWN, first_url

    if isinstance(params.get("text"), dict):
        txt_obj = params["text"]
        content = str(txt_obj.get("content") or "").strip()
        title = str(params.get("title") or "钉钉机器人通知").strip()
        return title, content or title, MessageFormat.TEXT, None

    title = str(params.get("title") or "钉钉机器人通知").strip()
    content = str(params.get("content") or params.get("text") or title).strip()
    return title, content, MessageFormat.MARKDOWN, None


def _parse_wecom_payload(
    params: Dict[str, Any],
) -> Tuple[str, str, MessageFormat, Optional[str]]:
    msgtype = str(params.get("msgtype") or "").strip().lower()

    if msgtype in ("markdown", "markdown_v2") or isinstance(
        params.get("markdown") or params.get("markdown_v2"), dict
    ):
        md = params.get("markdown") or params.get("markdown_v2") or {}
        content = str(md.get("content") or "").strip()
        title = str(params.get("title") or "").strip()
        if not title and content:
            first_line = content.splitlines()[0].strip()
            if first_line.startswith("#"):
                title = first_line.lstrip("#").strip()
        title = title or "企业微信机器人通知"
        return title, content or title, MessageFormat.MARKDOWN, None

    if msgtype == "news" or isinstance(params.get("news"), dict):
        news = params.get("news") if isinstance(params.get("news"), dict) else {}
        articles = news.get("articles") if isinstance(news.get("articles"), list) else []
        first_title = "企业微信图文通知"
        first_url: Optional[str] = None
        blocks: List[str] = []
        for idx, art in enumerate(articles):
            if not isinstance(art, dict):
                continue
            atitle = str(art.get("title") or f"图文 {idx + 1}").strip()
            adesc = str(art.get("description") or "").strip()
            aurl = str(art.get("url") or "").strip()
            if idx == 0:
                first_title = atitle or first_title
                first_url = aurl or None
            part = f"### {atitle}"
            if adesc:
                part += f"\n{adesc}"
            if aurl:
                part += f"\n[查看详情]({aurl})"
            blocks.append(part)
        body = "\n\n".join(blocks) or first_title
        return first_title, body, MessageFormat.MARKDOWN, first_url

    if isinstance(params.get("text"), dict):
        txt_obj = params["text"]
        content = str(txt_obj.get("content") or "").strip()
        title = str(params.get("title") or "企业微信机器人通知").strip()
        return title, content or title, MessageFormat.TEXT, None

    title = str(params.get("title") or "企业微信机器人通知").strip()
    content = str(params.get("content") or params.get("text") or title).strip()
    return title, content, MessageFormat.MARKDOWN, None


def _parse_feishu_payload(
    params: Dict[str, Any],
) -> Tuple[str, str, MessageFormat, Optional[str]]:
    msg_type = str(params.get("msg_type") or "").strip().lower()
    raw_content = params.get("content")
    content_obj: Dict[str, Any] = {}
    if isinstance(raw_content, dict):
        content_obj = raw_content
    elif isinstance(raw_content, str) and raw_content.strip().startswith("{"):
        try:
            parsed = json.loads(raw_content)
            if isinstance(parsed, dict):
                content_obj = parsed
        except json.JSONDecodeError:
            pass

    if msg_type == "interactive" or "card" in params:
        raw_card = params.get("card")
        card: Dict[str, Any] = {}
        if isinstance(raw_card, dict):
            card = raw_card
        elif isinstance(raw_card, str) and raw_card.strip().startswith("{"):
            try:
                parsed_c = json.loads(raw_card)
                if isinstance(parsed_c, dict):
                    card = parsed_c
            except json.JSONDecodeError:
                pass
        elif content_obj:
            card = content_obj

        header = card.get("header") if isinstance(card.get("header"), dict) else {}
        h_title_obj = header.get("title") if isinstance(header.get("title"), dict) else {}
        title = str(
            h_title_obj.get("content")
            or card.get("title")
            or params.get("title")
            or "飞书卡片通知"
        ).strip()

        elements = card.get("elements")
        if not isinstance(elements, list) and isinstance(card.get("body"), dict):
            elements = card["body"].get("elements")
        if not isinstance(elements, list):
            elements = []

        lines: List[str] = []
        card_url: Optional[str] = None
        for el in elements:
            if not isinstance(el, dict):
                continue
            tag = str(el.get("tag") or "").lower()
            if tag in ("markdown", "lark_md"):
                txt = str(el.get("content") or "").strip()
                if txt:
                    lines.append(txt)
            elif tag == "div":
                t_obj = el.get("text")
                if isinstance(t_obj, dict) and t_obj.get("content"):
                    lines.append(str(t_obj["content"]).strip())
                fields = el.get("fields")
                if isinstance(fields, list):
                    for fld in fields:
                        if isinstance(fld, dict) and isinstance(fld.get("text"), dict):
                            ftxt = str(fld["text"].get("content") or "").strip()
                            if ftxt:
                                lines.append(ftxt)
            elif tag == "action" and isinstance(el.get("actions"), list):
                for act in el["actions"]:
                    if isinstance(act, dict) and act.get("url") and not card_url:
                        card_url = str(act["url"]).strip()

        body = "\n\n".join(lines) if lines else title
        return title or "飞书卡片通知", body, MessageFormat.MARKDOWN, card_url

    if msg_type == "post" or "post" in content_obj or "zh_cn" in content_obj or "en_us" in content_obj:
        post_root = content_obj.get("post") if isinstance(content_obj.get("post"), dict) else content_obj
        lang_block: Dict[str, Any] = {}
        if isinstance(post_root, dict):
            for lang_key in ("zh_cn", "en_us", "ja_jp"):
                if isinstance(post_root.get(lang_key), dict):
                    lang_block = post_root[lang_key]
                    break
            if not lang_block and ("title" in post_root or "content" in post_root):
                lang_block = post_root

        title = str(lang_block.get("title") or params.get("title") or "飞书富文本通知").strip()
        paragraphs = lang_block.get("content") if isinstance(lang_block.get("content"), list) else []
        lines_out: List[str] = []
        first_href: Optional[str] = None
        for para in paragraphs:
            if not isinstance(para, list):
                continue
            segs: List[str] = []
            for node in para:
                if not isinstance(node, dict):
                    continue
                ntag = str(node.get("tag") or "").lower()
                if ntag == "text":
                    segs.append(str(node.get("text") or ""))
                elif ntag == "a":
                    atxt = str(node.get("text") or node.get("href") or "")
                    ahref = str(node.get("href") or "").strip()
                    if ahref and not first_href:
                        first_href = ahref
                    segs.append(f"[{atxt}]({ahref})" if ahref else atxt)
                elif ntag == "at":
                    at_name = str(node.get("user_name") or node.get("user_id") or "")
                    if at_name:
                        segs.append(f"@{at_name}")
            line_joined = "".join(segs).strip()
            if line_joined:
                lines_out.append(line_joined)

        body = "\n".join(lines_out) if lines_out else title
        return title or "飞书富文本通知", body, MessageFormat.MARKDOWN, first_href

    if content_obj and "text" in content_obj:
        txt = str(content_obj.get("text") or "").strip()
        title = str(params.get("title") or "飞书机器人通知").strip()
        return title, txt or title, MessageFormat.TEXT, None

    title = str(params.get("title") or "飞书机器人通知").strip()
    fallback_body = (
        str(raw_content).strip()
        if isinstance(raw_content, str) and raw_content.strip()
        else str(params.get("text") or title).strip()
    )
    return title, fallback_body or title, MessageFormat.TEXT, None


def mount_compat_routes(app: FastAPI) -> APIRouter:
    """
    Mount multi-protocol legacy webhook/push disguise endpoints onto FastAPI.

    Supports drop-in base-URL replacement for:
    - 方糖 Server酱 (Turbo / Classic / Server酱³ SC3)
    - PushPlus (推送加)
    - Bark (iOS Self-Hosted V1/V2 URL & JSON)
    - 钉钉 / 企业微信 / 飞书 群机器人 Webhook
    - Telegram Bot API (`/bot{token}/sendMessage`)
    - Gotify (`POST /message`)

    Registered AFTER all `/api/v1/*`, `/push/*`, `/approve/*`, `/mcp*`, and `/static/*`
    routes so core gateway endpoints are never shadowed.
    """
    router = APIRouter(tags=["compat"])

    def _add_get_post(
        path: str,
        endpoint: Any,
        *,
        op_prefix: str,
        include_in_schema: bool = True,
    ) -> None:
        router.add_api_route(
            path,
            endpoint,
            methods=["GET"],
            operation_id=f"{op_prefix}_get",
            include_in_schema=include_in_schema,
        )
        router.add_api_route(
            path,
            endpoint,
            methods=["POST"],
            operation_id=f"{op_prefix}_post",
            include_in_schema=include_in_schema,
        )

    # ------------------------------------------------------------------
    # 1. 方糖 Server酱 (Turbo / Classic / Server酱³ SC3)
    # ------------------------------------------------------------------
    async def _handle_serverchan(sendkey: str, request: Request) -> Dict[str, Any]:
        profile, channels = await _verify_compat_auth_and_routing(
            request, explicit_token=sendkey
        )
        params = await _extract_compat_params(request)

        raw_title = params.get("title") or params.get("text")
        title = str(raw_title).strip() if raw_title is not None and str(raw_title).strip() else "Server酱通知"

        raw_desp = params.get("desp")
        if raw_desp is None or not str(raw_desp).strip():
            raw_desp = params.get("content")
        if raw_desp is None or not str(raw_desp).strip():
            raw_desp = params.get("body")
        content = str(raw_desp).strip() if raw_desp is not None and str(raw_desp).strip() else title

        tags = _parse_tags_list(params.get("tags"))
        url = str(params.get("url") or "").strip() or None

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=content,
            format=MessageFormat.MARKDOWN,
            level=MessageLevel.INFO,
            url=url,
            tags=tags,
            channels=channels,
            profile=profile,
            source="compat:serverchan",
        )
        report = await eng.dispatch(msg)
        return {
            "code": 0,
            "message": "success",
            "data": {
                "pushid": report.message_id,
                "readkey": "omnipush",
                "error": "SUCCESS",
                "errno": 0,
            },
        }

    async def compat_serverchan_prefixed(
        sendkey: str, request: Request
    ) -> Dict[str, Any]:
        return await _handle_serverchan(sendkey=sendkey, request=request)

    _add_get_post(
        "/compat/serverchan/{sendkey}.send",
        compat_serverchan_prefixed,
        op_prefix="compat_serverchan_explicit",
    )
    _add_get_post(
        "/send/{sendkey}.send",
        compat_serverchan_prefixed,
        op_prefix="compat_serverchan_sc3",
    )

    # ------------------------------------------------------------------
    # 2. PushPlus (推送加)
    # ------------------------------------------------------------------
    async def _handle_pushplus(request: Request) -> Dict[str, Any]:
        params = await _extract_compat_params(request)
        raw_token = str(params.get("token") or "").strip() or None
        profile, channels = await _verify_compat_auth_and_routing(
            request, explicit_token=raw_token
        )

        storage: Optional[OmniPushStorage] = getattr(request.app.state, "storage", None)
        topic = str(params.get("topic") or "").strip()
        if topic and not profile and not channels:
            if storage is not None and storage.get_profile(topic) is not None:
                profile = topic

        raw_title = params.get("title")
        title = str(raw_title).strip() if raw_title is not None and str(raw_title).strip() else "PushPlus 通知"

        raw_content = params.get("content")
        if isinstance(raw_content, (dict, list)):
            content = json.dumps(raw_content, ensure_ascii=False, indent=2)
        elif raw_content is not None and str(raw_content).strip():
            content = str(raw_content)
        else:
            fallback_c = params.get("desp") or params.get("body")
            content = str(fallback_c).strip() if fallback_c is not None and str(fallback_c).strip() else title

        tpl = str(params.get("template") or "markdown").strip().lower()
        if tpl == "html":
            fmt = MessageFormat.HTML
        elif tpl in ("txt", "text"):
            fmt = MessageFormat.TEXT
        else:
            fmt = MessageFormat.MARKDOWN

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=content,
            format=fmt,
            level=MessageLevel.INFO,
            channels=channels,
            profile=profile,
            source="compat:pushplus",
        )
        report = await eng.dispatch(msg)
        return {
            "code": 200,
            "msg": "请求成功",
            "data": report.message_id,
        }

    async def compat_pushplus_send(request: Request) -> Dict[str, Any]:
        return await _handle_pushplus(request)

    _add_get_post(
        "/compat/pushplus/send",
        compat_pushplus_send,
        op_prefix="compat_pushplus_explicit",
    )
    _add_get_post(
        "/send",
        compat_pushplus_send,
        op_prefix="compat_pushplus_root",
    )

    # ------------------------------------------------------------------
    # 3. Bark (iOS Self-Hosted Server V1/V2)
    # ------------------------------------------------------------------
    @router.get("/compat/bark/ping", operation_id="compat_bark_ping_explicit")
    @router.get("/bark/ping", operation_id="compat_bark_ping_subpath")
    @router.get("/ping", operation_id="compat_bark_ping_root", include_in_schema=False)
    async def compat_bark_ping() -> Dict[str, Any]:
        return {
            "code": 200,
            "message": "pong",
            "timestamp": int(time.time()),
        }

    async def _dispatch_bark_message(
        request: Request,
        raw_key: Optional[str],
        path_title: Optional[str] = None,
        path_body: Optional[str] = None,
        path_category: Optional[str] = None,
    ) -> Dict[str, Any]:
        params = await _extract_compat_params(request)
        effective_key = raw_key
        if not effective_key:
            dk = params.get("device_key") or params.get("key")
            if not dk and isinstance(params.get("device_keys"), list) and params["device_keys"]:
                dk = params["device_keys"][0]
            if not dk:
                dk = params.get("token")
            effective_key = str(dk).strip() if dk is not None else None

        profile, channels = await _verify_compat_auth_and_routing(
            request, explicit_token=effective_key
        )

        storage: Optional[OmniPushStorage] = getattr(request.app.state, "storage", None)
        group_val = str(params.get("group") or "").strip()
        tags = _parse_tags_list(params.get("tags"))
        if path_category and path_category.strip() and path_category.strip() not in tags:
            tags.append(path_category.strip())
        if group_val:
            if group_val not in tags:
                tags.append(group_val)
            if not profile and not channels:
                if storage is not None and storage.get_profile(group_val) is not None:
                    profile = group_val

        title_val = (
            path_title
            if path_title is not None and str(path_title).strip()
            else params.get("title")
        )
        title = str(title_val).strip() if title_val is not None and str(title_val).strip() else "Bark 通知"

        body_val = (
            path_body
            if path_body is not None and str(path_body).strip()
            else (params.get("body") or params.get("content") or params.get("message"))
        )
        content = str(body_val).strip() if body_val is not None and str(body_val).strip() else title

        subtitle = str(params.get("subtitle") or "").strip()
        if subtitle:
            content = f"**{subtitle}**\n\n{content}"

        url = str(params.get("url") or "").strip() or None
        level = _map_bark_level(params.get("level"))

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=content,
            format=MessageFormat.MARKDOWN,
            level=level,
            url=url,
            tags=tags,
            channels=channels,
            profile=profile,
            source="compat:bark",
        )
        await eng.dispatch(msg)
        return {
            "code": 200,
            "message": "success",
            "timestamp": int(time.time()),
        }

    @router.post("/compat/bark/push", operation_id="compat_bark_v2_explicit")
    @router.post("/bark/push", operation_id="compat_bark_v2_subpath")
    @router.post("/push", operation_id="compat_bark_v2_root")
    async def compat_bark_v2_push(request: Request) -> Dict[str, Any]:
        return await _dispatch_bark_message(request=request, raw_key=None)

    async def compat_bark_key_body(
        device_key: str, body: str, request: Request
    ) -> Dict[str, Any]:
        return await _dispatch_bark_message(
            request=request,
            raw_key=device_key,
            path_title=None,
            path_body=body,
        )

    async def compat_bark_key_title_body(
        device_key: str, title: str, body: str, request: Request
    ) -> Dict[str, Any]:
        return await _dispatch_bark_message(
            request=request,
            raw_key=device_key,
            path_title=title,
            path_body=body,
        )

    async def compat_bark_key_category_title_body(
        device_key: str, category: str, title: str, body: str, request: Request
    ) -> Dict[str, Any]:
        return await _dispatch_bark_message(
            request=request,
            raw_key=device_key,
            path_title=title,
            path_body=body,
            path_category=category,
        )

    _add_get_post("/bark/{device_key}/{body}", compat_bark_key_body, op_prefix="compat_bark_2seg")
    _add_get_post("/bark/{device_key}/{title}/{body}", compat_bark_key_title_body, op_prefix="compat_bark_3seg")
    _add_get_post(
        "/bark/{device_key}/{category}/{title}/{body}",
        compat_bark_key_category_title_body,
        op_prefix="compat_bark_4seg",
    )

    # ------------------------------------------------------------------
    # 4. 钉钉 / 企业微信 / 飞书 群机器人 Webhook 伪装兼容
    # ------------------------------------------------------------------
    @router.post("/compat/dingtalk/robot/send", operation_id="compat_dingtalk_explicit")
    @router.post("/robot/send", operation_id="compat_dingtalk_root")
    async def compat_dingtalk_webhook(request: Request) -> Dict[str, Any]:
        access_token = request.query_params.get("access_token", "").strip() or None
        profile, channels = await _verify_compat_auth_and_routing(
            request, explicit_token=access_token
        )
        params = await _extract_compat_params(request)
        title, content, fmt, url = _parse_dingtalk_payload(params)

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=content,
            format=fmt,
            level=MessageLevel.INFO,
            url=url,
            channels=channels,
            profile=profile,
            source="compat:dingtalk",
        )
        await eng.dispatch(msg)
        return {"errcode": 0, "errmsg": "ok"}

    @router.post("/compat/wecom/webhook/send", operation_id="compat_wecom_explicit")
    @router.post("/cgi-bin/webhook/send", operation_id="compat_wecom_root")
    async def compat_wecom_webhook(request: Request) -> Dict[str, Any]:
        key_param = request.query_params.get("key", "").strip() or None
        profile, channels = await _verify_compat_auth_and_routing(
            request, explicit_token=key_param
        )
        params = await _extract_compat_params(request)
        title, content, fmt, url = _parse_wecom_payload(params)

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=content,
            format=fmt,
            level=MessageLevel.INFO,
            url=url,
            channels=channels,
            profile=profile,
            source="compat:wecom",
        )
        await eng.dispatch(msg)
        return {"errcode": 0, "errmsg": "ok"}

    @router.post("/compat/feishu/hook/{token}", operation_id="compat_feishu_explicit")
    @router.post("/open-apis/bot/v2/hook/{token}", operation_id="compat_feishu_root")
    async def compat_feishu_webhook(token: str, request: Request) -> Dict[str, Any]:
        profile, channels = await _verify_compat_auth_and_routing(
            request, explicit_token=token
        )
        params = await _extract_compat_params(request)
        title, content, fmt, url = _parse_feishu_payload(params)

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=content,
            format=fmt,
            level=MessageLevel.INFO,
            url=url,
            channels=channels,
            profile=profile,
            source="compat:feishu",
        )
        await eng.dispatch(msg)
        return {
            "code": 0,
            "msg": "success",
            "StatusCode": 0,
            "StatusMessage": "success",
        }

    # ------------------------------------------------------------------
    # 5. Telegram Bot API 反代 & Gotify 伪装兼容
    # ------------------------------------------------------------------
    async def compat_telegram_send_message(
        token: str, request: Request
    ) -> Dict[str, Any]:
        profile, channels = await _verify_compat_auth_and_routing(
            request,
            explicit_token=token,
            allow_telegram_bot_prefix=True,
        )
        params = await _extract_compat_params(request)
        raw_chat_id = params.get("chat_id", 0)
        chat_id: Any = raw_chat_id
        if isinstance(raw_chat_id, str) and raw_chat_id.lstrip("-").isdigit():
            try:
                chat_id = int(raw_chat_id)
            except ValueError:
                chat_id = raw_chat_id

        storage: Optional[OmniPushStorage] = getattr(request.app.state, "storage", None)
        chat_id_str = str(raw_chat_id).strip() if raw_chat_id is not None else ""
        if chat_id_str and not profile and not channels:
            if storage is not None and storage.get_profile(chat_id_str) is not None:
                profile = chat_id_str

        text_val = params.get("text")
        if text_val is None or not str(text_val).strip():
            text_val = params.get("caption") or params.get("content") or ""
        text_str = str(text_val)

        title = str(params.get("title") or "Telegram 通知").strip() or "Telegram 通知"
        parse_mode = str(params.get("parse_mode") or "").strip().lower()
        fmt = MessageFormat.HTML if parse_mode == "html" else MessageFormat.MARKDOWN

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=text_str or title,
            format=fmt,
            level=MessageLevel.INFO,
            channels=channels,
            profile=profile,
            source="compat:telegram",
        )
        await eng.dispatch(msg)
        return {
            "ok": True,
            "result": {
                "message_id": 1,
                "chat": {"id": chat_id},
                "text": text_str,
            },
        }

    _add_get_post(
        "/compat/telegram/bot{token}/sendMessage",
        compat_telegram_send_message,
        op_prefix="compat_telegram_explicit",
    )
    _add_get_post(
        "/bot{token}/sendMessage",
        compat_telegram_send_message,
        op_prefix="compat_telegram_root",
    )

    @router.post("/compat/gotify/message", operation_id="compat_gotify_explicit")
    @router.post("/message", operation_id="compat_gotify_root")
    async def compat_gotify_message(request: Request) -> Dict[str, Any]:
        params = await _extract_compat_params(request)
        raw_token = (
            request.query_params.get("token", "").strip()
            or request.headers.get("x-gotify-key", "").strip()
            or str(params.get("token") or "").strip()
            or None
        )
        profile, channels = await _verify_compat_auth_and_routing(
            request, explicit_token=raw_token
        )

        title = str(params.get("title") or "Gotify 通知").strip() or "Gotify 通知"
        message_text = str(params.get("message") or params.get("content") or title)

        raw_priority = params.get("priority", 5)
        try:
            priority = int(float(raw_priority))
        except (TypeError, ValueError):
            priority = 5

        if priority >= 8:
            level = MessageLevel.CRITICAL
        elif priority >= 5:
            level = MessageLevel.WARNING
        else:
            level = MessageLevel.INFO

        url: Optional[str] = str(params.get("url") or "").strip() or None
        extras = params.get("extras")
        if not url and isinstance(extras, dict):
            click_cfg = extras.get("client::notification")
            if isinstance(click_cfg, dict) and isinstance(click_cfg.get("click"), dict):
                url = str(click_cfg["click"].get("url") or "").strip() or None

        eng: OmniPushEngine = request.app.state.engine
        msg = PushMessage(
            title=title,
            content=message_text,
            format=MessageFormat.MARKDOWN,
            level=level,
            url=url,
            channels=channels,
            profile=profile,
            source="compat:gotify",
        )
        await eng.dispatch(msg)
        return {
            "id": 1,
            "appid": 1,
            "message": message_text,
            "title": title,
            "priority": priority,
            "date": utc_now_iso(),
        }

    # ------------------------------------------------------------------
    # 6. Dynamic Root Fallback Compat Routes (Registered LAST!)
    # ------------------------------------------------------------------
    async def compat_serverchan_root(
        sendkey: str, request: Request
    ) -> Dict[str, Any]:
        return await _handle_serverchan(sendkey=sendkey, request=request)

    async def compat_bark_root_three_segments(
        device_key: str, title: str, body: str, request: Request
    ) -> Dict[str, Any]:
        if device_key.strip().lower() in RESERVED_ROOT_PREFIXES:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Not Found",
            )
        return await _dispatch_bark_message(
            request=request,
            raw_key=device_key,
            path_title=title,
            path_body=body,
        )

    _add_get_post(
        "/{sendkey}.send",
        compat_serverchan_root,
        op_prefix="compat_serverchan_root",
    )
    _add_get_post(
        "/{device_key}/{title}/{body}",
        compat_bark_root_three_segments,
        op_prefix="compat_bark_root_3seg",
    )

    app.include_router(router)
    return router


__all__ = ["RESERVED_ROOT_PREFIXES", "mount_compat_routes"]
