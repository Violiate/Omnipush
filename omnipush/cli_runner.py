from __future__ import annotations

import asyncio
import locale
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

import httpx

from omnipush.engine import OmniPushEngine
from omnipush.models import MessageFormat, MessageLevel, PushMessage

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")

DEFAULT_TAIL_MAX_LINES = 35
DEFAULT_TAIL_MAX_CHARS = 3500


def strip_ansi(text: str) -> str:
    """Remove ANSI CSI terminal escape sequences from captured output."""
    if not text:
        return ""
    return ANSI_ESCAPE_RE.sub("", text)


def format_duration_cn(seconds: float) -> str:
    """
    Format elapsed wall-clock seconds into plain human-readable Chinese duration.
    Examples: "0.8秒", "42.5秒", "12分08秒", "1小时15分".
    """
    sec = max(0.0, float(seconds))
    if sec < 59.95:
        return f"{sec:.1f}秒"

    total_seconds = int(sec)
    if total_seconds < 3600:
        minutes, rem_seconds = divmod(total_seconds, 60)
        return f"{minutes}分{rem_seconds:02d}秒"

    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    return f"{hours}小时{minutes:02d}分"


def normalize_wrapped_command(command: Sequence[str]) -> List[str]:
    """Strip an optional leading '--' separator and validate that a command is present."""
    tokens = [str(item) for item in command]
    if tokens and tokens[0] == "--":
        tokens = tokens[1:]
    if not tokens or not tokens[0].strip():
        raise ValueError("Wrapped command must not be empty.")
    return tokens


def _format_token_display(token: str, *, normalize_exe: bool = False) -> str:
    val = token
    if normalize_exe and ("/" in val or "\\" in val):
        p = Path(val)
        if p.suffix.lower() in {".exe", ".cmd", ".bat", ".com"}:
            val = p.stem
        else:
            val = p.name
    if not val:
        return '""'
    if any(ch.isspace() or ch == '"' for ch in val):
        escaped = val.replace('"', '\\"')
        return f'"{escaped}"'
    return val


def summarize_command(command: Sequence[str], max_len: int = 60) -> str:
    """Build a concise, human-friendly summary of a command for notification titles."""
    tokens = normalize_wrapped_command(command)
    parts = [
        _format_token_display(tok, normalize_exe=(idx == 0))
        for idx, tok in enumerate(tokens)
    ]
    joined = " ".join(parts)
    if len(joined) <= max_len:
        return joined
    return joined[: max(1, max_len - 3)].rstrip() + "..."


def format_command_display(command: Sequence[str]) -> str:
    """Format full command string cleanly for Markdown display."""
    tokens = normalize_wrapped_command(command)
    return " ".join(_format_token_display(tok, normalize_exe=False) for tok in tokens)


