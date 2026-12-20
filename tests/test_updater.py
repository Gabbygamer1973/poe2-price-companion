"""Unit tests for the Windows auto-updater, install-mode detection, and version metadata."""

from __future__ import annotations

import hashlib
import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from poe2_companion.config import AppConfig, is_installed_app
from poe2_companion.updater import (
    UpdateError,
    UpdateInfo,
    build_installer_command,
    build_portable_swap_script,
    download_and_verify_update,
    get_install_mode,
    is_newer_version,
    parse_release_payload,
    parse_sha256_text,
    select_release_asset,
)


class _FakeHTTPResponse:
    def __init__(self, data: bytes, headers: dict[str, str] | None = None) -> None:
        self._stream = io.BytesIO(data)
        self.headers = headers or {"Content-Length": str(len(data))}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *_args) -> None:
        return None


class TestUpdater(unittest.TestCase):
    def test_version_comparison(self) -> None:
        self.assertTrue(is_newer_version("1.1.0", "1.0.5"))
        self.assertTrue(is_newer_version("v1.2.0", "1.1.9"))
        self.assertTrue(is_newer_version("1.10.0", "1.2.0"))
        self.assertTrue(is_newer_version("1.1.0", "1.1.0-beta.1"))
        self.assertFalse(is_newer_version("1.1.0", "1.1.0"))
        self.assertFalse(is_newer_version("v1.0.5", "1.1.0"))
        self.assertFalse(is_newer_version("1.1.0-rc1", "1.1.0"))

    def test_install_mode_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            self.assertFalse(is_installed_app(exe_dir=tmp_dir, frozen=False))
            self.assertEqual(get_install_mode(exe_dir=tmp_dir, frozen=False), "source")
            self.assertEqual(get_install_mode(exe_dir=tmp_dir, frozen=True), "portable")

            marker = tmp_dir / ".installed"
            marker.write_text("installed", encoding="utf-8")
            self.assertTrue(is_installed_app(exe_dir=tmp_dir, frozen=True))
            self.assertEqual(get_install_mode(exe_dir=tmp_dir, frozen=True), "installer")
            marker.unlink()

            unins = tmp_dir / "unins000.exe"
            unins.write_bytes(b"MZ")
            self.assertTrue(is_installed_app(exe_dir=tmp_dir, frozen=True))

    def test_select_release_asset_for_installer_and_portable(self) -> None:
        assets = [
            {
                "name": "PoE2PriceCompanion-Setup-1.2.0.exe",
                "browser_download_url": "https://example.test/setup.exe",
                "size": 12345678,
            },
            {
                "name": "PoE2PriceCompanion-Setup-1.2.0.exe.sha256",
                "browser_download_url": "https://example.test/setup.exe.sha256",
                "size": 100,
            },
            {
                "name": "PoE2PriceCompanion.exe",
                "browser_download_url": "https://example.test/portable.exe",
                "size": 15000000,
            },
            {
                "name": "PoE2PriceCompanion.exe.sha256",
                "browser_download_url": "https://example.test/portable.exe.sha256",
                "size": 95,
            },
        ]

        name, url, size, sha_url = select_release_asset(assets, "installer")
        self.assertEqual(name, "PoE2PriceCompanion-Setup-1.2.0.exe")
        self.assertEqual(url, "https://example.test/setup.exe")
        self.assertEqual(size, 12345678)
        self.assertEqual(sha_url, "https://example.test/setup.exe.sha256")

        name, url, size, sha_url = select_release_asset(assets, "portable")
        self.assertEqual(name, "PoE2PriceCompanion.exe")
        self.assertEqual(url, "https://example.test/portable.exe")
        self.assertEqual(sha_url, "https://example.test/portable.exe.sha256")

        self.assertEqual(select_release_asset(assets, "source"), ("", "", 0, ""))

    def test_parse_release_payload_filters_and_builds_info(self) -> None:
        payload = {
            "tag_name": "v1.2.0",
            "name": "PoE 2 Price Companion v1.2.0",
            "body": "## What's New\n- Native installer & auto-updater",
            "html_url": "https://github.com/Gabbygamer1973/poe2-price-companion/releases/tag/v1.2.0",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "PoE2PriceCompanion-Setup-1.2.0.exe",
                    "browser_download_url": "https://example.test/setup.exe",
                    "size": 1024,
                }
            ],
        }
        info = parse_release_payload(payload, current_version="1.1.0", install_mode="installer")
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.latest_version, "1.2.0")
        self.assertTrue(info.can_auto_install)

        self.assertIsNone(
            parse_release_payload(payload, current_version="1.2.0", install_mode="installer")
        )
        self.assertIsNone(
            parse_release_payload(
                {**payload, "prerelease": True}, current_version="1.1.0", install_mode="installer"
            )
        )

    def test_download_and_verify_sha256_success_and_mismatch(self) -> None:
        binary_data = b"PoE2-Installer-Binary-Payload" * 100
        good_sha = hashlib.sha256(binary_data).hexdigest()
        bad_sha = "0" * 64

        self.assertEqual(parse_sha256_text(f"{good_sha}  PoE2PriceCompanion-Setup-1.2.0.exe\n"), good_sha)

        info = UpdateInfo(
            current_version="1.1.0",
            latest_version="1.2.0",
            tag_name="v1.2.0",
            release_name="v1.2.0",
            release_notes="Notes",
            html_url="https://example.test/release",
            asset_name="PoE2PriceCompanion-Setup-1.2.0.exe",
            asset_url="https://example.test/setup.exe",
            asset_size=len(binary_data),
            checksum_url="https://example.test/setup.exe.sha256",
            install_mode="installer",
        )

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            phases: list[str] = []

            def fake_urlopen(req, timeout=30.0):
                if req.full_url.endswith(".sha256"):
                    return _FakeHTTPResponse(f"{good_sha}  {info.asset_name}\n".encode("ascii"))
                return _FakeHTTPResponse(binary_data)

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                out_path = download_and_verify_update(
                    info,
                    dest_dir=dest,
                    progress_cb=lambda _d, _t, phase: phases.append(phase),
                )
            self.assertTrue(out_path.exists())
            self.assertEqual(out_path.read_bytes(), binary_data)
            self.assertIn("downloading", phases)
            self.assertIn("verifying", phases)

            # Checksum mismatch must raise UpdateError and remove partial download
            def fake_bad_urlopen(req, timeout=30.0):
                if req.full_url.endswith(".sha256"):
                    return _FakeHTTPResponse(f"{bad_sha}  {info.asset_name}\n".encode("ascii"))
                return _FakeHTTPResponse(binary_data)

            with mock.patch("urllib.request.urlopen", side_effect=fake_bad_urlopen):
                with self.assertRaises(UpdateError):
                    download_and_verify_update(info, dest_dir=dest / "bad")
            self.assertFalse((dest / "bad" / f"{info.asset_name}.part").exists())

            # Cancellation must abort cleanly
            cancel = threading.Event()
            cancel.set()
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                with self.assertRaises(UpdateError):
                    download_and_verify_update(info, dest_dir=dest / "cancel", cancel_event=cancel)

    def test_installer_command_and_portable_swap_script(self) -> None:
        cmd = build_installer_command(Path("C:/Temp/PoE2PriceCompanion-Setup-1.2.0.exe"))
        self.assertIn("/VERYSILENT", cmd)
        self.assertIn("/CLOSEAPPLICATIONS", cmd)
        self.assertIn("/LAUNCHAFTER", cmd)

        script = build_portable_swap_script(
            Path("C:/Temp/new.exe"), Path("C:/Apps/PoE2PriceCompanion.exe"), pid=4321
        )
        self.assertIn("PID eq 4321", script)
        self.assertIn('move /Y "%NEW_EXE%" "%CUR_EXE%"', script)
        self.assertIn('start "" "%CUR_EXE%"', script)

    def test_config_persists_update_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = AppConfig(
                auto_check_updates=False,
                update_check_interval_hours=6,
                skipped_update_version="1.2.0",
            )
            cfg.save(cfg_path)
            loaded = AppConfig.load(cfg_path)
            self.assertFalse(loaded.auto_check_updates)
            self.assertEqual(loaded.update_check_interval_hours, 6)
            self.assertEqual(loaded.skipped_update_version, "1.2.0")

    def test_release_notes_extraction_and_fallback(self) -> None:
        from scripts.generate_version_info import build_release_notes, extract_changelog_notes

        sample_changelog = (
            "# Changelog\n\n"
            "## [1.6.0] - 2026-12-20\n"
            "### Added\n"
            "- **Cool Feature**: Does something useful.\n\n"
            "## [1.5.0] - 2026-12-19\n"
            "### Fixed\n"
            "- Fixed a thing.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            cl_path = Path(tmp) / "CHANGELOG.md"
            cl_path.write_text(sample_changelog, encoding="utf-8")

            extracted = extract_changelog_notes("v1.6.0", cl_path)
            self.assertIn("### Added", extracted)
            self.assertIn("Cool Feature", extracted)
            self.assertNotIn("1.5.0", extracted)

            self.assertEqual(extract_changelog_notes("1.9.9", cl_path), "")

            with mock.patch("scripts.generate_version_info._git_previous_tag", return_value="v1.5.0"):
                notes = build_release_notes("1.6.0", cl_path)
            self.assertIn("Cool Feature", notes)
            self.assertIn("compare/v1.5.0...v1.6.0", notes)

            with (
                mock.patch("scripts.generate_version_info._git_previous_tag", return_value="v1.5.0"),
                mock.patch("subprocess.check_output", return_value="- Fix quick crash\n- Tweak UI\n"),
            ):
                fallback = build_release_notes("1.5.1", cl_path)
            self.assertIn("### What's Changed", fallback)
            self.assertIn("- Fix quick crash", fallback)
            self.assertIn("compare/v1.5.0...v1.5.1", fallback)

    def test_windows_startup_registration_and_legacy_cleanup(self) -> None:
        from poe2_companion import startup_win

        # Frozen executable command
        cmd_frozen = startup_win.build_startup_command(
            minimized=False,
            executable=r"C:\Apps\PoE2PriceCompanion.exe",
            frozen=True,
        )
        self.assertEqual(cmd_frozen, r'"C:\Apps\PoE2PriceCompanion.exe"')

        cmd_min = startup_win.build_startup_command(
            minimized=True,
            executable=r"C:\Apps\PoE2PriceCompanion.exe",
            frozen=True,
        )
        self.assertEqual(cmd_min, r'"C:\Apps\PoE2PriceCompanion.exe" --minimized')

        # Source launch command
        cmd_src = startup_win.build_startup_command(
            minimized=True,
            executable=r"C:\Python\python.exe",
            frozen=False,
            script_path=Path(r"C:\Repo\run.py"),
        )
        self.assertIn("run.py", cmd_src)
        self.assertTrue(cmd_src.endswith(" --minimized"))

        # Mock winreg + legacy .lnk shortcut cleanup
        store: dict[str, str] = {}

        class _FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

        class _FakeWinreg:
            HKEY_CURRENT_USER = 1
            KEY_READ = 2
            KEY_SET_VALUE = 4
            REG_SZ = 1

            @staticmethod
            def OpenKey(_root, _subkey, _res, _access):
                return _FakeKey()

            @staticmethod
            def CreateKeyEx(_root, _subkey, _res, _access):
                return _FakeKey()

            @staticmethod
            def QueryValueEx(_key, name):
                if name not in store:
                    raise FileNotFoundError(name)
                return store[name], 1

            @staticmethod
            def SetValueEx(_key, name, _res, _rtype, value):
                store[name] = value

            @staticmethod
            def DeleteValue(_key, name):
                if name not in store:
                    raise FileNotFoundError(name)
                del store[name]

        with tempfile.TemporaryDirectory() as tmp:
            legacy_lnk = Path(tmp) / "PoE 2 Price Companion.lnk"
            legacy_lnk.write_bytes(b"LNK")

            with mock.patch.object(startup_win, "winreg", _FakeWinreg):
                # Legacy shortcut alone should report startup enabled
                self.assertTrue(startup_win.is_windows_startup_enabled(legacy_shortcut=legacy_lnk))
                self.assertFalse(startup_win.is_windows_startup_minimized())

                # Enabling writes HKCU Run with --minimized and deletes legacy shortcut
                ok = startup_win.set_windows_startup(
                    True, minimized=True, legacy_shortcut=legacy_lnk
                )
                self.assertTrue(ok)
                self.assertFalse(legacy_lnk.exists())
                self.assertTrue(startup_win.is_windows_startup_enabled(legacy_shortcut=legacy_lnk))
                self.assertTrue(startup_win.is_windows_startup_minimized())

                # Disabling removes HKCU Run value cleanly
                ok = startup_win.set_windows_startup(False, legacy_shortcut=legacy_lnk)
                self.assertTrue(ok)
                self.assertFalse(startup_win.is_windows_startup_enabled(legacy_shortcut=legacy_lnk))

                # Persists in AppConfig
                cfg_path = Path(tmp) / "config.json"
                cfg = AppConfig(start_with_windows=True, start_minimized_to_tray=True)
                cfg.save(cfg_path)
                loaded = AppConfig.load(cfg_path)
                self.assertTrue(loaded.start_with_windows)
                self.assertTrue(loaded.start_minimized_to_tray)


if __name__ == "__main__":
    unittest.main()
