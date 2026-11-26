from __future__ import annotations

import logging
import os
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

import httpx

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.desktop.launcher")

from omnipush.desktop.browser_finder import (
    DEFAULT_PROFILE_DIR,
    DEFAULT_WINDOW_SIZE,
    launch_app_window,
)
from omnipush.desktop.win_tray import WinSystemTray, is_win_tray_supported


def resolve_connect_host(bind_host: str) -> str:
    """Translate wildcard server bind addresses (`0.0.0.0`, `::`) into loopback client targets."""
    cleaned = str(bind_host or "127.0.0.1").strip()
    if cleaned in ("0.0.0.0", ""):
        return "127.0.0.1"
    if cleaned in ("::", "[::]"):
        return "[::1]"
    if ":" in cleaned and not cleaned.startswith("["):
        return f"[{cleaned}]"
    return cleaned


def build_console_url(bind_host: str, port: int) -> str:
    """Build local HTTP console URL for browser `--app` window and tray actions."""
    return f"http://{resolve_connect_host(bind_host)}:{int(port)}"


def probe_gateway_health(
    host: str = "127.0.0.1",
    port: int = 8765,
    timeout: float = 1.2,
) -> bool:
    """
    Probe `http://{host}:{port}/api/v1/health` with `trust_env=False` (bypassing system HTTP proxies)
    to detect whether an OmniPush gateway instance is already alive on this port.
    """
    base = build_console_url(host, port)
    health_url = f"{base}/api/v1/health"
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            resp = client.get(health_url)
            if resp.status_code != 200:
                return False
            data = resp.json()
            return (
                isinstance(data, dict)
                and data.get("status") == "ok"
                and data.get("service") == "omnipush"
            )
    except Exception:
        return False


def wait_for_gateway_ready(
    host: str = "127.0.0.1",
    port: int = 8765,
    timeout: float = 15.0,
    poll_interval: float = 0.12,
) -> bool:
    """Poll `probe_gateway_health` until the background Uvicorn server accepts connections."""
    deadline = time.monotonic() + max(0.2, float(timeout))
    while time.monotonic() < deadline:
        if probe_gateway_health(host=host, port=port, timeout=0.8):
            return True
        time.sleep(poll_interval)
    return probe_gateway_health(host=host, port=port, timeout=0.8)


