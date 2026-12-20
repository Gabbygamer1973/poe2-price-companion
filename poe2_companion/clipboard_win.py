"""Lock-free Windows clipboard watcher, UTF-16 text reader/writer, and topmost helpers via Win32 ctypes.

Note: Avoids pywin32's win32clipboard C extension, which triggers heap corruption
(0xc0000374) on Python 3.15. Uses pure Win32 user32/kernel32 ctypes with explicit
64-bit argtypes/restype definitions.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from typing import Optional

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
GWL_STYLE = -16
WS_MAXIMIZEBOX = 0x00010000
MONITOR_DEFAULTTONEAREST = 2
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWCP_ROUND = 2
ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.GetParent.argtypes = [wintypes.HWND]
    _user32.GetParent.restype = wintypes.HWND

    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL

    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR

    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL

    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL

    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long

    _user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _user32.SetWindowLongW.restype = ctypes.c_long

    _user32.GetClipboardSequenceNumber.argtypes = []
    _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD

    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL

    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL

    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL

    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE

    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE

    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL

    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = wintypes.LPVOID

    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL

    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL

    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowW.restype = wintypes.HWND

    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL

    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL

    try:
        _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        _shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
        _shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
    except Exception:
        _shell32 = None

    try:
        _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        _dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    except Exception:
        _dwmapi = None
else:  # pragma: no cover
    _user32 = None
    _kernel32 = None
    _dwmapi = None
    _shell32 = None


def set_app_user_model_id(app_id: str) -> None:
    """Register a Windows AppUserModelID for proper taskbar pinning and icon grouping."""
    if _shell32 is None or not app_id:
        return
    try:
        _shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def acquire_single_instance_mutex(mutex_name: str) -> tuple[Optional[int], bool]:
    """Create a named Win32 mutex for single-instance enforcement and installer detection.

    Returns:
        (handle, already_running)
    """
    if _kernel32 is None or not mutex_name:
        return None, False
    handle = _kernel32.CreateMutexW(None, False, mutex_name)
    if not handle:
        return None, False
    already_running = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    if already_running:
        _kernel32.CloseHandle(handle)
        return None, True
    return int(handle), False


def release_single_instance_mutex(handle: Optional[int]) -> None:
    """Release a previously acquired Win32 mutex handle."""
    if _kernel32 is None or not handle:
        return
    try:
        _kernel32.CloseHandle(wintypes.HANDLE(handle))
    except Exception:
        pass


def focus_existing_window(title: str) -> bool:
    """Bring an already-running PoE 2 Price Companion window to the foreground."""
    if _user32 is None or not title:
        return False
    hwnd = _user32.FindWindowW(None, title)
    if not hwnd:
        return False
    _user32.ShowWindow(hwnd, SW_RESTORE)
    _user32.SetForegroundWindow(hwnd)
    return True


def get_toplevel_hwnd(child_hwnd: int) -> Optional[int]:
    """Resolve the outer top-level HWND for a Tkinter window safely on 64-bit Windows."""
    if _user32 is None:
        return None
    parent = _user32.GetParent(wintypes.HWND(child_hwnd))
    return int(parent) if parent else int(child_hwnd)


def get_monitor_work_area(child_hwnd: int) -> Optional[tuple[int, int, int, int]]:
    """Return (left, top, right, bottom) work area of the monitor containing the window."""
    if _user32 is None:
        return None
    hwnd = get_toplevel_hwnd(child_hwnd)
    if not hwnd:
        return None
    hmon = _user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    if not _user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
        return None
    r = info.rcWork
    return (int(r.left), int(r.top), int(r.right), int(r.bottom))


def move_window_upper_right(child_hwnd: int, margin: int = 12) -> Optional[tuple[int, int]]:
    """Snap the outer Win32 window frame flush to the active monitor's upper-right corner."""
    if _user32 is None:
        return None
    hwnd = get_toplevel_hwnd(child_hwnd)
    if not hwnd:
        return None
    area = get_monitor_work_area(child_hwnd)
    if not area:
        return None
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return None
    win_w = max(1, rect.right - rect.left)
    left, top, right, _bottom = area
    x = max(left, right - win_w - margin)
    y = top + margin
    _user32.SetWindowPos(
        wintypes.HWND(hwnd),
        None,
        int(x),
        int(y),
        0,
        0,
        SWP_NOSIZE | 0x0004 | SWP_NOACTIVATE,  # SWP_NOZORDER
    )
    return (int(x), int(y))


