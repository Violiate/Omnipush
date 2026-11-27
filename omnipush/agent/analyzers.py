from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse
from typing import Any, Dict, List, Literal, Optional, Set, Tuple, Union

import httpx
from pydantic import BaseModel, ConfigDict, Field

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.agent.analyzers")

from omnipush.agent.tools import DiagnosticToolkit
from omnipush.channels.base import get_shared_ssl_context
from omnipush.models import PushMessage, RunbookItem, utc_now_iso
from omnipush.storage import OmniPushStorage

SECRET_MASK = "********"

DEFAULT_AGENT_SYSTEM_PROMPT = (
    "你是 OmniPush 智能运维与研发排障专家（SRE & DevOps Diagnostic Agent）。\n"
    "请针对收到的告警通知展开严谨的根因分析。若上下文不足且工具可用，请按需调用只读诊断工具"
    "（检索历史相似告警、读取安全白名单日志尾部、探测公开 HTTP 端点或查看系统快照）。\n"
    "请使用清晰、精炼的中文结构化 Markdown 输出最终报告，必须包含以下章节：\n"
    "1. **根因定位**：指出最可能的故障原因与触发链路；\n"
    "2. **影响等级与范围**：评估业务影响面与紧急程度；\n"
    "3. **排查与修复建议**：给出可直接执行的核查步骤与修复方案。"
)

AGENT_SETTING_KEYS: tuple[str, ...] = (
    "agent_enabled",
    "agent_mode",
    "agent_dispatch_strategy",
    "agent_push_followup",
    "agent_suggest_runbooks",
    "agent_base_url",
    "agent_api_key",
    "agent_model",
    "agent_enable_tools",
    "agent_allowed_log_dirs",
    "agent_max_tool_rounds",
    "agent_timeout",
    "agent_system_prompt",
    "agent_cli_command",
    "agent_cli_workdir",
    "agent_cli_timeout",
)

_PLACEHOLDER_PATTERN = re.compile(r"\{(prompt|title|content|level|message_id)\}")
_RECOMMENDED_RUNBOOK_LINE_RE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?(?:\*\*)?RECOMMENDED_RUNBOOK(?:\*\*)?\s*[:：]\s*`?([A-Za-z0-9_\-]+)`?(?:\s*[|｜\-–—]\s*(.+?))?\s*$"
)
_RECOMMENDED_RUNBOOK_JSON_ID_RE = re.compile(
    r'"recommended_runbook_id"\s*:\s*"([A-Za-z0-9_\-]+)"'
)
_RECOMMENDED_RUNBOOK_JSON_REASON_RE = re.compile(
    r'"recommended_runbook_reason"\s*:\s*"([^"]*)"'
)


class AgentConfig(BaseModel):
    """Configuration model for OmniPush Dual-Engine AI Diagnostic Agent."""

    model_config = ConfigDict(extra="ignore")

    agent_enabled: bool = False
    agent_mode: Literal["llm_api", "cli", "auto"] = "auto"
    agent_dispatch_strategy: Literal["async_followup", "inline_enrich"] = "async_followup"
    agent_push_followup: bool = True
    agent_suggest_runbooks: bool = False

    # LLM API Engine Parameters
    agent_base_url: str = "https://api.openai.com/v1"
    agent_api_key: str = ""
    agent_model: str = "gpt-4o-mini"
    agent_enable_tools: bool = True
    agent_allowed_log_dirs: List[str] = Field(default_factory=list)
    agent_max_tool_rounds: int = Field(default=3, ge=0, le=15)
    agent_timeout: float = Field(default=45.0, gt=0.0)
    agent_system_prompt: str = DEFAULT_AGENT_SYSTEM_PROMPT

    # External CLI Agent Engine Parameters
    agent_cli_command: Union[str, List[str]] = ""
    agent_cli_workdir: str = ""
    agent_cli_timeout: float = Field(default=60.0, gt=0.0)


