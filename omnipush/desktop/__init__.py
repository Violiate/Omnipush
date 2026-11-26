from __future__ import annotations

from omnipush.desktop.browser_finder import (
    BrowserInfo,
    build_app_mode_command,
    find_chromium_browser,
    launch_app_window,
)
from omnipush.desktop.launcher import (
    DesktopLauncher,
    build_console_url,
    probe_gateway_health,
    resolve_connect_host,
    run_desktop_client,
    wait_for_gateway_ready,
)
from omnipush.desktop.win_tray import (
    ID_EXIT_SERVICE,
    ID_OPEN_CONSOLE,
    ID_OPEN_DOCS,
    WinSystemTray,
    is_win_tray_supported,
)

__all__ = [
    "BrowserInfo",
    "find_chromium_browser",
    "build_app_mode_command",
    "launch_app_window",
    "WinSystemTray",
    "is_win_tray_supported",
    "ID_OPEN_CONSOLE",
    "ID_OPEN_DOCS",
    "ID_EXIT_SERVICE",
    "DesktopLauncher",
    "run_desktop_client",
    "probe_gateway_health",
    "wait_for_gateway_ready",
    "build_console_url",
    "resolve_connect_host",
]
