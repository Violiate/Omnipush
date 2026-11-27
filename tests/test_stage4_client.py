from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import httpx

from omnipush import ChannelDeliveryResult, ChannelInstance, OmniPushEngine, OmniPushStorage, PushMessage
from omnipush.__main__ import main as cli_main
from omnipush.__main__ import send_cli_push
from omnipush.channels.system_custom import CustomWebhookChannel
from omnipush.desktop import (
    DesktopLauncher,
    ID_EXIT_SERVICE,
    ID_OPEN_CONSOLE,
    ID_OPEN_DOCS,
    WinSystemTray,
    build_app_mode_command,
    build_console_url,
    find_chromium_browser,
    launch_app_window,
    probe_gateway_health,
    resolve_connect_host,
)
from omnipush.server import create_app
from omnipush.web import WEB_STATIC_DIR

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestStage4WebConsoleAndRouting(unittest.IsolatedAsyncioTestCase):
    """Verify Web Console static routes, PWA assets, JS syntax, zero CDN deps, and zero API route shadowing."""

    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "test_stage4.db"
        self.storage = OmniPushStorage(self.db_path)
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)

        async def _fake_webhook_send(
            msg: PushMessage,
            config: Dict[str, Any],
            client: Any,
            channel_id: str,
        ) -> ChannelDeliveryResult:
            return ChannelDeliveryResult(
                channel_id=channel_id,
                channel_type="custom_webhook",
                success=True,
                status_code=200,
                latency_ms=4.2,
                raw_response={"ok": True},
            )

        self._patcher = patch.object(
            CustomWebhookChannel, "_do_send", side_effect=_fake_webhook_send
        )
        self._patcher.start()

        self.storage.save_channel(
            ChannelInstance(
                id="ch_s4_wh",
                channel_type="custom_webhook",
                name="Stage4 Test Webhook",
                enabled=True,
                config={"url": "https://example.com/hook"},
            )
        )

        self.local_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 54321)),
            base_url="http://127.0.0.1:8765",
        )
        self.remote_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.88", 54321)),
            base_url="http://omnipush.example.com",
        )

    async def asyncTearDown(self) -> None:
        await self.local_client.aclose()
        await self.remote_client.aclose()
        self._patcher.stop()
        await self.app.state.agent_orchestrator.shutdown(cancel_running=True)
        self.app.state.sse_hub.shutdown()
        self.app.state.approval_manager.shutdown()
        self.storage.close()
        self._tmp_dir.cleanup()

    async def test_web_console_static_assets_pwa_and_zero_external_cdn(self) -> None:
        # 1) GET / returns full console HTML with all 7 workbenches
        res_index = await self.local_client.get("/")
        self.assertEqual(res_index.status_code, 200)
        self.assertIn("text/html", res_index.headers.get("content-type", ""))
        html_text = res_index.text
        self.assertIn("OmniPush", html_text)
        for pane_id in (
            "view-dashboard",
            "view-channels",
            "view-routing",
            "view-playground",
            "view-agent",
            "view-mcp",
            "view-history",
        ):
            self.assertIn(f'id="{pane_id}"', html_text)

        # Ensure zero external CDN <script src="http..."> or <link href="http..."> dependencies
        external_refs = re.findall(
            r'<(?:script|link)\b[^>]*(?:src|href)=["\'](https?:)?//',
            html_text,
            flags=re.IGNORECASE,
        )
        self.assertEqual(
            external_refs,
            [],
            f"Web console index.html must have zero external CDN dependencies, found: {external_refs}",
        )

        # 2) Static assets: styles.css, app.js, icon.svg, favicon.ico, manifest.json
        res_css = await self.local_client.get("/static/styles.css")
        self.assertEqual(res_css.status_code, 200)
        self.assertIn('[data-theme="dark"]', res_css.text)
        self.assertIn('[data-theme="light"]', res_css.text)

        res_js = await self.local_client.get("/static/app.js")
        self.assertEqual(res_js.status_code, 200)
        self.assertIn("/api/v1/channels/test-draft", res_js.text)
        self.assertIn("EventSource", res_js.text)
        self.assertIn("omnipushDesktop", res_js.text)

        res_manifest = await self.local_client.get("/manifest.json")
        self.assertEqual(res_manifest.status_code, 200)
        manifest_data = res_manifest.json()
        self.assertEqual(manifest_data["short_name"], "OmniPush")
        self.assertEqual(manifest_data["display"], "standalone")

        res_icon = await self.local_client.get("/static/icon.svg")
        self.assertEqual(res_icon.status_code, 200)
        self.assertIn("<svg", res_icon.text)

        res_fav = await self.local_client.get("/favicon.ico")
        self.assertEqual(res_fav.status_code, 200)
        self.assertIn("<svg", res_fav.text)

        # 3) Remote user visiting GET / when API Key auth is enabled still gets HTML shell (to input API Key)
        self.storage.set_setting("api_key", "s4_strict_key_999")
        self.storage.set_setting("allow_local_no_auth", False)
        remote_html = await self.remote_client.get("/")
        self.assertEqual(remote_html.status_code, 200)
        remote_unauth_api = await self.remote_client.get("/api/v1/stats")
        self.assertEqual(remote_unauth_api.status_code, 401)
        remote_auth_api = await self.remote_client.get(
            "/api/v1/stats", headers={"Authorization": "Bearer s4_strict_key_999"}
        )
        self.assertEqual(remote_auth_api.status_code, 200)

    async def test_zero_route_shadowing_for_rest_bark_approvals_and_mcp(self) -> None:
        # 1) /api/v1/health
        health = await self.local_client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        # 2) Bark-style GET /push/{title}/{message} with Chinese characters
        bark = await self.local_client.get("/push/桌面控制台测试/零路由冲突验证?level=success")
        self.assertEqual(bark.status_code, 200)
        self.assertTrue(bark.json()["overall_success"])

        # 3) Mobile approval flow /approve/{token}
        create_apr = await self.local_client.post(
            "/api/v1/approvals",
            json={
                "title": "Stage4 审批路由零遮挡验证",
                "description": "请确认静态资源挂载未遮挡 `/approve/{token}`",
            },
        )
        self.assertEqual(create_apr.status_code, 200)
        token = create_apr.json()["token"]

        mobile_page = await self.remote_client.get(f"/approve/{token}")
        self.assertEqual(mobile_page.status_code, 200)
        self.assertIn("Stage4 审批路由零遮挡验证", mobile_page.text)

        decide = await self.remote_client.post(
            f"/approve/{token}/decide",
            json={"decision": "approve", "comment": "路由正常"},
        )
        self.assertEqual(decide.status_code, 200)
        self.assertEqual(decide.json()["status"], "approved")

        # 4) Streamable HTTP MCP POST /mcp
        mcp_init = await self.local_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            },
        )
        self.assertEqual(mcp_init.status_code, 200)
        self.assertEqual(
            mcp_init.json()["result"]["serverInfo"]["name"], "omnipush-mcp"
        )