class AgentAnalysisResult(BaseModel):
    """Structured diagnostic outcome returned by `LLMApiAnalyzer`, `CLIAgentAnalyzer`, or `AgentOrchestrator`."""

    model_config = ConfigDict(extra="ignore")

    message_id: str
    success: bool
    engine: str = "none"
    model: str = ""
    analysis: str = ""
    error: Optional[str] = None
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    followup_message_id: Optional[str] = None
    recommended_runbook_id: Optional[str] = None
    recommended_runbook_reason: Optional[str] = None
    latency_ms: float = 0.0
    created_at: str = Field(default_factory=utc_now_iso)


def _parse_bool_env(val: str) -> bool:
    return val.strip().lower() in ("1", "true", "yes", "on")


def is_local_keyless_llm_url(base_url: str) -> bool:
    """Detect local keyless LLM endpoints such as Ollama (`http://127.0.0.1:11434/v1`)."""
    raw = str(base_url or "").strip()
    if not raw:
        return False
    lower = raw.lower()
    if "ollama" in lower or ":11434" in lower:
        return True
    try:
        parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").strip().lower()
        return host in ("127.0.0.1", "localhost", "::1")
    except ValueError:
        return False


def parse_cli_command(cmd: Union[str, List[str], None]) -> List[str]:
    """
    Safely split CLI command into an argument vector without invoking a shell.
    Strips residual outer quotes left by `shlex.split(..., posix=False)` on Windows.
    """
    if cmd is None:
        return []
    if isinstance(cmd, list):
        return [str(part) for part in cmd if str(part) != ""]

    raw_str = str(cmd).strip()
    if not raw_str:
        return []

    is_windows = os.name == "nt"
    parts = shlex.split(raw_str, posix=not is_windows)
    if is_windows:
        cleaned: List[str] = []
        for token in parts:
            if (
                len(token) >= 2
                and token[0] == token[-1]
                and token[0] in ('"', "'")
            ):
                token = token[1:-1]
            cleaned.append(token)
        return cleaned
    return parts


def resolve_effective_engine(
    config: AgentConfig,
    has_injected_http_client: bool = False,
) -> Optional[Literal["llm_api", "cli"]]:
    """
    Determine which diagnostic engine (`"llm_api"` or `"cli"`) is ready to run,
    or `None` if neither engine has credentials/commands configured.
    """
    llm_ready = bool(
        config.agent_api_key.strip()
        or is_local_keyless_llm_url(config.agent_base_url)
        or (
            has_injected_http_client
            and config.agent_base_url.strip() != "https://api.openai.com/v1"
        )
        or (has_injected_http_client and config.agent_mode == "llm_api")
    )
    cli_ready = bool(parse_cli_command(config.agent_cli_command))

    if config.agent_mode == "llm_api":
        return "llm_api" if llm_ready else None
    if config.agent_mode == "cli":
        return "cli" if cli_ready else None

    # auto mode: prefer configured llm_api, fallback to cli
    if llm_ready:
        return "llm_api"
    if cli_ready:
        return "cli"
    return None


