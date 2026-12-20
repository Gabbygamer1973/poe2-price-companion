"""ToS-safe Win32 RegisterHotKey manager (controls companion window only, zero game input)."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Dict, List, Optional, Tuple

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001

_MOD_MAP: Dict[str, int] = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
}

_SPECIAL_VKS: Dict[str, int] = {
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "delete": 0x2E,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "`": 0xC0,
    "~": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
}


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.UnregisterHotKey.restype = wintypes.BOOL
    _user32.PeekMessageW.argtypes = [
        ctypes.POINTER(_MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.PeekMessageW.restype = wintypes.BOOL
else:  # pragma: no cover
    _user32 = None


def parse_hotkey(spec: str) -> Optional[Tuple[int, int]]:
    """Parse a human-readable hotkey like 'Alt+Q', 'Ctrl+Shift+D', or 'F6' into (mods, vk)."""
    if not spec or not isinstance(spec, str):
        return None
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_token: Optional[str] = None
    for part in parts:
        if part in _MOD_MAP:
            mods |= _MOD_MAP[part]
        elif key_token is None:
            key_token = part
        else:
            return None

    if not key_token:
        return None

    vk: Optional[int] = None
    if key_token in _SPECIAL_VKS:
        vk = _SPECIAL_VKS[key_token]
    elif len(key_token) == 1 and key_token.isalnum():
        vk = ord(key_token.upper())
    else:
        return None

    # Require at least one modifier unless it is a Function key (F1-F12) so normal typing isn't hijacked
    is_fn = key_token.startswith("f") and key_token[1:].isdigit()
    if mods == 0 and not is_fn:
        return None

    return mods | MOD_NOREPEAT, vk


class GlobalHotkeyManager:
    """Registers and polls thread-level Win32 global hotkeys safely on Tkinter's main thread."""

    def __init__(self) -> None:
        self._id_to_action: Dict[int, str] = {}
        self._next_id = 100

    def register_all(self, bindings: Dict[str, str]) -> Tuple[List[str], List[str]]:
        """Replace all registered hotkeys. Returns (registered_labels, failed_labels)."""
        self.unregister_all()
        if _user32 is None:
            return [], []

        ok: List[str] = []
        failed: List[str] = []
        for action, spec in bindings.items():
            clean_spec = (spec or "").strip()
            if not clean_spec:
                continue
            parsed = parse_hotkey(clean_spec)
            if not parsed:
                failed.append(f"{action} ({clean_spec})")
                continue
            mods, vk = parsed
            hid = self._next_id
            self._next_id += 1
            if _user32.RegisterHotKey(None, hid, mods, vk):
                self._id_to_action[hid] = action
                ok.append(f"{clean_spec}")
            else:
                failed.append(f"{clean_spec}")
        return ok, failed

    def poll(self) -> List[str]:
        """Drain any pending WM_HOTKEY messages and return triggered action names."""
        if _user32 is None or not self._id_to_action:
            return []
        triggered: List[str] = []
        msg = _MSG()
        while _user32.PeekMessageW(ctypes.byref(msg), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE):
            action = self._id_to_action.get(int(msg.wParam))
            if action:
                triggered.append(action)
        return triggered

    def unregister_all(self) -> None:
        if _user32 is None:
            self._id_to_action.clear()
            return
        for hid in list(self._id_to_action.keys()):
            try:
                _user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._id_to_action.clear()
