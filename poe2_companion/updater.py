"""In-app GitHub Releases auto-updater for installed and portable Windows builds."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import GITHUB_REPO, __version__
from .config import is_installed_app

ProgressCallback = Callable[[int, int, str], None]

_SEMVER_RE = re.compile(r"^\s*v?(\d+(?:\.\d+)*)(?:[-+](.+))?\s*$", re.IGNORECASE)
_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")


class UpdateError(RuntimeError):
    """Raised when checking, downloading, verifying, or launching an update fails."""


@dataclass
class UpdateInfo:
    current_version: str
    latest_version: str
    tag_name: str
    release_name: str
    release_notes: str
    html_url: str
    published_at: str = ""
    asset_name: str = ""
    asset_url: str = ""
    asset_size: int = 0
    checksum_url: str = ""
    install_mode: str = "source"  # installer | portable | source

    @property
    def can_auto_install(self) -> bool:
        return self.install_mode in ("installer", "portable") and bool(self.asset_url)


def normalize_version(version_str: str) -> str:
    """Strip a leading 'v' and surrounding whitespace from a version string."""
    s = (version_str or "").strip()
    if s.lower().startswith("v"):
        s = s[1:]
    return s


def parse_version(version_str: str) -> Tuple[Tuple[int, ...], bool, str]:
    """Parse version string into ((major, minor, patch, ...), is_stable, prerelease).

    Stable releases sort strictly higher than prereleases of the same numeric version
    (e.g., 1.1.0 > 1.1.0-rc1).
    """
    match = _SEMVER_RE.match(version_str or "")
    if not match:
        return (0,), True, ""
    nums = tuple(int(part) for part in match.group(1).split("."))
    suffix = (match.group(2) or "").strip()
    is_stable = not bool(suffix)
    return nums, is_stable, suffix.lower()


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` is strictly newer than `current`."""
    l_nums, l_stable, l_pre = parse_version(latest)
    c_nums, c_stable, c_pre = parse_version(current)

    max_len = max(len(l_nums), len(c_nums))
    l_pad = l_nums + (0,) * (max_len - len(l_nums))
    c_pad = c_nums + (0,) * (max_len - len(c_nums))

    if l_pad != c_pad:
        return l_pad > c_pad
    if l_stable != c_stable:
        return l_stable and not c_stable
    return l_pre > c_pre


def get_install_mode(
    exe_dir: Optional[Path] = None, frozen: Optional[bool] = None
) -> str:
    """Detect whether the app is running as an installed Windows app, portable .exe, or source."""
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not is_frozen:
        return "source"
    if is_installed_app(exe_dir=exe_dir, frozen=True):
        return "installer"
    return "portable"


def select_release_asset(
    assets: List[Dict[str, Any]], install_mode: str
) -> Tuple[str, str, int, str]:
    """Select the best matching binary asset and optional .sha256 checksum URL for `install_mode`.

    Returns:
        (asset_name, download_url, size_bytes, checksum_url)
    """
    if install_mode not in ("installer", "portable"):
        return "", "", 0, ""

    valid_assets = [
        a
        for a in assets
        if isinstance(a, dict)
        and isinstance(a.get("name"), str)
        and isinstance(a.get("browser_download_url"), str)
    ]

    chosen: Optional[Dict[str, Any]] = None
    if install_mode == "installer":
        for a in valid_assets:
            lname = a["name"].lower()
            if lname.endswith(".exe") and ("setup" in lname or "installer" in lname):
                chosen = a
                break
    else:  # portable
        for a in valid_assets:
            lname = a["name"].lower()
            if lname == "poe2pricecompanion.exe":
                chosen = a
                break
        if chosen is None:
            for a in valid_assets:
                lname = a["name"].lower()
                if lname.endswith(".exe") and "setup" not in lname and "installer" not in lname:
                    chosen = a
                    break

    if chosen is None:
        return "", "", 0, ""

    asset_name = chosen["name"]
    asset_url = chosen["browser_download_url"]
    asset_size = int(chosen.get("size") or 0)

    checksum_url = ""
    expected_sha_name = f"{asset_name}.sha256".lower()
    for a in valid_assets:
        if a["name"].lower() == expected_sha_name:
            checksum_url = a["browser_download_url"]
            break

    return asset_name, asset_url, asset_size, checksum_url