def load_agent_config(storage: Optional[OmniPushStorage] = None) -> AgentConfig:
    """
    Load `AgentConfig` from `storage` `settings` table with `OMNIPUSH_AGENT_*` env fallbacks.
    """
    raw_data: Dict[str, Any] = {}
    if storage is not None:
        all_settings = storage.get_all_settings()
        for key in AGENT_SETTING_KEYS:
            if key in all_settings and all_settings[key] is not None:
                raw_data[key] = all_settings[key]

    # Environment variable fallbacks when DB value is absent or empty string
    env_map: Dict[str, str] = {
        "agent_enabled": "OMNIPUSH_AGENT_ENABLED",
        "agent_mode": "OMNIPUSH_AGENT_MODE",
        "agent_dispatch_strategy": "OMNIPUSH_AGENT_DISPATCH_STRATEGY",
        "agent_push_followup": "OMNIPUSH_AGENT_PUSH_FOLLOWUP",
        "agent_suggest_runbooks": "OMNIPUSH_AGENT_SUGGEST_RUNBOOKS",
        "agent_base_url": "OMNIPUSH_AGENT_BASE_URL",
        "agent_api_key": "OMNIPUSH_AGENT_API_KEY",
        "agent_model": "OMNIPUSH_AGENT_MODEL",
        "agent_cli_command": "OMNIPUSH_AGENT_CLI_COMMAND",
        "agent_cli_workdir": "OMNIPUSH_AGENT_CLI_WORKDIR",
    }
    for field_key, env_name in env_map.items():
        env_val = os.environ.get(env_name, "").strip()
        if not env_val:
            continue
        existing = raw_data.get(field_key)
        if existing is None or existing == "":
            if field_key in (
                "agent_enabled",
                "agent_push_followup",
                "agent_suggest_runbooks",
            ):
                raw_data[field_key] = _parse_bool_env(env_val)
            else:
                raw_data[field_key] = env_val

    env_log_dirs = os.environ.get("OMNIPUSH_AGENT_ALLOWED_LOG_DIRS", "").strip()
    if env_log_dirs and not raw_data.get("agent_allowed_log_dirs"):
        raw_data["agent_allowed_log_dirs"] = [
            p.strip() for p in env_log_dirs.split(os.pathsep) if p.strip()
        ]

    if isinstance(raw_data.get("agent_allowed_log_dirs"), str):
        raw_dirs_str = str(raw_data["agent_allowed_log_dirs"]).strip()
        raw_data["agent_allowed_log_dirs"] = (
            [d.strip() for d in raw_dirs_str.split(",") if d.strip()]
            if raw_dirs_str
            else []
        )

    return AgentConfig.model_validate(raw_data)


def save_agent_config(
    storage: OmniPushStorage,
    updates: Union[AgentConfig, Dict[str, Any]],
) -> AgentConfig:
    """
    Validate and persist partial or full `AgentConfig` updates into SQLite,
    preserving the stored `agent_api_key` when submitted as `SECRET_MASK` ("********").
    """
    current = load_agent_config(storage)
    merged = current.model_dump()

    incoming = (
        updates.model_dump()
        if isinstance(updates, AgentConfig)
        else dict(updates or {})
    )
    for key, val in incoming.items():
        if key not in AGENT_SETTING_KEYS:
            continue
        if key == "agent_api_key" and val == SECRET_MASK:
            # Keep existing DB or current key intact
            db_existing = storage.get_setting("agent_api_key", default=None)
            if db_existing is not None:
                merged["agent_api_key"] = db_existing
            continue
        merged[key] = val

    validated = AgentConfig.model_validate(merged)
    for key, val in validated.model_dump().items():
        storage.set_setting(key, val)
    return validated


def mask_agent_config(
    config: AgentConfig, reveal_secrets: bool = False
) -> Dict[str, Any]:
    """Serialize `AgentConfig` to dict with `agent_api_key` masked unless `reveal_secrets=True`."""
    dumped = config.model_dump(mode="json")
    if not reveal_secrets and dumped.get("agent_api_key"):
        dumped["agent_api_key"] = SECRET_MASK
    return dumped


def build_alert_user_prompt(msg: PushMessage) -> str:
    """Construct structured diagnostic user prompt from a `PushMessage`."""
    parts = [
        "请对以下告警通知进行排障分析：",
        f"- **消息 ID**: `{msg.id}`",
        f"- **告警级别**: `{msg.level.value.upper()}`",
        f"- **消息来源**: `{msg.source}`",
        f"- **告警标题**: {msg.title}",
        f"- **发生时间**: `{msg.created_at}`",
    ]
    if msg.tags:
        parts.append(f"- **标签**: {', '.join(msg.tags)}")
    if msg.url:
        parts.append(f"- **关联链接**: {msg.url}")
    parts.extend(
        [
            "",
            "### 告警正文内容",
            msg.content,
        ]
    )
    return "\n".join(parts)


