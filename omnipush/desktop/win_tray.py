from __future__ import annotations

import ctypes
import logging
import sys
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from loguru import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("omnipush.desktop.win_tray")

# Menu Command Identifiers
ID_OPEN_CONSOLE = 1001
ID_OPEN_DOCS = 1002
ID_EXIT_SERVICE = 1003

# Win32 Constants
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUIT = 0x0012
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAY_CALLBACK = WM_USER + 20

WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IDI_APPLICATION = 32512
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002


def is_win_tray_supported() -> bool:
    """Return True if running on native Windows where `Shell_NotifyIconW` is available."""
    return sys.platform == "win32"


if sys.platform == "win32":
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]


class WinSystemTray:
    """
    Zero-dependency Windows native system tray controller built with stdlib `ctypes` (`Shell_NotifyIconW`).

    Provides:
    - Double-click tray icon to open the OmniPush Console window;
    - Right-click popup context menu:
      1) 打开 OmniPush 控制台
      2) 浏览器打开 API 文档 (/docs)
      3) 退出 OmniPush 服务
    """

    def __init__(
        self,
        tooltip: str = "OmniPush 通用推送中枢",
        on_open_console: Optional[Callable[[], Any]] = None,
        on_open_docs: Optional[Callable[[], Any]] = None,
        on_exit: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.tooltip = tooltip[:127]
        self.on_open_console = on_open_console
        self.on_open_docs = on_open_docs
        self.on_exit = on_exit

        self._thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._hwnd: Optional[int] = None
        self._running = False
        self._wnd_proc_ref: Any = None
        self._nid: Any = None

    @property
    def is_running(self) -> bool:
        return self._running

    def get_menu_definitions(self) -> List[Tuple[int, str]]:
        """Return ordered `(command_id, label)` items for inspection and testing."""
        return [
            (ID_OPEN_CONSOLE, "打开 OmniPush 控制台"),
            (ID_OPEN_DOCS, "浏览器打开 API 文档 (/docs)"),
            (ID_EXIT_SERVICE, "退出 OmniPush 服务"),
        ]

    def dispatch_command(self, command_id: int) -> bool:
        """Execute callback mapped to `command_id`. Returns True if handled."""
        if command_id == ID_OPEN_CONSOLE:
            if self.on_open_console is not None:
                self.on_open_console()
            return True
        if command_id == ID_OPEN_DOCS:
            if self.on_open_docs is not None:
                self.on_open_docs()
            return True
        if command_id == ID_EXIT_SERVICE:
            if self.on_exit is not None:
                self.on_exit()
            self.stop()
            return True
        return False

    def start(self, dry_run: bool = False) -> Dict[str, Any]:
        """Start the Win32 tray icon message loop on a dedicated background thread."""
        if dry_run or not is_win_tray_supported():
            return {
                "supported": is_win_tray_supported(),
                "started": False,
                "dry_run": dry_run,
                "menu_items": self.get_menu_definitions(),
            }

        if self._running:
            return {
                "supported": True,
                "started": True,
                "dry_run": False,
                "menu_items": self.get_menu_definitions(),
            }

        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._win32_message_loop,
            name="omnipush-win32-tray",
            daemon=True,
        )
        self._thread.start()
        self._ready_event.wait(timeout=3.0)
        return {
            "supported": True,
            "started": self._running,
            "dry_run": False,
            "menu_items": self.get_menu_definitions(),
        }

    def stop(self) -> None:
        """Remove tray icon and signal the Win32 message loop thread to exit cleanly."""
        if not is_win_tray_supported():
            return

        hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass

        if (
            self._thread is not None
            and self._thread.is_alive()
            and threading.current_thread() is not self._thread
        ):
            self._thread.join(timeout=2.5)
        self._running = False

    def _win32_message_loop(self) -> None:  # pragma: no cover - GUI OS message pump
        if sys.platform != "win32":
            self._ready_event.set()
            return

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        user32.LoadIconW.restype = wintypes.HICON
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        def _show_context_menu(hwnd: int) -> None:
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN_CONSOLE, "打开 OmniPush 控制台")
                user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN_DOCS, "浏览器打开 API 文档 (/docs)")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING, ID_EXIT_SERVICE, "退出 OmniPush 服务")

                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                user32.TrackPopupMenu(
                    hmenu,
                    TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
                    pt.x,
                    pt.y,
                    0,
                    hwnd,
                    None,
                )
                user32.PostMessageW(hwnd, 0, 0, 0)
            finally:
                user32.DestroyMenu(hmenu)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == WM_TRAY_CALLBACK:
                event_code = lparam & 0xFFFF
                if event_code == WM_LBUTTONDBLCLK:
                    try:
                        self.dispatch_command(ID_OPEN_CONSOLE)
                    except Exception as exc:
                        logger.warning(f"Tray double-click handler error: {exc}")
                    return 0
                if event_code in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    _show_context_menu(hwnd)
                    return 0
            elif msg == WM_COMMAND:
                cmd_id = wparam & 0xFFFF
                try:
                    self.dispatch_command(cmd_id)
                except Exception as exc:
                    logger.warning(f"Tray command handler error: {exc}")
                return 0
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                if self._nid is not None:
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    self._nid = None
                user32.PostQuitMessage(0)
                return 0

            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wnd_proc_ref = WNDPROC(_wnd_proc)
        hinstance = kernel32.GetModuleHandleW(None)
        class_name = f"OmniPushTrayWnd_{uuid.uuid4().hex[:8]}"

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = self._wnd_proc_ref
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinstance
        wc.hIcon = user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR))
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = class_name
        wc.hIconSm = wc.hIcon

        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            logger.warning("Failed to register Win32 tray window class.")
            self._ready_event.set()
            return

        hwnd = user32.CreateWindowExW(
            0,
            class_name,
            "OmniPushTrayHiddenWindow",
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            logger.warning("Failed to create Win32 tray hidden window.")
            self._ready_event.set()
            return

        self._hwnd = int(hwnd)
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY_CALLBACK
        nid.hIcon = wc.hIcon
        nid.szTip = self.tooltip
        self._nid = nid

        added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        self._running = added
        self._ready_event.set()

        if not added:
            logger.warning("Shell_NotifyIconW(NIM_ADD) returned False.")
            user32.DestroyWindow(hwnd)
            self._hwnd = None
            return

        msg_struct = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg_struct), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg_struct))
                user32.DispatchMessageW(ctypes.byref(msg_struct))
        finally:
            if self._nid is not None:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                self._nid = None
            self._hwnd = None
            self._running = False
            user32.UnregisterClassW(class_name, hinstance)