class TestStage4DesktopLauncherAndTray(unittest.TestCase):
    """Verify Chromium `--app` detection, command assembly, single-instance reuse, and Win32 tray safety."""

    def test_browser_finder_priority_and_app_mode_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            prog_files = tmp_root / "ProgramFiles"
            local_app = tmp_root / "LocalAppData"

            edge_exe = prog_files / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            edge_exe.parent.mkdir(parents=True, exist_ok=True)
            edge_exe.write_bytes(b"MZ_FAKE_EDGE")

            fake_env = {
                "PROGRAMFILES": str(prog_files),
                "PROGRAMFILES(X86)": str(tmp_root / "ProgramFilesX86"),
                "LOCALAPPDATA": str(local_app),
            }

            with patch(
                "omnipush.desktop.browser_finder._iter_windows_registry_app_paths",
                return_value=[],
            ), patch("omnipush.desktop.browser_finder.shutil.which", return_value=None):
                # Only Edge exists -> picks Edge
                found_edge = find_chromium_browser(platform_name="win32", env=fake_env)
                self.assertIsNotNone(found_edge)
                assert found_edge is not None
                self.assertEqual(found_edge.kind, "edge")
                self.assertEqual(found_edge.executable, edge_exe)

                # Add Chrome -> Chrome takes higher priority over Edge!
                chrome_exe = (
                    local_app / "Google" / "Chrome" / "Application" / "chrome.exe"
                )
                chrome_exe.parent.mkdir(parents=True, exist_ok=True)
                chrome_exe.write_bytes(b"MZ_FAKE_CHROME")

                found_chrome = find_chromium_browser(platform_name="win32", env=fake_env)
                self.assertIsNotNone(found_chrome)
                assert found_chrome is not None
                self.assertEqual(found_chrome.kind, "chrome")
                self.assertEqual(found_chrome.executable, chrome_exe)

            # Verify `--app` frameless window command line construction
            profile_dir = tmp_root / "omni_profile"
            cmd = build_app_mode_command(
                browser_exe=chrome_exe,
                url="http://127.0.0.1:8765",
                profile_dir=profile_dir,
                window_size=(1320, 860),
            )
            self.assertEqual(cmd[0], str(chrome_exe))
            self.assertIn("--app=http://127.0.0.1:8765", cmd)
            self.assertIn(f"--user-data-dir={profile_dir.resolve()}", cmd)
            self.assertIn("--window-size=1320,860", cmd)
            self.assertIn("--no-first-run", cmd)
            self.assertIn("--no-default-browser-check", cmd)

    def test_launch_app_window_mock_popen_and_webbrowser_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_chrome = Path(tmp) / "chrome.exe"
            fake_chrome.write_bytes(b"MZ_FAKE")
            profile_dir = Path(tmp) / "profile"

            fake_proc = MagicMock()
            fake_proc.pid = 42424

            with patch(
                "omnipush.desktop.browser_finder.subprocess.Popen",
                return_value=fake_proc,
            ) as mock_popen:
                res = launch_app_window(
                    url="http://127.0.0.1:8765",
                    profile_dir=profile_dir,
                    browser_exe=fake_chrome,
                    dry_run=False,
                )
                self.assertEqual(res["mode"], "chromium_app")
                self.assertTrue(res["spawned"])
                self.assertEqual(res["pid"], 42424)
                mock_popen.assert_called_once()
                called_args = mock_popen.call_args[0][0]
                self.assertIn("--app=http://127.0.0.1:8765", called_args)

            # Fallback to webbrowser.open when no Chromium kernel is installed
            with patch(
                "omnipush.desktop.browser_finder.find_chromium_browser",
                return_value=None,
            ), patch(
                "omnipush.desktop.browser_finder.webbrowser.open",
                return_value=True,
            ) as mock_wb:
                fb_res = launch_app_window(url="http://127.0.0.1:8765", dry_run=False)
                self.assertEqual(fb_res["mode"], "webbrowser_fallback")
                mock_wb.assert_called_once_with("http://127.0.0.1:8765", new=1)

    def test_launcher_single_instance_reuse_and_dry_run_safety(self) -> None:
        self.assertEqual(resolve_connect_host("0.0.0.0"), "127.0.0.1")
        self.assertEqual(build_console_url("0.0.0.0", 8765), "http://127.0.0.1:8765")

        with tempfile.TemporaryDirectory() as tmp:
            fake_edge = Path(tmp) / "msedge.exe"
            fake_edge.write_bytes(b"MZ_FAKE")
            fake_proc = MagicMock(pid=9988)

            # Case 1: Existing healthy gateway detected -> reuses single instance without starting Uvicorn
            with patch(
                "omnipush.desktop.launcher.probe_gateway_health",
                return_value=True,
            ), patch(
                "omnipush.desktop.browser_finder.subprocess.Popen",
                return_value=fake_proc,
            ) as mock_popen:
                launcher = DesktopLauncher(
                    host="127.0.0.1",
                    port=8765,
                    profile_dir=Path(tmp) / "prof",
                    browser_exe=fake_edge,
                )
                result = launcher.run(dry_run=False)
                self.assertTrue(result["reused_existing"])
                self.assertEqual(result["console_url"], "http://127.0.0.1:8765")
                self.assertIsNone(launcher._uvicorn_server)
                mock_popen.assert_called_once()

            # Case 2: Gateway offline + dry_run=True -> builds full plan without binding sockets or blocking
            with patch(
                "omnipush.desktop.launcher.probe_gateway_health",
                return_value=False,
            ):
                launcher_dry = DesktopLauncher(
                    host="127.0.0.1",
                    port=18765,
                    profile_dir=Path(tmp) / "prof2",
                    browser_exe=fake_edge,
                )
                dry_res = launcher_dry.run(dry_run=True)
                self.assertFalse(dry_res["reused_existing"])
                self.assertTrue(dry_res["dry_run"])
                self.assertEqual(dry_res["browser"]["mode"], "chromium_app")
                self.assertFalse(dry_res["browser"]["spawned"])

    def test_win_tray_menu_definitions_and_command_dispatch(self) -> None:
        events: List[str] = []
        tray = WinSystemTray(
            tooltip="OmniPush Test Tray",
            on_open_console=lambda: events.append("open_console"),
            on_open_docs=lambda: events.append("open_docs"),
            on_exit=lambda: events.append("exit_service"),
        )

        menu_defs = dict(tray.get_menu_definitions())
        self.assertIn("控制台", menu_defs[ID_OPEN_CONSOLE])
        self.assertIn("/docs", menu_defs[ID_OPEN_DOCS])
        self.assertIn("退出", menu_defs[ID_EXIT_SERVICE])

        dry_info = tray.start(dry_run=True)
        self.assertFalse(dry_info["started"])
        self.assertTrue(dry_info["dry_run"])

        self.assertTrue(tray.dispatch_command(ID_OPEN_CONSOLE))
        self.assertTrue(tray.dispatch_command(ID_OPEN_DOCS))
        self.assertTrue(tray.dispatch_command(ID_EXIT_SERVICE))
        self.assertFalse(tray.dispatch_command(9999))
        self.assertEqual(events, ["open_console", "open_docs", "exit_service"])


