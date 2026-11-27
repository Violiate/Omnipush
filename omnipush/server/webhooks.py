from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional

from omnipush.formatter import is_safe_url
from omnipush.models import MessageFormat, MessageLevel, PushMessage


def _clean_url(val: Any) -> Optional[str]:
    if isinstance(val, str) and is_safe_url(val.strip()):
        return val.strip()
    return None


def _map_level(raw: Any, default: MessageLevel = MessageLevel.INFO) -> MessageLevel:
    raw_lvl = str(raw or "").strip().lower()
    lvl_map = {
        "debug": MessageLevel.DEBUG,
        "info": MessageLevel.INFO,
        "information": MessageLevel.INFO,
        "notice": MessageLevel.INFO,
        "success": MessageLevel.SUCCESS,
        "ok": MessageLevel.SUCCESS,
        "normal": MessageLevel.SUCCESS,
        "resolved": MessageLevel.SUCCESS,
        "warning": MessageLevel.WARNING,
        "warn": MessageLevel.WARNING,
        "error": MessageLevel.ERROR,
        "err": MessageLevel.ERROR,
        "fail": MessageLevel.ERROR,
        "failed": MessageLevel.ERROR,
        "critical": MessageLevel.CRITICAL,
        "crit": MessageLevel.CRITICAL,
        "fatal": MessageLevel.CRITICAL,
        "emergency": MessageLevel.CRITICAL,
        "alert": MessageLevel.CRITICAL,
    }
    return lvl_map.get(raw_lvl, default)


def _parse_github_webhook(
    payload: Dict[str, Any], headers: Mapping[str, str]
) -> Dict[str, Any]:
    event = ""
    for k, v in headers.items():
        if k.lower() == "x-github-event":
            event = v.strip().lower()
            break

    if not event:
        if "zen" in payload:
            event = "ping"
        elif "workflow_run" in payload:
            event = "workflow_run"
        elif "pull_request" in payload:
            event = "pull_request"
        elif "issue" in payload:
            event = "issues"
        elif "release" in payload:
            event = "release"
        elif "commits" in payload or "pusher" in payload:
            event = "push"
        else:
            event = "event"

    repo = payload.get("repository") or {}
    repo_name = (
        repo.get("full_name")
        or repo.get("name")
        or "GitHub Repository"
    )
    repo_url = _clean_url(repo.get("html_url"))
    sender = (payload.get("sender") or {}).get("login") or "github"

    if event == "ping":
        zen = payload.get("zen") or "Keep it logically awesome."
        hook_id = payload.get("hook_id")
        lines = [
            f"- **仓库**: `{repo_name}`",
            f"- **Zen**: {zen}",
        ]
        if hook_id is not None:
            lines.append(f"- **Hook ID**: `{hook_id}`")
        return {
            "title": "[GitHub] Webhook 连通成功",
            "content": "\n".join(lines),
            "level": MessageLevel.SUCCESS,
            "url": repo_url,
            "tags": ["github", "ping"],
        }

    if event == "push":
        ref = str(payload.get("ref") or "")
        branch = (
            ref[len("refs/heads/") :]
            if ref.startswith("refs/heads/")
            else (ref or "default")
        )
        pusher = (
            (payload.get("pusher") or {}).get("name")
            or sender
        )
        commits: List[Dict[str, Any]] = payload.get("commits") or []
        commit_count = len(commits)
        compare_url = _clean_url(payload.get("compare")) or repo_url

        lines = [
            f"- **仓库**: `{repo_name}`",
            f"- **分支**: `{branch}`",
            f"- **推送者**: `{pusher}`",
            f"- **提交数量**: **{commit_count}**",
        ]
        if commits:
            lines.append("")
            lines.append("### 最近提交摘要")
            for c in commits[:3]:
                sha = str(c.get("id") or "")[:7]
                raw_msg = str(c.get("message") or "").strip().splitlines()
                summary = raw_msg[0] if raw_msg else "(无提交说明)"
                author = (c.get("author") or {}).get("name") or pusher
                lines.append(f"- `{sha}` {summary} — *{author}*")
            if commit_count > 3:
                lines.append(f"- *... 另有 {commit_count - 3} 个提交*")
        if compare_url:
            lines.append("")
            lines.append(f"[查看代码对比 (Compare)]({compare_url})")

        return {
            "title": f"[GitHub] {repo_name}:{branch} 收到 {commit_count} 个提交",
            "content": "\n".join(lines),
            "level": MessageLevel.INFO,
            "url": compare_url,
            "tags": ["github", "push", branch],
        }

    if event == "workflow_run":
        wf = payload.get("workflow_run") or {}
        wf_name = (
            wf.get("name")
            or (payload.get("workflow") or {}).get("name")
            or "GitHub Actions"
        )
        conclusion = str(wf.get("conclusion") or wf.get("status") or "unknown").lower()
        branch = wf.get("head_branch") or "-"
        html_url = _clean_url(wf.get("html_url")) or repo_url
        actor = (wf.get("actor") or {}).get("login") or sender

        if conclusion in ("failure", "timed_out", "startup_failure"):
            level = MessageLevel.ERROR
        elif conclusion == "success":
            level = MessageLevel.SUCCESS
        elif conclusion in ("cancelled", "skipped", "action_required"):
            level = MessageLevel.WARNING
        else:
            level = MessageLevel.INFO

        lines = [
            f"- **仓库**: `{repo_name}`",
            f"- **工作流**: **{wf_name}**",
            f"- **分支**: `{branch}`",
            f"- **触发者**: `{actor}`",
            f"- **执行结论**: `{conclusion.upper()}`",
        ]
        if html_url:
            lines.append(f"- **详情链接**: [查看运行日志]({html_url})")

        return {
            "title": f"[GitHub Actions] {repo_name} - {wf_name}: {conclusion.upper()}",
            "content": "\n".join(lines),
            "level": level,
            "url": html_url,
            "tags": ["github", "workflow_run", conclusion],
        }

    if event in ("issues", "pull_request", "release"):
        action = str(payload.get("action") or "updated")
        obj_key = "issue" if event == "issues" else event
        obj = payload.get(obj_key) or {}
        item_title = (
            obj.get("title")
            or obj.get("name")
            or obj.get("tag_name")
            or f"#{obj.get('number', '')}"
        )
        author = (
            (obj.get("user") or {}).get("login")
            or (obj.get("author") or {}).get("login")
            or sender
        )
        html_url = _clean_url(obj.get("html_url")) or repo_url
        body_snippet = str(obj.get("body") or "").strip()
        if len(body_snippet) > 300:
            body_snippet = body_snippet[:297] + "..."

        label_map = {
            "issues": "Issue",
            "pull_request": "Pull Request",
            "release": "Release",
        }
        kind_label = label_map[event]
        merged = bool(obj.get("merged"))
        level = (
            MessageLevel.SUCCESS
            if (event == "release" and action == "published") or merged
            else MessageLevel.INFO
        )

        lines = [
            f"- **仓库**: `{repo_name}`",
            f"- **类型**: {kind_label} (`{action}`)",
            f"- **标题**: **{item_title}**",
            f"- **作者**: `{author}`",
        ]
        if body_snippet:
            lines.extend(["", f"> {body_snippet}"])
        if html_url:
            lines.extend(["", f"[前往 GitHub 查看详情]({html_url})"])

        return {
            "title": f"[GitHub {kind_label}] {repo_name}: {item_title} ({action})",
            "content": "\n".join(lines),
            "level": level,
            "url": html_url,
            "tags": ["github", event, action],
        }

    action = payload.get("action")
    action_suffix = f" ({action})" if action else ""
    return {
        "title": f"[GitHub] {repo_name} 事件: {event}{action_suffix}",
        "content": f"- **仓库**: `{repo_name}`\n- **事件**: `{event}`\n- **触发者**: `{sender}`",
        "level": MessageLevel.INFO,
        "url": repo_url,
        "tags": ["github", event],
    }


