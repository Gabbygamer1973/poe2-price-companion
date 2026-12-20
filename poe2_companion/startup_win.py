"""Windows startup registration via HKCU Run registry key (zero dependencies)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "PoE2PriceCompanion"
LEGACY_SHORTCUT_NAME = "PoE 2 Price Companion.lnk"


def get_legacy_startup_shortcut() -> Optional[Path]:
    """Return the legacy Inno Setup Startup-folder shortcut path, if APPDATA is available."""
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return None
    return (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / LEGACY_SHORTCUT_NAME
    )


def build_startup_command(
    *,
    minimized: bool = False,
    executable: Optional[str] = None,
    frozen: Optional[bool] = None,
    script_path: Optional[Path] = None,
) -> str:
    """Build the Windows Run command string for installed, portable, or source launches."""
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    exe = Path(executable) if executable is not None else Path(sys.executable).resolve()

    if is_frozen:
        cmd = f'"{exe}"'
    else:
        py_exe = exe
        if py_exe.name.lower() == "python.exe":
            pythonw = py_exe.with_name("pythonw.exe")
            if pythonw.exists():
                py_exe = pythonw
        run_py = (
            script_path
            if script_path is not None
            else Path(__file__).resolve().parent.parent / "run.py"
        )
        cmd = f'"{py_exe}" "{run_py}"'

    if minimized:
        cmd += " --minimized"
    return cmd


def read_startup_command() -> str:
    """Read the current HKCU Run command for PoE 2 Price Companion, or empty string if absent."""
    if winreg is None:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _reg_type = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return str(val or "").strip()
    except OSError:
        return ""


def is_windows_startup_enabled(*, legacy_shortcut: Optional[Path] = None) -> bool:
    """Return True if launch-at-Windows-startup is enabled via Registry Run or legacy shortcut."""
    if read_startup_command():
        return True
    shortcut = legacy_shortcut if legacy_shortcut is not None else get_legacy_startup_shortcut()
    try:
        return bool(shortcut is not None and shortcut.exists())
    except OSError:
        return False


def is_windows_startup_minimized() -> bool:
    """Return True if the registered Windows startup command includes --minimized."""
    cmd = read_startup_command().lower()
    return "--minimized" in cmd


def set_windows_startup(
    enabled: bool,
    *,
    minimized: bool = False,
    legacy_shortcut: Optional[Path] = None,
) -> bool:
    """Enable or disable automatic launch on Windows sign-in via HKCU\\...\\Run.

    Always removes any legacy Startup-folder .lnk shortcut created by older installers so
    toggling from Settings stays authoritative and never double-launches.
    """
    shortcut = legacy_shortcut if legacy_shortcut is not None else get_legacy_startup_shortcut()
    if shortcut is not None:
        try:
            if shortcut.exists():
                shortcut.unlink()
        except OSError:
            pass

    if winreg is None:
        return False

    try:
        if enabled:
            cmd = build_startup_command(minimized=minimized)
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
            return True

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                try:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        except FileNotFoundError:
            pass
        return True
    except OSError:
        return False