class DesktopLauncher:
    """
    Single-instance aware OmniPush Desktop Launcher (Mode A):
    1) Probes `http://{host}:{port}/api/v1/health`; if already running, opens `--app` window directly.
    2) Otherwise spins up `uvicorn.Server` in a daemon worker thread, waits for readiness,
       opens Chrome/Edge `--app` frameless window, and attaches Win32 system tray icon.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        db_path: Optional[Union[str, Path]] = None,
        enable_tray: bool = True,
        open_browser: bool = True,
        profile_dir: Optional[Union[str, Path]] = None,
        window_size: Tuple[int, int] = DEFAULT_WINDOW_SIZE,
        browser_exe: Optional[Union[str, Path]] = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.db_path = db_path
        self.enable_tray = enable_tray
        self.open_browser = open_browser
        self.profile_dir = Path(profile_dir) if profile_dir is not None else DEFAULT_PROFILE_DIR
        self.window_size = window_size
        self.browser_exe = browser_exe

        self.console_url = build_console_url(self.host, self.port)
        self.docs_url = f"{self.console_url}/docs"
        self._stop_event = threading.Event()
        self._uvicorn_server: Any = None
        self._server_thread: Optional[threading.Thread] = None
        self._tray: Optional[WinSystemTray] = None

    def open_console_window(self, dry_run: bool = False) -> Dict[str, Any]:
        return launch_app_window(
            url=self.console_url,
            profile_dir=self.profile_dir,
            window_size=self.window_size,
            browser_exe=self.browser_exe,
            dry_run=dry_run,
        )

    def open_api_docs(self, dry_run: bool = False) -> str:
        if not dry_run:
            webbrowser.open(self.docs_url, new=2)
        return self.docs_url

    def request_shutdown(self) -> None:
        """Signal the background Uvicorn server and foreground wait loop to terminate cleanly."""
        self._stop_event.set()
        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True

    def run(self, dry_run: bool = False) -> Dict[str, Any]:
        """
        Execute desktop launch workflow.
        When `dry_run=True`, performs health probe + launch plan assembly without starting Uvicorn,
        spawning browser windows, or entering a blocking message loop.
        """
        already_running = probe_gateway_health(self.host, self.port)
        if already_running:
            logger.info(
                f"Detected running OmniPush gateway at {self.console_url}; reusing single instance."
            )
            browser_info = (
                self.open_console_window(dry_run=dry_run) if self.open_browser else None
            )
            return {
                "reused_existing": True,
                "console_url": self.console_url,
                "docs_url": self.docs_url,
                "browser": browser_info,
                "tray_enabled": False,
                "dry_run": dry_run,
            }

        if dry_run:
            browser_info = (
                self.open_console_window(dry_run=True) if self.open_browser else None
            )
            tray_preview = WinSystemTray(
                on_open_console=lambda: self.open_console_window(dry_run=True),
                on_open_docs=lambda: self.open_api_docs(dry_run=True),
                on_exit=self.request_shutdown,
            ).start(dry_run=True)
            return {
                "reused_existing": False,
                "console_url": self.console_url,
                "docs_url": self.docs_url,
                "browser": browser_info,
                "tray": tray_preview,
                "tray_enabled": bool(self.enable_tray and is_win_tray_supported()),
                "dry_run": True,
            }

        # Start Uvicorn server in background thread
        import uvicorn

        from omnipush.server.app import create_app

        if self.db_path:
            os.environ["OMNIPUSH_DB_PATH"] = str(self.db_path)

        app = create_app(db_path=self.db_path)
        config = uvicorn.Config(
            app=app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config=config)
        # Allow main thread to own Ctrl+C signal handling cleanly
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._uvicorn_server = server

        self._stop_event.clear()
        self._server_thread = threading.Thread(
            target=server.run,
            name="omnipush-uvicorn-server",
            daemon=True,
        )
        self._server_thread.start()

        if not wait_for_gateway_ready(self.host, self.port, timeout=15.0):
            self.request_shutdown()
            raise RuntimeError(
                f"OmniPush gateway failed to become ready on {self.console_url} within 15s."
            )

        logger.info(f"OmniPush Desktop Gateway listening on {self.console_url}")

        browser_result = self.open_console_window(dry_run=False) if self.open_browser else None

        tray_started = False
        if self.enable_tray and is_win_tray_supported():
            self._tray = WinSystemTray(
                tooltip=f"OmniPush 通用推送中枢 ({self.console_url})",
                on_open_console=lambda: self.open_console_window(dry_run=False),
                on_open_docs=lambda: self.open_api_docs(dry_run=False),
                on_exit=self.request_shutdown,
            )
            tray_res = self._tray.start(dry_run=False)
            tray_started = bool(tray_res.get("started"))

        try:
            while not self._stop_event.is_set() and self._server_thread.is_alive():
                self._stop_event.wait(timeout=0.25)
        except KeyboardInterrupt:
            logger.info("Received Ctrl+C, shutting down OmniPush desktop service...")
        finally:
            self.request_shutdown()
            if self._tray is not None:
                self._tray.stop()
            if self._server_thread is not None and self._server_thread.is_alive():
                self._server_thread.join(timeout=5.0)

        return {
            "reused_existing": False,
            "console_url": self.console_url,
            "docs_url": self.docs_url,
            "browser": browser_result,
            "tray_enabled": tray_started,
            "dry_run": False,
        }


def run_desktop_client(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: Optional[Union[str, Path]] = None,
    enable_tray: bool = True,
    open_browser: bool = True,
    profile_dir: Optional[Union[str, Path]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Convenience entry point invoked by `python -m omnipush desktop`."""
    launcher = DesktopLauncher(
        host=host,
        port=port,
        db_path=db_path,
        enable_tray=enable_tray,
        open_browser=open_browser,
        profile_dir=profile_dir,
    )
    return launcher.run(dry_run=dry_run)