def _parse_gitlab_webhook(
    payload: Dict[str, Any], headers: Mapping[str, str]
) -> Dict[str, Any]:
    kind = str(payload.get("object_kind") or "").strip().lower()
    if not kind:
        gl_header = ""
        for k, v in headers.items():
            if k.lower() == "x-gitlab-event":
                gl_header = v.strip().lower()
                break
        header_map = {
            "push hook": "push",
            "tag push hook": "tag_push",
            "merge request hook": "merge_request",
            "pipeline hook": "pipeline",
            "issue hook": "issue",
        }
        kind = header_map.get(gl_header, gl_header or "event")

    project = payload.get("project") or {}
    project_name = (
        project.get("path_with_namespace")
        or project.get("name")
        or (payload.get("repository") or {}).get("name")
        or "GitLab Project"
    )
    project_url = _clean_url(
        project.get("web_url") or (payload.get("repository") or {}).get("homepage")
    )

    if kind in ("push", "tag_push"):
        ref = str(payload.get("ref") or "")
        branch = (
            ref.split("/", 2)[-1]
            if ref.startswith(("refs/heads/", "refs/tags/"))
            else (ref or "default")
        )
        user_name = (
            payload.get("user_name")
            or payload.get("user_username")
            or (payload.get("user") or {}).get("name")
            or "gitlab"
        )
        commits: List[Dict[str, Any]] = payload.get("commits") or []
        total_cnt = int(payload.get("total_commits_count") or len(commits))
        lines = [
            f"- **项目**: `{project_name}`",
            f"- **引用**: `{branch}`",
            f"- **推送者**: `{user_name}`",
            f"- **提交数量**: **{total_cnt}**",
        ]
        if commits:
            lines.append("")
            lines.append("### 提交记录")
            for c in commits[:3]:
                sha = str(c.get("id") or "")[:8]
                msg_line = (str(c.get("message") or "").strip().splitlines() or [""])[0]
                author = (c.get("author") or {}).get("name") or user_name
                lines.append(f"- `{sha}` {msg_line} — *{author}*")
        return {
            "title": f"[GitLab] {project_name}:{branch} 收到 {total_cnt} 个提交",
            "content": "\n".join(lines),
            "level": MessageLevel.INFO,
            "url": project_url,
            "tags": ["gitlab", kind, branch],
        }

    if kind == "pipeline":
        attrs = payload.get("object_attributes") or {}
        status = str(attrs.get("status") or "unknown").lower()
        ref = attrs.get("ref") or "-"
        pipe_id = attrs.get("id") or "-"
        duration = attrs.get("duration")
        pipe_url = (
            _clean_url(attrs.get("url"))
            or (f"{project_url}/-/pipelines/{pipe_id}" if project_url and pipe_id != "-" else project_url)
        )

        if status == "failed":
            level = MessageLevel.ERROR
        elif status == "success":
            level = MessageLevel.SUCCESS
        elif status in ("canceled", "cancelled", "skipped"):
            level = MessageLevel.WARNING
        else:
            level = MessageLevel.INFO

        lines = [
            f"- **项目**: `{project_name}`",
            f"- **Pipeline**: `#{pipe_id}` (分支 `{ref}`)",
            f"- **状态**: `{status.upper()}`",
        ]
        if duration is not None:
            lines.append(f"- **耗时**: `{duration}s`")
        builds = payload.get("builds") or []
        failed_jobs = [
            b.get("name") for b in builds if str(b.get("status", "")).lower() == "failed" and b.get("name")
        ]
        if failed_jobs:
            lines.append(f"- **失败阶段**: {', '.join(f'`{j}`' for j in failed_jobs[:5])}")

        return {
            "title": f"[GitLab Pipeline] {project_name} #{pipe_id}: {status.upper()}",
            "content": "\n".join(lines),
            "level": level,
            "url": _clean_url(pipe_url),
            "tags": ["gitlab", "pipeline", status],
        }

    if kind in ("merge_request", "issue"):
        attrs = payload.get("object_attributes") or {}
        item_title = attrs.get("title") or kind
        action = str(attrs.get("action") or attrs.get("state") or "updated")
        author = (payload.get("user") or {}).get("name") or "gitlab"
        item_url = _clean_url(attrs.get("url")) or project_url
        label = "Merge Request" if kind == "merge_request" else "Issue"
        level = (
            MessageLevel.SUCCESS
            if action.lower() in ("merge", "merged")
            else MessageLevel.INFO
        )
        lines = [
            f"- **项目**: `{project_name}`",
            f"- **类型**: {label} (`{action}`)",
            f"- **标题**: **{item_title}**",
            f"- **操作人**: `{author}`",
        ]
        if kind == "merge_request" and attrs.get("source_branch") and attrs.get("target_branch"):
            lines.append(
                f"- **分支合并**: `{attrs.get('source_branch')}` -> `{attrs.get('target_branch')}`"
            )
        return {
            "title": f"[GitLab {label}] {project_name}: {item_title} ({action})",
            "content": "\n".join(lines),
            "level": level,
            "url": item_url,
            "tags": ["gitlab", kind, action],
        }

    return {
        "title": f"[GitLab] {project_name} 事件: {kind}",
        "content": f"- **项目**: `{project_name}`\n- **事件类型**: `{kind}`",
        "level": MessageLevel.INFO,
        "url": project_url,
        "tags": ["gitlab", kind],
    }