def parse_sha256_text(text: str) -> Optional[str]:
    """Extract a 64-character lowercase SHA-256 hex digest from checksum file contents."""
    match = _SHA256_RE.search(text or "")
    return match.group(1).lower() if match else None


def compute_sha256(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest for a local file."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _http_get_bytes(url: str, *, accept: str = "*/*", timeout: float = 12.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": f"poe2-price-companion/{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"GitHub returned HTTP {exc.code} while checking updates.") from exc
    except urllib.error.URLError as exc:
        raise UpdateError(f"Could not reach GitHub: {exc.reason}") from exc
    except OSError as exc:
        raise UpdateError(f"Network error while contacting GitHub: {exc}") from exc


def parse_release_payload(
    payload: Dict[str, Any],
    *,
    current_version: str = __version__,
    install_mode: Optional[str] = None,
) -> Optional[UpdateInfo]:
    """Convert a GitHub `/releases/latest` JSON payload into UpdateInfo if newer."""
    if not isinstance(payload, dict):
        return None
    if payload.get("draft") or payload.get("prerelease"):
        return None

    tag_name = str(payload.get("tag_name") or "").strip()
    if not tag_name:
        return None
    latest_version = normalize_version(tag_name)
    if not is_newer_version(latest_version, current_version):
        return None

    mode = install_mode or get_install_mode()
    assets = payload.get("assets") if isinstance(payload.get("assets"), list) else []
    asset_name, asset_url, asset_size, checksum_url = select_release_asset(assets, mode)

    return UpdateInfo(
        current_version=normalize_version(current_version),
        latest_version=latest_version,
        tag_name=tag_name,
        release_name=str(payload.get("name") or f"PoE 2 Price Companion {tag_name}").strip(),
        release_notes=str(payload.get("body") or "").strip(),
        html_url=str(payload.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases").strip(),
        published_at=str(payload.get("published_at") or "").strip(),
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        checksum_url=checksum_url,
        install_mode=mode,
    )


def check_for_update(
    *,
    current_version: str = __version__,
    repo: str = GITHUB_REPO,
    install_mode: Optional[str] = None,
    timeout: float = 10.0,
) -> Optional[UpdateInfo]:
    """Query GitHub Releases for the latest stable release and return UpdateInfo if newer."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    raw = _http_get_bytes(url, accept="application/vnd.github+json", timeout=timeout)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("Received an invalid update manifest from GitHub.") from exc
    return parse_release_payload(
        payload,
        current_version=current_version,
        install_mode=install_mode,
    )


def download_and_verify_update(
    info: UpdateInfo,
    *,
    dest_dir: Optional[Path] = None,
    progress_cb: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 30.0,
) -> Path:
    """Download the update binary and verify its SHA-256 checksum when published."""
    if not info.asset_url or not info.asset_name:
        raise UpdateError("This release does not include a downloadable Windows binary for your install mode.")

    target_dir = dest_dir or (Path(tempfile.gettempdir()) / "PoE2PriceCompanion-Updates")
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(info.asset_name).name
    final_path = target_dir / safe_name
    part_path = target_dir / f"{safe_name}.part"

    req = urllib.request.Request(
        info.asset_url,
        headers={
            "Accept": "application/octet-stream",
            "User-Agent": f"poe2-price-companion/{__version__}",
        },
    )

    downloaded = 0
    total = info.asset_size
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_len = resp.headers.get("Content-Length")
            if content_len and content_len.isdigit():
                total = int(content_len)
            with part_path.open("wb") as fh:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateError("Update download cancelled.")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total, "downloading")
    except UpdateError:
        part_path.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, OSError) as exc:
        part_path.unlink(missing_ok=True)
        raise UpdateError(f"Download failed: {exc}") from exc

    if info.checksum_url:
        if progress_cb is not None:
            progress_cb(downloaded, total or downloaded, "verifying")
        sha_bytes = _http_get_bytes(info.checksum_url, accept="text/plain", timeout=12.0)
        expected_hash = parse_sha256_text(sha_bytes.decode("utf-8", errors="ignore"))
        if not expected_hash:
            part_path.unlink(missing_ok=True)
            raise UpdateError("Could not parse the published SHA-256 checksum file.")
        actual_hash = compute_sha256(part_path)
        if actual_hash != expected_hash:
            part_path.unlink(missing_ok=True)
            raise UpdateError(
                "Downloaded file failed SHA-256 integrity verification and was discarded."
            )

    part_path.replace(final_path)
    return final_path


def build_installer_command(installer_path: Path) -> List[str]:
    """Build silent Inno Setup upgrade arguments that auto-relaunch the app afterwards."""
    return [
        str(installer_path),
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        "/SP-",
        "/LAUNCHAFTER",
    ]


def build_portable_swap_script(new_exe: Path, current_exe: Path, pid: int) -> str:
    """Create a self-cleaning Windows batch script that swaps a portable .exe once the app exits."""
    new_s = str(new_exe)
    cur_s = str(current_exe)
    return (
        "@echo off\r\n"
        "setlocal\r\n"
        f'set "NEW_EXE={new_s}"\r\n'
        f'set "CUR_EXE={cur_s}"\r\n'
        f"set /a TRIES=0\r\n"
        ":waitloop\r\n"
        f'tasklist /FI "PID eq {int(pid)}" 2>NUL | find /I "{int(pid)}" >NUL\r\n'
        "if not errorlevel 1 (\r\n"
        "  set /a TRIES+=1\r\n"
        "  if %TRIES% GEQ 45 goto finish\r\n"
        "  ping -n 2 127.0.0.1 >NUL\r\n"
        "  goto waitloop\r\n"
        ")\r\n"
        "set /a MOVETRIES=0\r\n"
        ":moveloop\r\n"
        'move /Y "%NEW_EXE%" "%CUR_EXE%" >NUL 2>&1\r\n'
        "if errorlevel 1 (\r\n"
        "  set /a MOVETRIES+=1\r\n"
        "  if %MOVETRIES% GEQ 20 goto finish\r\n"
        "  ping -n 2 127.0.0.1 >NUL\r\n"
        "  goto moveloop\r\n"
        ")\r\n"
        'start "" "%CUR_EXE%"\r\n'
        ":finish\r\n"
        'del "%~f0" >NUL 2>&1\r\n'
    )


def apply_update(
    downloaded_path: Path,
    install_mode: str,
    *,
    current_exe: Optional[Path] = None,
    pid: Optional[int] = None,
) -> None:
    """Launch the verified installer or portable swapper in a detached Windows process."""
    if sys.platform != "win32":
        raise UpdateError("Automatic in-app updates are only supported on Windows.")
    if not downloaded_path.exists():
        raise UpdateError(f"Update package not found: {downloaded_path}")

    creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )

    if install_mode == "installer":
        cmd = build_installer_command(downloaded_path)
        try:
            subprocess.Popen(cmd, close_fds=True, creationflags=creation_flags)
        except OSError as exc:
            raise UpdateError(f"Failed to launch installer: {exc}") from exc
        return

    if install_mode == "portable":
        target_exe = current_exe or Path(sys.executable).resolve()
        script_path = downloaded_path.parent / "apply_poe2_update.cmd"
        script_text = build_portable_swap_script(
            downloaded_path, target_exe, pid if pid is not None else os.getpid()
        )
        script_path.write_text(script_text, encoding="utf-8")
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            subprocess.Popen(
                ["cmd.exe", "/C", str(script_path)],
                close_fds=True,
                creationflags=no_window | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        except OSError as exc:
            raise UpdateError(f"Failed to start portable updater script: {exc}") from exc
        return

    raise UpdateError("Auto-install is not available when running from source.")
