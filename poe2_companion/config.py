"""Persistent configuration and currency exchange rate settings."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List


def _resolve_app_and_data_dirs() -> tuple[Path, Path, Path]:
    """Resolve app, resource, and writable data directories (works both from source and PyInstaller .exe)."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        resource_dir = Path(getattr(sys, "_MEIPASS", exe_dir))
        candidate_data = exe_dir / "data"
        try:
            candidate_data.mkdir(parents=True, exist_ok=True)
            probe = candidate_data / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return exe_dir, resource_dir, candidate_data
        except OSError:
            local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PoE2PriceCompanion"
            local_app.mkdir(parents=True, exist_ok=True)
            return exe_dir, resource_dir, local_app

    app_dir = Path(__file__).resolve().parent.parent
    return app_dir, app_dir, app_dir / "data"


APP_DIR, RESOURCE_DIR, DATA_DIR = _resolve_app_and_data_dirs()
CONFIG_PATH = DATA_DIR / "config.json"
CACHE_DIR = DATA_DIR / "cache"
QUEUE_STATE_PATH = DATA_DIR / "queue_state.json"
LISTINGS_SNAPSHOT_PATH = DATA_DIR / "my_listings_snapshot.json"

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
    mod_min_ratio: float = 0.80  # search for >= 80% of item's rolled mod values
    max_mods_in_query: int = 5
    skip_outliers: int = 1
    always_on_top: bool = True
    compact_mode: bool = False
    compact_opacity: float = 0.94
    full_width: int = 1140
    full_height: int = 670
    watch_clipboard: bool = True
    auto_copy_price: bool = False
    copy_format: str = "number"  # number | note
    auto_sync_rates: bool = True
    rates_updated_at: str = ""
    high_value_ex: float = 15.0
    big_hit_ex: float = 90.0
    play_high_value_sound: bool = True
    account_name: str = ""
    stale_hours: int = 24
    poesessid: str = ""
    user_agent: str = "OAuth poe2-price-companion/1.0 (local-desktop-tool)"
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