def _parse_alertmanager_or_grafana_webhook(
    provider: str, payload: Dict[str, Any]
) -> Dict[str, Any]:
    alerts: List[Dict[str, Any]] = payload.get("alerts") or []
    raw_status = str(payload.get("status") or payload.get("state") or "").strip().lower()

    if not raw_status:
        if any(str(a.get("status", "")).lower() == "firing" for a in alerts):
            raw_status = "firing"
        elif alerts and all(str(a.get("status", "")).lower() == "resolved" for a in alerts):
            raw_status = "resolved"
        else:
            raw_status = "firing"

    common_labels = payload.get("commonLabels") or {}
    common_annotations = payload.get("commonAnnotations") or {}

    severities: List[str] = []
    if common_labels.get("severity"):
        severities.append(str(common_labels["severity"]).strip().lower())
    for alert in alerts:
        lbls = alert.get("labels") or {}
        if lbls.get("severity"):
            severities.append(str(lbls["severity"]).strip().lower())

    if raw_status in ("resolved", "ok", "normal"):
        level = MessageLevel.SUCCESS
    elif raw_status in ("firing", "alerting"):
        if "critical" in severities:
            level = MessageLevel.CRITICAL
        else:
            level = MessageLevel.ERROR
    else:
        level = MessageLevel.WARNING

    badge_source = "Grafana" if provider == "grafana" else "Alertmanager"
    primary_alertname = (
        common_labels.get("alertname")
        or ((alerts[0].get("labels") or {}).get("alertname") if alerts else None)
        or payload.get("ruleName")
        or payload.get("title")
        or "监控告警"
    )
    status_label = "已恢复 (RESOLVED)" if level == MessageLevel.SUCCESS else "触发告警 (FIRING)"
    title = payload.get("title") or f"[{badge_source}] {primary_alertname} - {status_label}"
    if badge_source.lower() not in title.lower():
        title = f"[{badge_source}] {title}"

    lines: List[str] = [
        f"- **全局状态**: `{raw_status.upper()}`",
        f"- **告警条数**: **{len(alerts) if alerts else 1}**",
    ]

    if alerts:
        lines.append("")
        for idx, alert in enumerate(alerts[:10], start=1):
            lbls = alert.get("labels") or {}
            annos = alert.get("annotations") or {}
            a_name = lbls.get("alertname") or primary_alertname
            a_sev = lbls.get("severity") or common_labels.get("severity") or "warning"
            a_inst = lbls.get("instance") or lbls.get("pod") or lbls.get("host") or "-"
            a_status = str(alert.get("status") or raw_status).upper()
            summary = (
                annos.get("summary")
                or common_annotations.get("summary")
                or ""
            )
            description = (
                annos.get("description")
                or annos.get("message")
                or common_annotations.get("description")
                or ""
            )
            lines.append(f"### {idx}. [{a_status}] {a_name}")
            lines.append(f"- **级别 (severity)**: `{a_sev}` | **实例 (instance)**: `{a_inst}`")
            if summary:
                lines.append(f"- **摘要**: {summary}")
            if description:
                lines.append(f"- **详情**: {description}")
            lines.append("")
    else:
        msg_body = (
            payload.get("message")
            or common_annotations.get("description")
            or common_annotations.get("summary")
            or ""
        )
        if msg_body:
            lines.extend(["", str(msg_body)])

    ext_url = _clean_url(
        payload.get("externalURL")
        or payload.get("ruleUrl")
        or (alerts[0].get("panelURL") if alerts else None)
        or (alerts[0].get("generatorURL") if alerts else None)
    )

    return {
        "title": title,
        "content": "\n".join(lines).strip(),
        "level": level,
        "url": ext_url,
        "tags": [provider, raw_status],
    }


