from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import httpx
from fastapi.testclient import TestClient

from omnipush import (
    ChannelDeliveryResult,
    ChannelInstance,
    OmniPushStorage,
    PushMessage,
)
from omnipush.__main__ import main as cli_main
from omnipush.channels.system_custom import CustomWebhookChannel
from omnipush.cli_runner import (
    build_run_notification,
    execute_child_command,
    format_duration_cn,
    normalize_wrapped_command,
    run_wrapped_command,
    strip_ansi,
    summarize_command,
)
from omnipush.server import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestStage6FormattingAndHelpers(unittest.TestCase):
    """Verify Chinese duration formatting, ANSI escape stripping, and command normalization."""

    def test_format_duration_cn(self) -> None:
        self.assertEqual(format_duration_cn(0.0), "0.0秒")
        self.assertEqual(format_duration_cn(-3.2), "0.0秒")
        self.assertEqual(format_duration_cn(0.8), "0.8秒")
        self.assertEqual(format_duration_cn(42.5), "42.5秒")
        self.assertEqual(format_duration_cn(12 * 60 + 8), "12分08秒")
        self.assertEqual(format_duration_cn(3600 + 15 * 60), "1小时15分")
        self.assertEqual(format_duration_cn(2 * 3600 + 5 * 60 + 49), "2小时05分")

    def test_strip_ansi_and_command_normalization(self) -> None:
        colored = "\x1b[31;1mRuntimeError:\x1b[0m \x1b[33mCUDA out of memory\x1b[0m\x1b[?25h"
        self.assertEqual(strip_ansi(colored), "RuntimeError: CUDA out of memory")
        self.assertEqual(strip_ansi(""), "")

        self.assertEqual(
            normalize_wrapped_command(["--", "python", "train.py", "--lr", "0.01"]),
            ["python", "train.py", "--lr", "0.01"],
        )
        self.assertEqual(
            normalize_wrapped_command(["python", "train.py"]),
            ["python", "train.py"],
        )
        with self.assertRaises(ValueError):
            normalize_wrapped_command([])
        with self.assertRaises(ValueError):
            normalize_wrapped_command(["--"])
        with self.assertRaises(ValueError):
            run_wrapped_command(["--"])

        summary = summarize_command([sys.executable, "train.py", "--epochs", "50"])
        self.assertTrue(summary.startswith("python"))
        self.assertIn("train.py --epochs 50", summary)