class TestStage4UnifiedCLIAndElectronShell(unittest.TestCase):
    """Verify unified CLI (`omnipush/__main__.py`), JS syntax checks, and Electron project integrity."""

    def test_cli_help_and_desktop_dry_run(self) -> None:
        for sub in ([], ["desktop", "--help"], ["serve", "--help"], ["mcp", "--help"], ["send", "--help"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                try:
                    rc = cli_main(sub)
                    self.assertEqual(rc, 0)
                except SystemExit as exc:
                    self.assertEqual(exc.code, 0)
            self.assertIn("omnipush", buf.getvalue().lower())

        # `desktop --dry-run` via CLI entry
        with patch(
            "omnipush.desktop.launcher.probe_gateway_health", return_value=False
        ):
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc = cli_main(["desktop", "--port", "18799", "--dry-run"])
            self.assertEqual(rc, 0)
            parsed = json.loads(out_buf.getvalue())
            self.assertEqual(parsed["console_url"], "http://127.0.0.1:18799")
            self.assertTrue(parsed["dry_run"])

    def test_cli_send_subcommand_end_to_end_against_gateway(self) -> None:
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "cli_send.db"
            storage = OmniPushStorage(db_file)
            storage.set_setting("api_key", "cli_secret_token")
            storage.set_setting("allow_local_no_auth", False)

            app = create_app(storage=storage)
            try:
                with TestClient(app, base_url="http://127.0.0.1:8765") as tc:
                    # 1) Direct helper test with injected client
                    rep = send_cli_push(
                        title="CLI 直连测试",
                        content="来自 `send_cli_push` 的验证消息",
                        level="warning",
                        server="http://127.0.0.1:8765",
                        api_key="cli_secret_token",
                        http_client=tc,  # type: ignore[arg-type]
                    )
                    self.assertEqual(rep["title"], "CLI 直连测试")

                    # 2) Full `python -m omnipush send ...` CLI argument flow via patched httpx.Client
                    mock_ctx = MagicMock()
                    mock_ctx.__enter__.return_value = tc
                    mock_ctx.__exit__.return_value = False

                    out_buf = io.StringIO()
                    with patch("omnipush.__main__.httpx.Client", return_value=mock_ctx), redirect_stdout(out_buf):
                        rc = cli_main(
                            [
                                "send",
                                "--title",
                                "命令行子命令推送",
                                "--content",
                                "**Stage 4** CLI 验收通过",
                                "--level",
                                "success",
                                "--server",
                                "http://127.0.0.1:8765",
                                "--api-key",
                                "cli_secret_token",
                            ]
                        )
                    self.assertEqual(rc, 0)
                    cli_json = json.loads(out_buf.getvalue())
                    self.assertEqual(cli_json["title"], "命令行子命令推送")

                    hist = storage.list_history(limit=10)
                    self.assertEqual(len(hist), 2)
                    self.assertEqual(hist[0]["source"], "cli")
            finally:
                storage.close()

    def test_probe_gateway_health_mocked(self) -> None:
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {"status": "ok", "service": "omnipush"}

        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.__exit__.return_value = False
        fake_client.get.return_value = fake_resp

        with patch("omnipush.desktop.launcher.httpx.Client", return_value=fake_client):
            self.assertTrue(probe_gateway_health("127.0.0.1", 8765))

    def test_electron_shell_and_frontend_js_syntax_validation(self) -> None:
        electron_dir = PROJECT_ROOT / "desktop" / "electron"
        pkg_file = electron_dir / "package.json"
        main_js = electron_dir / "main.js"
        preload_js = electron_dir / "preload.js"
        electron_readme = electron_dir / "README.md"
        web_app_js = WEB_STATIC_DIR / "app.js"
        bat_file = PROJECT_ROOT / "start_desktop.bat"
        root_readme = PROJECT_ROOT / "README.md"

        for f in (pkg_file, main_js, preload_js, electron_readme, web_app_js, bat_file, root_readme):
            self.assertTrue(f.is_file(), f"Expected deliverable file missing: {f}")

        # Validate package.json schema
        pkg_data = json.loads(pkg_file.read_text(encoding="utf-8"))
        self.assertEqual(pkg_data["main"], "main.js")
        self.assertIn("start", pkg_data["scripts"])
        self.assertIn("electron", pkg_data["devDependencies"])
        self.assertIn("electron-builder", pkg_data["devDependencies"])
        win_targets = [t["target"] for t in pkg_data["build"]["win"]["target"]]
        self.assertIn("nsis", win_targets)
        self.assertIn("portable", win_targets)
        self.assertIn("--publish never", pkg_data["scripts"]["dist"])
        self.assertNotIn("${target}", json.dumps(pkg_data["build"]))
        self.assertIn("artifactName", pkg_data["build"]["nsis"])
        self.assertIn("artifactName", pkg_data["build"]["portable"])

        # Validate Electron security boundaries & embedded PNG icon signature
        main_src = main_js.read_text(encoding="utf-8")
        preload_src = preload_js.read_text(encoding="utf-8")
        self.assertIn("contextIsolation: true", main_src)
        self.assertIn("nodeIntegration: false", main_src)
        self.assertIn('exposeInMainWorld("omnipushDesktop"', preload_src)

        m = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", main_src)
        self.assertIsNotNone(m, "Embedded Base64 tray PNG data URL must exist in main.js")
        assert m is not None
        png_bytes = base64.b64decode(m.group(1))
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

        # Run `node --check` on all JavaScript files
        node_bin = shutil.which("node")
        if node_bin:
            for js_path in (web_app_js, main_js, preload_js):
                proc = subprocess.run(
                    [node_bin, "--check", str(js_path)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"node --check failed for {js_path}:\n{proc.stderr}",
                )


if __name__ == "__main__":
    unittest.main()