def _parse_uptime_kuma_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    heartbeat = payload.get("heartbeat") or {}
    monitor = payload.get("monitor") or {}
    msg_text = str(payload.get("msg") or heartbeat.get("msg") or "").strip()

    monitor_name = (
        monitor.get("name")
        or payload.get("title")
        or "Uptime Kuma 监控项"
    )
    monitor_url = _clean_url(monitor.get("url"))
    raw_status = heartbeat.get("status")

    status_int: Optional[int] = None
    if raw_status is not None and raw_status != "":
        try:
            status_int = int(raw_status)
        except (TypeError, ValueError):
            status_int = None

    if status_int == 0:
        level = MessageLevel.CRITICAL
        state_str = "DOWN (故障宕机)"
        title = f"[Uptime Kuma] {monitor_name} 故障宕机 (DOWN)"
    elif status_int == 1:
        level = MessageLevel.SUCCESS
        state_str = "UP (恢复正常)"
        title = f"[Uptime Kuma] {monitor_name} 恢复正常 (UP)"
    else:
        level = MessageLevel.INFO
        state_str = "INFO / TEST"
        title = f"[Uptime Kuma] {monitor_name} 状态通知"

    lines = [
        f"- **监控名称**: **{monitor_name}**",
        f"- **当前状态**: `{state_str}`",
    ]
    if monitor_url:
        lines.append(f"- **监控地址**: [{monitor_url}]({monitor_url})")
    if heartbeat.get("ping") is not None:
        lines.append(f"- **响应延迟**: `{heartbeat.get('ping')} ms`")
    if heartbeat.get("time"):
        lines.append(f"- **检测时间**: `{heartbeat.get('time')}`")
    if msg_text:
        lines.extend(["", f"> {msg_text}"])

    return {
        "title": title,
        "content": "\n".join(lines),
        "level": level,
        "url": monitor_url,
        "tags": ["uptime_kuma", "down" if status_int == 0 else ("up" if status_int == 1 else "test")],
    }


_STRIPE_ZERO_DECIMAL_CURRENCIES = {
    "bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga",
    "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf",
}