def build_runbook_catalog_prompt(runbooks: List[RunbookItem]) -> str:
    """Build a prompt appendix listing administrator-whitelisted Runbooks for AI suggestion."""
    if not runbooks:
        return ""
    lines = [
        "",
        "### 可用白名单自愈动作库 (Whitelisted Runbooks)",
        "以下为管理员预先批准且已启用的自愈动作清单（严禁编造清单之外的 ID 或任意 Shell 命令）：",
    ]
    for rb in runbooks:
        desc = (rb.description or "无补充说明").strip()
        lines.append(f"- `{rb.id}` | 名称: {rb.name} | 说明: {desc}")
    lines.extend(
        [
            "",
            "如果上述白名单中存在能高置信度修复当前故障的动作，请在诊断报告末尾单独输出一行：",
            "RECOMMENDED_RUNBOOK: <runbook_id> | <简短推荐理由>",
            "若无完全匹配的自愈动作，请勿输出该行。",
        ]
    )
    return "\n".join(lines)


def extract_recommended_runbook(
    text: str,
    valid_runbook_ids: Set[str],
) -> Tuple[Optional[str], Optional[str]]:
    """
    Parse `RECOMMENDED_RUNBOOK: <id> | <reason>` or JSON `"recommended_runbook_id"`
    from AI output, strictly enforcing membership in `valid_runbook_ids`.
    """
    if not text or not valid_runbook_ids:
        return None, None

    # 1. Line marker format: RECOMMENDED_RUNBOOK: <runbook_id> | <brief reason>
    matches = list(_RECOMMENDED_RUNBOOK_LINE_RE.finditer(text))
    for match in reversed(matches):
        cand_id = (match.group(1) or "").strip()
        if cand_id in valid_runbook_ids:
            raw_reason = (match.group(2) or "").strip()
            return cand_id, (raw_reason or None)

    # 2. Fallback JSON format: {"recommended_runbook_id": "...", "recommended_runbook_reason": "..."}
    id_match = _RECOMMENDED_RUNBOOK_JSON_ID_RE.search(text)
    if id_match:
        cand_id = id_match.group(1).strip()
        if cand_id in valid_runbook_ids:
            reason_match = _RECOMMENDED_RUNBOOK_JSON_REASON_RE.search(text)
            raw_reason = reason_match.group(1).strip() if reason_match else ""
            return cand_id, (raw_reason or None)

    return None, None