class TestStage6CLIRunnerExecutionAndNotifications(unittest.TestCase):
    """Verify live streaming, tail truncation, child flag passthrough, notifications, and dual-mode delivery."""

    def test_streaming_ansi_rolling_tail_and_exit_code_propagation(self) -> None:
        script = (
            "import sys\n"
            "for i in range(50):\n"
            "    print(f'\\x1b[32mstdout-line-{i}\\x1b[0m')\n"
            "print('\\x1b[31;1mstderr-fatal-boom\\x1b[0m', file=sys.stderr)\n"
            "sys.exit(2)\n"
        )
        out_buf = io.StringIO()
        err_buf = io.StringIO()

        res = execute_child_command(
            ["--", sys.executable, "-c", script],
            stdout=out_buf,
            stderr=err_buf,
            tail_max_lines=35,
            tail_max_chars=3500,
        )
        self.assertEqual(res.returncode, 2)
        # Live streams retain original lines from both stdout and stderr
        self.assertIn("stdout-line-0", out_buf.getvalue())
        self.assertIn("stdout-line-49", out_buf.getvalue())
        self.assertIn("stderr-fatal-boom", err_buf.getvalue())

        # Rolling tail buffer has ANSI stripped and keeps <= 35 lines
        self.assertNotIn("\x1b[", res.tail_output)
        tail_lines = res.tail_output.splitlines()
        self.assertLessEqual(len(tail_lines), 35)
        self.assertNotIn("stdout-line-0", res.tail_output)
        self.assertIn("stdout-line-49", res.tail_output)
        self.assertIn("stderr-fatal-boom", res.tail_output)

        # Verify character length cap (<= 3500 chars) on very long lines
        long_res = execute_child_command(
            [sys.executable, "-c", "print('X' * 5200)"],
            stdout=io.StringIO(),
            stderr=io.StringIO(),
            tail_max_lines=35,
            tail_max_chars=3500,
        )
        self.assertEqual(long_res.returncode, 0)
        self.assertLessEqual(len(long_res.tail_output), 3500)

        # Verify `run --help` and empty `run --` error handling
        help_buf = io.StringIO()
        with redirect_stdout(help_buf):
            with self.assertRaises(SystemExit) as cm:
                cli_main(["run", "--help"])
            self.assertEqual(cm.exception.code, 0)
        self.assertIn("--only-on-failure", help_buf.getvalue())

        empty_err = io.StringIO()
        with redirect_stderr(empty_err):
            self.assertEqual(cli_main(["run", "--"]), 2)
        self.assertIn("OmniPush CLI Error", empty_err.getvalue())

    def test_cli_main_run_with_child_flags_and_only_on_failure(self) -> None:
        captured_calls: List[Dict[str, Any]] = []

        def _fake_send_cli_push(**kwargs: Any) -> Dict[str, Any]:
            captured_calls.append(kwargs)
            return {"overall_success": True, "message_id": "msg_fake_1"}

        child_code_ok = (
            "import sys\n"
            "assert '--foo' in sys.argv and 'bar' in sys.argv and '--help' in sys.argv\n"
            "print('child flags ok:', ' '.join(sys.argv[1:]))\n"
            "sys.exit(0)\n"
        )

        # 1) Success run via `cli_main(["run", ...])` with child flags (`--foo bar -v --help`)
        out_ok = io.StringIO()
        with patch("omnipush.__main__.send_cli_push", side_effect=_fake_send_cli_push), redirect_stdout(out_ok):
            rc_ok = cli_main(
                [
                    "run",
                    "--title",
                    "夜间特征构建",
                    "--channels",
                    "wecom,bark",
                    "--",
                    sys.executable,
                    "-c",
                    child_code_ok,
                    "--foo",
                    "bar",
                    "-v",
                    "--help",
                ]
            )
        self.assertEqual(rc_ok, 0)
        self.assertIn("child flags ok: --foo bar -v --help", out_ok.getvalue())
        self.assertEqual(len(captured_calls), 1)
        call_ok = captured_calls[0]
        self.assertEqual(call_ok["level"], "success")
        self.assertFalse(call_ok["analyze"])
        self.assertIn("夜间特征构建", call_ok["title"])
        self.assertEqual(call_ok["channels"], ["wecom", "bark"])
        self.assertNotIn("```text", call_ok["content"])

        # 2) `--only-on-failure` skips push when returncode == 0
        captured_calls.clear()
        out_skip = io.StringIO()
        with patch("omnipush.__main__.send_cli_push", side_effect=_fake_send_cli_push), redirect_stdout(out_skip):
            rc_skip = cli_main(
                [
                    "run",
                    "--only-on-failure",
                    "--",
                    sys.executable,
                    "-c",
                    "print('silent ok')",
                ]
            )
        self.assertEqual(rc_skip, 0)
        self.assertEqual(captured_calls, [])

        # 3) Non-zero exit (`2`) triggers error push with `analyze=True` and fenced tail block, propagating `2`
        child_code_fail = (
            "import sys\n"
            "print('\\x1b[31mValueError: invalid lr=0.01\\x1b[0m', file=sys.stderr)\n"
            "sys.exit(2)\n"
        )
        out_fail = io.StringIO()
        err_fail = io.StringIO()
        with (
            patch("omnipush.__main__.send_cli_push", side_effect=_fake_send_cli_push),
            redirect_stdout(out_fail),
            redirect_stderr(err_fail),
        ):
            rc_fail = cli_main(
                [
                    "run",
                    "--only-on-failure",
                    "--title",
                    "ResNet训练",
                    "--",
                    sys.executable,
                    "-c",
                    child_code_fail,
                    "--epochs",
                    "10",
                    "--lr",
                    "0.01",
                ]
            )
        self.assertEqual(rc_fail, 2)
        self.assertEqual(len(captured_calls), 1)
        call_fail = captured_calls[0]
        self.assertEqual(call_fail["level"], "error")
        self.assertTrue(call_fail["analyze"])
        self.assertIn("退出码 2", call_fail["title"])
        self.assertIn("ResNet训练", call_fail["title"])
        self.assertIn("```text", call_fail["content"])
        self.assertIn("ValueError: invalid lr=0.01", call_fail["content"])
        self.assertNotIn("\x1b[", call_fail["content"])

        # 4) `--no-analyze` disables AI diagnosis even on failure
        captured_calls.clear()
        with (
            patch("omnipush.__main__.send_cli_push", side_effect=_fake_send_cli_push),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            rc_no_ai = cli_main(
                [
                    "run",
                    "--no-analyze",
                    "--",
                    sys.executable,
                    "-c",
                    "import sys; sys.exit(3)",
                ]
            )
        self.assertEqual(rc_no_ai, 3)
        self.assertEqual(len(captured_calls), 1)
        self.assertFalse(captured_calls[0]["analyze"])

    def test_keyboard_interrupt_returns_130_and_terminates_child(self) -> None:
        fake_proc = MagicMock()
        fake_proc.stdout = io.BytesIO(b"starting...\n")
        fake_proc.stderr = io.BytesIO(b"")
        fake_proc.wait.side_effect = [KeyboardInterrupt(), 0]

        with patch("omnipush.cli_runner.subprocess.Popen", return_value=fake_proc):
            res = execute_child_command(
                ["python", "long_job.py"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
        self.assertTrue(res.interrupted)
        self.assertEqual(res.returncode, 130)
        fake_proc.terminate.assert_called_once()

        title, content, level, analyze = build_run_notification(res, title="长耗时任务")
        self.assertEqual(level, "error")
        self.assertTrue(analyze)
        self.assertIn("130", title)
        self.assertIn("starting...", content)

    @unittest.skipUnless(os.name == "nt", "Windows .cmd PATH resolution check")
    def test_windows_cmd_batch_resolution_via_which(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cmd_file = Path(tmp) / "fake_tool_s6.cmd"
            cmd_file.write_text("@echo off\r\necho hello_from_cmd %1\r\nexit /b 0\r\n", encoding="utf-8")
            env = dict(os.environ)
            env["PATH"] = f"{tmp}{os.pathsep}{env.get('PATH', '')}"

            out_buf = io.StringIO()
            with patch("omnipush.cli_runner.shutil.which", return_value=str(cmd_file)):
                res = execute_child_command(
                    ["fake_tool_s6", "win_ok"],
                    stdout=out_buf,
                    stderr=io.StringIO(),
                    env=env,
                )
            self.assertEqual(res.returncode, 0)
            self.assertIn("hello_from_cmd win_ok", out_buf.getvalue())

    def test_gateway_http_delivery_and_offline_local_engine_fallback(self) -> None:
        delivered_messages: List[PushMessage] = []

        async def _fake_webhook_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Any,
            channel_id: str,
        ) -> ChannelDeliveryResult:
            delivered_messages.append(msg)
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                latency_ms=2.5,
                raw_response={"ok": True},
            )

        with tempfile.TemporaryDirectory() as tmp:
            # Part A: Gateway HTTP push delivery when gateway is online
            gw_db = Path(tmp) / "gateway.db"
            gw_storage = OmniPushStorage(gw_db)
            gw_storage.save_channel(
                ChannelInstance(
                    id="ch_gw_wh",
                    channel_type="custom_webhook",
                    name="Gateway Webhook",
                    enabled=True,
                    config={"url": "https://example.com/gw"},
                )
            )
            app = create_app(storage=gw_storage)
            try:
                with (
                    patch.object(CustomWebhookChannel, "_do_send", side_effect=_fake_webhook_send),
                    TestClient(app, base_url="http://127.0.0.1:8765") as tc,
                ):
                    rc_gw = run_wrapped_command(
                        ["--", sys.executable, "-c", "print('gateway mode ok')"],
                        title="网关在线任务",
                        server="http://127.0.0.1:8765",
                        http_client=tc,  # type: ignore[arg-type]
                        stdout=io.StringIO(),
                        stderr=io.StringIO(),
                    )
                    self.assertEqual(rc_gw, 0)
                    self.assertEqual(len(delivered_messages), 1)
                    self.assertIn("网关在线任务", delivered_messages[0].title)
                    gw_hist = gw_storage.list_history(limit=5)
                    self.assertEqual(len(gw_hist), 1)
            finally:
                gw_storage.close()

            # Part B: Gateway raises `httpx.ConnectError` -> automatic fallback to local `OmniPushEngine`
            delivered_messages.clear()
            offline_db = Path(tmp) / "offline_fallback.db"
            init_storage = OmniPushStorage(offline_db)
            init_storage.save_channel(
                ChannelInstance(
                    id="ch_local_wh",
                    channel_type="custom_webhook",
                    name="Offline Fallback Webhook",
                    enabled=True,
                    config={"url": "https://example.com/offline"},
                )
            )
            init_storage.close()

            def _raise_connect_error(**kwargs: Any) -> Dict[str, Any]:
                raise httpx.ConnectError("Connection refused (gateway not running)")

            err_stream = io.StringIO()
            with (
                patch("omnipush.__main__.send_cli_push", side_effect=_raise_connect_error),
                patch.object(CustomWebhookChannel, "_do_send", side_effect=_fake_webhook_send),
            ):
                rc_fb = run_wrapped_command(
                    [
                        "--",
                        sys.executable,
                        "-c",
                        "import sys; print('boom_offline', file=sys.stderr); sys.exit(4)",
                    ],
                    title="离线回退任务",
                    server="http://127.0.0.1:59999",
                    db_path=str(offline_db),
                    stdout=io.StringIO(),
                    stderr=err_stream,
                )

            # Exit code 4 is preserved and offline engine dispatched & persisted history cleanly
            self.assertEqual(rc_fb, 4)
            self.assertEqual(len(delivered_messages), 1)
            fb_msg = delivered_messages[0]
            self.assertEqual(fb_msg.level.value, "error")
            self.assertTrue(fb_msg.analyze)
            self.assertIn("离线回退任务", fb_msg.title)
            self.assertIn("boom_offline", fb_msg.content)

            verify_storage = OmniPushStorage(offline_db)
            try:
                fb_hist = verify_storage.list_history(limit=5)
                self.assertEqual(len(fb_hist), 1)
                self.assertIn("离线回退任务", fb_hist[0]["title"])
            finally:
                verify_storage.close()

            # Part C: Even if push raises an unexpected error, wrapped command exit code is never altered
            warn_err = io.StringIO()
            with patch(
                "omnipush.__main__.send_cli_push",
                side_effect=RuntimeError("HTTP 401 Invalid API Key"),
            ):
                rc_resilient = run_wrapped_command(
                    ["--", sys.executable, "-c", "import sys; sys.exit(0)"],
                    stdout=io.StringIO(),
                    stderr=warn_err,
                )
            self.assertEqual(rc_resilient, 0)
            self.assertIn("OmniPush", warn_err.getvalue())


class TestStage6DockerDeliverables(unittest.TestCase):
    """Validate Dockerfile, docker-compose.yml, and .dockerignore structure and best practices."""

    def test_dockerfile_compose_and_dockerignore_integrity(self) -> None:
        dockerfile_path = PROJECT_ROOT / "Dockerfile"
        compose_path = PROJECT_ROOT / "docker-compose.yml"
        ignore_path = PROJECT_ROOT / ".dockerignore"

        self.assertTrue(dockerfile_path.is_file(), "Dockerfile must exist at project root")
        self.assertTrue(compose_path.is_file(), "docker-compose.yml must exist at project root")
        self.assertTrue(ignore_path.is_file(), ".dockerignore must exist at project root")

        dockerfile_text = dockerfile_path.read_text(encoding="utf-8")
        self.assertIn("FROM python:3.12-slim", dockerfile_text)
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", dockerfile_text)
        self.assertIn("PYTHONUNBUFFERED=1", dockerfile_text)
        self.assertIn("TZ=Asia/Shanghai", dockerfile_text)
        self.assertIn("OMNIPUSH_HOST=0.0.0.0", dockerfile_text)
        self.assertIn("OMNIPUSH_PORT=8765", dockerfile_text)
        self.assertIn("pip install --no-cache-dir -r", dockerfile_text)
        self.assertIn("/app/data", dockerfile_text)
        self.assertIn("EXPOSE 8765", dockerfile_text)
        self.assertIn("HEALTHCHECK", dockerfile_text)
        self.assertIn(
            "urllib.request.urlopen('http://127.0.0.1:8765/api/v1/health')",
            dockerfile_text,
        )
        self.assertIn('"/app/data/omnipush.db"', dockerfile_text)

        compose_text = compose_path.read_text(encoding="utf-8")
        self.assertIn("8765:8765", compose_text)
        self.assertIn("./data:/app/data", compose_text)
        self.assertIn("TZ=Asia/Shanghai", compose_text)
        self.assertIn("restart: unless-stopped", compose_text)

        ignore_lines = {
            line.strip()
            for line in ignore_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for required_entry in (
            ".git",
            "data",
            "desktop/electron/node_modules",
            "desktop/electron/dist",
            "__pycache__",
            "*.pyc",
            ".venv",
            "venv",
            "tests",
            "push.py",
        ):
            self.assertIn(
                required_entry,
                ignore_lines,
                f"Expected '{required_entry}' in .dockerignore",
            )


if __name__ == "__main__":
    unittest.main()