def _parse_stripe_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    event_type = str(payload.get("type") or "event").strip()
    event_lower = event_type.lower()
    data_obj = (payload.get("data") or {}).get("object") or {}

    obj_id = str(data_obj.get("id") or payload.get("id") or "-")
    currency_raw = str(data_obj.get("currency") or "").strip().lower()
    currency_upper = currency_raw.upper()

    raw_amount: Any = None
    for key in ("amount_received", "amount_paid", "amount_total", "amount", "amount_due"):
        val = data_obj.get(key)
        if val is not None and val != "":
            raw_amount = val
            break

    amount_display = ""
    if raw_amount is not None:
        try:
            amt_num = float(raw_amount)
            if currency_raw in _STRIPE_ZERO_DECIMAL_CURRENCIES:
                amt_str = f"{int(round(amt_num))}"
            else:
                amt_str = f"{amt_num / 100.0:.2f}"
            amount_display = f"{amt_str} {currency_upper}".strip()
        except (TypeError, ValueError):
            amount_display = f"{raw_amount} {currency_upper}".strip()

    customer_email = (
        data_obj.get("customer_email")
        or data_obj.get("receipt_email")
        or (data_obj.get("customer_details") or {}).get("email")
        or (data_obj.get("billing_details") or {}).get("email")
        or ""
    )
    description = str(data_obj.get("description") or "").strip()
    status = str(data_obj.get("status") or "").strip()
    failure_msg = str(
        data_obj.get("failure_message")
        or (data_obj.get("last_payment_error") or {}).get("message")
        or ""
    ).strip()
    receipt_url = _clean_url(
        data_obj.get("receipt_url") or data_obj.get("hosted_invoice_url")
    )

    if any(tok in event_lower for tok in ("failed", "dispute")):
        level = MessageLevel.ERROR
    elif any(
        tok in event_lower
        for tok in ("canceled", "cancelled", "expired", "deleted", "refunded", "requires_action")
    ):
        level = MessageLevel.WARNING
    elif any(tok in event_lower for tok in ("succeeded", "completed", "paid")):
        level = MessageLevel.SUCCESS
    else:
        level = MessageLevel.INFO

    title = (
        f"[Stripe] {event_type} ({amount_display})"
        if amount_display
        else f"[Stripe] {event_type}"
    )

    lines = [
        f"- **事件类型**: `{event_type}`",
        f"- **对象 ID**: `{obj_id}`",
    ]
    if amount_display:
        lines.append(f"- **金额**: **{amount_display}**")
    if status:
        lines.append(f"- **状态**: `{status}`")
    if customer_email:
        lines.append(f"- **客户邮箱**: `{customer_email}`")
    if description:
        lines.append(f"- **描述**: {description}")
    if failure_msg:
        lines.append(f"- **失败原因**: {failure_msg}")
    if receipt_url:
        lines.extend(["", f"[查看账单/收据]({receipt_url})"])

    return {
        "title": title,
        "content": "\n".join(lines),
        "level": level,
        "url": receipt_url,
        "tags": ["stripe", event_type],
    }


def _parse_afdian_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    ec = payload.get("ec")
    data = payload.get("data") or {}
    data_type = str(data.get("type") or "order").strip()
    order = data.get("order") or {}

    out_trade_no = str(order.get("out_trade_no") or "").strip()
    user_id = str(order.get("user_id") or "").strip()
    plan_title = str(order.get("plan_title") or "自定义赞助").strip()
    month = order.get("month")
    total_amount = str(
        order.get("total_amount")
        if order.get("total_amount") is not None
        else (order.get("show_amount") or "")
    ).strip()
    remark = str(order.get("remark") or "").strip()
    status = order.get("status")

    status_int: Optional[int] = None
    if status is not None and str(status).strip() != "":
        try:
            status_int = int(status)
        except (TypeError, ValueError):
            status_int = None

    if ec is not None and ec != 200:
        level = MessageLevel.ERROR
    elif order and (status_int == 2 or (status_int is None and ec in (None, 200))):
        level = MessageLevel.SUCCESS
    else:
        level = MessageLevel.INFO

    if order:
        amt_label = f"¥{total_amount}" if total_amount else ""
        title = (
            f"[爱发电] 收到赞助订单 {amt_label} ({plan_title})".replace("  ", " ")
        )
    else:
        title = f"[爱发电] Webhook 通知 ({data_type})"

    lines = [f"- **事件类型**: `{data_type}`"]
    if out_trade_no:
        lines.append(f"- **订单号**: `{out_trade_no}`")
    if plan_title and order:
        lines.append(f"- **赞助方案**: **{plan_title}**")
    if total_amount:
        lines.append(f"- **赞助金额**: **¥{total_amount}**")
    if month is not None and str(month).strip() != "":
        lines.append(f"- **赞助时长**: `{month}` 个月")
    if user_id:
        lines.append(f"- **赞助者 ID**: `{user_id}`")
    if status is not None:
        lines.append(f"- **订单状态**: `{status}`")
    if remark:
        lines.extend(["", f"> 留言备注：{remark}"])

    return {
        "title": title,
        "content": "\n".join(lines),
        "level": level,
        "url": None,
        "tags": ["afdian", data_type],
    }