class LLMApiAnalyzer:
    """
    OpenAI-compatible Chat Completions diagnostic engine supporting ReAct multi-round
    read-only `tool_calls` and automatic 400 fallback for models without function-calling support.
    """

    def __init__(
        self,
        storage: Optional[OmniPushStorage] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.storage = storage
        self.http_client = http_client

    async def analyze(
        self,
        msg: PushMessage,
        config: AgentConfig,
    ) -> AgentAnalysisResult:
        start = time.perf_counter()
        endpoint = f"{config.agent_base_url.rstrip('/')}/chat/completions"
        api_key = config.agent_api_key.strip() or (
            "ollama" if is_local_keyless_llm_url(config.agent_base_url) else "none"
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        toolkit = DiagnosticToolkit(
            storage=self.storage,
            allowed_log_dirs=config.agent_allowed_log_dirs,
            http_client=self.http_client,
            current_message_id=msg.id,
        )

        enabled_runbooks: List[RunbookItem] = []
        valid_runbook_ids: Set[str] = set()
        if config.agent_suggest_runbooks and self.storage is not None:
            enabled_runbooks = self.storage.list_runbooks(enabled_only=True)
            valid_runbook_ids = {rb.id for rb in enabled_runbooks}

        user_prompt = build_alert_user_prompt(msg)
        if enabled_runbooks:
            user_prompt = f"{user_prompt}\n{build_runbook_catalog_prompt(enabled_runbooks)}"

        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": config.agent_system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        tool_call_records: List[Dict[str, Any]] = []
        tools_enabled = bool(
            config.agent_enable_tools and config.agent_max_tool_rounds > 0
        )
        max_rounds = max(0, int(config.agent_max_tool_rounds))

        async def _execute_loop(client: httpx.AsyncClient) -> AgentAnalysisResult:
            nonlocal tools_enabled
            for round_idx in range(max_rounds + 1):
                req_body: Dict[str, Any] = {
                    "model": config.agent_model,
                    "messages": messages,
                    "temperature": 0.2,
                }
                sending_tools = tools_enabled and (round_idx < max_rounds)
                if sending_tools:
                    req_body["tools"] = toolkit.get_openai_tools_schema()
                    req_body["tool_choice"] = "auto"

                resp = await client.post(endpoint, headers=headers, json=req_body)

                # Graceful fallback if model/endpoint returns 400 rejecting `tools` schema
                if resp.status_code == 400 and sending_tools:
                    tools_enabled = False
                    if self.storage is not None:
                        self.storage.add_agent_log(
                            event_type="agent.tools_fallback",
                            summary="Model returned HTTP 400 with tools schema; falling back to pure prompt mode.",
                            message_id=msg.id,
                            detail={"status_code": 400, "response": resp.text[:300]},
                        )
                    fallback_body = {
                        "model": config.agent_model,
                        "messages": messages,
                        "temperature": 0.2,
                    }
                    resp = await client.post(
                        endpoint, headers=headers, json=fallback_body
                    )

                if resp.status_code >= 400:
                    elapsed = round((time.perf_counter() - start) * 1000.0, 2)
                    return AgentAnalysisResult(
                        message_id=msg.id,
                        success=False,
                        engine="llm_api",
                        model=config.agent_model,
                        error=f"LLM API HTTP {resp.status_code}: {resp.text[:400]}",
                        tool_calls=tool_call_records,
                        latency_ms=elapsed,
                    )

                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    elapsed = round((time.perf_counter() - start) * 1000.0, 2)
                    return AgentAnalysisResult(
                        message_id=msg.id,
                        success=False,
                        engine="llm_api",
                        model=config.agent_model,
                        error="LLM API returned empty choices.",
                        tool_calls=tool_call_records,
                        latency_ms=elapsed,
                    )

                assistant_msg = choices[0].get("message") or {}
                raw_tool_calls = assistant_msg.get("tool_calls") or []

                if raw_tool_calls and tools_enabled and round_idx < max_rounds:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": assistant_msg.get("content") or "",
                            "tool_calls": raw_tool_calls,
                        }
                    )
                    for call_idx, tc in enumerate(raw_tool_calls):
                        tc_id = str(tc.get("id") or f"call_{round_idx}_{call_idx}")
                        fn_obj = tc.get("function") or {}
                        fn_name = str(fn_obj.get("name") or "")
                        raw_args = fn_obj.get("arguments", "{}")

                        parsed_args: Any = raw_args
                        if isinstance(raw_args, str):
                            try:
                                parsed_args = json.loads(raw_args)
                            except json.JSONDecodeError:
                                parsed_args = {"_raw": raw_args}

                        tool_res = await toolkit.execute_tool(fn_name, raw_args)
                        record_entry = {
                            "round": round_idx + 1,
                            "tool_call_id": tc_id,
                            "name": fn_name,
                            "arguments": parsed_args,
                            "result": tool_res,
                        }
                        tool_call_records.append(record_entry)

                        if self.storage is not None:
                            self.storage.add_agent_log(
                                event_type="agent.tool_call",
                                summary=f"Executed diagnostic tool '{fn_name}' (round {round_idx + 1})",
                                message_id=msg.id,
                                detail=record_entry,
                            )

                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc_id,
                                "name": fn_name,
                                "content": json.dumps(tool_res, ensure_ascii=False),
                            }
                        )
                    continue

                final_text = str(assistant_msg.get("content") or "").strip()
                elapsed = round((time.perf_counter() - start) * 1000.0, 2)
                if not final_text:
                    return AgentAnalysisResult(
                        message_id=msg.id,
                        success=False,
                        engine="llm_api",
                        model=config.agent_model,
                        error="LLM API returned an empty diagnostic response.",
                        tool_calls=tool_call_records,
                        latency_ms=elapsed,
                    )

                rec_rb_id, rec_rb_reason = extract_recommended_runbook(
                    final_text, valid_runbook_ids
                )
                return AgentAnalysisResult(
                    message_id=msg.id,
                    success=True,
                    engine="llm_api",
                    model=config.agent_model,
                    analysis=final_text,
                    tool_calls=tool_call_records,
                    recommended_runbook_id=rec_rb_id,
                    recommended_runbook_reason=rec_rb_reason,
                    latency_ms=elapsed,
                )

            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            return AgentAnalysisResult(
                message_id=msg.id,
                success=False,
                engine="llm_api",
                model=config.agent_model,
                error=f"Exceeded max tool rounds ({max_rounds}) without final conclusion.",
                tool_calls=tool_call_records,
                latency_ms=elapsed,
            )

        timeout_sec = max(0.1, float(config.agent_timeout))
        try:
            if self.http_client is not None:
                return await asyncio.wait_for(
                    _execute_loop(self.http_client), timeout=timeout_sec
                )

            async with httpx.AsyncClient(
                timeout=timeout_sec,
                verify=get_shared_ssl_context(),
            ) as local_client:
                return await asyncio.wait_for(
                    _execute_loop(local_client), timeout=timeout_sec
                )
        except asyncio.TimeoutError:
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            if self.storage is not None:
                self.storage.add_agent_log(
                    event_type="agent.timeout",
                    summary=f"LLM API analyzer timed out after {timeout_sec}s",
                    message_id=msg.id,
                    detail={"timeout": timeout_sec},
                )
            return AgentAnalysisResult(
                message_id=msg.id,
                success=False,
                engine="llm_api",
                model=config.agent_model,
                error=f"LLM API analysis timed out after {timeout_sec}s.",
                tool_calls=tool_call_records,
                latency_ms=elapsed,
            )
        except Exception as exc:
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            return AgentAnalysisResult(
                message_id=msg.id,
                success=False,
                engine="llm_api",
                model=config.agent_model,
                error=f"{type(exc).__name__}: {exc}",
                tool_calls=tool_call_records,
                latency_ms=elapsed,
            )