def _decode_pipe_bytes(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        fallback_enc = locale.getpreferredencoding(False) or "utf-8"
        return raw.decode(fallback_enc, errors="replace")


def _safe_stream_write(stream: Any, text: str) -> None:
    if not text or stream is None:
        return
    try:
        stream.write(text)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "utf-8"
        safe_text = text.encode(enc, errors="replace").decode(enc, errors="replace")
        stream.write(safe_text)
    try:
        stream.flush()
    except Exception:
        pass


@dataclass
class CommandExecutionResult:
    """Low-level execution outcome of a wrapped child process."""

    command: List[str]
    returncode: int
    duration_seconds: float
    duration_text: str
    tail_output: str
    interrupted: bool = False


def execute_child_command(
    command: Sequence[str],
    *,
    stdout: Any = None,
    stderr: Any = None,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    tail_max_lines: int = DEFAULT_TAIL_MAX_LINES,
    tail_max_chars: int = DEFAULT_TAIL_MAX_CHARS,
) -> CommandExecutionResult:
    """
    Execute `command` with live stdout/stderr passthrough and capture a bounded,
    ANSI-stripped rolling tail buffer.
    """
    clean_cmd = normalize_wrapped_command(command)
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr

    resolved_exe = shutil.which(clean_cmd[0]) or clean_cmd[0]
    exec_cmd = [resolved_exe, *clean_cmd[1:]]

    max_lines = max(1, int(tail_max_lines))
    max_chars = max(64, int(tail_max_chars))
    tail_lines: Deque[Tuple[int, str]] = deque(maxlen=max_lines)
    stderr_lines: Deque[Tuple[int, str]] = deque(maxlen=min(max_lines, 20))
    seq_counter = 0
    lock = threading.Lock()

    def _append_tail_line(line_text: str, *, is_stderr: bool = False) -> None:
        nonlocal seq_counter
        cleaned = strip_ansi(line_text)
        if len(cleaned) > max_chars:
            cleaned = cleaned[-max_chars:]
        with lock:
            seq_counter += 1
            entry = (seq_counter, cleaned)
            tail_lines.append(entry)
            if is_stderr:
                stderr_lines.append(entry)

    start_ts = time.perf_counter()
    try:
        proc = subprocess.Popen(
            exec_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            shell=False,
        )
    except FileNotFoundError as exc:
        elapsed = time.perf_counter() - start_ts
        msg = f"无法找到可执行命令 '{clean_cmd[0]}': {exc}\n"
        _safe_stream_write(err_stream, msg)
        _append_tail_line(msg.rstrip("\r\n"))
        return CommandExecutionResult(
            command=clean_cmd,
            returncode=127,
            duration_seconds=elapsed,
            duration_text=format_duration_cn(elapsed),
            tail_output=msg.strip(),
            interrupted=False,
        )
    except PermissionError as exc:
        elapsed = time.perf_counter() - start_ts
        msg = f"无权限执行命令 '{clean_cmd[0]}': {exc}\n"
        _safe_stream_write(err_stream, msg)
        _append_tail_line(msg.rstrip("\r\n"))
        return CommandExecutionResult(
            command=clean_cmd,
            returncode=126,
            duration_seconds=elapsed,
            duration_text=format_duration_cn(elapsed),
            tail_output=msg.strip(),
            interrupted=False,
        )

    def _pump_pipe(pipe: Any, target_stream: Any, is_stderr: bool) -> None:
        pending = ""
        try:
            while True:
                chunk = pipe.readline(4096)
                if not chunk:
                    break
                decoded = _decode_pipe_bytes(chunk)
                with lock:
                    _safe_stream_write(target_stream, decoded)

                cleaned_chunk = strip_ansi(decoded).replace("\r\n", "\n").replace("\r", "\n")
                combined = pending + cleaned_chunk
                parts = combined.split("\n")
                pending = parts.pop()
                if len(pending) > max_chars:
                    pending = pending[-max_chars:]
                for completed_line in parts:
                    _append_tail_line(completed_line, is_stderr=is_stderr)
            if pending:
                _append_tail_line(pending, is_stderr=is_stderr)
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    t_out = threading.Thread(
        target=_pump_pipe, args=(proc.stdout, out_stream, False), daemon=True
    )
    t_err = threading.Thread(
        target=_pump_pipe, args=(proc.stderr, err_stream, True), daemon=True
    )
    t_out.start()
    t_err.start()

    interrupted = False
    try:
        returncode = proc.wait()
    except KeyboardInterrupt:
        interrupted = True
        try:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
        except Exception:
            pass
        returncode = 130
    finally:
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        for p in (proc.stdout, proc.stderr):
            if p is not None:
                try:
                    p.close()
                except Exception:
                    pass

    elapsed = time.perf_counter() - start_ts
    with lock:
        retained_ids = {seq_id for seq_id, _ in tail_lines}
        final_lines = [text for _, text in tail_lines]
        evicted_stderr = [
            text for seq_id, text in stderr_lines if seq_id not in retained_ids
        ]
        if evicted_stderr:
            final_lines = (final_lines + evicted_stderr)[-max_lines:]
        joined_tail = "\n".join(final_lines).strip("\r\n")

    if len(joined_tail) > max_chars:
        joined_tail = "...\n" + joined_tail[-(max_chars - 4) :]

    return CommandExecutionResult(
        command=clean_cmd,
        returncode=int(returncode),
        duration_seconds=elapsed,
        duration_text=format_duration_cn(elapsed),
        tail_output=joined_tail,
        interrupted=interrupted,
    )


def build_run_notification(
    exec_result: CommandExecutionResult,
    *,
    title: Optional[str] = None,
    no_analyze: bool = False,
    cwd: Optional[str] = None,
    hostname: Optional[str] = None,
) -> Tuple[str, str, str, bool]:
    """
    Construct `(notif_title, notif_content, level, analyze)` in plain Chinese Markdown.
    """
    task_name = (title or "").strip() or summarize_command(exec_result.command)
    cmd_display = format_command_display(exec_result.command)
    work_dir = os.path.abspath(cwd) if cwd else os.getcwd()
    host_display = (hostname or socket.gethostname() or "localhost").strip()
    rc = exec_result.returncode

    if rc == 0:
        notif_title = f"任务执行完成 · {task_name}"
        content_lines = [
            f"- **执行命令**：`{cmd_display}`",
            f"- **所在主机**：`{host_display}`",
            f"- **工作目录**：`{work_dir}`",
            f"- **运行耗时**：{exec_result.duration_text}",
        ]
        return notif_title, "\n".join(content_lines), "success", False

    notif_title = f"任务运行报错 (退出码 {rc}) · {task_name}"
    analyze = not bool(no_analyze)
    raw_tail = exec_result.tail_output.strip()
    if raw_tail:
        safe_tail = raw_tail.replace("```", "'''")
    else:
        safe_tail = "(无终端输出)"

    content_lines = [
        f"- **执行命令**：`{cmd_display}`",
        f"- **所在主机**：`{host_display}`",
        f"- **工作目录**：`{work_dir}`",
        f"- **运行耗时**：{exec_result.duration_text}",
        f"- **退出状态**：异常退出（退出码 `{rc}`）",
        "",
        "**最近终端输出**：",
        "```text",
        safe_tail,
        "```",
    ]
    return notif_title, "\n".join(content_lines), "error", analyze


def deliver_run_notification(
    *,
    title: str,
    content: str,
    level: str,
    analyze: bool,
    channels: Optional[List[str]] = None,
    profile: Optional[str] = None,
    server: Optional[str] = None,
    api_key: Optional[str] = None,
    db_path: Optional[str] = None,
    http_client: Optional[httpx.Client] = None,
    stderr: Any = None,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """
    Dual-mode notification delivery:
    1) Try HTTP Gateway (`POST /api/v1/push`) via `send_cli_push`.
    2) On `httpx.RequestError` (gateway offline), fall back to local `OmniPushEngine(db_path=...)`.
    Never raises: logs a concise warning to `stderr` if delivery fails.
    Returns `(mode, report_dict_or_none)` where `mode` is `"gateway"`, `"local_engine"`, or `"failed"`.
    """
    from omnipush.__main__ import send_cli_push

    err_stream = stderr if stderr is not None else sys.stderr
    effective_server = (
        server or os.environ.get("OMNIPUSH_SERVER_URL") or "http://127.0.0.1:8765"
    ).strip()
    effective_db = db_path or os.environ.get("OMNIPUSH_DB_PATH") or "data/omnipush.db"

    try:
        gateway_report = send_cli_push(
            title=title,
            content=content,
            level=level,
            fmt="markdown",
            channels=channels,
            profile=profile,
            analyze=analyze,
            server=effective_server,
            api_key=api_key,
            http_client=http_client,
        )
        return "gateway", gateway_report
    except httpx.RequestError:
        # Gateway is unreachable -> seamlessly fall back to local SQLite OmniPushEngine
        engine: Optional[OmniPushEngine] = None
        try:
            engine = OmniPushEngine(db_path=effective_db)
            msg = PushMessage(
                title=title,
                content=content,
                format=MessageFormat.MARKDOWN,
                level=MessageLevel(level),
                channels=channels,
                profile=profile,
                analyze=bool(analyze),
                source="cli",
            )
            try:
                asyncio.get_running_loop()
                has_running_loop = True
            except RuntimeError:
                has_running_loop = False

            if not has_running_loop:
                dispatch_report = asyncio.run(engine.dispatch(msg))
            else:
                dispatch_report = engine.dispatch_sync(msg)
            return "local_engine", dispatch_report.model_dump(mode="json")
        except Exception as fallback_exc:
            _safe_stream_write(
                err_stream,
                f"[OmniPush 提示] 本地离线引擎推送失败（不影响原命令退出码）: {fallback_exc}\n",
            )
            return "failed", None
        finally:
            if engine is not None:
                engine.close()
    except Exception as exc:
        _safe_stream_write(
            err_stream,
            f"[OmniPush 提示] 网关推送通知失败（不影响原命令退出码）: {exc}\n",
        )
        return "failed", None


def run_wrapped_command(
    command: Sequence[str],
    *,
    title: Optional[str] = None,
    channels: Optional[List[str]] = None,
    profile: Optional[str] = None,
    only_on_failure: bool = False,
    no_analyze: bool = False,
    server: Optional[str] = None,
    api_key: Optional[str] = None,
    db_path: Optional[str] = None,
    stdout: Any = None,
    stderr: Any = None,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    tail_max_lines: int = DEFAULT_TAIL_MAX_LINES,
    tail_max_chars: int = DEFAULT_TAIL_MAX_CHARS,
    http_client: Optional[httpx.Client] = None,
) -> int:
    """
    Run `command`, stream terminal output live, send completion/crash notification,
    and return the wrapped command's exact exit code (`130` on KeyboardInterrupt).
    """
    exec_res = execute_child_command(
        command,
        stdout=stdout,
        stderr=stderr,
        cwd=cwd,
        env=env,
        tail_max_lines=tail_max_lines,
        tail_max_chars=tail_max_chars,
    )

    if only_on_failure and exec_res.returncode == 0:
        return exec_res.returncode

    notif_title, notif_content, notif_level, notif_analyze = build_run_notification(
        exec_res,
        title=title,
        no_analyze=no_analyze,
        cwd=cwd,
    )
    deliver_run_notification(
        title=notif_title,
        content=notif_content,
        level=notif_level,
        analyze=notif_analyze,
        channels=channels,
        profile=profile,
        server=server,
        api_key=api_key,
        db_path=db_path,
        http_client=http_client,
        stderr=stderr,
    )
    return exec_res.returncode