def _parse_lemonsqueezy_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    meta = payload.get("meta") or {}
    event_name = str(meta.get("event_name") or "event").strip()
    event_lower = event_name.lower()

    data = payload.get("data") or {}
    attrs = data.get("attributes") or {}
    order_id = str(data.get("id") or attrs.get("order_number") or "-")

    user_name = str(attrs.get("user_name") or "").strip()
    user_email = str(attrs.get("user_email") or "").strip()
    currency = str(attrs.get("currency") or "").strip().upper()
    total_formatted = str(attrs.get("total_formatted") or "").strip()
    if not total_formatted and attrs.get("total") is not None:
        try:
            total_formatted = f"{float(attrs['total']) / 100.0:.2f} {currency}".strip()
        except (TypeError, ValueError):
            total_formatted = f"{attrs['total']} {currency}".strip()

    status = str(attrs.get("status") or "").strip()
    first_item = attrs.get("first_order_item") or {}
    product_name = str(
        first_item.get("product_name") or attrs.get("product_name") or ""
    ).strip()
    urls = attrs.get("urls") or {}
    receipt_url = _clean_url(
        urls.get("receipt") or urls.get("update_payment_method") or attrs.get("receipt_url")
    )

    if any(tok in event_lower for tok in ("failed", "past_due", "unpaid")) or status.lower() == "failed":
        level = MessageLevel.ERROR
    elif any(tok in event_lower for tok in ("cancelled", "canceled", "expired", "refunded", "paused")):
        level = MessageLevel.WARNING
    elif any(
        tok in event_lower
        for tok in ("order_created", "subscription_created", "payment_success", "payment_recovered", "paid")
    ) or status.lower() == "paid":
        level = MessageLevel.SUCCESS
    else:
        level = MessageLevel.INFO

    title_parts = [f"[LemonSqueezy] {event_name}"]
    if product_name:
        title_parts.append(f"- {product_name}")
    if total_formatted:
        title_parts.append(f"({total_formatted})")
    title = " ".join(title_parts)

    lines = [
        f"- **事件**: `{event_name}`",
        f"- **记录 ID**: `{order_id}`",
    ]
    if product_name:
        lines.append(f"- **商品**: **{product_name}**")
    if total_formatted:
        lines.append(f"- **金额**: **{total_formatted}**")
    if status:
        lines.append(f"- **状态**: `{status}`")
    if user_name or user_email:
        customer_str = f"{user_name} ({user_email})" if user_name and user_email else (user_name or user_email)
        lines.append(f"- **用户**: `{customer_str}`")
    if receipt_url:
        lines.extend(["", f"[查看订单详情]({receipt_url})"])

    return {
        "title": title,
        "content": "\n".join(lines),
        "level": level,
        "url": receipt_url,
        "tags": ["lemonsqueezy", event_name],
    }


def _parse_sentry_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    action = str(payload.get("action") or "triggered").strip()
    data = payload.get("data") or {}
    issue = data.get("issue") if isinstance(data.get("issue"), dict) else {}
    event = (
        data.get("event")
        if isinstance(data.get("event"), dict)
        else (payload.get("event") if isinstance(payload.get("event"), dict) else {})
    )

    raw_project = issue.get("project") or payload.get("project_name") or payload.get("project")
    if isinstance(raw_project, dict):
        project = str(raw_project.get("slug") or raw_project.get("name") or "sentry").strip()
    else:
        project = str(raw_project or "sentry").strip()

    issue_title = str(
        issue.get("title")
        or event.get("title")
        or payload.get("message")
        or payload.get("culprit")
        or "Sentry Alert"
    ).strip()
    culprit = str(
        issue.get("culprit") or event.get("culprit") or payload.get("culprit") or ""
    ).strip()
    raw_level = str(
        issue.get("level") or event.get("level") or payload.get("level") or "error"
    ).strip().lower()
    web_url = _clean_url(
        issue.get("permalink")
        or issue.get("web_url")
        or event.get("web_url")
        or payload.get("url")
    )

    if action.lower() == "resolved":
        level = MessageLevel.SUCCESS
    else:
        level = _map_level(raw_level, default=MessageLevel.ERROR)

    lines = [
        f"- **项目**: `{project}`",
        f"- **动作**: `{action}` | **级别**: `{raw_level.upper()}`",
    ]
    if culprit:
        lines.append(f"- **定位 (Culprit)**: `{culprit}`")

    # Extract exception stacktrace frames summary if available
    exc_container = event.get("exception") or payload.get("exception") or {}
    exc_values = exc_container.get("values") if isinstance(exc_container, dict) else []
    if isinstance(exc_values, list) and exc_values:
        stack_lines: List[str] = []
        for exc_item in exc_values[-2:]:
            if not isinstance(exc_item, dict):
                continue
            exc_type = exc_item.get("type") or "Exception"
            exc_val = exc_item.get("value") or ""
            stack_lines.append(f"{exc_type}: {exc_val}".strip())
            frames = (exc_item.get("stacktrace") or {}).get("frames") or []
            if isinstance(frames, list):
                for frame in frames[-5:]:
                    if not isinstance(frame, dict):
                        continue
                    fname = frame.get("filename") or frame.get("abs_path") or "<unknown>"
                    lineno = frame.get("lineno")
                    func = frame.get("function") or "<module>"
                    loc = f"{fname}:{lineno}" if lineno is not None else str(fname)
                    stack_lines.append(f"  at {loc} in {func}")
        if stack_lines:
            lines.extend(["", "### 异常调用栈摘要", "```text", *stack_lines, "```"])

    if web_url:
        lines.extend(["", f"[前往 Sentry 查看详情]({web_url})"])

    return {
        "title": f"[Sentry] [{project}] {issue_title}",
        "content": "\n".join(lines),
        "level": level,
        "url": web_url,
        "tags": ["sentry", project, raw_level],
    }