class CLIAgentAnalyzer:
    """
    Subprocess-isolated CLI Agent diagnostic engine (compatible with `claude -p`, `codex exec`,
    or custom Python/Node scripts). Never invokes `shell=True`.
    """

    def __init__(self, storage: Optional[OmniPushStorage] = None) -> None:
        self.storage = storage

    async def analyze(
        self,
        msg: PushMessage,
        config: AgentConfig,
    ) -> AgentAnalysisResult:
        start = time.perf_counter()
        raw_argv = parse_cli_command(config.agent_cli_command)
        if not raw_argv:
            return AgentAnalysisResult(
                message_id=msg.id,
                success=False,
                engine="cli",
                error="CLI Agent command (agent_cli_command) is empty.",
            )

        enabled_runbooks: List[RunbookItem] = []
        valid_runbook_ids: Set[str] = set()
        if config.agent_suggest_runbooks and self.storage is not None:
            enabled_runbooks = self.storage.list_runbooks(enabled_only=True)
            valid_runbook_ids = {rb.id for rb in enabled_runbooks}

        user_prompt = build_alert_user_prompt(msg)
        if enabled_runbooks:
            user_prompt = f"{user_prompt}\n{build_runbook_catalog_prompt(enabled_runbooks)}"
        full_prompt = f"{config.agent_system_prompt}\n\n{user_prompt}"
        replacements: Dict[str, str] = {
            "prompt": full_prompt,
            "title": msg.title,
            "content": msg.content,
            "level": msg.level.value,
            "message_id": msg.id,
        }

        rendered_argv = [
            _PLACEHOLDER_PATTERN.sub(lambda m: replacements[m.group(1)], token)
            for token in raw_argv
        ]

        alert_context = {
            "message_id": msg.id,
            "title": msg.title,
            "content": msg.content,
            "level": msg.level.value,
            "format": msg.format.value,
            "url": msg.url,
            "tags": msg.tags,
            "source": msg.source,
            "extra": msg.extra,
            "created_at": msg.created_at,
            "prompt": full_prompt,
        }
        alert_json_str = json.dumps(alert_context, ensure_ascii=False)

        child_env = os.environ.copy()
        child_env["OMNIPUSH_ALERT_JSON"] = alert_json_str
        child_env["PYTHONIOENCODING"] = "utf-8"
        child_env["PYTHONUTF8"] = "1"

        workdir = config.agent_cli_workdir.strip() or None
        timeout_sec = max(0.05, float(config.agent_cli_timeout))
        cli_label = rendered_argv[0]
        resolved_exe = shutil.which(rendered_argv[0]) or rendered_argv[0]
        exec_argv = [resolved_exe, *rendered_argv[1:]]
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if sys.platform == "win32"
            else 0
        )

        proc: Optional[asyncio.subprocess.Process] = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *exec_argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
                env=child_env,
                creationflags=creationflags,
            )

            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(input=alert_json_str.encode("utf-8")),
                timeout=timeout_sec,
            )
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)

            stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
            stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

            if proc.returncode != 0:
                err_msg = (
                    stderr_text
                    or stdout_text
                    or f"CLI Agent exited with non-zero code {proc.returncode}"
                )
                return AgentAnalysisResult(
                    message_id=msg.id,
                    success=False,
                    engine="cli",
                    model=cli_label,
                    error=f"CLI exit code {proc.returncode}: {err_msg[:500]}",
                    latency_ms=elapsed,
                )

            if not stdout_text:
                return AgentAnalysisResult(
                    message_id=msg.id,
                    success=False,
                    engine="cli",
                    model=cli_label,
                    error="CLI Agent produced empty stdout output.",
                    latency_ms=elapsed,
                )

            rec_rb_id, rec_rb_reason = extract_recommended_runbook(
                stdout_text, valid_runbook_ids
            )
            return AgentAnalysisResult(
                message_id=msg.id,
                success=True,
                engine="cli",
                model=cli_label,
                analysis=stdout_text,
                recommended_runbook_id=rec_rb_id,
                recommended_runbook_reason=rec_rb_reason,
                latency_ms=elapsed,
            )

        except asyncio.TimeoutError:
            if proc is not None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await proc.communicate()
                except Exception:
                    try:
                        await proc.wait()
                    except Exception:
                        pass

            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            if self.storage is not None:
                self.storage.add_agent_log(
                    event_type="agent.timeout",
                    summary=f"CLI Agent subprocess timed out after {timeout_sec}s and was killed",
                    message_id=msg.id,
                    detail={"timeout": timeout_sec, "executable": cli_label},
                )
            return AgentAnalysisResult(
                message_id=msg.id,
                success=False,
                engine="cli",
                model=cli_label,
                error=f"CLI Agent timed out after {timeout_sec}s (process killed).",
                latency_ms=elapsed,
            )
        except Exception as exc:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            return AgentAnalysisResult(
                message_id=msg.id,
                success=False,
                engine="cli",
                model=cli_label,
                error=f"{type(exc).__name__}: {exc}",
                latency_ms=elapsed,
            )
