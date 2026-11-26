from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.desktop.browser_finder")


@dataclass(frozen=True)
class BrowserInfo:
    """Detected local Chromium-based browser executable metadata."""

    kind: str
    name: str
    executable: Path


DEFAULT_WINDOW_SIZE: Tuple[int, int] = (1320, 860)
DEFAULT_PROFILE_DIR: Path = Path("data") / "desktop_profile"


def _iter_windows_registry_app_paths(exe_names: Sequence[str]) -> List[Path]:
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:  # pragma: no cover
        return []

    found: List[Path] = []
    roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    for exe_name in exe_names:
        subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
        for hive in roots:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, None)
                    if isinstance(val, str) and val.strip():
                        cleaned = val.strip().strip('"')
                        found.append(Path(cleaned))
            except OSError:
                continue
    return found


def _candidate_specs_for_platform(
    platform_name: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> List[Tuple[str, str, List[Path], List[str], List[str]]]:
    """
    Return ordered browser specs:
    `(kind, display_name, explicit_paths, registry_exe_names, which_names)`
    """
    plat = platform_name or sys.platform
    environ = env if env is not None else dict(os.environ)

    if plat == "win32":
        roots = [
            Path(p)
            for p in (
                environ.get("PROGRAMFILES", r"C:\Program Files"),
                environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                environ.get("LOCALAPPDATA", ""),
            )
            if p
        ]
        return [
            (
                "chrome",
                "Google Chrome",
                [r / "Google" / "Chrome" / "Application" / "chrome.exe" for r in roots],
                ["chrome.exe"],
                ["chrome", "chrome.exe", "google-chrome"],
            ),
            (
                "edge",
                "Microsoft Edge",
                [r / "Microsoft" / "Edge" / "Application" / "msedge.exe" for r in roots],
                ["msedge.exe"],
                ["msedge", "msedge.exe", "microsoft-edge"],
            ),
            (
                "brave",
                "Brave Browser",
                [
                    r / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"
                    for r in roots
                ],
                ["brave.exe"],
                ["brave", "brave.exe"],
            ),
            (
                "chromium",
                "Chromium",
                [r / "Chromium" / "Application" / "chrome.exe" for r in roots],
                [],
                ["chromium", "chromium.exe"],
            ),
        ]

    if plat == "darwin":
        app_dirs = [Path("/Applications"), Path.home() / "Applications"]
        return [
            (
                "chrome",
                "Google Chrome",
                [
                    d / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome"
                    for d in app_dirs
                ],
                [],
                ["google-chrome", "chrome"],
            ),
            (
                "edge",
                "Microsoft Edge",
                [
                    d / "Microsoft Edge.app" / "Contents" / "MacOS" / "Microsoft Edge"
                    for d in app_dirs
                ],
                [],
                ["microsoft-edge", "msedge"],
            ),
            (
                "brave",
                "Brave Browser",
                [
                    d / "Brave Browser.app" / "Contents" / "MacOS" / "Brave Browser"
                    for d in app_dirs
                ],
                [],
                ["brave-browser", "brave"],
            ),
            (
                "chromium",
                "Chromium",
                [
                    d / "Chromium.app" / "Contents" / "MacOS" / "Chromium"
                    for d in app_dirs
                ],
                [],
                ["chromium"],
            ),
        ]

    # Linux / POSIX
    return [
        (
            "chrome",
            "Google Chrome",
            [Path("/usr/bin/google-chrome"), Path("/usr/bin/google-chrome-stable")],
            [],
            ["google-chrome", "google-chrome-stable", "chrome"],
        ),
        (
            "edge",
            "Microsoft Edge",
            [Path("/usr/bin/microsoft-edge"), Path("/usr/bin/microsoft-edge-stable")],
            [],
            ["microsoft-edge", "microsoft-edge-stable", "msedge"],
        ),
        (
            "brave",
            "Brave Browser",
            [Path("/usr/bin/brave-browser"), Path("/snap/bin/brave")],
            [],
            ["brave-browser", "brave"],
        ),
        (
            "chromium",
            "Chromium",
            [
                Path("/usr/bin/chromium"),
                Path("/usr/bin/chromium-browser"),
                Path("/snap/bin/chromium"),
            ],
            [],
            ["chromium", "chromium-browser"],
        ),
    ]


def find_chromium_browser(
    preferred_exe: Optional[Union[str, Path]] = None,
    platform_name: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Optional[BrowserInfo]:
    """
    Locate the highest-priority Chromium-based browser on the host machine
    (Chrome > Edge > Brave > Chromium) for `--app` frameless desktop window mode.
    """
    environ = env if env is not None else dict(os.environ)
    explicit_override = preferred_exe or environ.get("OMNIPUSH_BROWSER_PATH")
    if explicit_override:
        override_path = Path(str(explicit_override)).expanduser()
        if override_path.is_file():
            return BrowserInfo(
                kind="custom",
                name=override_path.stem,
                executable=override_path.resolve(),
            )

    plat = platform_name or sys.platform
    specs = _candidate_specs_for_platform(platform_name=plat, env=environ)

    for kind, display_name, explicit_paths, reg_names, which_names in specs:
        for candidate in explicit_paths:
            if candidate.is_file():
                return BrowserInfo(
                    kind=kind,
                    name=display_name,
                    executable=candidate,
                )

        if plat == "win32" and reg_names:
            for reg_path in _iter_windows_registry_app_paths(reg_names):
                if reg_path.is_file():
                    return BrowserInfo(
                        kind=kind,
                        name=display_name,
                        executable=reg_path,
                    )

        for cmd_name in which_names:
            resolved = shutil.which(cmd_name)
            if resolved:
                resolved_path = Path(resolved)
                if resolved_path.is_file():
                    return BrowserInfo(
                        kind=kind,
                        name=display_name,
                        executable=resolved_path,
                    )

    return None


def build_app_mode_command(
    browser_exe: Union[str, Path],
    url: str,
    profile_dir: Optional[Union[str, Path]] = None,
    window_size: Tuple[int, int] = DEFAULT_WINDOW_SIZE,
    extra_args: Optional[Sequence[str]] = None,
) -> List[str]:
    """
    Build Chromium `--app` standalone desktop window launch arguments
    (address-bar-free, tab-free native desktop window experience).
    """
    resolved_profile = Path(profile_dir) if profile_dir is not None else DEFAULT_PROFILE_DIR
    resolved_profile = resolved_profile.resolve()
    width, height = int(window_size[0]), int(window_size[1])

    cmd: List[str] = [
        str(browser_exe),
        f"--app={url}",
        f"--user-data-dir={resolved_profile}",
        f"--window-size={width},{height}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if extra_args:
        cmd.extend(str(a) for a in extra_args)
    return cmd


def launch_app_window(
    url: str,
    profile_dir: Optional[Union[str, Path]] = None,
    window_size: Tuple[int, int] = DEFAULT_WINDOW_SIZE,
    browser_exe: Optional[Union[str, Path]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Launch OmniPush Web Console in a standalone Chrome/Edge `--app` desktop window,
    falling back cleanly to `webbrowser.open` when no Chromium kernel is installed.

    When `dry_run=True`, no OS process or browser tab is spawned.
    """
    target_profile = Path(profile_dir) if profile_dir is not None else DEFAULT_PROFILE_DIR
    info = find_chromium_browser(preferred_exe=browser_exe)

    if info is not None:
        if not dry_run:
            target_profile.mkdir(parents=True, exist_ok=True)

        cmd = build_app_mode_command(
            browser_exe=info.executable,
            url=url,
            profile_dir=target_profile,
            window_size=window_size,
        )
        if dry_run:
            return {
                "mode": "chromium_app",
                "browser": info.name,
                "kind": info.kind,
                "executable": str(info.executable),
                "command": cmd,
                "url": url,
                "spawned": False,
            }

        popen_kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(cmd, **popen_kwargs)
        logger.info(f"Launched {info.name} in --app desktop mode (PID={proc.pid}): {url}")
        return {
            "mode": "chromium_app",
            "browser": info.name,
            "kind": info.kind,
            "executable": str(info.executable),
            "command": cmd,
            "url": url,
            "pid": proc.pid,
            "spawned": True,
        }

    # Graceful fallback to system default browser
    if not dry_run:
        webbrowser.open(url, new=1)
        logger.info(f"No Chromium browser detected; opened via system webbrowser: {url}")

    return {
        "mode": "webbrowser_fallback",
        "browser": "system_default",
        "kind": "fallback",
        "executable": None,
        "command": None,
        "url": url,
        "spawned": not dry_run,
    }