def _parse_synology_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    device = str(
        payload.get("hostname")
        or payload.get("device")
        or payload.get("host")
        or payload.get("nas")
        or "Synology DSM"
    ).strip()
    event = str(payload.get("event") or payload.get("event_name") or "").strip()
    raw_title = str(payload.get("title") or "").strip()
    body_text = str(
        payload.get("text")
        or payload.get("message")
        or payload.get("content")
        or payload.get("msg")
        or ""
    ).strip()
    url = _clean_url(payload.get("url") or payload.get("link"))

    raw_sev = payload.get("severity") or payload.get("level")
    if raw_sev:
        level = _map_level(raw_sev, default=MessageLevel.INFO)
    else:
        probe = f"{raw_title} {event} {body_text}".lower()
        if any(k in probe for k in ("critical", "fatal", "crash", "degraded", "损坏", "严重")):
            level = MessageLevel.CRITICAL
        elif any(k in probe for k in ("error", "fail", "失败", "错误", "故障")):
            level = MessageLevel.ERROR
        elif any(k in probe for k in ("warn", "警告", "异常", "空间不足")):
            level = MessageLevel.WARNING
        elif any(k in probe for k in ("success", "completed", "完成", "成功", "恢复")):
            level = MessageLevel.SUCCESS
        else:
            level = MessageLevel.INFO

    if raw_title:
        title = (
            raw_title
            if any(k in raw_title.lower() for k in ("synology", "dsm")) or "群晖" in raw_title
            else f"[群晖 DSM] {raw_title}"
        )
    elif event:
        title = f"[群晖 DSM] {device}: {event}"
    else:
        title = f"[群晖 DSM] {device} 系统通知"

    lines = [f"- **设备**: `{device}`"]
    if event:
        lines.append(f"- **事件**: `{event}`")
    if body_text:
        lines.extend(["", body_text])
    else:
        lines.extend(
            ["", "```json", json.dumps(payload, ensure_ascii=False, indent=2), "```"]
        )

    tags = ["synology", "nas"]
    if event:
        tags.append(event)

    return {
        "title": title,
        "content": "\n".join(lines),
        "level": level,
        "url": url,
        "tags": tags,
    }


def _parse_fnos_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    device = str(
        payload.get("device")
        or payload.get("host")
        or payload.get("hostname")
        or "飞牛 NAS"
    ).strip()
    event = str(payload.get("event") or payload.get("type") or "").strip()
    raw_title = str(payload.get("title") or "").strip()
    body_text = str(
        payload.get("content")
        or payload.get("message")
        or payload.get("msg")
        or payload.get("text")
        or ""
    ).strip()
    url = _clean_url(payload.get("url") or payload.get("link"))

    raw_sev = payload.get("level") or payload.get("severity")
    level = _map_level(raw_sev, default=MessageLevel.INFO)

    if raw_title:
        title = (
            raw_title
            if "飞牛" in raw_title or "fnos" in raw_title.lower()
            else f"[飞牛 NAS] {raw_title}"
        )
    elif event:
        title = f"[飞牛 NAS] {device}: {event}"
    else:
        title = f"[飞牛 NAS] {device} 系统通知"

    lines = [f"- **设备**: `{device}`"]
    if event:
        lines.append(f"- **事件**: `{event}`")
    if body_text:
        lines.extend(["", body_text])
    else:
        lines.extend(
            ["", "```json", json.dumps(payload, ensure_ascii=False, indent=2), "```"]
        )

    tags = ["fnos", "nas"]
    if event:
        tags.append(event)

    return {
        "title": title,
        "content": "\n".join(lines),
        "level": level,
        "url": url,
        "tags": tags,
    }


def _parse_home_assistant_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
    entity_id = str(payload.get("entity_id") or "").strip()
    domain = str(
        payload.get("domain")
        or (entity_id.split(".", 1)[0] if "." in entity_id else "")
    ).strip()
    state = payload.get("state")
    raw_title = str(payload.get("title") or "").strip()
    body_text = str(
        payload.get("message")
        or payload.get("content")
        or payload.get("text")
        or ""
    ).strip()
    url = _clean_url(payload.get("url") or payload.get("link"))
    level = _map_level(
        payload.get("severity") or payload.get("level"),
        default=MessageLevel.INFO,
    )

    if raw_title:
        title = (
            raw_title
            if "home assistant" in raw_title.lower() or "[ha]" in raw_title.lower()
            else f"[Home Assistant] {raw_title}"
        )
    elif entity_id:
        title = (
            f"[Home Assistant] {entity_id} -> {state}"
            if state is not None
            else f"[Home Assistant] {entity_id}"
        )
    else:
        title = "[Home Assistant] 自动化通知"

    lines: List[str] = []
    if entity_id:
        lines.append(f"- **实体 (entity_id)**: `{entity_id}`")
    if domain:
        lines.append(f"- **域 (domain)**: `{domain}`")
    if state is not None and str(state).strip() != "":
        lines.append(f"- **当前状态**: `{state}`")
    if body_text:
        if lines:
            lines.append("")
        lines.append(body_text)
    elif not lines:
        lines.extend(
            ["```json", json.dumps(payload, ensure_ascii=False, indent=2), "```"]
        )

    tags = ["home_assistant"]
    if domain:
        tags.append(domain)

    return {
        "title": title,
        "content": "\n".join(lines),
        "level": level,
        "url": url,
        "tags": tags,
    }