def disable_maximize_button(child_hwnd: int) -> None:
    """Disable the native Windows Maximize button and titlebar double-click maximize."""
    if _user32 is None:
        return
    hwnd = get_toplevel_hwnd(child_hwnd)
    if not hwnd:
        return
    style = _user32.GetWindowLongW(wintypes.HWND(hwnd), GWL_STYLE)
    new_style = style & ~WS_MAXIMIZEBOX
    if new_style != style:
        _user32.SetWindowLongW(wintypes.HWND(hwnd), GWL_STYLE, new_style)
        _user32.SetWindowPos(
            wintypes.HWND(hwnd),
            None,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )


def apply_windows_dark_chrome(
    child_hwnd: int,
    caption_hex: str = "#0b0e14",
    border_hex: str = "#262f42",
    text_hex: str = "#e8ecf4",
) -> None:
    """Apply Windows 11 native dark title bar, custom caption color, and rounded corners."""
    if _dwmapi is None:
        return
    hwnd = get_toplevel_hwnd(child_hwnd)
    if not hwnd:
        return

    def _to_colorref(hex_str: str) -> int:
        h = hex_str.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return (b << 16) | (g << 8) | r

    for attr, val in (
        (DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
        (DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND),
        (DWMWA_CAPTION_COLOR, _to_colorref(caption_hex)),
        (DWMWA_BORDER_COLOR, _to_colorref(border_hex)),
        (DWMWA_TEXT_COLOR, _to_colorref(text_hex)),
    ):
        try:
            cval = ctypes.c_int(val)
            _dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), attr, ctypes.byref(cval), ctypes.sizeof(cval)
            )
        except Exception:
            pass


def set_window_topmost(child_hwnd: int, enable: bool) -> None:
    """Apply HWND_TOPMOST/HWND_NOTOPMOST without stealing focus from games."""
    if _user32 is None:
        return
    hwnd = get_toplevel_hwnd(child_hwnd)
    if not hwnd:
        return
    insert_after = wintypes.HWND(HWND_TOPMOST if enable else HWND_NOTOPMOST)
    _user32.SetWindowPos(
        wintypes.HWND(hwnd),
        insert_after,
        0,
        0,
        0,
        0,
        SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
    )


def position_popup_topmost(popup_hwnd: int, x: int, y: int) -> None:
    """Move an overrideredirect popup's outer HWND directly to screen (x, y) above all topmost windows."""
    if _user32 is None or not popup_hwnd:
        return
    hwnd = get_toplevel_hwnd(popup_hwnd)
    if not hwnd:
        return
    _user32.SetWindowPos(
        wintypes.HWND(hwnd),
        wintypes.HWND(HWND_TOPMOST),
        int(x),
        int(y),
        0,
        0,
        SWP_NOSIZE | SWP_SHOWWINDOW,
    )


def get_sequence_number() -> int:
    """Return the Windows clipboard sequence number without locking the clipboard."""
    if _user32 is None:
        return 0
    return int(_user32.GetClipboardSequenceNumber())


def _open_clipboard_with_retry(
    hwnd: Optional[int] = None, attempts: int = 5, delay_s: float = 0.015
) -> bool:
    if _user32 is None:
        return False
    owner = wintypes.HWND(hwnd) if hwnd else None
    for _ in range(attempts):
        if _user32.OpenClipboard(owner):
            return True
        time.sleep(delay_s)
    return False


def read_clipboard_text() -> Optional[str]:
    """Read Unicode text from Windows clipboard.

    Returns:
        str: clipboard text (or "" if clipboard holds non-text data).
        None: clipboard was temporarily busy/locked; caller should retry on next tick.
    """
    if _user32 is None or _kernel32 is None:
        return None
    if not _open_clipboard_with_retry():
        return None
    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def write_clipboard_text(text: str, hwnd: Optional[int] = None) -> bool:
    """Write Unicode text directly to Windows clipboard via CF_UNICODETEXT."""
    if _user32 is None or _kernel32 is None:
        return False
    encoded = (text + "\0").encode("utf-16-le")
    if not _open_clipboard_with_retry(hwnd=hwnd):
        return False
    try:
        if not _user32.EmptyClipboard():
            return False
        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            _kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            _kernel32.GlobalUnlock(hmem)
        if not _user32.SetClipboardData(CF_UNICODETEXT, hmem):
            _kernel32.GlobalFree(hmem)
            return False
        return True
    finally:
        _user32.CloseClipboard()
