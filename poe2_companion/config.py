"""Persistent configuration and currency exchange rate settings."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List

from . import __version__


def is_installed_app(exe_dir: Path | None = None, frozen: bool | None = None) -> bool:
    """Return True when running from an Inno Setup installed Windows app directory."""
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not is_frozen:
        return False
    base = exe_dir if exe_dir is not None else Path(sys.executable).resolve().parent
    return (base / ".installed").exists() or (base / "unins000.exe").exists()


def _resolve_app_and_data_dirs() -> tuple[Path, Path, Path]:
    """Resolve app, resource, and writable data directories (source, portable .exe, and installed app)."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        resource_dir = Path(getattr(sys, "_MEIPASS", exe_dir))
        local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PoE2PriceCompanion"

        # Installed Windows apps always store user data in %LOCALAPPDATA% so upgrades
        # preserve settings/cache and keep the program directory clean.
        if is_installed_app(exe_dir=exe_dir, frozen=True):
            local_app.mkdir(parents=True, exist_ok=True)
            return exe_dir, resource_dir, local_app

        # Portable .exe prefers a sibling data\ folder, falling back to %LOCALAPPDATA% if read-only.
        candidate_data = exe_dir / "data"
        try:
            candidate_data.mkdir(parents=True, exist_ok=True)
            probe = candidate_data / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return exe_dir, resource_dir, candidate_data
        except OSError:
            local_app.mkdir(parents=True, exist_ok=True)
            return exe_dir, resource_dir, local_app

    app_dir = Path(__file__).resolve().parent.parent
    return app_dir, app_dir, app_dir / "data"


IS_INSTALLED = is_installed_app()
APP_DIR, RESOURCE_DIR, DATA_DIR = _resolve_app_and_data_dirs()
CONFIG_PATH = DATA_DIR / "config.json"
CACHE_DIR = DATA_DIR / "cache"
QUEUE_STATE_PATH = DATA_DIR / "queue_state.json"
LISTINGS_SNAPSHOT_PATH = DATA_DIR / "my_listings_snapshot.json"
RATE_HISTORY_PATH = DATA_DIR / "rate_history.json"

DEFAULT_CURRENCY_RATES_IN_EXALTED: Dict[str, float] = {
    "exalted": 1.0,
    "exalt": 1.0,
    "divine": 120.0,
    "chaos": 2.0,
    "annul": 15.0,
    "chance": 3.0,
    "alch": 0.25,
    "alc": 0.25,
    "alchemy": 0.25,
    "regal": 0.25,
    "vaal": 0.5,
    "mirror": 150000.0,
    "gcp": 3.0,
    "gemcutters": 3.0,
    "artificer": 0.5,
    "aug": 0.05,
    "augment": 0.05,
    "trans": 0.05,
    "transmute": 0.05,
    "wisdom": 0.01,
    "scroll": 0.01,
    "greater-exalted": 5.0,
    "perfect-exalted": 25.0,
}


@dataclass
class AppConfig:
    league: str = ""  # Auto-selects the active PoE 2 challenge league on first launch
    trade_status: str = "available"  # available | securable | online | any
    unique_currency_instant_only: bool = True  # Per-category rule: Instant Buyout for Uniques & Currency
    custom_priority_mods: List[str] = field(default_factory=list)
    pricing_strategy: str = "undercut_median"  # undercut_median | median | lowest_reliable
    undercut_percent: float = 10.0
    whole_number_prices: bool = True  # Convert fractional divines (e.g. 1.8 div) to whole exalts/chaos for in-game listing
    mod_min_ratio: float = 0.80  # search for >= 80% of item's rolled mod values
    max_mods_in_query: int = 5
    skip_outliers: int = 1
    always_on_top: bool = True
    compact_mode: bool = False
    compact_opacity: float = 0.94
    full_width: int = 1140
    full_height: int = 670
    watch_clipboard: bool = True
    auto_copy_item_name: bool = True  # Copy item name on queue select / Next for Ctrl+F stash search
    auto_copy_price: bool = False
    copy_format: str = "number"  # number | note
    auto_sync_rates: bool = True
    rates_updated_at: str = ""
    dump_threshold_ex: float = 3.0
    high_value_ex: float = 15.0
    big_hit_ex: float = 90.0
    play_high_value_sound: bool = True
    account_name: str = ""
    stale_hours: int = 24
    auto_refresh_listings: bool = False
    listings_refresh_minutes: int = 15
    poesessid: str = ""
    enable_global_hotkeys: bool = True
    hotkey_toggle_hud: str = "Alt+Q"
    hotkey_done_next: str = "Alt+D"
    hotkey_copy_price: str = "Alt+E"
    start_with_windows: bool = False
    start_minimized_to_tray: bool = False
    minimize_to_tray: bool = False
    auto_check_updates: bool = True
    update_check_interval_hours: int = 4
    skipped_update_version: str = ""
    user_agent: str = f"OAuth poe2-price-companion/{__version__} (local-desktop-tool)"
    currency_rates: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_CURRENCY_RATES_IN_EXALTED)
    )

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "AppConfig":
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            cfg = cls()
            cfg.save(path)
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()

        defaults = asdict(cls())
        merged = {**defaults, **{k: v for k, v in raw.items() if k in defaults}}
        if isinstance(raw.get("currency_rates"), dict):
            rates = dict(DEFAULT_CURRENCY_RATES_IN_EXALTED)
            for k, v in raw["currency_rates"].items():
                try:
                    rates[str(k).lower()] = float(v)
                except (TypeError, ValueError):
                    pass
            merged["currency_rates"] = rates
        if not isinstance(merged.get("custom_priority_mods"), list):
            merged["custom_priority_mods"] = []
        return cls(**merged)

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