def _parse_generic_or_qinglong_webhook(
    provider: str, payload: Dict[str, Any]
) -> Dict[str, Any]:
    title_candidates = ("title", "subject", "name", "header", "event")
    body_candidates = ("content", "message", "desp", "body", "text", "msg", "description")

    extracted_title = ""
    for key in title_candidates:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            extracted_title = val.strip()
            break
    if not extracted_title:
        prefix = "青龙面板" if provider == "qinglong" else provider
        extracted_title = f"[{prefix}] Webhook 通知"

    extracted_body = ""
    for key in body_candidates:
        val = payload.get(key)
        if val is not None and str(val).strip():
            extracted_body = (
                json.dumps(val, ensure_ascii=False, indent=2)
                if isinstance(val, (dict, list))
                else str(val).strip()
            )
            break

    if not extracted_body:
        extracted_body = (
            "```json\n"
            + json.dumps(payload, ensure_ascii=False, indent=2)
            + "\n```"
        )

    level = MessageLevel.INFO
    raw_lvl = str(payload.get("level") or payload.get("severity") or "").strip().lower()
    lvl_map = {
        "debug": MessageLevel.DEBUG,
        "info": MessageLevel.INFO,
        "success": MessageLevel.SUCCESS,
        "ok": MessageLevel.SUCCESS,
        "warning": MessageLevel.WARNING,
        "warn": MessageLevel.WARNING,
        "error": MessageLevel.ERROR,
        "err": MessageLevel.ERROR,
        "critical": MessageLevel.CRITICAL,
        "fatal": MessageLevel.CRITICAL,
    }
    if raw_lvl in lvl_map:
        level = lvl_map[raw_lvl]

    url = _clean_url(payload.get("url") or payload.get("link"))

    return {
        "title": extracted_title,
        "content": extracted_body,
        "level": level,
        "url": url,
        "tags": [provider],
    }


def normalize_inbound_webhook(
    provider: str,
    payload: Dict[str, Any],
    headers: Optional[Mapping[str, str]] = None,
    channels: Optional[List[str]] = None,
    profile: Optional[str] = None,
) -> PushMessage:
    """
    Convert heterogeneous third-party inbound webhook JSON payloads
    into a standardized Markdown `PushMessage`.
    """
    hdrs = headers or {}
    provider_raw = str(provider or "generic").strip().lower()
    provider_canonical = provider_raw.replace("-", "_")

    if provider_canonical == "github":
        parsed = _parse_github_webhook(payload, hdrs)
    elif provider_canonical == "gitlab":
        parsed = _parse_gitlab_webhook(payload, hdrs)
    elif provider_canonical in ("grafana", "alertmanager", "prometheus"):
        parsed = _parse_alertmanager_or_grafana_webhook(provider_canonical, payload)
    elif provider_canonical == "uptime_kuma":
        parsed = _parse_uptime_kuma_webhook(payload)
    elif provider_canonical == "stripe":
        parsed = _parse_stripe_webhook(payload)
    elif provider_canonical == "afdian":
        parsed = _parse_afdian_webhook(payload)
    elif provider_canonical in ("lemonsqueezy", "lemon_squeezy"):
        parsed = _parse_lemonsqueezy_webhook(payload)
    elif provider_canonical == "sentry":
        parsed = _parse_sentry_webhook(payload)
    elif provider_canonical in ("synology", "dsm"):
        parsed = _parse_synology_webhook(payload)
    elif provider_canonical in ("fnos", "feiniu", "fn_os"):
        parsed = _parse_fnos_webhook(payload)
    elif provider_canonical in ("home_assistant", "ha", "homeassistant"):
        parsed = _parse_home_assistant_webhook(payload)
    else:
        parsed = _parse_generic_or_qinglong_webhook(provider_canonical, payload)

    return PushMessage(
        title=parsed["title"],
        content=parsed["content"],
        format=MessageFormat.MARKDOWN,
        level=parsed["level"],
        url=parsed.get("url"),
        tags=parsed.get("tags", [provider_canonical]),
        channels=channels,
        profile=profile,
        source=f"webhook:{provider_canonical}",
        extra={"webhook_provider": provider_canonical},
    )
