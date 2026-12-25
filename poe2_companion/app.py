"""Native Windows desktop companion app + compact always-on-top HUD for PoE 2."""

from __future__ import annotations

import csv
import ctypes
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Tuple

from . import APP_ID, APP_MUTEX_NAME, APP_NAME, DONATE_URL, USER_GUIDE_URL, __version__
from .clipboard_win import (
    acquire_single_instance_mutex,
    apply_windows_dark_chrome,
    disable_maximize_button,
    focus_existing_window,
    get_monitor_work_area,
    get_sequence_number,
    get_toplevel_hwnd,
    move_window_upper_right,
    position_popup_topmost,
    read_clipboard_text,
    release_single_instance_mutex,
    set_app_user_model_id,
    set_window_topmost,
    write_clipboard_text,
)
from .config import RESOURCE_DIR, AppConfig
from .hotkeys_win import GlobalHotkeyManager
from .item_compare import (
    MOD_GROUP_ORDER,
    ItemCardData,
    ModDiffLine,
    build_card_from_parsed_item,
    build_card_from_trade_listing,
    compare_item_cards,
)
from .parser import ParsedItem, is_poe2_item_text, parse_item_text
from .pricing import (
    PriceEstimate,
    compute_reprice_delta,
    estimate_price,
    format_compact_ex,
    format_currency_equivalents,
    format_listed_price,
    get_value_tier,
    nudge_estimate,
)
from .rate_history import (
    PAIR_OPTIONS,
    RatePoint,
    backfill_league_history_from_poe_ninja,
    compute_rate_stats,
    load_league_history,
    record_rate_snapshot,
)
from .startup_win import (
    is_windows_startup_enabled,
    is_windows_startup_minimized,
    set_windows_startup,
)
from .tray_win import SystemTrayIcon
from .storage import (
    diff_and_save_listings_snapshot,
    load_listings_snapshot,
    load_queue_state,
    save_queue_state,
)
from .trade_api import (
    MyListing,
    PoE2TradeClient,
    TradeAPIError,
    TradeListing,
    TradeSearchResult,
    extract_poesessid,
    parsed_item_from_my_listing,
)
from .updater import (
    UpdateError,
    UpdateInfo,
    apply_update,
    check_for_update,
    download_and_verify_update,
    get_install_mode,
)

if sys.platform == "win32":
    import winsound
else:  # pragma: no cover
    winsound = None

# Modern PoE 2 obsidian & gold palette
COLORS = {
    "bg": "#0b0e14",
    "panel": "#111622",
    "panel_alt": "#151b29",
    "card": "#192030",
    "card_hover": "#232c42",
    "border": "#242d40",
    "border_bright": "#34415c",
    "text": "#edf1f7",
    "muted": "#8793ac",
    "gold": "#e2ba6c",
    "gold_hover": "#f0cc84",
    "gold_bright": "#f7dc9c",
    "accent": "#60a5fa",
    "green": "#34d399",
    "green_bg": "#123426",
    "green_hover": "#194734",
    "amber": "#fbbf24",
    "red": "#f87171",
}

RARITY_COLORS = {
    "unique": "#e07b39",
    "rare": "#f7e87a",
    "magic": "#8ca0ff",
    "currency": "#dcc9a1",
    "gem": "#2dd4bf",
    "divination card": "#7dd3fc",
    "normal": "#edf1f7",
}


def attach_hover(btn: tk.Button, normal_bg: str, hover_bg: str) -> tk.Button:
    """Attach subtle hover color transition to a flat tkinter Button."""
    btn._normal_bg = normal_bg  # type: ignore[attr-defined]
    btn._hover_bg = hover_bg  # type: ignore[attr-defined]
    btn.bind("<Enter>", lambda _e: btn.configure(bg=btn._hover_bg))  # type: ignore[attr-defined]
    btn.bind("<Leave>", lambda _e: btn.configure(bg=btn._normal_bg))  # type: ignore[attr-defined]
    return btn


def make_button(
    parent: tk.Widget,
    text: str,
    command,
    *,
    variant: str = "secondary",  # primary | secondary | success | ghost | accent_text
    size: str = "md",  # sm | md
    takefocus: int = 0,
) -> tk.Button:
    """Create a sleek modern flat button with hairline border and hover state."""
    palettes = {
        "primary": (COLORS["gold"], COLORS["gold_hover"], "#0d1016", COLORS["gold"], True),
        "secondary": (COLORS["card"], COLORS["card_hover"], COLORS["text"], COLORS["border_bright"], False),
        "accent_text": (COLORS["card"], COLORS["card_hover"], COLORS["gold"], COLORS["border_bright"], False),
        "success": (COLORS["green_bg"], COLORS["green_hover"], COLORS["green"], "#24664a", True),
        "ghost": (COLORS["panel"], COLORS["card"], COLORS["text"], COLORS["border"], False),
    }
    bg, hover_bg, fg, border, bold = palettes.get(variant, palettes["secondary"])
    font_size = 8 if size == "sm" else 9
    padx = 9 if size == "sm" else 12
    pady = 4 if size == "sm" else 5
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        font=("Segoe UI Semibold" if bold else "Segoe UI", font_size),
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=border,
        highlightcolor=border,
        padx=padx,
        pady=pady,
        takefocus=takefocus,
        cursor="hand2",
    )
    return attach_hover(btn, bg, hover_bg)

STATUS_OPTIONS: List[Tuple[str, str]] = [
    ("Instant + Online", "available"),
    ("Instant Buyout Only", "securable"),
    ("Online In-Person", "online"),
    ("Any Listing", "any"),
]

STRATEGY_OPTIONS: List[Tuple[str, str]] = [
    ("Undercut Median", "undercut_median"),
    ("Market Median", "median"),
    ("Lowest Reliable", "lowest_reliable"),
]

SAMPLE_ITEMS: List[str] = [
    """Item Class: Belts
Rarity: Unique
Ingenuity
Utility Belt
--------
Requirements:
Level: 56
--------
Item Level: 81
--------
20% of Flask Recovery applied Instantly (implicit)
--------
58% increased bonuses gained from Equipped Rings
--------
The simplest ideas are often the most profound.""",
    """Item Class: Boots
Rarity: Rare
Brimstone Stride
Sekhema Sandals
--------
Energy Shield: 84 (augmented)
--------
Requirements:
Level: 65
Int: 109
--------
Item Level: 79
--------
+68 to maximum Life
30% increased Movement Speed
+34% to Fire Resistance
+28% to Cold Resistance
+42 to maximum Energy Shield""",
    """Item Class: Stackable Currency
Rarity: Currency
Divine Orb
--------
Stack Size: 3/20
--------
Randomises the numeric values of the random modifiers on an item""",
]


@dataclass
class QueueEntry:
    entry_id: int
    item: ParsedItem
    status: str = "Queued"  # Queued | Searching | Priced | No Comps | Error
    search_result: Optional[TradeSearchResult] = None
    estimate: Optional[PriceEstimate] = None
    error_message: str = ""
    done: bool = False
    added_at: str = field(default_factory=lambda: datetime.now().strftime("%H:%M:%S"))
    listed_amount: float = 0.0
    listed_currency: str = ""
    listed_stash: str = ""


def _age_hours(indexed_iso: str) -> Optional[float]:
    if not indexed_iso:
        return None
    try:
        dt = datetime.fromisoformat(indexed_iso.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - dt
        return max(0.0, delta.total_seconds() / 3600.0)
    except ValueError:
        return None


def _relative_age(indexed_iso: str) -> str:
    if not indexed_iso:
        return "—"
    try:
        dt = datetime.fromisoformat(indexed_iso.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - dt
        secs = max(0, int(delta.total_seconds()))
        if secs < 60:
            return f"{secs}s ago"
        if secs < 3600:
            return f"{secs // 60}m ago"
        if secs < 86400:
            return f"{secs // 3600}h ago"
        return f"{secs // 86400}d ago"
    except ValueError:
        return indexed_iso[:10]


class SettingsDialog(tk.Toplevel):
    """Compact two-column modal dialog for pricing rules, alerts, rates, and session."""

    def __init__(self, parent: "PoE2CompanionApp", config: AppConfig) -> None:
        super().__init__(parent.root)
        self.parent_app = parent
        self.config = config
        self.title("PoE 2 Companion — Settings")
        self.configure(bg=COLORS["bg"])
        self.resizable(False, False)
        self.transient(parent.root)
        self.attributes("-topmost", True)
        self.update_idletasks()
        if sys.platform == "win32":
            apply_windows_dark_chrome(
                self.winfo_id(), caption_hex=COLORS["bg"], border_hex=COLORS["border_bright"]
            )
        self.grab_set()

        outer = tk.Frame(self, bg=COLORS["bg"], padx=18, pady=14)
        outer.pack(fill="both", expand=True)

        cols = tk.Frame(outer, bg=COLORS["bg"])
        cols.pack(fill="both", expand=True)

        left_col = tk.Frame(cols, bg=COLORS["bg"])
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 14))
        tk.Frame(cols, bg=COLORS["border"], width=1).pack(side="left", fill="y", pady=4)
        right_col = tk.Frame(cols, bg=COLORS["bg"])
        right_col.pack(side="left", fill="both", expand=True, padx=(14, 0))

        def make_builder(frame: tk.Frame):
            state = {"row": 0}
            frame.columnconfigure(1, weight=1)

            def section(title: str) -> None:
                r = state["row"]
                tk.Label(
                    frame,
                    text=title,
                    bg=COLORS["bg"],
                    fg=COLORS["gold"],
                    font=("Segoe UI Semibold", 9),
                ).grid(row=r, column=0, columnspan=2, sticky="w", pady=(10 if r else 0, 4))
                state["row"] += 1

            def field(label: str, widget: tk.Widget) -> None:
                r = state["row"]
                tk.Label(
                    frame,
                    text=label,
                    bg=COLORS["bg"],
                    fg=COLORS["text"],
                    font=("Segoe UI", 9),
                ).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
                widget.grid(row=r, column=1, sticky="ew", pady=3)
                state["row"] += 1

            def check(text: str, var: tk.BooleanVar) -> None:
                r = state["row"]
                tk.Checkbutton(
                    frame,
                    text=text,
                    variable=var,
                    bg=COLORS["bg"],
                    fg=COLORS["text"],
                    selectcolor=COLORS["card"],
                    activebackground=COLORS["bg"],
                    activeforeground=COLORS["gold"],
                    font=("Segoe UI", 8),
                    anchor="w",
                ).grid(row=r, column=0, columnspan=2, sticky="w", pady=2)
                state["row"] += 1

            def note(text: str) -> None:
                r = state["row"]
                tk.Label(
                    frame,
                    text=text,
                    bg=COLORS["bg"],
                    fg=COLORS["muted"],
                    font=("Segoe UI", 8),
                    justify="left",
                ).grid(row=r, column=0, columnspan=2, sticky="w", pady=(4, 0))
                state["row"] += 1

            return section, field, check, note

        l_sec, l_fld, l_chk, _l_note = make_builder(left_col)
        r_sec, r_fld, r_chk, r_note = make_builder(right_col)

        # LEFT COLUMN: Pricing, Per-Category Search Rules & Rates
        l_sec("PRICING & SEARCH RULES")
        self.strategy_var = tk.StringVar(
            value=next(
                (lbl for lbl, code in STRATEGY_OPTIONS if code == config.pricing_strategy),
                STRATEGY_OPTIONS[0][0],
            )
        )
        l_fld(
            "Strategy:",
            ttk.Combobox(
                left_col,
                textvariable=self.strategy_var,
                values=[lbl for lbl, _ in STRATEGY_OPTIONS],
                state="readonly",
                width=22,
            ),
        )
        self.undercut_var = tk.StringVar(value=str(config.undercut_percent))
        l_fld("Undercut %:", self._entry(left_col, self.undercut_var))

        self.skip_outliers_var = tk.StringVar(value=str(config.skip_outliers))
        l_fld("Skip lowest outliers:", self._entry(left_col, self.skip_outliers_var))

        self.mod_ratio_var = tk.StringVar(value=str(int(round(config.mod_min_ratio * 100))))
        l_fld("Rare mod min roll %:", self._entry(left_col, self.mod_ratio_var))

        self.max_mods_var = tk.StringVar(value=str(config.max_mods_in_query))
        l_fld("Max mods in rare search:", self._entry(left_col, self.max_mods_var))

        self.instant_uniques_var = tk.BooleanVar(value=config.unique_currency_instant_only)
        l_chk("Instant Buyout Only for Uniques & Currency", self.instant_uniques_var)

        self.whole_numbers_var = tk.BooleanVar(value=config.whole_number_prices)
        l_chk("Whole-number listing prices (auto-convert down currency ladder)", self.whole_numbers_var)

        self.priority_mods_var = tk.StringVar(value=", ".join(config.custom_priority_mods))
        l_fld("Priority mods (comma):", self._entry(left_col, self.priority_mods_var))

        l_sec("CURRENCY RATES (IN EXALTED)")
        self.auto_rates_var = tk.BooleanVar(value=config.auto_sync_rates)
        l_chk("Auto-sync live Divine & Chaos rates on startup", self.auto_rates_var)

        self.div_rate_var = tk.StringVar(value=str(config.currency_rates.get("divine", 120.0)))
        l_fld("1 Divine Orb =", self._entry(left_col, self.div_rate_var))

        self.chaos_rate_var = tk.StringVar(value=str(config.currency_rates.get("chaos", 2.0)))
        l_fld("1 Chaos Orb =", self._entry(left_col, self.chaos_rate_var))

        self.annul_rate_var = tk.StringVar(value=str(config.currency_rates.get("annul", 15.0)))
        l_fld("1 Orb of Annulment =", self._entry(left_col, self.annul_rate_var))

        l_sec("GLOBAL HOTKEYS (IN-GAME OVERLAY)")
        self.hotkeys_enabled_var = tk.BooleanVar(value=config.enable_global_hotkeys)
        l_chk("Enable global hotkeys (controls companion only)", self.hotkeys_enabled_var)

        self.hk_hud_var = tk.StringVar(value=config.hotkey_toggle_hud)
        l_fld("Toggle HUD / Show:", self._entry(left_col, self.hk_hud_var))

        self.hk_done_var = tk.StringVar(value=config.hotkey_done_next)
        l_fld("Done ✓ & Copy Next:", self._entry(left_col, self.hk_done_var))

        self.hk_copy_var = tk.StringVar(value=config.hotkey_copy_price)
        l_fld("Copy Suggested Price:", self._entry(left_col, self.hk_copy_var))

        l_sec("WINDOWS STARTUP & SYSTEM TRAY")
        startup_active = (
            is_windows_startup_enabled() if sys.platform == "win32" else config.start_with_windows
        )
        startup_min = (
            (is_windows_startup_minimized() if startup_active else config.start_minimized_to_tray)
            if sys.platform == "win32"
            else config.start_minimized_to_tray
        )
        self.start_with_windows_var = tk.BooleanVar(value=startup_active)
        l_chk("Launch automatically when Windows starts", self.start_with_windows_var)

        self.start_minimized_var = tk.BooleanVar(value=startup_min)
        l_chk("Start minimized to system tray on Windows startup", self.start_minimized_var)

        self.minimize_tray_var = tk.BooleanVar(value=config.minimize_to_tray)
        l_chk("Close button minimizes to Windows system tray", self.minimize_tray_var)

        # RIGHT COLUMN: Value Tiers, Clipboard & My Listings Session
        r_sec("VALUE TIERS & AUDIO CHIME")
        self.dump_ex_var = tk.StringVar(value=str(config.dump_threshold_ex))
        r_fld("DUMP threshold (ex):", self._entry(right_col, self.dump_ex_var))

        self.good_ex_var = tk.StringVar(value=str(config.high_value_ex))
        r_fld("GOOD threshold (ex):", self._entry(right_col, self.good_ex_var))

        self.bighit_ex_var = tk.StringVar(value=str(config.big_hit_ex))
        r_fld("BIG HIT threshold (ex):", self._entry(right_col, self.bighit_ex_var))

        self.sound_var = tk.BooleanVar(value=config.play_high_value_sound)
        r_chk("Play soft chime on GOOD / BIG HIT / Sold items", self.sound_var)

        r_sec("CLIPBOARD & OVERLAY")
        self.auto_copy_name_var = tk.BooleanVar(value=config.auto_copy_item_name)
        r_chk("Auto-copy item name on select / Next (for Ctrl+F search)", self.auto_copy_name_var)

        self.auto_copy_var = tk.BooleanVar(value=config.auto_copy_price)
        r_chk("Auto-copy suggested price when lookup finishes", self.auto_copy_var)

        self.copy_fmt_var = tk.StringVar(value=config.copy_format)
        r_fld(
            "Auto-copy format:",
            ttk.Combobox(
                right_col,
                textvariable=self.copy_fmt_var,
                values=["number", "note"],
                state="readonly",
                width=22,
            ),
        )

        r_sec("MY LISTINGS & TRADE SESSION")
        self.account_var = tk.StringVar(value=config.account_name)
        r_fld("PoE Account (Name#1234):", self._entry(right_col, self.account_var))

        self.stale_hours_var = tk.StringVar(value=str(config.stale_hours))
        r_fld("Stale listing alert (hrs):", self._entry(right_col, self.stale_hours_var))

        self.auto_refresh_listings_var = tk.BooleanVar(value=config.auto_refresh_listings)
        r_chk("Auto-refresh My Listings for live Sold! alerts", self.auto_refresh_listings_var)

        self.listings_refresh_min_var = tk.StringVar(value=str(config.listings_refresh_minutes))
        r_fld("Listings check every (min):", self._entry(right_col, self.listings_refresh_min_var))

        self.poesessid_var = tk.StringVar(value=config.poesessid)
        sess_row = tk.Frame(right_col, bg=COLORS["bg"])
        self._poesessid_entry = self._entry(sess_row, self.poesessid_var, show="*")
        self._poesessid_entry.configure(width=14)
        self._poesessid_entry.pack(side="left", fill="x", expand=True)
        self._sess_hidden = True
        self._sess_eye_btn = make_button(
            sess_row,
            "Show",
            self._toggle_poesessid_visibility,
            variant="ghost",
            size="sm",
        )
        self._sess_eye_btn.pack(side="left", padx=(4, 0))
        make_button(
            sess_row,
            "Get...",
            self._open_poesessid_helper,
            variant="accent_text",
            size="sm",
        ).pack(side="left", padx=(4, 0))
        r_fld("POESESSID Cookie:", sess_row)

        r_note(
            "Click 'Get...' for guided 1-copy setup (auto-captures & verifies\nyour session and account name)."
        )

        r_sec("APPLICATION UPDATES")
        self.auto_updates_var = tk.BooleanVar(value=config.auto_check_updates)
        r_chk("Auto-check updates (startup + background)", self.auto_updates_var)

        self.update_interval_var = tk.StringVar(value=str(config.update_check_interval_hours))
        r_fld("Check interval (hrs):", self._entry(right_col, self.update_interval_var))

        # Footer Buttons
        tk.Frame(outer, bg=COLORS["border"], height=1).pack(fill="x", pady=(12, 10))
        btn_frame = tk.Frame(outer, bg=COLORS["bg"])
        btn_frame.pack(fill="x")

        mode_label = {"installer": "Installed", "portable": "Portable", "source": "Source"}.get(
            get_install_mode(), "Source"
        )
        tk.Label(
            btn_frame,
            text=f"v{__version__} ({mode_label})",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 8))

        make_button(
            btn_frame,
            "Check for Updates",
            self._check_updates_now,
            variant="accent_text",
            size="sm",
        ).pack(side="left", padx=(0, 6))

        make_button(
            btn_frame,
            "User Guide ↗",
            lambda: webbrowser.open(USER_GUIDE_URL),
            variant="ghost",
            size="sm",
        ).pack(side="left")

        make_button(btn_frame, "Cancel", self.destroy, variant="secondary", size="md").pack(
            side="right", padx=(8, 0)
        )
        make_button(btn_frame, "Save Settings", self._save, variant="primary", size="md").pack(side="right")

    def _toggle_poesessid_visibility(self) -> None:
        self._sess_hidden = not self._sess_hidden
        self._poesessid_entry.configure(show="*" if self._sess_hidden else "")
        self._sess_eye_btn.configure(text="Show" if self._sess_hidden else "Hide")

    def _open_poesessid_helper(self) -> None:
        def _on_apply(sess_id: str, account_name: str) -> None:
            self.poesessid_var.set(sess_id)
            if account_name:
                self.account_var.set(account_name)

        PoeSessIdHelperDialog(
            self.parent_app,
            master=self,
            initial_value=self.poesessid_var.get().strip(),
            on_apply=_on_apply,
        )

    def _check_updates_now(self) -> None:
        self.destroy()
        self.parent_app.check_for_updates_async(manual=True)

    @staticmethod
    def _entry(parent: tk.Widget, var: tk.StringVar, show: str = "") -> tk.Entry:
        return tk.Entry(
            parent,
            textvariable=var,
            show=show,
            bg=COLORS["card"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border_bright"],
            highlightcolor=COLORS["gold"],
            width=24,
        )

    def _save(self) -> None:
        try:
            undercut = max(0.0, min(50.0, float(self.undercut_var.get().strip())))
            skip = max(0, min(5, int(self.skip_outliers_var.get().strip())))
            mod_ratio = max(0.30, min(1.0, float(self.mod_ratio_var.get().strip()) / 100.0))
            max_mods = max(1, min(8, int(self.max_mods_var.get().strip())))
            div_rate = max(1.0, float(self.div_rate_var.get().strip()))
            chaos_rate = max(0.05, float(self.chaos_rate_var.get().strip()))
            annul_rate = max(0.1, float(self.annul_rate_var.get().strip()))
            dump_ex = max(0.0, float(self.dump_ex_var.get().strip()))
            good_ex = max(dump_ex + 1.0, float(self.good_ex_var.get().strip()))
            bighit_ex = max(good_ex, float(self.bighit_ex_var.get().strip()))
            stale_hrs = max(1, min(720, int(self.stale_hours_var.get().strip())))
            listings_min = max(5, min(240, int(self.listings_refresh_min_var.get().strip())))
            update_hrs = max(1, min(168, int(self.update_interval_var.get().strip())))
        except ValueError:
            messagebox.showerror("Invalid Number", "Please enter valid numeric values.", parent=self)
            return

        strat_code = next(
            (code for lbl, code in STRATEGY_OPTIONS if lbl == self.strategy_var.get()),
            "undercut_median",
        )
        custom_mods = [
            part.strip() for part in self.priority_mods_var.get().split(",") if part.strip()
        ]
        self.config.pricing_strategy = strat_code
        self.config.undercut_percent = undercut
        self.config.skip_outliers = skip
        self.config.mod_min_ratio = mod_ratio
        self.config.max_mods_in_query = max_mods
        self.config.unique_currency_instant_only = self.instant_uniques_var.get()
        self.config.whole_number_prices = self.whole_numbers_var.get()
        self.config.custom_priority_mods = custom_mods
        self.config.auto_sync_rates = self.auto_rates_var.get()
        self.config.currency_rates["divine"] = div_rate
        self.config.currency_rates["chaos"] = chaos_rate
        self.config.currency_rates["annul"] = annul_rate
        self.config.dump_threshold_ex = dump_ex
        self.config.high_value_ex = good_ex
        self.config.big_hit_ex = bighit_ex
        self.config.play_high_value_sound = self.sound_var.get()
        self.config.auto_copy_item_name = self.auto_copy_name_var.get()
        self.config.auto_copy_price = self.auto_copy_var.get()
        self.config.start_with_windows = self.start_with_windows_var.get()
        self.config.start_minimized_to_tray = self.start_minimized_var.get()
        self.config.minimize_to_tray = self.minimize_tray_var.get()
        self.config.copy_format = self.copy_fmt_var.get()
        self.config.account_name = self.account_var.get().strip()
        self.config.stale_hours = stale_hrs
        self.config.auto_refresh_listings = self.auto_refresh_listings_var.get()
        self.config.listings_refresh_minutes = listings_min
        raw_sess = self.poesessid_var.get().strip()
        self.config.poesessid = extract_poesessid(raw_sess) or raw_sess
        self.config.enable_global_hotkeys = self.hotkeys_enabled_var.get()
        self.config.hotkey_toggle_hud = self.hk_hud_var.get().strip()
        self.config.hotkey_done_next = self.hk_done_var.get().strip()
        self.config.hotkey_copy_price = self.hk_copy_var.get().strip()
        self.config.auto_check_updates = self.auto_updates_var.get()
        self.config.update_check_interval_hours = update_hrs
        self.config.save()
        if sys.platform == "win32":
            set_windows_startup(
                self.config.start_with_windows,
                minimized=self.config.start_minimized_to_tray,
            )

        self.parent_app.on_settings_saved()
        self.destroy()


class PoeSessIdHelperDialog(tk.Toplevel):
    """Guided 3-step POESESSID helper with live auto-clipboard capture and verification."""

    CHROME_STEPS = (
        "1. Sign in on pathofexile.com, then press F12 (or Ctrl+Shift+I).",
        "2. Open the Application tab (click >> if hidden) → Cookies → https://www.pathofexile.com.",
        "3. Click the POESESSID row (or double-click its Value) and press Ctrl+C — caught automatically!",
    )
    FIREFOX_STEPS = (
        "1. Sign in on pathofexile.com, then press F12 (or Ctrl+Shift+I).",
        "2. Open the Storage tab → Cookies → https://www.pathofexile.com.",
        "3. Double-click the Value next to POESESSID and press Ctrl+C — caught automatically!",
    )

    def __init__(
        self,
        app: "PoE2CompanionApp",
        *,
        master: Optional[tk.Misc] = None,
        initial_value: str = "",
        on_apply=None,
    ) -> None:
        super().__init__(master or app.root)
        self.app = app
        self._on_apply = on_apply
        self._verified_account: str = ""
        self._verifying: bool = False
        self._poll_after_id: Optional[str] = None
        self._last_clip_seq: int = get_sequence_number()
        self._last_seen_id: str = extract_poesessid(initial_value) or ""
        self._hidden = False

        self.title("Connect Path of Exile Account (POESESSID)")
        self.configure(bg=COLORS["bg"])
        self.resizable(False, False)
        self.transient(master or app.root)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _e: self._on_close())

        outer = tk.Frame(self, bg=COLORS["bg"], padx=18, pady=16)
        outer.pack(fill="both", expand=True)

        tk.Label(
            outer,
            text="Connect Your Path of Exile Account",
            bg=COLORS["bg"],
            fg=COLORS["gold_bright"],
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            outer,
            text=(
                "Your POESESSID unlocks higher poe2trade rate limits and auto-loads My Listings.\n"
                "It stays strictly on your PC and is only sent to official pathofexile.com endpoints."
            ),
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(2, 12))

        # Step 1: Open site
        step1 = tk.Frame(
            outer, bg=COLORS["panel"], padx=12, pady=10, highlightthickness=1, highlightbackground=COLORS["border"]
        )
        step1.pack(fill="x", pady=(0, 8))
        tk.Label(
            step1,
            text="STEP 1 — OPEN PATHOFEXILE.COM IN YOUR BROWSER",
            bg=COLORS["panel"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))
        s1_row = tk.Frame(step1, bg=COLORS["panel"])
        s1_row.pack(fill="x")
        make_button(
            s1_row,
            "Open pathofexile.com/my-account ↗",
            lambda: webbrowser.open("https://www.pathofexile.com/my-account"),
            variant="primary",
            size="sm",
        ).pack(side="left")
        tk.Label(
            s1_row,
            text="  Sign in if needed (Steam / Epic / GGG)",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left")

        # Step 2: Browser-specific copy steps
        step2 = tk.Frame(
            outer, bg=COLORS["panel"], padx=12, pady=10, highlightthickness=1, highlightbackground=COLORS["border"]
        )
        step2.pack(fill="x", pady=(0, 8))

        s2_hdr = tk.Frame(step2, bg=COLORS["panel"])
        s2_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(
            s2_hdr,
            text="STEP 2 — COPY YOUR POESESSID COOKIE",
            bg=COLORS["panel"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
        ).pack(side="left")
        self._btn_ff = make_button(
            s2_hdr, "Firefox", lambda: self._set_browser("firefox"), variant="ghost", size="sm"
        )
        self._btn_ff.pack(side="right")
        self._btn_chr = make_button(
            s2_hdr, "Chrome / Edge / Brave", lambda: self._set_browser("chrome"), variant="accent_text", size="sm"
        )
        self._btn_chr.pack(side="right", padx=(0, 5))

        self._steps_lbl = tk.Label(
            step2,
            text="",
            bg=COLORS["panel"],
            fg=COLORS["text"],
            font=("Segoe UI", 9),
            justify="left",
            anchor="w",
            wraplength=500,
        )
        self._steps_lbl.pack(fill="x")
        self._set_browser("chrome")

        # Step 3: Auto-captured / pasted value + live verification
        step3 = tk.Frame(
            outer, bg=COLORS["panel"], padx=12, pady=10, highlightthickness=1, highlightbackground=COLORS["border"]
        )
        step3.pack(fill="x", pady=(0, 10))
        tk.Label(
            step3,
            text="STEP 3 — AUTO-CAPTURED & VERIFIED",
            bg=COLORS["panel"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        val_row = tk.Frame(step3, bg=COLORS["panel"])
        val_row.pack(fill="x")
        self._sess_var = tk.StringVar(value=self._last_seen_id)
        self._entry = tk.Entry(
            val_row,
            textvariable=self._sess_var,
            bg=COLORS["card"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border_bright"],
            highlightcolor=COLORS["gold"],
            font=("Consolas", 9),
            width=36,
        )
        self._entry.pack(side="left", fill="x", expand=True)

        make_button(val_row, "Paste", self._paste_now, variant="secondary", size="sm").pack(
            side="left", padx=(6, 0)
        )
        self._test_btn = make_button(
            val_row, "Verify", self._verify_current, variant="accent_text", size="sm"
        )
        self._test_btn.pack(side="left", padx=(6, 0))

        self._status_lbl = tk.Label(
            step3,
            text="● Listening for Ctrl+C from your browser... (even a full copied cookie row works!)",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
            justify="left",
            wraplength=500,
        )
        self._status_lbl.pack(fill="x", pady=(6, 0))

        # Footer buttons
        footer = tk.Frame(outer, bg=COLORS["bg"])
        footer.pack(fill="x")
        make_button(footer, "Cancel", self._on_close, variant="secondary", size="md").pack(
            side="right", padx=(8, 0)
        )
        self._save_btn = make_button(
            footer, "Save & Connect", self._save_and_close, variant="primary", size="md"
        )
        self._save_btn.pack(side="right")

        self.update_idletasks()
        if sys.platform == "win32":
            apply_windows_dark_chrome(
                self.winfo_id(), caption_hex=COLORS["bg"], border_hex=COLORS["border_bright"]
            )
        self.grab_set()

        if self._last_seen_id:
            self._verify_current()
        self._poll_clipboard()

    def _set_browser(self, which: str) -> None:
        lines = self.FIREFOX_STEPS if which == "firefox" else self.CHROME_STEPS
        self._steps_lbl.configure(text="\n".join(lines))
        if which == "firefox":
            self._btn_ff.configure(fg=COLORS["gold"])
            self._btn_chr.configure(fg=COLORS["muted"])
        else:
            self._btn_chr.configure(fg=COLORS["gold"])
            self._btn_ff.configure(fg=COLORS["muted"])

    def _poll_clipboard(self) -> None:
        if not self.winfo_exists():
            return
        seq = get_sequence_number()
        if seq != self._last_clip_seq:
            self._last_clip_seq = seq
            text = self.app._read_clipboard_safe()
            if text:
                found = extract_poesessid(text)
                if found and found != self._last_seen_id:
                    self._last_seen_id = found
                    self._sess_var.set(found)
                    self._status_lbl.configure(
                        text="✓ Caught POESESSID from clipboard — verifying with pathofexile.com...",
                        fg=COLORS["amber"],
                    )
                    self._verify_current()
        self._poll_after_id = self.after(300, self._poll_clipboard)

    def _paste_now(self) -> None:
        text = self.app._read_clipboard_safe() or ""
        found = extract_poesessid(text)
        if not found:
            self._status_lbl.configure(
                text="Clipboard does not contain a 32-character POESESSID yet.",
                fg=COLORS["amber"],
            )
            return
        self._last_seen_id = found
        self._sess_var.set(found)
        self._verify_current()

    def _verify_current(self) -> None:
        if self._verifying:
            return
        raw = self._sess_var.get().strip()
        cleaned = extract_poesessid(raw)
        if not cleaned:
            self._status_lbl.configure(
                text="✕ Expected a 32-character hex POESESSID (copy the Value next to POESESSID).",
                fg=COLORS["red"],
            )
            return
        if cleaned != raw:
            self._sess_var.set(cleaned)
        self._last_seen_id = cleaned
        self._verifying = True
        self._test_btn.configure(state="disabled", text="Checking...")
        self._status_lbl.configure(text="↻ Verifying session with pathofexile.com...", fg=COLORS["amber"])

        def _worker() -> None:
            ok, msg = self.app.client.verify_poesessid(cleaned)
            self.after(0, lambda o=ok, m=msg: self._on_verified(o, m))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_verified(self, ok: bool, msg: str) -> None:
        if not self.winfo_exists():
            return
        self._verifying = False
        self._test_btn.configure(state="normal", text="Verify")
        if ok:
            self._verified_account = msg
            self._status_lbl.configure(
                text=f"✓ Connected as {msg}! Click 'Save & Connect' to finish.",
                fg=COLORS["green"],
            )
        else:
            self._verified_account = ""
            self._status_lbl.configure(text=f"✕ {msg}", fg=COLORS["red"])

    def _save_and_close(self) -> None:
        raw = self._sess_var.get().strip()
        cleaned = extract_poesessid(raw)
        if not cleaned:
            self._status_lbl.configure(
                text="✕ Please copy or paste a valid 32-character POESESSID first.",
                fg=COLORS["red"],
            )
            return
        if callable(self._on_apply):
            self._on_apply(cleaned, self._verified_account)
        self._on_close()

    def _on_close(self) -> None:
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
            self._poll_after_id = None
        self.destroy()


class UpdateDialog(tk.Toplevel):
    """Dark-themed modal dialog to review release notes and install an app update."""

    def __init__(self, parent: "PoE2CompanionApp", info: UpdateInfo) -> None:
        super().__init__(parent.root)
        self.parent_app = parent
        self.info = info
        self._downloading = False
        self._cancel_event = threading.Event()

        self.title(f"{APP_NAME} — Update Available")
        self.configure(bg=COLORS["bg"])
        self.resizable(False, False)
        self.transient(parent.root)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.update_idletasks()
        if sys.platform == "win32":
            apply_windows_dark_chrome(
                self.winfo_id(), caption_hex=COLORS["bg"], border_hex=COLORS["border_bright"]
            )
        self.grab_set()

        outer = tk.Frame(self, bg=COLORS["bg"], padx=18, pady=16)
        outer.pack(fill="both", expand=True)

        tk.Label(
            outer,
            text=f"New Version Available: v{info.latest_version}",
            bg=COLORS["bg"],
            fg=COLORS["gold_bright"],
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(fill="x")

        mode_desc = {
            "installer": "Windows Installer upgrade",
            "portable": "Portable .exe update",
            "source": "Running from source (download via GitHub)",
        }.get(info.install_mode, info.install_mode)
        size_mb = f" • {info.asset_size / (1024 * 1024):.1f} MB" if info.asset_size else ""
        tk.Label(
            outer,
            text=f"Installed: v{info.current_version}  →  Latest: v{info.latest_version}  ({mode_desc}{size_mb})",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        notes_wrap = tk.Frame(
            outer, bg=COLORS["panel"], highlightthickness=1, highlightbackground=COLORS["border"]
        )
        notes_wrap.pack(fill="both", expand=True)

        notes_text = tk.Text(
            notes_wrap,
            width=60,
            height=11,
            wrap="word",
            bg=COLORS["panel"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            font=("Segoe UI", 9),
            padx=10,
            pady=8,
        )
        notes_scroll = ttk.Scrollbar(
            notes_wrap,
            orient="vertical",
            command=notes_text.yview,
            style="Dark.Vertical.TScrollbar",
        )
        notes_text.configure(yscrollcommand=notes_scroll.set)
        self._render_markdown_notes(notes_text, info.release_notes or "No release notes provided.")
        notes_text.configure(state="disabled")
        notes_text.pack(side="left", fill="both", expand=True)
        notes_scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)

        self.progress_lbl = tk.Label(
            outer,
            text=(
                f"Ready to download {info.asset_name} (SHA-256 verified)."
                if info.can_auto_install
                else "Open the GitHub Release page to download the latest Windows installer."
            ),
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.progress_lbl.pack(fill="x", pady=(10, 4))

        self.progress_bar = ttk.Progressbar(
            outer,
            orient="horizontal",
            mode="determinate",
            maximum=100,
            style="Dark.Horizontal.TProgressbar",
        )
        self.progress_bar.pack(fill="x", pady=(0, 12))

        btn_frame = tk.Frame(outer, bg=COLORS["bg"])
        btn_frame.pack(fill="x")

        self.github_btn = make_button(
            btn_frame,
            "Release Notes ↗",
            lambda: webbrowser.open(info.html_url),
            variant="accent_text",
            size="sm",
        )
        self.github_btn.pack(side="left")

        self.skip_btn = make_button(
            btn_frame,
            "Skip Version",
            self._skip_version,
            variant="ghost",
            size="sm",
        )
        self.skip_btn.pack(side="left", padx=(6, 0))

        self.later_btn = make_button(
            btn_frame,
            "Later",
            self._on_cancel,
            variant="secondary",
            size="md",
        )
        self.later_btn.pack(side="right", padx=(8, 0))

        if info.can_auto_install:
            self.install_btn = make_button(
                btn_frame,
                "Install & Restart",
                self._start_download,
                variant="primary",
                size="md",
            )
            self.install_btn.pack(side="right")
        else:
            self.install_btn = make_button(
                btn_frame,
                "Download on GitHub ↗",
                lambda: webbrowser.open(info.html_url),
                variant="primary",
                size="md",
            )
            self.install_btn.pack(side="right")

    @staticmethod
    def _render_markdown_notes(widget: tk.Text, markdown_text: str) -> None:
        """Render lightweight Markdown headings, bold, code, and bullets cleanly in UpdateDialog."""
        import re as _re

        widget.tag_configure("heading", foreground=COLORS["gold"], font=("Segoe UI Semibold", 10))
        widget.tag_configure("bold", foreground="#ffffff", font=("Segoe UI Semibold", 9))
        widget.tag_configure("code", foreground=COLORS["accent"], font=("Consolas", 8))
        widget.tag_configure("muted", foreground=COLORS["muted"], font=("Segoe UI", 8))

        token_re = _re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")
        for raw_line in markdown_text.splitlines():
            line = raw_line.rstrip()
            stripped = line.strip()
            if stripped == "---":
                widget.insert("end", "\n")
                continue
            if stripped.startswith("#"):
                heading_txt = stripped.lstrip("#").strip()
                widget.insert("end", heading_txt + "\n", ("heading",))
                continue
            if stripped.startswith(("- ", "* ")):
                line = "  •  " + stripped[2:]
            tag_default = ("muted",) if stripped.lower().startswith("**full changelog") else ()
            pos = 0
            for m in token_re.finditer(line):
                if m.start() > pos:
                    widget.insert("end", line[pos : m.start()], tag_default)
                tok = m.group(0)
                if tok.startswith("**"):
                    widget.insert("end", tok[2:-2], ("bold",))
                elif tok.startswith("`"):
                    widget.insert("end", tok[1:-1], ("code",))
                pos = m.end()
            if pos < len(line):
                widget.insert("end", line[pos:], tag_default)
            widget.insert("end", "\n")

    def _skip_version(self) -> None:
        if self._downloading:
            return
        self.parent_app.config.skipped_update_version = self.info.latest_version
        self.parent_app.config.save()
        self.parent_app._set_status(f"Skipped update v{self.info.latest_version}.")
        self.destroy()

    def _on_cancel(self) -> None:
        if self._downloading:
            self._cancel_event.set()
            self.progress_lbl.configure(text="Cancelling download...", fg=COLORS["amber"])
            return
        self.destroy()

    def _start_download(self) -> None:
        if self._downloading:
            return
        self._downloading = True
        self._cancel_event.clear()
        self.install_btn.configure(state="disabled", text="Downloading...")
        self.skip_btn.configure(state="disabled")
        self.later_btn.configure(text="Cancel")
        self.progress_bar.configure(value=0)
        self.progress_lbl.configure(text=f"Downloading {self.info.asset_name}...", fg=COLORS["text"])

        def worker() -> None:
            def on_progress(done: int, total: int, phase: str) -> None:
                def ui_update() -> None:
                    if not self.winfo_exists():
                        return
                    if phase == "verifying":
                        self.progress_bar.configure(value=100)
                        self.progress_lbl.configure(
                            text="Verifying SHA-256 checksum...", fg=COLORS["gold"]
                        )
                        return
                    if total > 0:
                        pct = min(100.0, (done / total) * 100.0)
                        self.progress_bar.configure(value=pct)
                        self.progress_lbl.configure(
                            text=(
                                f"Downloading {self.info.asset_name}: "
                                f"{done / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB ({pct:.0f}%)"
                            ),
                            fg=COLORS["text"],
                        )
                    else:
                        self.progress_lbl.configure(
                            text=f"Downloading {self.info.asset_name}: {done / (1024 * 1024):.1f} MB",
                            fg=COLORS["text"],
                        )

                self.after(0, ui_update)

            try:
                downloaded_path = download_and_verify_update(
                    self.info,
                    progress_cb=on_progress,
                    cancel_event=self._cancel_event,
                )
            except UpdateError as exc:
                self.after(0, lambda msg=str(exc): self._on_download_failed(msg))
                return

            self.after(0, lambda p=downloaded_path: self._on_download_complete(p))

        threading.Thread(target=worker, daemon=True).start()

    def _on_download_failed(self, message: str) -> None:
        if not self.winfo_exists():
            return
        self._downloading = False
        self.install_btn.configure(state="normal", text="Install & Restart")
        self.skip_btn.configure(state="normal")
        self.later_btn.configure(text="Later")
        self.progress_lbl.configure(text=message, fg=COLORS["red"])

    def _on_download_complete(self, downloaded_path: Path) -> None:
        if not self.winfo_exists():
            return
        self.progress_lbl.configure(
            text="Verified ✓ Launching updater and restarting...", fg=COLORS["green"]
        )
        self.update_idletasks()
        try:
            self.parent_app.launch_update_and_exit(downloaded_path, self.info.install_mode)
        except UpdateError as exc:
            self._on_download_failed(str(exc))


class ItemInspectDialog(tk.Toplevel):
    """PoE 2 dark item tooltip card and side-by-side comparable item diff window."""

    MOD_KIND_COLORS = {
        "enchant": "#5eead4",
        "rune": "#5eead4",
        "implicit": "#93b4ff",
        "fractured": "#e2ba6c",
        "desecrated": "#6ee7b7",
        "explicit": "#93b4ff",
    }

    def __init__(
        self,
        parent: "PoE2CompanionApp",
        *,
        your_entry: Optional[QueueEntry] = None,
        comparables: Optional[List[TradeListing]] = None,
        comp_index: int = 0,
        mode: str = "single_yours",  # single_yours | single_comp | compare
    ) -> None:
        super().__init__(parent.root)
        self.parent_app = parent
        self.your_entry = your_entry
        self.comparables: List[TradeListing] = list(comparables or [])
        self.comp_index = max(0, min(comp_index, max(0, len(self.comparables) - 1)))
        self.mode = mode

        self.configure(bg=COLORS["bg"])
        self.resizable(True, True)
        self.transient(parent.root)
        self.attributes("-topmost", True)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Left>", lambda _e: self._step_comp(-1))
        self.bind("<Right>", lambda _e: self._step_comp(1))

        self._body = tk.Frame(self, bg=COLORS["bg"], padx=14, pady=12)
        self._body.pack(fill="both", expand=True)

        self._rebuild()
        self.update_idletasks()
        if sys.platform == "win32":
            apply_windows_dark_chrome(
                self.winfo_id(), caption_hex=COLORS["bg"], border_hex=COLORS["border_bright"]
            )
        self._center_near_parent()
        self._bring_above_parent()

    def _bring_above_parent(self) -> None:
        self.attributes("-topmost", True)
        if sys.platform == "win32":
            try:
                set_window_topmost(self.winfo_id(), True)
            except Exception:
                pass
        self.lift()
        self.focus_force()

    def _center_near_parent(self) -> None:
        self.update_idletasks()
        w = max(self.winfo_reqwidth(), 780 if self.mode == "compare" else 400)
        h = min(max(self.winfo_reqheight(), 360), 680)
        area = None
        if sys.platform == "win32":
            try:
                area = get_monitor_work_area(self.parent_app.root.winfo_id())
            except Exception:
                area = None
        try:
            px = self.parent_app.root.winfo_rootx()
            py = self.parent_app.root.winfo_rooty()
            pw = self.parent_app.root.winfo_width()
            ph = self.parent_app.root.winfo_height()
            x = px + (pw - w) // 2
            y = py + (ph - h) // 2
        except tk.TclError:
            x, y = 80, 80
        if area:
            left, top, right, bottom = area
            x = max(left + 12, min(x, right - w - 12))
            y = max(top + 12, min(y, bottom - h - 12))
        else:
            x = max(16, x)
            y = max(16, y)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.update_idletasks()

    def _step_comp(self, delta: int) -> None:
        if self.mode == "single_yours" or len(self.comparables) <= 1:
            return
        self.comp_index = (self.comp_index + delta) % len(self.comparables)
        self._rebuild()

    def _switch_mode(self, new_mode: str) -> None:
        self.mode = new_mode
        self._rebuild()
        self._center_near_parent()
        self._bring_above_parent()

    def _build_your_card(self) -> Optional[ItemCardData]:
        if not self.your_entry:
            return None
        div_rate = float(self.parent_app.config.currency_rates.get("divine", 120.0) or 120.0)
        price_txt = (
            f"Suggested: {self.your_entry.estimate.format_display(div_rate)}"
            if self.your_entry.estimate
            else self.your_entry.status
        )
        return build_card_from_parsed_item(
            self.your_entry.item,
            price_text=price_txt,
            badge_text="YOUR ITEM",
        )

    def _build_comp_card(self) -> Optional[ItemCardData]:
        if not self.comparables or self.comp_index >= len(self.comparables):
            return None
        listing = self.comparables[self.comp_index]
        fb_rarity = self.your_entry.item.rarity if self.your_entry else "Rare"
        fb_class = self.your_entry.item.item_class if self.your_entry else ""
        return build_card_from_trade_listing(
            listing,
            relative_age=_relative_age(listing.indexed),
            fallback_rarity=fb_rarity,
            fallback_class=fb_class,
        )

    def _rebuild(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()

        your_card = self._build_your_card()
        comp_card = self._build_comp_card()

        if self.mode == "compare" and your_card and comp_card:
            self.title(f"Compare — {your_card.title} vs {comp_card.title}")
            y_diffs, c_diffs = compare_item_cards(your_card, comp_card)

            # Navigation header bar
            nav = tk.Frame(self._body, bg=COLORS["bg"])
            nav.pack(fill="x", pady=(0, 8))
            tk.Label(
                nav,
                text="SIDE-BY-SIDE ITEM COMPARISON",
                bg=COLORS["bg"],
                fg=COLORS["gold"],
                font=("Segoe UI Semibold", 9),
            ).pack(side="left")
            if len(self.comparables) > 1:
                make_button(
                    nav, "Next ▶", lambda: self._step_comp(1), variant="secondary", size="sm"
                ).pack(side="right")
                tk.Label(
                    nav,
                    text=f"Comp {self.comp_index + 1} / {len(self.comparables)}",
                    bg=COLORS["bg"],
                    fg=COLORS["muted"],
                    font=("Segoe UI Semibold", 8),
                ).pack(side="right", padx=8)
                make_button(
                    nav, "◀ Prev", lambda: self._step_comp(-1), variant="secondary", size="sm"
                ).pack(side="right")

            cols = tk.Frame(self._body, bg=COLORS["bg"])
            cols.pack(fill="both", expand=True)
            cols.columnconfigure(0, weight=1, uniform="cmp")
            cols.columnconfigure(1, weight=1, uniform="cmp")
            cols.rowconfigure(0, weight=1)

            left_wrap = tk.Frame(cols, bg=COLORS["bg"])
            left_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
            right_wrap = tk.Frame(cols, bg=COLORS["bg"])
            right_wrap.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

            self._render_item_card(
                left_wrap,
                your_card,
                mod_diffs=y_diffs,
                other_ilvl=comp_card.item_level,
                is_yours=True,
            )
            self._render_item_card(
                right_wrap,
                comp_card,
                mod_diffs=c_diffs,
                other_ilvl=your_card.item_level,
                is_yours=False,
            )

            legend = tk.Label(
                self._body,
                text="Diff key:  +N Higher roll   ·   -N Lower roll   ·   = Same roll   ·   ★ Only on this item   (Use ◀/▶ keys to flip comps)",
                bg=COLORS["bg"],
                fg=COLORS["muted"],
                font=("Segoe UI", 8),
                anchor="w",
            )
            legend.pack(fill="x", pady=(8, 0))
        elif self.mode == "single_comp" and comp_card:
            self.title(f"Comparable Item — {comp_card.title}")
            self._render_item_card(self._body, comp_card, is_yours=False)
        elif your_card:
            self.title(f"Item Preview — {your_card.title}")
            self._render_item_card(self._body, your_card, is_yours=True)

        # Footer action bar
        tk.Frame(self._body, bg=COLORS["border"], height=1).pack(fill="x", pady=(10, 8))
        footer = tk.Frame(self._body, bg=COLORS["bg"])
        footer.pack(fill="x")

        if self.mode != "compare" and your_card and comp_card:
            make_button(
                footer,
                "Compare Side-by-Side ↔",
                lambda: self._switch_mode("compare"),
                variant="primary",
                size="sm",
            ).pack(side="left", padx=(0, 6))

        if self.your_entry:
            make_button(
                footer,
                "Copy Name",
                lambda: self.parent_app._copy_selected_name(),
                variant="secondary",
                size="sm",
            ).pack(side="left", padx=(0, 6))

        if self.your_entry and self.your_entry.estimate:
            est = self.your_entry.estimate
            make_button(
                footer,
                f"Copy Price ({est.paste_number})",
                lambda: self.parent_app._copy_selected_price("number"),
                variant="success",
                size="sm",
            ).pack(side="left", padx=(0, 6))

        if self.your_entry and self.your_entry.search_result and self.your_entry.search_result.trade_url:
            url = self.your_entry.search_result.trade_url
            make_button(
                footer,
                "poe2trade ↗",
                lambda u=url: webbrowser.open(u),
                variant="accent_text",
                size="sm",
            ).pack(side="left")

        make_button(footer, "Close", self.destroy, variant="secondary", size="sm").pack(side="right")

    def _render_item_card(
        self,
        parent: tk.Widget,
        card: ItemCardData,
        *,
        mod_diffs: Optional[Dict[str, List[ModDiffLine]]] = None,
        other_ilvl: Optional[int] = None,
        is_yours: bool = True,
    ) -> None:
        rcolor = RARITY_COLORS.get(card.rarity.lower(), COLORS["text"])
        shell = tk.Frame(
            parent,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=rcolor,
        )
        shell.pack(fill="both", expand=True)

        # Top role + price ribbon
        ribbon_bg = "#182236" if is_yours else "#1f1d29"
        ribbon = tk.Frame(shell, bg=ribbon_bg, padx=10, pady=6)
        ribbon.pack(fill="x")
        tk.Label(
            ribbon,
            text=card.badge_text,
            bg=ribbon_bg,
            fg=COLORS["gold"] if is_yours else COLORS["accent"],
            font=("Segoe UI Semibold", 8),
            anchor="w",
        ).pack(side="left")
        if card.price_text:
            tk.Label(
                ribbon,
                text=card.price_text,
                bg=ribbon_bg,
                fg=COLORS["gold_bright"],
                font=("Segoe UI Semibold", 8),
                anchor="e",
            ).pack(side="right")

        # PoE-style centered item title header
        header_bg = "#131926"
        header = tk.Frame(shell, bg=header_bg, padx=10, pady=8)
        header.pack(fill="x")
        tk.Label(
            header,
            text=card.title,
            bg=header_bg,
            fg=rcolor,
            font=("Segoe UI Semibold", 11),
            wraplength=330,
            justify="center",
        ).pack()
        if card.subtitle:
            tk.Label(
                header,
                text=card.subtitle,
                bg=header_bg,
                fg=rcolor,
                font=("Segoe UI", 9),
                wraplength=330,
                justify="center",
            ).pack()
        tk.Frame(shell, bg=rcolor, height=1).pack(fill="x")

        # Scrollable tooltip body
        scroll_wrap = tk.Frame(shell, bg=COLORS["panel"])
        scroll_wrap.pack(fill="both", expand=True)

        canvas = tk.Canvas(
            scroll_wrap,
            bg=COLORS["panel"],
            highlightthickness=0,
            yscrollincrement=14,
            height=340,
        )
        vbar = ttk.Scrollbar(
            scroll_wrap,
            orient="vertical",
            command=canvas.yview,
            style="Dark.Vertical.TScrollbar",
        )
        inner = tk.Frame(canvas, bg=COLORS["panel"], padx=12, pady=10)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.configure(yscrollcommand=vbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        vbar.pack(side="right", fill="y", padx=(0, 2), pady=2)

        def _on_wheel(e: tk.Event) -> str:
            if getattr(e, "delta", 0):
                steps = -1 * (int(e.delta / 120) or (1 if e.delta > 0 else -1))
                canvas.yview_scroll(steps * 3, "units")
            return "break"

        canvas.bind("<MouseWheel>", _on_wheel)
        inner.bind("<MouseWheel>", _on_wheel)

        def _sep() -> None:
            tk.Frame(inner, bg=COLORS["border"], height=1).pack(fill="x", pady=6)

        # Class / iLvl / Sockets metadata row
        meta_row = tk.Frame(inner, bg=COLORS["panel"])
        meta_row.pack(fill="x")
        meta_bits: List[str] = []
        if card.item_class:
            meta_bits.append(card.item_class)
        if card.item_level is not None:
            meta_bits.append(f"iLvl {card.item_level}")
        if card.sockets_count > 0:
            meta_bits.append(f"{card.sockets_count} Socket{'s' if card.sockets_count != 1 else ''}")
        tk.Label(
            meta_row,
            text="  ·  ".join(meta_bits) if meta_bits else card.rarity,
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left")

        if card.crafting_summary:
            craft_fg = COLORS["green"] if "Open" in card.crafting_summary else COLORS["muted"]
            craft_bg = "#123426" if "Open" in card.crafting_summary else COLORS["card"]
            tk.Label(
                meta_row,
                text=card.crafting_summary,
                bg=craft_bg,
                fg=craft_fg,
                font=("Segoe UI Semibold", 7),
                padx=5,
                pady=1,
            ).pack(side="right", padx=(6, 0))

        if (
            mod_diffs is not None
            and card.item_level is not None
            and other_ilvl is not None
            and card.item_level != other_ilvl
        ):
            d_ilvl = card.item_level - other_ilvl
            fg_c, bg_c = (COLORS["green"], "#123426") if d_ilvl > 0 else (COLORS["red"], "#3b1d20")
            tk.Label(
                meta_row,
                text=f"iLvl {'+' if d_ilvl > 0 else ''}{d_ilvl}",
                bg=bg_c,
                fg=fg_c,
                font=("Segoe UI Semibold", 7),
                padx=5,
                pady=1,
            ).pack(side="right")

        # Properties & Requirements
        if card.properties or card.requirements:
            _sep()
            for prop in card.properties:
                lbl = tk.Label(
                    inner,
                    text=prop,
                    bg=COLORS["panel"],
                    fg=COLORS["text"],
                    font=("Segoe UI", 8),
                    anchor="w",
                    justify="left",
                    wraplength=320,
                )
                lbl.pack(fill="x", pady=1)
                lbl.bind("<MouseWheel>", _on_wheel)
            if card.requirements:
                req_lbl = tk.Label(
                    inner,
                    text="Requires: " + ", ".join(r.replace("Requires:", "").strip() for r in card.requirements),
                    bg=COLORS["panel"],
                    fg=COLORS["muted"],
                    font=("Segoe UI", 8),
                    anchor="w",
                    justify="left",
                    wraplength=320,
                )
                req_lbl.pack(fill="x", pady=(3, 1))
                req_lbl.bind("<MouseWheel>", _on_wheel)

        # Mod sections
        rendered_any_mods = False
        for kind, heading in MOD_GROUP_ORDER:
            diff_lines = mod_diffs.get(kind) if mod_diffs is not None else None
            raw_lines = card.mod_groups.get(kind, [])
            if not diff_lines and not raw_lines:
                continue
            _sep()
            rendered_any_mods = True
            if kind != "explicit":
                sec_lbl = tk.Label(
                    inner,
                    text=heading.upper(),
                    bg=COLORS["panel"],
                    fg=COLORS["muted"],
                    font=("Segoe UI Semibold", 7),
                    anchor="w",
                )
                sec_lbl.pack(fill="x", pady=(0, 2))
                sec_lbl.bind("<MouseWheel>", _on_wheel)

            mod_fg = self.MOD_KIND_COLORS.get(kind, "#93b4ff")
            items_to_draw = (
                diff_lines
                if diff_lines is not None
                else [ModDiffLine(text=t, kind=kind) for t in raw_lines]
            )
            for md in items_to_draw:
                row = tk.Frame(inner, bg=COLORS["panel"])
                row.pack(fill="x", pady=2)
                row.bind("<MouseWheel>", _on_wheel)

                text_lbl = tk.Label(
                    row,
                    text=md.text,
                    bg=COLORS["panel"],
                    fg=mod_fg,
                    font=("Segoe UI", 9),
                    anchor="w",
                    justify="left",
                    wraplength=275 if mod_diffs is not None else 325,
                )
                text_lbl.pack(side="left", fill="x", expand=True)
                text_lbl.bind("<MouseWheel>", _on_wheel)

                if mod_diffs is not None and md.delta_label:
                    if md.status == "better":
                        dfg, dbg = COLORS["green"], "#123426"
                    elif md.status == "worse":
                        dfg, dbg = COLORS["red"], "#3b1d20"
                    elif md.status == "equal":
                        dfg, dbg = COLORS["accent"], "#172742"
                    else:  # only_here
                        dfg, dbg = (COLORS["gold"], "#2c2414") if is_yours else (COLORS["amber"], "#2e2412")
                    badge = tk.Label(
                        row,
                        text=md.delta_label,
                        bg=dbg,
                        fg=dfg,
                        font=("Segoe UI Semibold", 7),
                        padx=5,
                        pady=1,
                    )
                    badge.pack(side="right", anchor="n", padx=(6, 0))
                    badge.bind("<MouseWheel>", _on_wheel)

        if not rendered_any_mods and card.missing_details_hint:
            _sep()
            hint_lbl = tk.Label(
                inner,
                text=card.missing_details_hint,
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                font=("Segoe UI", 8),
                wraplength=320,
                justify="left",
            )
            hint_lbl.pack(fill="x", pady=4)
            hint_lbl.bind("<MouseWheel>", _on_wheel)

        if card.corrupted:
            _sep()
            tk.Label(
                inner,
                text="Corrupted",
                bg=COLORS["panel"],
                fg=COLORS["red"],
                font=("Segoe UI Semibold", 9),
            ).pack(pady=2)


class RateHistoryDialog(tk.Toplevel):
    """Interactive dark currency exchange rate history graph (bars + trend line) and quick converter."""

    def __init__(self, parent: "PoE2CompanionApp") -> None:
        super().__init__(parent.root)
        self.parent_app = parent
        self._pair_key: str = "divine_ex"
        self._timeframe: str = "7d"
        self._plot_points: List[Tuple[float, float, RatePoint]] = []
        self._hover_idx: Optional[int] = None
        self._syncing: bool = False

        league = parent.config.league or "Standard"
        self.title(f"Currency Exchange History — {league}")
        self.configure(bg=COLORS["bg"])
        self.resizable(True, True)
        self.minsize(640, 480)
        self.transient(parent.root)
        self.attributes("-topmost", True)
        self.bind("<Escape>", lambda _e: self.destroy())

        outer = tk.Frame(self, bg=COLORS["bg"], padx=16, pady=14)
        outer.pack(fill="both", expand=True)

        # Header row: Pair pills + Timeframe pills + Sync button
        hdr = tk.Frame(outer, bg=COLORS["bg"])
        hdr.pack(fill="x", pady=(0, 10))

        self._pair_btns: Dict[str, tk.Button] = {}
        for key, label, _unit in PAIR_OPTIONS:
            btn = make_button(
                hdr,
                label,
                lambda k=key: self._select_pair(k),
                variant="primary" if key == self._pair_key else "secondary",
                size="sm",
            )
            btn.pack(side="left", padx=(0, 5))
            self._pair_btns[key] = btn

        self._sync_btn = make_button(
            hdr,
            "↻ Sync Now",
            self._sync_now,
            variant="accent_text",
            size="sm",
        )
        self._sync_btn.pack(side="right", padx=(8, 0))

        self._tf_btns: Dict[str, tk.Button] = {}
        for tf in ("All", "30d", "7d", "24h"):
            btn = make_button(
                hdr,
                tf,
                lambda t=tf: self._select_timeframe(t),
                variant="primary" if tf == self._timeframe else "ghost",
                size="sm",
            )
            btn.pack(side="right", padx=(0, 4))
            self._tf_btns[tf] = btn

        # KPI summary cards
        kpi_row = tk.Frame(outer, bg=COLORS["bg"])
        kpi_row.pack(fill="x", pady=(0, 10))
        for col_i in range(4):
            kpi_row.columnconfigure(col_i, weight=1, uniform="kpi")

        def _make_kpi(col: int, title: str) -> tk.Label:
            card = tk.Frame(
                kpi_row,
                bg=COLORS["panel"],
                padx=10,
                pady=8,
                highlightthickness=1,
                highlightbackground=COLORS["border"],
            )
            card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 4, 0 if col == 3 else 4))
            tk.Label(
                card,
                text=title,
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                font=("Segoe UI Semibold", 7),
                anchor="w",
            ).pack(fill="x")
            val_lbl = tk.Label(
                card,
                text="—",
                bg=COLORS["panel"],
                fg=COLORS["gold_bright"],
                font=("Segoe UI Semibold", 12),
                anchor="w",
            )
            val_lbl.pack(fill="x", pady=(2, 0))
            return val_lbl

        self._kpi_current = _make_kpi(0, "CURRENT RATE")
        self._kpi_change = _make_kpi(1, "PERIOD CHANGE")
        self._kpi_range = _make_kpi(2, "LOW / HIGH")
        self._kpi_avg = _make_kpi(3, "AVERAGE")

        # Hover readout line
        self._hover_lbl = tk.Label(
            outer,
            text="Hover over the chart to inspect exact timestamps & rates",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self._hover_lbl.pack(fill="x", pady=(0, 4))

        # Vector Chart Canvas
        chart_shell = tk.Frame(
            outer,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border_bright"],
        )
        chart_shell.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(
            chart_shell,
            bg=COLORS["panel"],
            height=230,
            highlightthickness=0,
        )
        self._canvas.pack(fill="both", expand=True, padx=4, pady=4)
        self._canvas.bind("<Configure>", lambda _e: self._redraw())
        self._canvas.bind("<Motion>", self._on_mouse_move)
        self._canvas.bind("<Leave>", self._on_mouse_leave)

        # Quick Currency Converter Bar
        conv_shell = tk.Frame(
            outer,
            bg=COLORS["panel"],
            padx=12,
            pady=9,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        conv_shell.pack(fill="x", pady=(10, 0))

        tk.Label(
            conv_shell,
            text="CONVERTER",
            bg=COLORS["panel"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
        ).pack(side="left", padx=(0, 8))

        self._conv_amt_var = tk.StringVar(value="1")
        conv_entry = tk.Entry(
            conv_shell,
            textvariable=self._conv_amt_var,
            bg=COLORS["card"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border_bright"],
            highlightcolor=COLORS["gold"],
            font=("Segoe UI Semibold", 9),
            width=8,
        )
        conv_entry.pack(side="left", padx=(0, 6))
        self._conv_amt_var.trace_add("write", lambda *_args: self._update_converter())

        self._conv_cur_var = tk.StringVar(value="Divine")
        conv_combo = ttk.Combobox(
            conv_shell,
            textvariable=self._conv_cur_var,
            values=["Divine", "Chaos", "Exalted", "Annul"],
            state="readonly",
            width=9,
        )
        conv_combo.pack(side="left", padx=(0, 10))
        conv_combo.bind("<<ComboboxSelected>>", lambda _e: self._update_converter())

        self._conv_out_lbl = tk.Label(
            conv_shell,
            text="",
            bg=COLORS["panel"],
            fg=COLORS["accent"],
            font=("Segoe UI Semibold", 9),
            anchor="w",
        )
        self._conv_out_lbl.pack(side="left", fill="x", expand=True)

        make_button(conv_shell, "Close", self.destroy, variant="secondary", size="sm").pack(
            side="right", padx=(8, 0)
        )

        self._update_converter()
        self.update_idletasks()
        if sys.platform == "win32":
            apply_windows_dark_chrome(
                self.winfo_id(), caption_hex=COLORS["bg"], border_hex=COLORS["border_bright"]
            )
        self._center_near_parent()
        self._bring_above_parent()
        self._redraw()
        self._maybe_backfill_history()

    def _maybe_backfill_history(self) -> None:
        league = self.parent_app.config.league or "Standard"
        if len(load_league_history(league)) >= 4:
            return

        def _worker() -> None:
            added = backfill_league_history_from_poe_ninja(league)
            if added > 0 and self.winfo_exists():
                self.after(0, self._redraw)

        threading.Thread(target=_worker, daemon=True).start()

    def _center_near_parent(self) -> None:
        self.update_idletasks()
        w = max(self.winfo_reqwidth(), 720)
        h = max(self.winfo_reqheight(), 500)
        area = None
        if sys.platform == "win32":
            try:
                area = get_monitor_work_area(self.parent_app.root.winfo_id())
            except Exception:
                area = None
        try:
            px = self.parent_app.root.winfo_rootx()
            py = self.parent_app.root.winfo_rooty()
            pw = self.parent_app.root.winfo_width()
            ph = self.parent_app.root.winfo_height()
            x = px + (pw - w) // 2
            y = py + (ph - h) // 2
        except tk.TclError:
            x, y = 80, 80
        if area:
            left, top, right, bottom = area
            x = max(left + 12, min(x, right - w - 12))
            y = max(top + 12, min(y, bottom - h - 12))
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.update_idletasks()

    def _bring_above_parent(self) -> None:
        self.attributes("-topmost", True)
        if sys.platform == "win32":
            try:
                set_window_topmost(self.winfo_id(), True)
            except Exception:
                pass
        self.lift()
        self.focus_force()

    def _style_pill(self, btn: tk.Button, active: bool) -> None:
        if active:
            bg, hbg, fg, border = COLORS["gold"], COLORS["gold_hover"], "#0d1016", COLORS["gold"]
        else:
            bg, hbg, fg, border = COLORS["card"], COLORS["card_hover"], COLORS["text"], COLORS["border_bright"]
        btn._normal_bg = bg  # type: ignore[attr-defined]
        btn._hover_bg = hbg  # type: ignore[attr-defined]
        btn.configure(bg=bg, activebackground=hbg, fg=fg, highlightbackground=border)

    def _select_pair(self, pair_key: str) -> None:
        self._pair_key = pair_key
        self._hover_idx = None
        for k, b in self._pair_btns.items():
            self._style_pill(b, k == pair_key)
        self._redraw()

    def _select_timeframe(self, tf: str) -> None:
        self._timeframe = tf
        self._hover_idx = None
        for t, b in self._tf_btns.items():
            self._style_pill(b, t == tf)
        self._redraw()

    def _sync_now(self) -> None:
        if self._syncing:
            return
        self._syncing = True
        self._sync_btn.configure(state="disabled", text="Syncing...")
        self.parent_app._sync_currency_rates_async(
            manual=True,
            force=True,
            on_done=lambda: self.after(0, self._on_sync_finished),
        )

    def _on_sync_finished(self) -> None:
        if not self.winfo_exists():
            return
        self._syncing = False
        self._sync_btn.configure(state="normal", text="↻ Sync Now")
        self._update_converter()
        self._redraw()

    def _unit_label(self) -> str:
        for key, _lbl, unit in PAIR_OPTIONS:
            if key == self._pair_key:
                return unit
        return "ex"

    @staticmethod
    def _fmt_num(val: float) -> str:
        if val >= 100:
            return f"{round(val):,}"
        if abs(val - round(val)) < 0.05:
            return f"{int(round(val))}"
        return f"{val:.1f}"

    def _update_converter(self) -> None:
        try:
            amt = float(self._conv_amt_var.get().strip())
        except ValueError:
            self._conv_out_lbl.configure(text="Enter a number to convert")
            return
        if amt <= 0:
            self._conv_out_lbl.configure(text="")
            return
        rates = self.parent_app.config.currency_rates
        key_map = {"Divine": "divine", "Chaos": "chaos", "Exalted": "exalted", "Annul": "annul"}
        src_key = key_map.get(self._conv_cur_var.get(), "divine")
        src_rate = float(rates.get(src_key, 1.0) or 1.0)
        ex_total = amt * src_rate

        parts: List[str] = []
        for lbl, key, short in (
            ("Divine", "divine", "div"),
            ("Chaos", "chaos", "chaos"),
            ("Exalted", "exalted", "ex"),
            ("Annul", "annul", "annul"),
        ):
            if key == src_key:
                continue
            r = float(rates.get(key, 0.0) or 0.0)
            if r <= 0:
                continue
            v = ex_total / r
            if key == "divine" and v < 10:
                vs = f"{v:.2f}".rstrip("0").rstrip(".")
            else:
                vs = f"{int(round(v)):,}" if v >= 1 else f"{v:.2f}".rstrip("0").rstrip(".")
            parts.append(f"{vs} {short}")
        self._conv_out_lbl.configure(text="=  " + "   ·   ".join(parts))

    def _redraw(self) -> None:
        c = self._canvas
        c.delete("all")
        w = max(200, c.winfo_width())
        h = max(160, c.winfo_height())

        league = self.parent_app.config.league or "Standard"
        rows = load_league_history(league)
        stats = compute_rate_stats(
            rows,
            self._pair_key,
            self._timeframe,
            fallback_rates=self.parent_app.config.currency_rates,
        )
        unit = self._unit_label()
        self._plot_points = []

        # Populate KPI cards
        if stats.current is not None:
            self._kpi_current.configure(text=f"{self._fmt_num(stats.current)} {unit}")
            if len(stats.points) >= 2:
                sign = "+" if stats.delta >= 0 else ""
                chg_fg = COLORS["green"] if stats.delta >= 0 else COLORS["red"]
                self._kpi_change.configure(
                    text=f"{sign}{self._fmt_num(stats.delta)} {unit} ({sign}{stats.delta_pct:.1f}%)",
                    fg=chg_fg,
                )
            else:
                self._kpi_change.configure(text="Baseline", fg=COLORS["muted"])
            assert stats.min_val is not None and stats.max_val is not None and stats.avg_val is not None
            self._kpi_range.configure(
                text=f"{self._fmt_num(stats.min_val)} – {self._fmt_num(stats.max_val)} {unit}",
                fg=COLORS["text"],
            )
            self._kpi_avg.configure(
                text=f"{self._fmt_num(stats.avg_val)} {unit}",
                fg=COLORS["accent"],
            )
        else:
            self._kpi_current.configure(text="—")
            self._kpi_change.configure(text="—", fg=COLORS["muted"])
            self._kpi_range.configure(text="—", fg=COLORS["muted"])
            self._kpi_avg.configure(text="—", fg=COLORS["muted"])
            c.create_text(
                w / 2,
                h / 2,
                text="No rate history recorded yet — click '↻ Sync Now' to fetch live league rates.",
                fill=COLORS["muted"],
                font=("Segoe UI", 9),
            )
            return

        pad_l, pad_r, pad_t, pad_b = 58, 22, 18, 30
        plot_w = max(60, w - pad_l - pad_r)
        plot_h = max(60, h - pad_t - pad_b)

        vals = [p.value for p in stats.points]
        vmin, vmax = min(vals), max(vals)
        if abs(vmax - vmin) < 1e-6:
            margin = max(1.0, vmax * 0.12)
            y_min, y_max = max(0.0, vmin - margin), vmax + margin
        else:
            pad_v = (vmax - vmin) * 0.15
            y_min, y_max = max(0.0, vmin - pad_v), vmax + pad_v
        y_span = max(1e-6, y_max - y_min)

        # Horizontal gridlines & Y-axis labels
        grid_steps = 4
        for gi in range(grid_steps + 1):
            frac = gi / grid_steps
            gy = pad_t + plot_h * (1.0 - frac)
            gval = y_min + y_span * frac
            c.create_line(pad_l, gy, pad_l + plot_w, gy, fill="#1f2738", dash=(2, 4))
            c.create_text(
                pad_l - 8,
                gy,
                text=self._fmt_num(gval),
                fill=COLORS["muted"],
                font=("Segoe UI", 8),
                anchor="e",
            )

        # X-axis baseline
        base_y = pad_t + plot_h
        c.create_line(pad_l, base_y, pad_l + plot_w, base_y, fill=COLORS["border_bright"])

        n = len(stats.points)
        coords: List[Tuple[float, float]] = []
        if n == 1:
            px = pad_l + plot_w * 0.5
            py = pad_t + plot_h * (1.0 - (stats.points[0].value - y_min) / y_span)
            coords.append((px, py))
            self._plot_points.append((px, py, stats.points[0]))
        else:
            for idx, pt in enumerate(stats.points):
                px = pad_l + (plot_w * idx / (n - 1))
                py = pad_t + plot_h * (1.0 - (pt.value - y_min) / y_span)
                coords.append((px, py))
                self._plot_points.append((px, py, pt))

        # Histogram bars behind the trend line
        bar_w = max(4.0, min(28.0, (plot_w / max(n, 1)) * 0.58))
        for idx, (px, py) in enumerate(coords):
            is_hov = self._hover_idx == idx
            bar_fill = "#2d3f63" if is_hov else "#1c263b"
            bar_outline = COLORS["gold"] if is_hov else "#2a3854"
            c.create_rectangle(
                px - bar_w / 2,
                py,
                px + bar_w / 2,
                base_y,
                fill=bar_fill,
                outline=bar_outline,
                width=1,
            )

        # Trend line overlay
        if n >= 2:
            flat_line: List[float] = []
            for px, py in coords:
                flat_line.extend([px, py])
            c.create_line(*flat_line, fill=COLORS["gold"], width=2, smooth=False)

        # Data point markers
        for idx, (px, py) in enumerate(coords):
            is_hov = self._hover_idx == idx
            r = 5 if is_hov else (3.5 if n <= 40 else 2)
            fill_c = COLORS["gold_bright"] if is_hov else COLORS["gold"]
            c.create_oval(px - r, py - r, px + r, py + r, fill=fill_c, outline=COLORS["panel"], width=1)

        # Hover vertical crosshair
        if self._hover_idx is not None and 0 <= self._hover_idx < len(self._plot_points):
            hx, hy, hpt = self._plot_points[self._hover_idx]
            c.create_line(hx, pad_t, hx, base_y, fill=COLORS["gold"], dash=(3, 3))
            ts_str = hpt.timestamp.strftime("%b %d, %H:%M")
            first_v = stats.points[0].value
            pct_s = ""
            if first_v > 0 and len(stats.points) >= 2:
                d_pct = (hpt.value - first_v) / first_v * 100.0
                pct_s = f"  ({'+' if d_pct >= 0 else ''}{d_pct:.1f}% vs period start)"
            pair_lbl = next((lbl for k, lbl, _u in PAIR_OPTIONS if k == self._pair_key), self._pair_key)
            self._hover_lbl.configure(
                text=f"{ts_str}  ·  {pair_lbl}: {self._fmt_num(hpt.value)} {unit}{pct_s}",
                fg=COLORS["gold_bright"],
            )
        elif n == 1:
            self._hover_lbl.configure(
                text="1 live snapshot recorded — auto-syncs hourly (or click '↻ Sync Now') to build your league trend.",
                fg=COLORS["muted"],
            )
        else:
            self._hover_lbl.configure(
                text=f"{n} snapshots in {league} ({self._timeframe}) — hover over any bar to inspect.",
                fg=COLORS["muted"],
            )

        # X-axis timestamps (first, middle, last)
        label_indices = sorted({0, n // 2, n - 1})
        for li in label_indices:
            px, _py, pt = self._plot_points[li]
            fmt = "%H:%M" if self._timeframe == "24h" else "%b %d %H:%M"
            anc = "w" if li == 0 and n > 1 else ("e" if li == n - 1 and n > 1 else "center")
            c.create_text(
                px,
                base_y + 14,
                text=pt.timestamp.strftime(fmt),
                fill=COLORS["muted"],
                font=("Segoe UI", 8),
                anchor=anc,
            )

    def _on_mouse_move(self, event: tk.Event) -> None:
        if not self._plot_points:
            return
        best_i = min(
            range(len(self._plot_points)),
            key=lambda i: abs(self._plot_points[i][0] - event.x),
        )
        if best_i != self._hover_idx:
            self._hover_idx = best_i
            self._redraw()

    def _on_mouse_leave(self, _event: tk.Event) -> None:
        if self._hover_idx is not None:
            self._hover_idx = None
            self._redraw()


class SoldToast(tk.Toplevel):
    """Non-focus-stealing bottom-right dark notification toast when listed items sell."""

    def __init__(self, parent: "PoE2CompanionApp", sold_items: List[Dict[str, Any]]) -> None:
        super().__init__(parent.root)
        self.withdraw()
        self.overrideredirect(True)
        self.configure(bg=COLORS["gold"])
        self.attributes("-topmost", True)

        body = tk.Frame(self, bg=COLORS["panel"], padx=14, pady=10)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        count = len(sold_items)
        hdr = f"💰 {count} Item{'s' if count != 1 else ''} Sold!"
        tk.Label(
            body,
            text=hdr,
            bg=COLORS["panel"],
            fg=COLORS["gold_bright"],
            font=("Segoe UI Semibold", 10),
            anchor="w",
        ).pack(fill="x")

        for row in sold_items[:3]:
            amt = float(row.get("amount", 0.0) or 0.0)
            amt_s = int(amt) if amt.is_integer() else round(amt, 2)
            cur = str(row.get("currency", ""))
            price_s = f"{amt_s} {cur}" if amt > 0 and cur else ""
            name_s = str(row.get("display_name", "Item"))
            line = f"• {name_s}" + (f" — {price_s}" if price_s else "")
            tk.Label(
                body,
                text=line,
                bg=COLORS["panel"],
                fg=COLORS["green"],
                font=("Segoe UI", 8),
                anchor="w",
                wraplength=300,
                justify="left",
            ).pack(fill="x", pady=(2, 0))
        if count > 3:
            tk.Label(
                body,
                text=f"+ {count - 3} more in My Listings → Recently Sold",
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(fill="x", pady=(2, 0))

        self.bind("<Button-1>", lambda _e: self.destroy())
        body.bind("<Button-1>", lambda _e: self.destroy())

        self.update_idletasks()
        w = max(270, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        area = None
        if sys.platform == "win32":
            try:
                area = get_monitor_work_area(parent.root.winfo_id())
            except Exception:
                area = None
        if area:
            _l, _t, right, bottom = area
        else:
            right = parent.root.winfo_screenwidth()
            bottom = parent.root.winfo_screenheight()
        x = right - w - 18
        y = bottom - h - 18
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.deiconify()
        self.update_idletasks()
        if sys.platform == "win32":
            try:
                set_window_topmost(self.winfo_id(), True)
            except Exception:
                pass
        self.after(6500, lambda: self.destroy() if self.winfo_exists() else None)


class PoE2CompanionApp:
    """Main Tkinter application supporting Full Queue View and Compact HUD mode."""

    def __init__(
        self,
        root: tk.Tk,
        instance_mutex: Optional[int] = None,
        start_minimized: bool = False,
    ) -> None:
        self.root = root
        self._instance_mutex: Optional[int] = instance_mutex
        if start_minimized and sys.platform == "win32":
            self.root.withdraw()
        self.config = AppConfig.load()
        self.client = PoE2TradeClient(self.config)
        self._available_update: Optional[UpdateInfo] = None
        self._checking_updates: bool = False
        self._update_check_after_id: Optional[str] = None
        self._rate_sync_after_id: Optional[str] = None
        self._listings_refresh_after_id: Optional[str] = None
        self._sold_verify_after_id: Optional[str] = None
        self._hotkey_manager = GlobalHotkeyManager()
        self._tray_icon: Optional[SystemTrayIcon] = None
        self._sold_timeframe: str = "All"  # Today | 7d | All
        self._sold_tf_btns: Dict[str, tk.Button] = {}
        self._inspect_dialog: Optional[ItemInspectDialog] = None
        self._rate_history_dialog: Optional[RateHistoryDialog] = None
        self._context_popup: Optional[tk.Toplevel] = None
        self._comps_by_iid: Dict[str, TradeListing] = {}
        self._comps_order: List[TradeListing] = []

        self.entries: List[QueueEntry] = []
        self.entries_by_id: Dict[int, QueueEntry] = {}
        self._next_entry_id = 1
        self._selected_entry_id: Optional[int] = None
        self._sample_idx = 0

        # Clipboard tracking (uses Win32 sequence number to avoid locking clipboard every tick)
        self._last_clipboard_seq: int = get_sequence_number()
        self._last_clipboard_text: str = ""
        self._last_self_copied: str = ""
        self._watching = self.config.watch_clipboard

        # Background worker queue
        self._work_queue: "queue.Queue[int]" = queue.Queue()
        self._stop_event = threading.Event()
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)

        # Mod checkbox references for currently inspected item
        self._mod_vars: List[Tuple[int, tk.BooleanVar]] = []
        self._modal_open: bool = False
        self._switching_mode: bool = False
        self._programmatic_select: bool = False
        self._active_tab: str = "queue"  # queue | listings

        # Table sort states: (column_id, descending)
        self._queue_sort: Tuple[Optional[str], bool] = (None, False)
        self._listings_sort: Tuple[Optional[str], bool] = (None, False)
        self._comps_sort: Tuple[Optional[str], bool] = (None, False)
        self._queue_headings: Dict[str, str] = {}
        self._listings_headings: Dict[str, str] = {}
        self._comps_headings: Dict[str, str] = {}

        # My Listings & Sales Tracker state
        self.my_listings: List[MyListing] = []
        self.my_listings_by_id: Dict[str, MyListing] = {}
        self.my_listings_url: str = ""
        self._refreshing_listings: bool = False
        self.sold_history: List[Dict[str, object]] = list(
            load_listings_snapshot().get("sold_history", [])
        )

        self._setup_window()
        self._configure_styles()
        self._build_full_ui()
        self._build_compact_ui()

        self._apply_view_mode(self.config.compact_mode, initial=True)
        self._apply_always_on_top(self.config.always_on_top)
        self._restore_saved_queue()
        self._render_sold_history()
        self._refresh_rates_badge()

        # Seed initial clipboard so we don't immediately parse stale text from before launch
        self._last_clipboard_seq = get_sequence_number()
        self._last_clipboard_text = self._read_clipboard_safe() or ""

        self._worker_thread.start()
        self._load_leagues_async(force=False)
        self._poll_clipboard()
        self._keep_on_top_tick()
        self._schedule_periodic_update_check(initial=True)
        self._schedule_periodic_rate_sync()
        self._schedule_periodic_listings_refresh()
        self._apply_global_hotkeys()
        self._poll_hotkeys()
        self._start_system_tray()

    def _setup_window(self) -> None:
        self.root.title(APP_NAME)
        self.root.configure(bg=COLORS["bg"])
        self.root.minsize(360, 188)
        icon_path = RESOURCE_DIR / "assets" / "poe2_companion.ico"
        if icon_path.exists():
            try:
                self.root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Configure>", self._on_root_configure)
        self.root.update_idletasks()
        if sys.platform == "win32":
            apply_windows_dark_chrome(
                self.root.winfo_id(),
                caption_hex=COLORS["bg"],
                border_hex=COLORS["border_bright"],
            )
            disable_maximize_button(self.root.winfo_id())

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        # Dark dropdown menus for ttk.Combobox
        self.root.option_add("*TCombobox*Listbox*Background", COLORS["card"])
        self.root.option_add("*TCombobox*Listbox*Foreground", COLORS["text"])
        self.root.option_add("*TCombobox*Listbox*selectBackground", "#273552")
        self.root.option_add("*TCombobox*Listbox*selectForeground", "#ffffff")
        self.root.option_add("*TCombobox*Listbox*Font", ("Segoe UI", 9))

        style.configure(
            "Treeview",
            background=COLORS["panel"],
            foreground=COLORS["text"],
            fieldbackground=COLORS["panel"],
            borderwidth=0,
            relief="flat",
            rowheight=30,
            font=("Segoe UI", 9),
        )
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Treeview.Heading",
            background=COLORS["panel_alt"],
            foreground=COLORS["muted"],
            borderwidth=0,
            relief="flat",
            padding=(6, 7),
            font=("Segoe UI Semibold", 8),
        )
        style.map(
            "Treeview.Heading",
            background=[("active", COLORS["card"])],
            foreground=[("active", COLORS["gold"])],
        )
        style.map(
            "Treeview",
            background=[("selected", "#23304a")],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "TCombobox",
            fieldbackground=COLORS["card"],
            background=COLORS["card"],
            foreground=COLORS["text"],
            arrowcolor=COLORS["gold"],
            bordercolor=COLORS["border_bright"],
            lightcolor=COLORS["border_bright"],
            darkcolor=COLORS["border_bright"],
            padding=(6, 4),
            relief="flat",
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", COLORS["card"]), ("hover", COLORS["card_hover"])],
            foreground=[("readonly", COLORS["text"])],
            bordercolor=[("focus", COLORS["gold"])],
        )
        style.configure(
            "Dark.Vertical.TScrollbar",
            troughcolor=COLORS["panel"],
            background=COLORS["border_bright"],
            darkcolor=COLORS["panel"],
            lightcolor=COLORS["panel"],
            bordercolor=COLORS["panel"],
            arrowcolor=COLORS["muted"],
            gripcount=0,
            width=10,
            relief="flat",
        )
        style.map(
            "Dark.Vertical.TScrollbar",
            background=[("active", COLORS["gold"]), ("pressed", COLORS["gold_bright"])],
        )
        style.configure(
            "Dark.Horizontal.TProgressbar",
            troughcolor=COLORS["panel"],
            background=COLORS["gold"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["gold"],
            darkcolor=COLORS["gold"],
            thickness=10,
        )

    # ------------------------------------------------------------------
    # Full Queue View UI
    # ------------------------------------------------------------------
    def _build_full_ui(self) -> None:
        self.full_frame = tk.Frame(self.root, bg=COLORS["bg"])

        # Top Toolbar
        toolbar = tk.Frame(
            self.full_frame,
            bg=COLORS["panel"],
            padx=14,
            pady=10,
            highlightthickness=0,
        )
        toolbar.pack(fill="x")
        tk.Frame(self.full_frame, bg=COLORS["border"], height=1).pack(fill="x")

        self.watch_btn = make_button(
            toolbar,
            "● Watching Ctrl+C",
            self._toggle_watching,
            variant="success",
            size="md",
        )
        self.watch_btn.pack(side="left", padx=(0, 6))
        self._refresh_watch_buttons()

        make_button(
            toolbar,
            "Paste",
            self._force_read_clipboard,
            variant="accent_text",
            size="md",
        ).pack(side="left", padx=(0, 14))

        tk.Label(toolbar, text="LEAGUE", bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI Semibold", 8)).pack(
            side="left", padx=(0, 6)
        )
        self.league_var = tk.StringVar(value=self.config.league or "Loading...")
        self.league_combo = ttk.Combobox(
            toolbar,
            textvariable=self.league_var,
            values=[self.config.league] if self.config.league else [],
            state="readonly",
            width=23,
        )
        self.league_combo.pack(side="left")
        self.league_combo.bind("<<ComboboxSelected>>", self._on_league_changed)

        make_button(
            toolbar,
            "↻",
            lambda: self._load_leagues_async(force=True),
            variant="accent_text",
            size="sm",
        ).pack(side="left", padx=(5, 14))

        tk.Label(toolbar, text="LISTINGS", bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI Semibold", 8)).pack(
            side="left", padx=(0, 6)
        )
        self.status_var = tk.StringVar(
            value=next(
                (lbl for lbl, code in STATUS_OPTIONS if code == self.config.trade_status),
                STATUS_OPTIONS[0][0],
            )
        )
        self.status_combo = ttk.Combobox(
            toolbar,
            textvariable=self.status_var,
            values=[lbl for lbl, _ in STATUS_OPTIONS],
            state="readonly",
            width=16,
        )
        self.status_combo.pack(side="left", padx=(0, 10))
        self.status_combo.bind("<<ComboboxSelected>>", self._on_trade_status_changed)

        # Right-side toolbar controls
        make_button(
            toolbar,
            "♥ Support",
            self._open_donate_url,
            variant="accent_text",
            size="md",
        ).pack(side="right", padx=(6, 0))

        make_button(toolbar, "Settings", self._open_settings, variant="secondary", size="md").pack(
            side="right", padx=(6, 0)
        )

        make_button(
            toolbar,
            "Compact HUD",
            lambda: self._apply_view_mode(True),
            variant="primary",
            size="md",
        ).pack(side="right", padx=(6, 0))

        self.pin_btn = make_button(toolbar, "Pin Top", self._toggle_always_on_top, variant="secondary", size="md")
        self.pin_btn.pack(side="right")

        # Sub-bar: Mode Tabs + Live Currency Rates
        tab_bar = tk.Frame(self.full_frame, bg=COLORS["bg"], padx=14)
        tab_bar.pack(fill="x", pady=(10, 0))

        self.tab_queue_btn = make_button(
            tab_bar,
            "Appraisal Queue",
            lambda: self._switch_tab("queue"),
            variant="primary",
            size="sm",
        )
        self.tab_queue_btn.pack(side="left", padx=(0, 6))

        self.tab_listings_btn = make_button(
            tab_bar,
            "My Listings",
            lambda: self._switch_tab("listings"),
            variant="secondary",
            size="sm",
        )
        self.tab_listings_btn.pack(side="left", padx=(0, 12))

        self.sync_rates_btn = make_button(
            tab_bar,
            "↻ Sync Rates",
            lambda: self._sync_currency_rates_async(manual=True),
            variant="accent_text",
            size="sm",
        )
        self.sync_rates_btn.pack(side="right")

        self.rates_badge_lbl = tk.Label(
            tab_bar,
            text="",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self.rates_badge_lbl.pack(side="right", padx=(0, 8))
        self.rates_badge_lbl.bind("<Button-1>", lambda _e: self._open_rate_history())
        self.rates_badge_lbl.bind(
            "<Enter>", lambda _e: self.rates_badge_lbl.configure(fg=COLORS["gold"])
        )
        self.rates_badge_lbl.bind(
            "<Leave>", lambda _e: self.rates_badge_lbl.configure(fg=COLORS["muted"])
        )

        self.update_btn = make_button(
            tab_bar,
            "↑ Update",
            self._open_available_update,
            variant="success",
            size="sm",
        )

        # Tab Body Container
        self.tab_body = tk.Frame(self.full_frame, bg=COLORS["bg"])
        self.tab_body.pack(fill="both", expand=True)

        # TAB 1: Main Split Pane (Appraisal Queue + Inspector)
        self.queue_tab_frame = tk.Frame(self.tab_body, bg=COLORS["bg"])
        self.queue_tab_frame.pack(fill="both", expand=True)

        paned = tk.PanedWindow(
            self.queue_tab_frame,
            orient="horizontal",
            bg=COLORS["bg"],
            sashwidth=8,
            sashrelief="flat",
        )
        paned.pack(fill="both", expand=True, padx=14, pady=(10, 10))

        # LEFT PANE: Appraisal Queue
        left_pane = tk.Frame(paned, bg=COLORS["bg"])
        paned.add(left_pane, minsize=540, width=705)

        q_header = tk.Frame(left_pane, bg=COLORS["bg"])
        q_header.pack(fill="x", pady=(0, 6))
        tk.Label(
            q_header,
            text="STASH APPRAISAL QUEUE",
            bg=COLORS["bg"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 9),
        ).pack(side="left")
        self.queue_sel_badge_lbl = tk.Label(
            q_header,
            text="",
            bg=COLORS["bg"],
            fg=COLORS["accent"],
            font=("Segoe UI Semibold", 8),
        )
        self.queue_sel_badge_lbl.pack(side="left", padx=(8, 0))
        tk.Label(
            q_header,
            text="Ctrl/Shift+Click to multi-select  ·  Ctrl+C in PoE 2 to scan",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(side="right")

        self.queue_wrap = tk.Frame(
            left_pane, bg=COLORS["panel"], highlightthickness=1, highlightbackground=COLORS["border"]
        )
        self.queue_wrap.pack(fill="both", expand=True)

        cols = ("idx", "item", "tier", "price", "range", "comps", "status", "done")
        self.queue_tree = ttk.Treeview(self.queue_wrap, columns=cols, show="headings", selectmode="extended")
        col_specs = [
            ("idx", "#", 30, "center", False),
            ("item", "Item", 195, "w", True),
            ("tier", "Tier", 64, "center", False),
            ("price", "Suggested", 92, "e", False),
            ("range", "Market Range", 104, "e", False),
            ("comps", "Comps", 48, "center", False),
            ("status", "Status", 90, "center", False),
            ("done", "✓", 36, "center", False),
        ]
        for cid, heading, width, anchor, stretch in col_specs:
            self._queue_headings[cid] = heading
            self.queue_tree.heading(
                cid, text=heading, command=lambda c=cid: self._sort_queue_by(c)
            )
            self.queue_tree.column(cid, width=width, minwidth=28, anchor=anchor, stretch=stretch)

        for rkey, color in RARITY_COLORS.items():
            self.queue_tree.tag_configure(f"rarity_{rkey}", foreground=color)
        self.queue_tree.tag_configure("tier_bighit", foreground=COLORS["gold_bright"], background="#241f12")
        self.queue_tree.tag_configure("tier_good", foreground=COLORS["green"], background="#10241c")
        self.queue_tree.tag_configure("done_row", foreground=COLORS["muted"])
        self.queue_tree.tag_configure("error_row", foreground=COLORS["red"])

        q_scroll = ttk.Scrollbar(
            self.queue_wrap,
            orient="vertical",
            command=self.queue_tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.queue_tree.configure(yscrollcommand=q_scroll.set)
        self.queue_tree.pack(side="left", fill="both", expand=True, padx=(0, 6))
        q_scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)

        self.queue_tree.bind("<<TreeviewSelect>>", self._on_queue_select)
        self.queue_tree.bind("<Double-1>", lambda _e: self._copy_selected_price(mode="number"))
        self.queue_tree.bind("<Button-3>", self._on_queue_right_click)
        self.queue_tree.bind("<Control-a>", self._select_all_queue)
        self.queue_tree.bind("<Control-A>", self._select_all_queue)
        self.queue_tree.bind("<Delete>", lambda _e: self._remove_selected())

        # Queue Action Bar
        q_actions = tk.Frame(left_pane, bg=COLORS["bg"], pady=8)
        q_actions.pack(fill="x")

        self.q_done_btn = self._small_btn(q_actions, "Done ✓ & Copy Next", self._mark_done_and_next, primary=True)
        self.q_done_btn.pack(side="left", padx=(0, 6))
        self.q_recheck_btn = self._small_btn(q_actions, "Re-check", self._recheck_selected)
        self.q_recheck_btn.pack(side="left", padx=(0, 6))
        self.q_remove_btn = self._small_btn(q_actions, "Remove", self._remove_selected)
        self.q_remove_btn.pack(side="left", padx=(0, 6))
        self._small_btn(q_actions, "Clear Dump", self._clear_dump_items).pack(side="left", padx=(0, 6))
        self._small_btn(q_actions, "Skip Fair", self._skip_fair_shop_items).pack(side="left", padx=(0, 6))
        self._small_btn(q_actions, "Clear", self._clear_queue).pack(side="left", padx=(0, 6))
        self.q_export_btn = self._small_btn(q_actions, "Export CSV", self._export_csv)
        self.q_export_btn.pack(side="right")
        self._small_btn(q_actions, "+ Test Item", self._add_sample_item).pack(side="right", padx=(0, 6))

        # RIGHT PANE: Selected Item Inspector
        right_pane = tk.Frame(paned, bg=COLORS["bg"])
        paned.add(right_pane, minsize=390)

        # Item Header Card with dynamic left rarity accent stripe
        insp_shell = tk.Frame(
            right_pane,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        insp_shell.pack(fill="x")

        self.insp_accent = tk.Frame(insp_shell, bg=COLORS["gold"], width=4)
        self.insp_accent.pack(side="left", fill="y")

        self.insp_card = tk.Frame(insp_shell, bg=COLORS["panel"], padx=15, pady=13)
        self.insp_card.pack(side="left", fill="both", expand=True)

        self.insp_name_lbl = tk.Label(
            self.insp_card,
            text="No item selected",
            bg=COLORS["panel"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 13),
            anchor="w",
            justify="left",
            wraplength=390,
            cursor="hand2",
        )
        self.insp_name_lbl.pack(fill="x")
        self.insp_name_lbl.bind("<Button-1>", lambda _e: self._copy_selected_name())

        meta_bar = tk.Frame(self.insp_card, bg=COLORS["panel"])
        meta_bar.pack(fill="x", pady=(3, 10))
        self.insp_meta_lbl = tk.Label(
            meta_bar,
            text="Copy any item in Path of Exile 2 with Ctrl+C to appraise it.",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.insp_meta_lbl.pack(side="left", fill="x", expand=True)

        self.insp_craft_lbl = tk.Label(
            meta_bar,
            text="",
            bg=COLORS["panel"],
            fg=COLORS["green"],
            font=("Segoe UI Semibold", 7),
            padx=6,
            pady=1,
        )
        self.insp_craft_lbl.pack(side="right")

        # Modern Price Callout Card with top gold hairline
        price_shell = tk.Frame(
            self.insp_card,
            bg=COLORS["card"],
            highlightthickness=1,
            highlightbackground=COLORS["border_bright"],
        )
        price_shell.pack(fill="x")
        tk.Frame(price_shell, bg=COLORS["gold"], height=2).pack(fill="x")

        price_box = tk.Frame(price_shell, bg=COLORS["card"], padx=13, pady=11)
        price_box.pack(fill="x")

        top_price_row = tk.Frame(price_box, bg=COLORS["card"])
        top_price_row.pack(fill="x")

        self.insp_price_lbl = tk.Label(
            top_price_row,
            text="—",
            bg=COLORS["card"],
            fg=COLORS["gold_bright"],
            font=("Segoe UI Semibold", 20),
        )
        self.insp_price_lbl.pack(side="left")

        self.insp_conf_lbl = tk.Label(
            top_price_row,
            text="",
            bg=COLORS["card"],
            fg=COLORS["muted"],
            font=("Segoe UI Semibold", 8),
            padx=8,
            pady=3,
        )
        self.insp_conf_lbl.pack(side="right", anchor="center")

        self.insp_tier_lbl = tk.Label(
            top_price_row,
            text="",
            bg=COLORS["card"],
            fg=COLORS["muted"],
            font=("Segoe UI Semibold", 8),
            padx=8,
            pady=3,
        )
        self.insp_tier_lbl.pack(side="right", anchor="center", padx=(0, 6))

        self.insp_conv_lbl = tk.Label(
            price_box,
            text="",
            bg=COLORS["card"],
            fg=COLORS["accent"],
            font=("Segoe UI Semibold", 8),
            anchor="w",
        )
        self.insp_conv_lbl.pack(fill="x", pady=(2, 0))

        # Shop Reprice Delta Banner (only shown when auditing an item from My Listings)
        self.insp_shop_lbl = tk.Label(
            price_box,
            text="",
            bg="#1b2436",
            fg=COLORS["amber"],
            font=("Segoe UI Semibold", 8),
            anchor="w",
            justify="left",
            padx=8,
            pady=4,
        )

        # Mini Price-Cluster Distribution Bar (outliers vs cluster vs suggested)
        self.price_cluster_canvas = tk.Canvas(
            price_box,
            bg=COLORS["panel"],
            height=22,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self.price_cluster_canvas.pack(fill="x", pady=(4, 2))
        self.price_cluster_canvas.bind(
            "<Configure>",
            lambda _e: self._render_price_cluster(self._current_entry()),
        )

        self.insp_range_lbl = tk.Label(
            price_box,
            text="",
            bg=COLORS["card"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
            justify="left",
            wraplength=370,
        )
        self.insp_range_lbl.pack(fill="x", pady=(3, 8))
        price_box.bind(
            "<Configure>",
            lambda e: (
                self.insp_range_lbl.configure(wraplength=max(220, e.width - 28)),
                self.insp_shop_lbl.configure(wraplength=max(220, e.width - 44)),
            ),
        )

        # Quick Price Nudge Row
        nudge_row = tk.Frame(price_box, bg=COLORS["card"])
        nudge_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            nudge_row,
            text="NUDGE",
            bg=COLORS["card"],
            fg=COLORS["muted"],
            font=("Segoe UI Semibold", 7),
        ).pack(side="left", padx=(0, 6))
        for label, kwargs in (
            ("-10%", {"delta_pct": -10.0}),
            ("-1", {"delta_amount": -1.0}),
            ("+1", {"delta_amount": 1.0}),
            ("+10%", {"delta_pct": 10.0}),
            ("⇄ ex/ch/div", {"cycle_currency": True}),
        ):
            make_button(
                nudge_row,
                label,
                lambda kw=kwargs: self._nudge_selected_price(**kw),
                variant="ghost",
                size="sm",
            ).pack(side="left", padx=(0, 4))

        # Copy & Open Buttons
        copy_row = tk.Frame(price_box, bg=COLORS["card"])
        copy_row.pack(fill="x")

        self.copy_num_btn = make_button(
            copy_row,
            "Copy Price",
            lambda: self._copy_selected_price("number"),
            variant="primary",
            size="sm",
        )
        self.copy_num_btn.pack(side="left", padx=(0, 4))

        self.copy_note_btn = make_button(
            copy_row,
            "~price Note",
            lambda: self._copy_selected_price("note"),
            variant="ghost",
            size="sm",
        )
        self.copy_note_btn.pack(side="left", padx=(0, 4))

        make_button(
            copy_row,
            "Copy Name",
            self._copy_selected_name,
            variant="secondary",
            size="sm",
        ).pack(side="left", padx=(0, 4))

        self.open_trade_btn = make_button(
            copy_row,
            "poe2trade ↗",
            self._open_selected_trade_url,
            variant="accent_text",
            size="sm",
        )
        self.open_trade_btn.pack(side="right")

        # Parsed Mods Filter Section (for Rare/Magic tuning)
        mods_header = tk.Frame(right_pane, bg=COLORS["bg"])
        mods_header.pack(fill="x", pady=(12, 5))
        tk.Label(
            mods_header,
            text="PARSED MODIFIERS",
            bg=COLORS["bg"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
        ).pack(side="left")
        tk.Label(
            mods_header,
            text="Toggle & click Re-check",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(side="right")

        self.mods_outer = tk.Frame(
            right_pane,
            bg=COLORS["panel"],
            height=138,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self.mods_outer.pack(fill="x")
        self.mods_outer.pack_propagate(False)

        self.mods_canvas = tk.Canvas(
            self.mods_outer,
            bg=COLORS["panel"],
            highlightthickness=0,
            yscrollincrement=14,
        )
        mods_scroll = ttk.Scrollbar(
            self.mods_outer,
            orient="vertical",
            command=self.mods_canvas.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.mods_inner = tk.Frame(self.mods_canvas, bg=COLORS["panel"], padx=10, pady=7)
        self._mods_window_id = self.mods_canvas.create_window((0, 0), window=self.mods_inner, anchor="nw")
        self.mods_inner.bind(
            "<Configure>",
            lambda _e: self.mods_canvas.configure(scrollregion=self.mods_canvas.bbox("all")),
        )
        self.mods_canvas.bind(
            "<Configure>",
            lambda e: self.mods_canvas.itemconfigure(self._mods_window_id, width=e.width),
        )
        self.mods_canvas.configure(yscrollcommand=mods_scroll.set)
        self.mods_canvas.pack(side="left", fill="both", expand=True)
        mods_scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)

        # Comparable Listings Table
        comps_header = tk.Frame(right_pane, bg=COLORS["bg"])
        comps_header.pack(fill="x", pady=(12, 5))
        tk.Label(
            comps_header,
            text="LIVE COMPARABLE LISTINGS",
            bg=COLORS["bg"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
        ).pack(side="left")
        tk.Label(
            comps_header,
            text="Right-click or double-click to compare",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(side="right")

        self.comps_wrap = tk.Frame(
            right_pane, bg=COLORS["panel"], highlightthickness=1, highlightbackground=COLORS["border"]
        )
        self.comps_wrap.pack(fill="both", expand=True)

        self.comps_tree = ttk.Treeview(
            self.comps_wrap,
            columns=("price", "seller", "age", "ilvl"),
            show="headings",
            height=6,
        )
        for cid, heading, w, anc in [
            ("price", "Price", 105, "e"),
            ("seller", "Seller Account", 150, "w"),
            ("age", "Listed", 76, "center"),
            ("ilvl", "iLvl", 48, "center"),
        ]:
            self._comps_headings[cid] = heading
            self.comps_tree.heading(
                cid, text=heading, command=lambda c=cid: self._sort_comps_by(c)
            )
            self.comps_tree.column(cid, width=w, minwidth=40, anchor=anc)
        self.comps_tree.tag_configure("odd_row", background=COLORS["panel_alt"])
        self.comps_tree.tag_configure("even_row", background=COLORS["panel"])

        c_scroll = ttk.Scrollbar(
            self.comps_wrap,
            orient="vertical",
            command=self.comps_tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.comps_tree.configure(yscrollcommand=c_scroll.set)
        self.comps_tree.pack(side="left", fill="both", expand=True)
        c_scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)
        self.comps_tree.bind("<Button-3>", self._on_comps_right_click)
        self.comps_tree.bind("<Double-1>", self._on_comps_double_click)

        # TAB 2: My Listings & Sales Tracker
        self.listings_tab_frame = tk.Frame(self.tab_body, bg=COLORS["bg"], padx=14, pady=10)
        self._build_my_listings_tab()

        # Hover-based mouse-wheel scrolling (bind directly on Treeviews BEFORE class bindings too)
        for w in (
            self.queue_tree,
            self.comps_tree,
            self.mods_canvas,
            self.mods_inner,
            self.mods_outer,
            self.my_listings_tree,
            self.sold_tree,
        ):
            w.bind("<MouseWheel>", self._on_mousewheel)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        # Bottom Status Bar
        tk.Frame(self.full_frame, bg=COLORS["border"], height=1).pack(fill="x", side="bottom")
        status_bar = tk.Frame(
            self.full_frame,
            bg=COLORS["panel"],
            padx=14,
            pady=6,
        )
        status_bar.pack(fill="x", side="bottom")

        self.status_lbl = tk.Label(
            status_bar,
            text="Ready — hover an item in PoE 2 and press Ctrl+C",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.status_lbl.pack(side="left", fill="x", expand=True)

        self.version_lbl = tk.Label(
            status_bar,
            text=f"v{__version__}",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self.version_lbl.pack(side="right", padx=(10, 0))
        self.version_lbl.bind("<Button-1>", lambda _e: self.check_for_updates_async(manual=True))

        self.totals_lbl = tk.Label(
            status_bar,
            text="Queue: 0 items | Priced: 0/0 | Total: 0 ex",
            bg=COLORS["panel"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
        )
        self.totals_lbl.pack(side="right")

    # ------------------------------------------------------------------
    # Compact Always-on-Top HUD UI
    # ------------------------------------------------------------------
    def _build_compact_ui(self) -> None:
        self.compact_frame = tk.Frame(
            self.root,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border_bright"],
        )

        self.hud_accent = tk.Frame(self.compact_frame, bg=COLORS["gold"], width=4)
        self.hud_accent.pack(side="left", fill="y")

        hud_body = tk.Frame(self.compact_frame, bg=COLORS["panel"], padx=12, pady=10)
        hud_body.pack(side="left", fill="both", expand=True)

        top = tk.Frame(hud_body, bg=COLORS["panel"])
        top.pack(fill="x")

        self.hud_watch_btn = make_button(
            top,
            "● Ctrl+C",
            self._toggle_watching,
            variant="success",
            size="sm",
        )
        self.hud_watch_btn.pack(side="left")

        self.hud_progress_lbl = tk.Label(
            top,
            text="0/0",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        )
        self.hud_progress_lbl.pack(side="left", padx=8)

        self.hud_tier_lbl = tk.Label(
            top,
            text="",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI Semibold", 7),
            padx=6,
            pady=1,
        )
        self.hud_tier_lbl.pack(side="left")

        make_button(
            top,
            "Expand ⤢",
            lambda: self._apply_view_mode(False),
            variant="accent_text",
            size="sm",
        ).pack(side="right")

        self.hud_item_lbl = tk.Label(
            hud_body,
            text="Waiting for Ctrl+C item...",
            bg=COLORS["panel"],
            fg=COLORS["text"],
            font=("Segoe UI Semibold", 10),
            anchor="w",
            cursor="hand2",
        )
        self.hud_item_lbl.pack(fill="x", pady=(9, 2))
        self.hud_item_lbl.bind("<Button-1>", lambda _e: self._copy_selected_name())

        mid = tk.Frame(hud_body, bg=COLORS["panel"])
        mid.pack(fill="x")

        self.hud_price_lbl = tk.Label(
            mid,
            text="—",
            bg=COLORS["panel"],
            fg=COLORS["gold_bright"],
            font=("Segoe UI Semibold", 17),
        )
        self.hud_price_lbl.pack(side="left")

        self.hud_meta_lbl = tk.Label(
            mid,
            text="",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        )
        self.hud_meta_lbl.pack(side="right")

        btns = tk.Frame(hud_body, bg=COLORS["panel"])
        btns.pack(fill="x", pady=(10, 0))

        self.hud_copy_btn = make_button(
            btns,
            "Copy Price",
            lambda: self._copy_selected_price("number"),
            variant="primary",
            size="sm",
        )
        self.hud_copy_btn.pack(side="left", padx=(0, 5))

        make_button(
            btns,
            "Note",
            lambda: self._copy_selected_price("note"),
            variant="secondary",
            size="sm",
        ).pack(side="left", padx=(0, 5))

        make_button(
            btns,
            "Trade ↗",
            self._open_selected_trade_url,
            variant="accent_text",
            size="sm",
        ).pack(side="left", padx=(0, 5))

        make_button(
            btns,
            "Done & Next ✓",
            self._mark_done_and_next,
            variant="success",
            size="sm",
        ).pack(side="right")

        self._refresh_watch_buttons()

    @staticmethod
    def _small_btn(parent: tk.Widget, text: str, cmd, primary: bool = False) -> tk.Button:
        return make_button(
            parent,
            text,
            cmd,
            variant="success" if primary else "secondary",
            size="sm",
        )

    # ------------------------------------------------------------------
    # View Modes & Toolbar Handlers
    # ------------------------------------------------------------------
    def _enforce_win32_topmost(self, enable: bool) -> None:
        """Apply Win32 HWND_TOPMOST on the outer frame without stealing game focus."""
        self.root.attributes("-topmost", enable)
        if sys.platform != "win32":
            return
        try:
            set_window_topmost(self.root.winfo_id(), enable)
        except Exception:
            pass

    def _keep_on_top_tick(self) -> None:
        """Re-assert topmost Z-order over Windowed Fullscreen games without burying popups/dialogs."""
        should_pin = self.config.compact_mode or self.config.always_on_top
        popup_open = False
        if self._context_popup is not None:
            try:
                popup_open = bool(self._context_popup.winfo_exists())
            except tk.TclError:
                self._context_popup = None

        inspect_open = False
        if self._inspect_dialog is not None:
            try:
                inspect_open = bool(self._inspect_dialog.winfo_exists())
            except tk.TclError:
                self._inspect_dialog = None
            if not inspect_open:
                self._inspect_dialog = None

        rates_open = False
        if self._rate_history_dialog is not None:
            try:
                rates_open = bool(self._rate_history_dialog.winfo_exists())
            except tk.TclError:
                self._rate_history_dialog = None
            if not rates_open:
                self._rate_history_dialog = None

        if (
            should_pin
            and not self._modal_open
            and not popup_open
            and not inspect_open
            and not rates_open
            and self.root.state() not in ("iconic", "withdrawn")
        ):
            self._enforce_win32_topmost(True)
        self.root.after(750, self._keep_on_top_tick)

    def _snap_upper_right_geometry(self, width: int, height: int, margin: int = 16) -> str:
        area = None
        if sys.platform == "win32":
            try:
                area = get_monitor_work_area(self.root.winfo_id())
            except Exception:
                area = None
        if area:
            left, top, right, _bottom = area
        else:
            left, top = 0, 0
            right = self.root.winfo_screenwidth()
        x = max(left, right - width - margin)
        y = top + margin
        return f"{width}x{height}+{x}+{y}"

    def _capture_full_window_size(self) -> None:
        """Record the current expanded window dimensions when in Full View."""
        if self.config.compact_mode or self._switching_mode:
            return
        try:
            if self.root.state() != "normal":
                return
            w = int(self.root.winfo_width())
            h = int(self.root.winfo_height())
        except tk.TclError:
            return
        if w >= 700 and h >= 420:
            self.config.full_width = w
            self.config.full_height = h

    def _on_root_configure(self, event: tk.Event) -> None:
        if event.widget is not self.root:
            return
        if not self.config.compact_mode and not self._switching_mode:
            w, h = getattr(event, "width", 0), getattr(event, "height", 0)
            if w >= 700 and h >= 420:
                self.config.full_width = int(w)
                self.config.full_height = int(h)

    def _apply_view_mode(self, compact: bool, initial: bool = False) -> None:
        if not initial and compact and not self.config.compact_mode:
            self._capture_full_window_size()

        self._switching_mode = True
        try:
            self.config.compact_mode = compact
            if compact:
                self.full_frame.pack_forget()
                self.compact_frame.pack(fill="both", expand=True)
                width, height = 370, 185
                topmost = True
                alpha = self.config.compact_opacity
            else:
                self.compact_frame.pack_forget()
                self.full_frame.pack(fill="both", expand=True)
                width = max(700, int(self.config.full_width))
                height = max(420, int(self.config.full_height))
                topmost = self.config.always_on_top
                alpha = 1.0

            # Apply style attributes BEFORE sizing/moving so Tk doesn't revert coordinates
            self._enforce_win32_topmost(topmost)
            try:
                self.root.attributes("-alpha", alpha)
            except tk.TclError:
                pass

            self.root.geometry(self._snap_upper_right_geometry(width, height, margin=12))
            self.root.update_idletasks()
            if sys.platform == "win32":
                disable_maximize_button(self.root.winfo_id())
                pos = move_window_upper_right(self.root.winfo_id(), margin=12)
                if pos:
                    self.root.geometry(f"{width}x{height}+{pos[0]}+{pos[1]}")
                self._enforce_win32_topmost(topmost)
        finally:
            self._switching_mode = False

        if not initial:
            self.config.save()

    @staticmethod
    def _point_in_widget(px: int, py: int, widget: tk.Misc) -> bool:
        try:
            if not widget.winfo_ismapped():
                return False
            x0 = widget.winfo_rootx()
            y0 = widget.winfo_rooty()
            return x0 <= px <= x0 + widget.winfo_width() and y0 <= py <= y0 + widget.winfo_height()
        except tk.TclError:
            return False

    def _on_mousewheel(self, event: tk.Event) -> Optional[str]:
        if self.config.compact_mode or not getattr(event, "delta", 0):
            return None
        try:
            px, py = self.root.winfo_pointerxy()
        except tk.TclError:
            px, py = getattr(event, "x_root", -1), getattr(event, "y_root", -1)

        steps = -1 * (int(event.delta / 120) or (1 if event.delta > 0 else -1))

        if self._point_in_widget(px, py, self.mods_outer):
            self.mods_canvas.update_idletasks()
            bbox = self.mods_canvas.bbox("all")
            if bbox:
                self.mods_canvas.configure(scrollregion=bbox)
                if (bbox[3] - bbox[1]) > self.mods_canvas.winfo_height():
                    self.mods_canvas.yview_scroll(steps * 3, "units")
            return "break"
        if self._point_in_widget(px, py, self.comps_wrap):
            self.comps_tree.yview_scroll(steps * 3, "units")
            return "break"
        if self._point_in_widget(px, py, self.queue_wrap):
            self.queue_tree.yview_scroll(steps * 3, "units")
            return "break"
        if hasattr(self, "my_listings_wrap") and self._point_in_widget(px, py, self.my_listings_wrap):
            self.my_listings_tree.yview_scroll(steps * 3, "units")
            return "break"
        if hasattr(self, "sold_wrap") and self._point_in_widget(px, py, self.sold_wrap):
            self.sold_tree.yview_scroll(steps * 3, "units")
            return "break"
        return None

    def _apply_always_on_top(self, enabled: bool) -> None:
        self.config.always_on_top = enabled
        if not self.config.compact_mode:
            self._enforce_win32_topmost(enabled)
        if hasattr(self, "pin_btn"):
            bg = "#1e2d4a" if enabled else COLORS["card"]
            hover = "#273b61" if enabled else COLORS["card_hover"]
            self.pin_btn._normal_bg = bg  # type: ignore[attr-defined]
            self.pin_btn._hover_bg = hover  # type: ignore[attr-defined]
            self.pin_btn.configure(
                text="Pinned ✓" if enabled else "Pin Top",
                bg=bg,
                activebackground=hover,
                fg=COLORS["gold"] if enabled else COLORS["text"],
                highlightbackground=COLORS["gold"] if enabled else COLORS["border_bright"],
            )

    def _toggle_always_on_top(self) -> None:
        self._apply_always_on_top(not self.config.always_on_top)
        self.config.save()

    def _toggle_watching(self) -> None:
        self._watching = not self._watching
        self.config.watch_clipboard = self._watching
        self.config.save()
        self._refresh_watch_buttons()
        self._set_status(
            "Clipboard watcher active — press Ctrl+C on items in PoE 2"
            if self._watching
            else "Clipboard watcher paused"
        )

    def _refresh_watch_buttons(self) -> None:
        bg = COLORS["green_bg"] if self._watching else COLORS["card"]
        hover = COLORS["green_hover"] if self._watching else COLORS["card_hover"]
        fg = COLORS["green"] if self._watching else COLORS["muted"]
        border = "#24664a" if self._watching else COLORS["border_bright"]
        if hasattr(self, "watch_btn"):
            self.watch_btn._normal_bg = bg  # type: ignore[attr-defined]
            self.watch_btn._hover_bg = hover  # type: ignore[attr-defined]
            self.watch_btn.configure(
                text="● Watching Ctrl+C" if self._watching else "○ Paused",
                bg=bg,
                activebackground=hover,
                fg=fg,
                highlightbackground=border,
            )
        if hasattr(self, "hud_watch_btn"):
            self.hud_watch_btn._normal_bg = bg  # type: ignore[attr-defined]
            self.hud_watch_btn._hover_bg = hover  # type: ignore[attr-defined]
            self.hud_watch_btn.configure(
                text="● Ctrl+C" if self._watching else "○ Paused",
                bg=bg,
                activebackground=hover,
                fg=fg,
                highlightbackground=border,
            )

    def _on_league_changed(self, _event=None) -> None:
        self.config.league = self.league_var.get()
        self.config.save()
        self._set_status(f"Switched league to {self.config.league}")
        if self.config.auto_sync_rates:
            self._sync_currency_rates_async(manual=False, force=True)
        entry = self._current_entry()
        if entry and entry.status in ("No Comps", "Error"):
            self._recheck_selected()

    def _on_trade_status_changed(self, _event=None) -> None:
        selected_lbl = self.status_var.get()
        code = next((c for l, c in STATUS_OPTIONS if l == selected_lbl), "available")
        self.config.trade_status = code
        self.config.save()
        self._set_status(f"Listing filter set to {selected_lbl}")
        entry = self._current_entry()
        if entry and entry.status in ("No Comps", "Error"):
            self._recheck_selected()

    def _open_donate_url(self) -> None:
        webbrowser.open(DONATE_URL)
        self._set_status("Opened Buy Me a Coffee — thank you for supporting PoE 2 Price Companion!")

    def _open_poesessid_helper_from_listings(self) -> None:
        def _on_apply(sess_id: str, account_name: str) -> None:
            self.config.poesessid = sess_id
            if account_name:
                self.config.account_name = account_name
                if hasattr(self, "my_account_var"):
                    self.my_account_var.set(account_name)
            self.config.save()
            self._set_status(
                f"Connected POESESSID" + (f" ({account_name})" if account_name else "") + " — refreshing My Listings..."
            )
            self._refresh_my_listings_async()

        self._modal_open = True
        dlg = PoeSessIdHelperDialog(
            self,
            initial_value=self.config.poesessid,
            on_apply=_on_apply,
        )
        dlg.bind("<Destroy>", lambda e: setattr(self, "_modal_open", False) if e.widget is dlg else None)

    def _open_settings(self) -> None:
        self._modal_open = True
        dlg = SettingsDialog(self, self.config)
        dlg.bind("<Destroy>", lambda e: setattr(self, "_modal_open", False) if e.widget is dlg else None)

    def _open_available_update(self) -> None:
        if self._available_update is not None:
            self._open_update_dialog(self._available_update)
        else:
            self.check_for_updates_async(manual=True)

    def _open_update_dialog(self, info: UpdateInfo) -> None:
        self._modal_open = True
        dlg = UpdateDialog(self, info)
        dlg.bind("<Destroy>", lambda e: setattr(self, "_modal_open", False) if e.widget is dlg else None)

    def _schedule_periodic_update_check(self, *, initial: bool = False) -> None:
        """Schedule startup and recurring background update checks."""
        if self._update_check_after_id is not None:
            try:
                self.root.after_cancel(self._update_check_after_id)
            except tk.TclError:
                pass
            self._update_check_after_id = None

        if not self.config.auto_check_updates:
            return

        if initial:
            delay_ms = 1800
        else:
            hours = max(1, min(168, int(getattr(self.config, "update_check_interval_hours", 4) or 4)))
            delay_ms = hours * 3600 * 1000
        self._update_check_after_id = self.root.after(delay_ms, self._periodic_update_check_tick)

    def _periodic_update_check_tick(self) -> None:
        self._update_check_after_id = None
        if not self.config.auto_check_updates:
            return
        self.check_for_updates_async(manual=False)
        self._schedule_periodic_update_check(initial=False)

    def check_for_updates_async(self, manual: bool = False) -> None:
        """Check GitHub Releases in a background thread for a newer version."""
        if self._checking_updates:
            return
        self._checking_updates = True
        if manual:
            self._set_status("Checking GitHub Releases for updates...")

        def worker() -> None:
            try:
                info = check_for_update(current_version=__version__)
            except UpdateError as exc:
                self.root.after(0, lambda msg=str(exc): self._on_update_check_done(None, manual, msg))
                return
            self.root.after(0, lambda res=info: self._on_update_check_done(res, manual, ""))

        threading.Thread(target=worker, daemon=True).start()

    def _on_update_check_done(
        self, info: Optional[UpdateInfo], manual: bool, error_msg: str
    ) -> None:
        self._checking_updates = False
        if error_msg:
            if manual:
                self._set_status(f"Update check failed: {error_msg}")
                self._modal_open = True
                self._enforce_win32_topmost(False)
                try:
                    messagebox.showwarning("Update Check Failed", error_msg, parent=self.root)
                finally:
                    self._modal_open = False
                    if self.config.compact_mode or self.config.always_on_top:
                        self._enforce_win32_topmost(True)
            return

        if info is None:
            if manual:
                self._set_status(f"You are up to date (v{__version__}).")
                self._modal_open = True
                self._enforce_win32_topmost(False)
                try:
                    messagebox.showinfo(
                        "Up to Date",
                        f"{APP_NAME} v{__version__} is already the latest version.",
                        parent=self.root,
                    )
                finally:
                    self._modal_open = False
                    if self.config.compact_mode or self.config.always_on_top:
                        self._enforce_win32_topmost(True)
            return

        self._available_update = info
        if hasattr(self, "update_btn"):
            self.update_btn.configure(text=f"↑ Update v{info.latest_version}")
            if not self.update_btn.winfo_ismapped():
                self.update_btn.pack(side="right", padx=(0, 8))
        if hasattr(self, "version_lbl"):
            self.version_lbl.configure(
                text=f"v{__version__} → v{info.latest_version}",
                fg=COLORS["green"],
            )

        if manual:
            self._open_update_dialog(info)
        elif info.latest_version != self.config.skipped_update_version:
            self._set_status(
                f"Update v{info.latest_version} is available — click '↑ Update v{info.latest_version}' to install."
            )

    def launch_update_and_exit(self, downloaded_path: Path, install_mode: str) -> None:
        """Persist state, release the single-instance mutex, start the updater, and exit."""
        self._capture_full_window_size()
        self._save_queue()
        self.config.save()
        self._hotkey_manager.unregister_all()
        if self._tray_icon is not None:
            self._tray_icon.stop()
            self._tray_icon = None
        if self._instance_mutex is not None:
            release_single_instance_mutex(self._instance_mutex)
            self._instance_mutex = None
        apply_update(downloaded_path, install_mode)
        self._stop_event.set()
        self.root.destroy()

    # ------------------------------------------------------------------
    # Clipboard Polling & Queue Management
    # ------------------------------------------------------------------
    def _read_clipboard_safe(self) -> Optional[str]:
        if sys.platform == "win32":
            return read_clipboard_text()
        try:
            text = self.root.clipboard_get()
            return text if isinstance(text, str) else ""
        except tk.TclError:
            return ""

    def _get_toplevel_hwnd(self) -> Optional[int]:
        if sys.platform != "win32":
            return None
        try:
            return get_toplevel_hwnd(self.root.winfo_id())
        except Exception:
            return None

    def _write_clipboard(self, text: str) -> None:
        self._last_self_copied = text
        self._last_clipboard_text = text
        if sys.platform == "win32" and write_clipboard_text(text, hwnd=self._get_toplevel_hwnd()):
            self._last_clipboard_seq = get_sequence_number()
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()
        self._last_clipboard_seq = get_sequence_number()

    def _force_read_clipboard(self) -> None:
        text = self._read_clipboard_safe()
        if text and is_poe2_item_text(text):
            self._last_clipboard_seq = get_sequence_number()
            self._last_clipboard_text = text
            self.ingest_item_text(text)
        else:
            self._set_status("Clipboard does not currently contain a PoE 2 item copy.")

    def _poll_clipboard(self) -> None:
        try:
            if self._watching:
                if sys.platform == "win32":
                    seq = get_sequence_number()
                    if seq != self._last_clipboard_seq:
                        text = self._read_clipboard_safe()
                        if text is not None:
                            self._last_clipboard_seq = seq
                            if text and text != self._last_self_copied:
                                self._last_clipboard_text = text
                                if is_poe2_item_text(text):
                                    self.ingest_item_text(text)
                else:
                    text = self._read_clipboard_safe()
                    if text and text != self._last_clipboard_text and text != self._last_self_copied:
                        self._last_clipboard_text = text
                        if is_poe2_item_text(text):
                            self.ingest_item_text(text)
        except Exception as exc:
            self._set_status(f"Clipboard read warning: {exc}")
        finally:
            self.root.after(150, self._poll_clipboard)

    def ingest_item_text(self, raw_text: str) -> Optional[QueueEntry]:
        parsed = parse_item_text(raw_text)
        if parsed is None:
            return None
        return self.ingest_parsed_item(parsed)

    def ingest_parsed_item(
        self,
        parsed: ParsedItem,
        *,
        listed_amount: float = 0.0,
        listed_currency: str = "",
        listed_stash: str = "",
    ) -> QueueEntry:
        # Deduplicate already-queued identical copy
        for existing in self.entries:
            if existing.item.fingerprint == parsed.fingerprint:
                if listed_amount > 0 and listed_currency:
                    existing.listed_amount = listed_amount
                    existing.listed_currency = listed_currency
                    existing.listed_stash = listed_stash
                    self._refresh_entry_ui(existing.entry_id)
                self._select_entry(existing.entry_id)
                self._set_status(f"Already in queue: {parsed.display_name} (click Re-check to refresh)")
                return existing

        entry = QueueEntry(
            entry_id=self._next_entry_id,
            item=parsed,
            listed_amount=listed_amount,
            listed_currency=listed_currency,
            listed_stash=listed_stash,
        )
        self._next_entry_id += 1
        self.entries.append(entry)
        self.entries_by_id[entry.entry_id] = entry
        self._insert_queue_row(entry)
        self._select_entry(entry.entry_id)
        self._update_totals()
        self._save_queue()
        self._set_status(f"Queued {parsed.display_name} for price check...")
        self._work_queue.put(entry.entry_id)
        return entry

    def _save_queue(self) -> None:
        save_queue_state(self.entries)

    def _restore_saved_queue(self) -> None:
        saved = load_queue_state()
        if not saved:
            return
        for row in saved:
            entry = QueueEntry(
                entry_id=self._next_entry_id,
                item=row["item"],
                status=row["status"],
                search_result=row["search_result"],
                estimate=row["estimate"],
                error_message=row["error_message"],
                done=row["done"],
                added_at=row["added_at"] or datetime.now().strftime("%H:%M:%S"),
                listed_amount=float(row.get("listed_amount", 0.0) or 0.0),
                listed_currency=str(row.get("listed_currency", "") or ""),
                listed_stash=str(row.get("listed_stash", "") or ""),
            )
            self._next_entry_id += 1
            self.entries.append(entry)
            self.entries_by_id[entry.entry_id] = entry
            self._insert_queue_row(entry)
            if entry.status == "Queued":
                self._work_queue.put(entry.entry_id)
        if self.entries:
            self._select_entry(self.entries[-1].entry_id)
            self._update_totals()
            self._set_status(f"Restored {len(self.entries)} item(s) from your previous session.")

    def _add_sample_item(self) -> None:
        raw = SAMPLE_ITEMS[self._sample_idx % len(SAMPLE_ITEMS)]
        self._sample_idx += 1
        self.ingest_item_text(raw)

    # ------------------------------------------------------------------
    # Background API Worker
    # ------------------------------------------------------------------
    def _load_leagues_async(self, force: bool = False) -> None:
        def _task() -> None:
            try:
                leagues = self.client.fetch_leagues(
                    force_refresh=force,
                    status_cb=lambda msg: self.root.after(0, self._set_status, msg),
                )
                self.root.after(0, self._apply_loaded_leagues, leagues)
            except TradeAPIError as exc:
                self.root.after(
                    0,
                    self._set_status,
                    f"Using cached/default league ({exc})",
                )

        threading.Thread(target=_task, daemon=True).start()

    def _apply_loaded_leagues(self, leagues: List[str]) -> None:
        if not leagues:
            return
        self.league_combo["values"] = leagues
        if not self.config.league or self.config.league not in leagues:
            self.config.league = leagues[0]
            self.config.save()
        self.league_var.set(self.config.league)
        self._set_status(f"Connected to poe2trade — active league: {self.config.league}")
        if not load_league_history(self.config.league):
            record_rate_snapshot(self.config.league, self.config.currency_rates)
        self._backfill_rate_history_async(self.config.league)
        if self.config.auto_sync_rates:
            self._sync_currency_rates_async(manual=False)

    def _backfill_rate_history_async(self, league: str) -> None:
        if len(load_league_history(league)) >= 4:
            return

        def _worker() -> None:
            added = backfill_league_history_from_poe_ninja(league)
            if added > 0:
                self.root.after(0, self._on_history_backfilled)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_history_backfilled(self) -> None:
        if self._rate_history_dialog is not None:
            try:
                if self._rate_history_dialog.winfo_exists():
                    self._rate_history_dialog._redraw()
            except tk.TclError:
                pass

    def _open_rate_history(self) -> None:
        if self._rate_history_dialog is not None:
            try:
                if self._rate_history_dialog.winfo_exists():
                    self._rate_history_dialog._bring_above_parent()
                    return
            except tk.TclError:
                pass
            self._rate_history_dialog = None
        self._rate_history_dialog = RateHistoryDialog(self)

    def _schedule_periodic_rate_sync(self) -> None:
        """Quietly re-sync live league currency rates every 60 minutes to build trend history."""
        if self._rate_sync_after_id is not None:
            try:
                self.root.after_cancel(self._rate_sync_after_id)
            except tk.TclError:
                pass
            self._rate_sync_after_id = None
        if not self.config.auto_sync_rates:
            return
        self._rate_sync_after_id = self.root.after(60 * 60 * 1000, self._periodic_rate_sync_tick)

    def _periodic_rate_sync_tick(self) -> None:
        self._rate_sync_after_id = None
        if self.config.auto_sync_rates:
            self._sync_currency_rates_async(manual=False, force=True)
            self._schedule_periodic_rate_sync()

    def _refresh_rates_badge(self) -> None:
        if not hasattr(self, "rates_badge_lbl"):
            return
        div_r = self.config.currency_rates.get("divine", 120.0)
        ch_r = self.config.currency_rates.get("chaos", 2.0)
        div_s = int(div_r) if float(div_r).is_integer() else round(div_r, 1)
        ch_s = int(ch_r) if float(ch_r).is_integer() else round(ch_r, 1)
        suffix = f" · synced {self.config.rates_updated_at[11:]}" if len(self.config.rates_updated_at) >= 16 else ""
        self.rates_badge_lbl.configure(text=f"📈 1 div = {div_s} ex  ·  1 chaos = {ch_s} ex{suffix}")

    def _sync_currency_rates_async(
        self, manual: bool = False, force: bool = False, on_done=None
    ) -> None:
        # Skip automatic startup sync if already synced within the last 2 hours
        if not manual and not force and self.config.rates_updated_at:
            try:
                last_dt = datetime.strptime(self.config.rates_updated_at, "%Y-%m-%d %H:%M")
                if (datetime.now() - last_dt).total_seconds() < 7200:
                    if callable(on_done):
                        on_done()
                    return
            except ValueError:
                pass

        def _task() -> None:
            try:
                updated = self.client.fetch_live_currency_rates(
                    status_cb=lambda msg: self.root.after(0, self._set_status, msg)
                )
                self.root.after(0, self._on_rates_synced, updated, manual, on_done)
            except TradeAPIError as exc:
                if manual:
                    self.root.after(0, self._set_status, f"Rate sync failed: {exc}")
                if callable(on_done):
                    self.root.after(0, on_done)

        threading.Thread(target=_task, daemon=True).start()

    def _on_rates_synced(self, updated: Dict[str, float], manual: bool, on_done=None) -> None:
        self._refresh_rates_badge()
        if updated:
            record_rate_snapshot(self.config.league, self.config.currency_rates)
            self.recalculate_all_estimates(quiet=not manual)
            parts = [f"1 {k} = {v:g} ex" for k, v in updated.items()]
            self._set_status("Synced live league rates: " + ", ".join(parts))
            if self._rate_history_dialog is not None:
                try:
                    if self._rate_history_dialog.winfo_exists():
                        self._rate_history_dialog._update_converter()
                        self._rate_history_dialog._redraw()
                except tk.TclError:
                    pass
        elif manual:
            self._set_status("Could not read live Divine/Chaos rates right now.")
        if callable(on_done):
            on_done()

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                entry_id = self._work_queue.get(timeout=0.4)
            except queue.Empty:
                continue

            entry = self.entries_by_id.get(entry_id)
            if entry is None:
                continue

            entry.status = "Searching"
            entry.error_message = ""
            self.root.after(0, self._refresh_entry_ui, entry_id)

            try:
                result = self.client.search_and_fetch(
                    entry.item,
                    status_cb=lambda msg: self.root.after(0, self._set_status, msg),
                )
                entry.search_result = result
                estimate = estimate_price(entry.item, result, self.config)
                entry.estimate = estimate
                entry.status = "Priced" if estimate else "No Comps"
                self.root.after(0, self._on_entry_priced, entry_id)
            except TradeAPIError as exc:
                entry.status = "Error"
                entry.error_message = str(exc)
                self.root.after(0, self._refresh_entry_ui, entry_id)
                self.root.after(0, self._set_status, str(exc))
            except Exception as exc:  # pragma: no cover - defensive UI guard
                entry.status = "Error"
                entry.error_message = f"Unexpected error: {exc}"
                self.root.after(0, self._refresh_entry_ui, entry_id)
                self.root.after(0, self._set_status, entry.error_message)

    def _play_chime_if_valuable(self, estimate: PriceEstimate) -> None:
        if not self.config.play_high_value_sound or winsound is None:
            return
        tier, _, _ = get_value_tier(estimate, self.config)
        if tier in ("GOOD", "BIG HIT"):
            try:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                pass

    def _on_entry_priced(self, entry_id: int) -> None:
        self._refresh_entry_ui(entry_id)
        self._save_queue()
        entry = self.entries_by_id.get(entry_id)
        if not entry:
            return
        if entry.estimate:
            self._play_chime_if_valuable(entry.estimate)
            self._set_status(
                f"Priced {entry.item.display_name}: {entry.estimate.display_price} "
                f"({self.client.rate_limiter.last_status})"
            )
            if self.config.auto_copy_price and self._selected_entry_id == entry_id:
                text = (
                    entry.estimate.paste_note
                    if self.config.copy_format == "note"
                    else entry.estimate.paste_number
                )
                self._write_clipboard(text)
        else:
            self._set_status(f"No comparable priced listings found for {entry.item.display_name}")

    # ------------------------------------------------------------------
    # My Listings & Sales Tracker Tab
    # ------------------------------------------------------------------
    def _build_my_listings_tab(self) -> None:
        top = tk.Frame(self.listings_tab_frame, bg=COLORS["bg"])
        top.pack(fill="x", pady=(0, 8))

        tk.Label(
            top,
            text="ACCOUNT",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI Semibold", 8),
        ).pack(side="left", padx=(0, 6))

        self.my_account_var = tk.StringVar(value=self.config.account_name)
        acct_entry = tk.Entry(
            top,
            textvariable=self.my_account_var,
            bg=COLORS["card"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border_bright"],
            highlightcolor=COLORS["gold"],
            font=("Segoe UI", 9),
            width=22,
        )
        acct_entry.pack(side="left", padx=(0, 6))

        self.refresh_listings_btn = make_button(
            top,
            "↻ Refresh My Listings",
            self._refresh_my_listings_async,
            variant="primary",
            size="sm",
        )
        self.refresh_listings_btn.pack(side="left", padx=(0, 6))

        make_button(
            top,
            "Connect POESESSID",
            self._open_poesessid_helper_from_listings,
            variant="accent_text",
            size="sm",
        ).pack(side="left", padx=(0, 6))

        make_button(
            top,
            "Open poe2trade ↗",
            self._open_my_listings_url,
            variant="accent_text",
            size="sm",
        ).pack(side="left", padx=(0, 10))

        self.my_listings_summary_lbl = tk.Label(
            top,
            text="Click Refresh to load your live poe2trade listings",
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            font=("Segoe UI Semibold", 8),
        )
        self.my_listings_summary_lbl.pack(side="right")

        # Active Listings Table
        self.my_listings_wrap = tk.Frame(
            self.listings_tab_frame,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self.my_listings_wrap.pack(fill="both", expand=True)

        mcols = ("item", "price", "tab", "method", "age", "health")
        self.my_listings_tree = ttk.Treeview(
            self.my_listings_wrap, columns=mcols, show="headings", selectmode="extended"
        )
        for cid, heading, width, anchor, stretch in [
            ("item", "Listed Item", 330, "w", True),
            ("price", "Listed Price", 110, "e", False),
            ("tab", "Stash Tab", 120, "center", False),
            ("method", "Trade Type", 115, "center", False),
            ("age", "Listed Age", 90, "center", False),
            ("health", "Status", 95, "center", False),
        ]:
            self._listings_headings[cid] = heading
            self.my_listings_tree.heading(
                cid, text=heading, command=lambda c=cid: self._sort_my_listings_by(c)
            )
            self.my_listings_tree.column(cid, width=width, minwidth=60, anchor=anchor, stretch=stretch)

        for rkey, color in RARITY_COLORS.items():
            self.my_listings_tree.tag_configure(f"rarity_{rkey}", foreground=color)
        self.my_listings_tree.tag_configure("stale_row", foreground=COLORS["amber"], background="#251f12")

        m_scroll = ttk.Scrollbar(
            self.my_listings_wrap,
            orient="vertical",
            command=self.my_listings_tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.my_listings_tree.configure(yscrollcommand=m_scroll.set)
        self.my_listings_tree.pack(side="left", fill="both", expand=True)
        m_scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)
        self.my_listings_tree.bind(
            "<Control-a>",
            lambda _e: (self.my_listings_tree.selection_set(self.my_listings_tree.get_children()), "break")[1],
        )
        self.my_listings_tree.bind(
            "<Control-A>",
            lambda _e: (self.my_listings_tree.selection_set(self.my_listings_tree.get_children()), "break")[1],
        )

        # Action Row
        act = tk.Frame(self.listings_tab_frame, bg=COLORS["bg"], pady=8)
        act.pack(fill="x")

        make_button(
            act,
            "Audit All Stale",
            self._audit_stale_my_listings,
            variant="primary",
            size="sm",
        ).pack(side="left", padx=(0, 6))

        make_button(
            act,
            "Audit Entire Shop",
            self._audit_all_my_listings,
            variant="secondary",
            size="sm",
        ).pack(side="left", padx=(0, 6))

        make_button(
            act,
            "Re-price Selected in Queue",
            self._reprice_selected_my_listing,
            variant="success",
            size="sm",
        ).pack(side="left", padx=(0, 6))

        make_button(
            act,
            "Copy Item Name",
            self._copy_selected_my_listing_name,
            variant="secondary",
            size="sm",
        ).pack(side="left", padx=(0, 6))

        make_button(
            act,
            "Clear Sold Log",
            self._clear_sold_history,
            variant="secondary",
            size="sm",
        ).pack(side="right")

        # Recently Sold / Removed Panel
        sold_hdr = tk.Frame(self.listings_tab_frame, bg=COLORS["bg"])
        sold_hdr.pack(fill="x", pady=(2, 4))
        tk.Label(
            sold_hdr,
            text="RECENTLY SOLD / REMOVED SINCE LAST REFRESH",
            bg=COLORS["bg"],
            fg=COLORS["green"],
            font=("Segoe UI Semibold", 8),
        ).pack(side="left")
        self.sold_summary_lbl = tk.Label(
            sold_hdr,
            text="",
            bg=COLORS["bg"],
            fg=COLORS["gold"],
            font=("Segoe UI Semibold", 8),
        )
        self.sold_summary_lbl.pack(side="right")

        make_button(
            sold_hdr,
            "Export CSV",
            self._export_sold_csv,
            variant="ghost",
            size="sm",
        ).pack(side="right", padx=(6, 8))

        for tf in ("All", "7d", "Today"):
            btn = make_button(
                sold_hdr,
                tf,
                lambda t=tf: self._set_sold_timeframe(t),
                variant="primary" if tf == self._sold_timeframe else "ghost",
                size="sm",
            )
            btn.pack(side="right", padx=(0, 4))
            self._sold_tf_btns[tf] = btn

        self.sold_wrap = tk.Frame(
            self.listings_tab_frame,
            bg=COLORS["panel"],
            height=135,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        self.sold_wrap.pack(fill="x")
        self.sold_wrap.pack_propagate(False)

        self.sold_tree = ttk.Treeview(
            self.sold_wrap,
            columns=("item", "price", "tab", "detected"),
            show="headings",
            height=4,
        )
        for cid, heading, width, anchor, stretch in [
            ("item", "Sold / Removed Item", 360, "w", True),
            ("price", "Was Listed At", 120, "e", False),
            ("tab", "Tab", 130, "center", False),
            ("detected", "Detected", 90, "center", False),
        ]:
            self.sold_tree.heading(cid, text=heading)
            self.sold_tree.column(cid, width=width, minwidth=60, anchor=anchor, stretch=stretch)
        self.sold_tree.tag_configure("sold_row", foreground=COLORS["green"])

        s_scroll = ttk.Scrollbar(
            self.sold_wrap,
            orient="vertical",
            command=self.sold_tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.sold_tree.configure(yscrollcommand=s_scroll.set)
        self.sold_tree.pack(side="left", fill="both", expand=True)
        s_scroll.pack(side="right", fill="y", padx=(0, 2), pady=2)

    def _switch_tab(self, tab_name: str) -> None:
        self._active_tab = tab_name
        if tab_name == "listings":
            self.queue_tab_frame.pack_forget()
            self.listings_tab_frame.pack(fill="both", expand=True)
            self._style_tab_btn(self.tab_queue_btn, active=False)
            self._style_tab_btn(self.tab_listings_btn, active=True)
            if not self.my_listings and (self.config.account_name or self.config.poesessid):
                self._refresh_my_listings_async()
        else:
            self.listings_tab_frame.pack_forget()
            self.queue_tab_frame.pack(fill="both", expand=True)
            self._style_tab_btn(self.tab_queue_btn, active=True)
            self._style_tab_btn(self.tab_listings_btn, active=False)

    @staticmethod
    def _style_tab_btn(btn: tk.Button, active: bool) -> None:
        bg = COLORS["gold"] if active else COLORS["card"]
        hover = COLORS["gold_hover"] if active else COLORS["card_hover"]
        fg = "#0d1016" if active else COLORS["text"]
        border = COLORS["gold"] if active else COLORS["border_bright"]
        btn._normal_bg = bg  # type: ignore[attr-defined]
        btn._hover_bg = hover  # type: ignore[attr-defined]
        btn.configure(bg=bg, activebackground=hover, fg=fg, highlightbackground=border)

    def _set_listings_progress(self, msg: str, color: str = COLORS["amber"]) -> None:
        self._set_status(msg)
        if hasattr(self, "my_listings_summary_lbl"):
            self.my_listings_summary_lbl.configure(text=msg, fg=color)

    def _finish_listings_refresh(self) -> None:
        self._refreshing_listings = False
        if hasattr(self, "refresh_listings_btn"):
            self.refresh_listings_btn.configure(text="↻ Refresh My Listings", state="normal")

    def _refresh_my_listings_async(self) -> None:
        if self._refreshing_listings:
            return
        self._refreshing_listings = True
        acct_input = self.my_account_var.get().strip()
        if hasattr(self, "refresh_listings_btn"):
            self.refresh_listings_btn.configure(text="Refreshing...", state="disabled")
        self._set_listings_progress("Refreshing live listings from poe2trade...", COLORS["amber"])

        def _task() -> None:
            try:
                acct = acct_input
                if not acct:
                    detected = self.client.detect_account_name(
                        status_cb=lambda msg: self.root.after(0, self._set_listings_progress, msg)
                    )
                    acct = detected or ""
                if not acct:
                    self.root.after(
                        0,
                        self._set_listings_progress,
                        "Enter your PoE Account (Name#1234) or add POESESSID in Settings.",
                        COLORS["red"],
                    )
                    return
                if acct != self.config.account_name:
                    self.config.account_name = acct
                    self.config.save()
                total, listings, url = self.client.fetch_my_listings(
                    acct,
                    max_items=40,
                    status_cb=lambda msg: self.root.after(0, self._set_listings_progress, msg),
                )
                all_live_ids = list(self.client.last_my_listing_ids)
                self.root.after(0, self._apply_my_listings, acct, total, listings, url, all_live_ids)
            except TradeAPIError as exc:
                self.root.after(
                    0, self._set_listings_progress, f"Refresh failed: {exc}", COLORS["red"]
                )
            except Exception as exc:  # pragma: no cover
                self.root.after(
                    0, self._set_listings_progress, f"Refresh error: {exc}", COLORS["red"]
                )
            finally:
                self.root.after(0, self._finish_listings_refresh)

        threading.Thread(target=_task, daemon=True).start()

    def _apply_my_listings(
        self,
        acct: str,
        total: int,
        listings: List[MyListing],
        url: str,
        all_live_ids: Optional[List[str]] = None,
    ) -> None:
        self.my_account_var.set(acct)
        self.my_listings = listings
        self.my_listings_by_id = {m.listing_id: m for m in listings}
        self.my_listings_url = url
        self.tab_listings_btn.configure(text=f"My Listings ({total})")

        for iid in self.my_listings_tree.get_children():
            self.my_listings_tree.delete(iid)

        stale_count = 0
        for ml in listings:
            hrs = _age_hours(ml.indexed)
            is_stale = hrs is not None and hrs >= float(self.config.stale_hours)
            if is_stale:
                stale_count += 1
            health = f"Stale (>{self.config.stale_hours}h) ⚠" if is_stale else "Fresh"
            tag = "stale_row" if is_stale else f"rarity_{ml.rarity.lower()}"
            if tag not in ("stale_row",) and ml.rarity.lower() not in RARITY_COLORS:
                tag = "rarity_normal"
            self.my_listings_tree.insert(
                "",
                "end",
                iid=ml.listing_id,
                values=(
                    ml.display_name,
                    ml.price_label,
                    ml.stash_name,
                    ml.listing_type_label,
                    _relative_age(ml.indexed),
                    health,
                ),
                tags=(tag,),
            )

        if self._listings_sort[0]:
            self._sort_my_listings_by(self._listings_sort[0], toggle=False)

        # Diff against previous snapshot to detect genuinely sold items (2-poll confirmed)
        snap_rows = [
            {
                "listing_id": ml.listing_id,
                "item_id": ml.item_id,
                "display_name": ml.display_name,
                "base_type": ml.base_type,
                "item_level": ml.item_level,
                "indexed": ml.indexed,
                "amount": ml.amount,
                "currency": ml.currency,
                "stash_name": ml.stash_name,
            }
            for ml in listings
        ]
        newly_sold, full_sold = diff_and_save_listings_snapshot(
            self.config.league,
            acct,
            snap_rows,
            all_live_ids=all_live_ids,
            total_live=total,
            confirm_misses=2,
        )
        self.sold_history = full_sold
        self._render_sold_history()

        pending_cnt = len(load_listings_snapshot().get("pending_missing", {}))
        if pending_cnt > 0:
            self._schedule_sold_verify_check()
        else:
            self._cancel_sold_verify_check()

        now_lbl = datetime.now().strftime("%H:%M:%S")
        summary = f"{total} Live  ·  {stale_count} Stale (>{self.config.stale_hours}h)  ·  Updated {now_lbl}"
        if newly_sold:
            summary += f"  ·  {len(newly_sold)} Sold!"
            if self.config.play_high_value_sound and winsound is not None:
                try:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
            try:
                SoldToast(self, newly_sold)
            except tk.TclError:
                pass
        self.my_listings_summary_lbl.configure(
            text=summary,
            fg=COLORS["green"] if newly_sold else COLORS["gold"],
        )
        self._set_status(
            f"Loaded {len(listings)} of {total} live listings for {acct}"
            + (f" — {len(newly_sold)} sold since last check!" if newly_sold else "")
        )

    def _set_sold_timeframe(self, tf: str) -> None:
        self._sold_timeframe = tf
        for key, btn in self._sold_tf_btns.items():
            if key == tf:
                bg, hbg, fg, border = COLORS["gold"], COLORS["gold_hover"], "#0d1016", COLORS["gold"]
            else:
                bg, hbg, fg, border = COLORS["panel"], COLORS["card"], COLORS["text"], COLORS["border"]
            btn._normal_bg = bg  # type: ignore[attr-defined]
            btn._hover_bg = hbg  # type: ignore[attr-defined]
            btn.configure(bg=bg, activebackground=hbg, fg=fg, highlightbackground=border)
        self._render_sold_history()

    def _filtered_sold_history(self) -> List[Dict[str, object]]:
        if self._sold_timeframe == "All":
            return list(self.sold_history)
        now_dt = datetime.now()
        if self._sold_timeframe == "Today":
            cutoff = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        else:  # 7d
            cutoff = now_dt - timedelta(days=7)

        filtered: List[Dict[str, object]] = []
        for row in self.sold_history:
            iso = str(row.get("sold_at_iso") or "")
            if not iso:
                # Legacy entries without full ISO timestamp count toward Today/7d if from current session
                filtered.append(row)
                continue
            try:
                dt = datetime.fromisoformat(iso)
                if dt >= cutoff:
                    filtered.append(row)
            except ValueError:
                filtered.append(row)
        return filtered

    def _render_sold_history(self) -> None:
        if not hasattr(self, "sold_tree"):
            return
        for iid in self.sold_tree.get_children():
            self.sold_tree.delete(iid)
        rows = self._filtered_sold_history()
        total_ex = 0.0
        for row in rows:
            amt = float(row.get("amount", 0.0) or 0.0)
            cur = str(row.get("currency", ""))
            rate = float(self.config.currency_rates.get(cur.lower(), 0.0))
            total_ex += amt * rate
            amt_s = int(amt) if amt.is_integer() else round(amt, 2)
            pstr = f"{amt_s} {cur}" if amt > 0 and cur else "—"
            self.sold_tree.insert(
                "",
                "end",
                values=(
                    str(row.get("display_name", "")),
                    pstr,
                    str(row.get("stash_name", "—")),
                    str(row.get("detected_at", "")),
                ),
                tags=("sold_row",),
            )
        div_r = float(self.config.currency_rates.get("divine", 120.0))
        if rows:
            self.sold_summary_lbl.configure(
                text=f"{self._sold_timeframe}: {len(rows)} sold  ·  Est. ~{format_compact_ex(total_ex, div_r)}"
            )
        elif self.sold_history:
            self.sold_summary_lbl.configure(text=f"No sales in {self._sold_timeframe} window")
        else:
            self.sold_summary_lbl.configure(text="No sold items detected yet (refresh again later)")

    def _export_sold_csv(self) -> None:
        rows = self._filtered_sold_history()
        if not rows:
            self._set_status("No sold items to export.")
            return
        self._modal_open = True
        self._enforce_win32_topmost(False)
        try:
            path_str = filedialog.asksaveasfilename(
                parent=self.root,
                title="Export Sold Listings History",
                defaultextension=".csv",
                initialfile=f"poe2_sold_history_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
                filetypes=[("CSV files", "*.csv")],
            )
        finally:
            self._modal_open = False
            if self.config.compact_mode or self.config.always_on_top:
                self._enforce_win32_topmost(True)
        if not path_str:
            return
        with Path(path_str).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Item", "Amount", "Currency", "Stash Tab", "Detected At", "Sold Timestamp"])
            for r in rows:
                writer.writerow(
                    [
                        r.get("display_name", ""),
                        r.get("amount", ""),
                        r.get("currency", ""),
                        r.get("stash_name", ""),
                        r.get("detected_at", ""),
                        r.get("sold_at_iso", ""),
                    ]
                )
        self._set_status(f"Exported {len(rows)} sold items to {Path(path_str).name}")

    def _schedule_periodic_listings_refresh(self) -> None:
        if self._listings_refresh_after_id is not None:
            try:
                self.root.after_cancel(self._listings_refresh_after_id)
            except tk.TclError:
                pass
            self._listings_refresh_after_id = None
        if not self.config.auto_refresh_listings:
            return
        mins = max(5, min(240, int(getattr(self.config, "listings_refresh_minutes", 15) or 15)))
        self._listings_refresh_after_id = self.root.after(
            mins * 60 * 1000, self._periodic_listings_refresh_tick
        )

    def _periodic_listings_refresh_tick(self) -> None:
        self._listings_refresh_after_id = None
        if not self.config.auto_refresh_listings:
            return
        if (self.config.account_name or self.config.poesessid) and not self._refreshing_listings:
            self._refresh_my_listings_async()
        self._schedule_periodic_listings_refresh()

    def _cancel_sold_verify_check(self) -> None:
        if self._sold_verify_after_id is not None:
            try:
                self.root.after_cancel(self._sold_verify_after_id)
            except tk.TclError:
                pass
            self._sold_verify_after_id = None

    def _schedule_sold_verify_check(self) -> None:
        """Schedule a single 45s follow-up check to confirm potential sales and filter API blips."""
        self._cancel_sold_verify_check()
        self._sold_verify_after_id = self.root.after(45_000, self._sold_verify_tick)

    def _sold_verify_tick(self) -> None:
        self._sold_verify_after_id = None
        if (self.config.account_name or self.config.poesessid) and not self._refreshing_listings:
            self._refresh_my_listings_async()

    def _clear_sold_history(self) -> None:
        self._cancel_sold_verify_check()
        self.sold_history = []
        snap_rows = [
            {
                "listing_id": ml.listing_id,
                "item_id": ml.item_id,
                "display_name": ml.display_name,
                "base_type": ml.base_type,
                "item_level": ml.item_level,
                "indexed": ml.indexed,
                "amount": ml.amount,
                "currency": ml.currency,
                "stash_name": ml.stash_name,
            }
            for ml in self.my_listings
        ]
        from .config import LISTINGS_SNAPSHOT_PATH

        try:
            LISTINGS_SNAPSHOT_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        if snap_rows and self.config.account_name:
            diff_and_save_listings_snapshot(
                self.config.league,
                self.config.account_name,
                snap_rows,
                all_live_ids=list(self.client.last_my_listing_ids) or None,
            )
        self._render_sold_history()
        self._set_status("Cleared sold items history.")

    def _open_my_listings_url(self) -> None:
        if not self.my_listings_url:
            self._set_status("Click Refresh My Listings first to generate your poe2trade link.")
            return
        webbrowser.open(self.my_listings_url)

    def _copy_selected_my_listing_name(self) -> None:
        sel = self.my_listings_tree.selection()
        if not sel:
            return
        ml = self.my_listings_by_id.get(sel[0])
        if ml:
            self._write_clipboard(ml.name)
            self._set_status(f"Copied '{ml.name}' to clipboard (paste into PoE 2 stash search!)")

    def _queue_my_listings_for_audit(self, targets: List[MyListing], source_label: str) -> None:
        if not targets:
            self._set_status(f"No {source_label} found to audit.")
            return
        batch: List[Tuple[ParsedItem, MyListing]] = []
        for ml in targets:
            parsed = parsed_item_from_my_listing(ml)
            if parsed:
                batch.append((parsed, ml))
        if not batch:
            self._set_status(f"Could not parse any {source_label} for re-pricing.")
            return
        self._switch_tab("queue")
        first_entry: Optional[QueueEntry] = None
        for parsed, ml in batch:
            entry = self.ingest_parsed_item(
                parsed,
                listed_amount=ml.amount,
                listed_currency=ml.currency,
                listed_stash=ml.stash_name,
            )
            if first_entry is None:
                first_entry = entry
        if first_entry is not None:
            self._select_entry(first_entry.entry_id)
        self._set_status(
            f"Auditing {len(batch)} {source_label} in Queue — click 'Skip Fair' once priced to focus only on items needing changes."
        )

    def _audit_stale_my_listings(self) -> None:
        if not self.my_listings:
            self._set_status("Click '↻ Refresh My Listings' first to load your shop.")
            return
        stale = [
            ml
            for ml in self.my_listings
            if (_age_hours(ml.indexed) or 0.0) >= float(self.config.stale_hours)
        ]
        if not stale:
            self._set_status(f"No stale listings (>{self.config.stale_hours}h) to audit right now.")
            return
        self._queue_my_listings_for_audit(stale, f"stale listing(s) (>{self.config.stale_hours}h)")

    def _audit_all_my_listings(self) -> None:
        if not self.my_listings:
            self._set_status("Click '↻ Refresh My Listings' first to load your shop.")
            return
        self._queue_my_listings_for_audit(list(self.my_listings), "shop listing(s)")

    def _reprice_selected_my_listing(self) -> None:
        sel = self.my_listings_tree.selection()
        if not sel:
            self._set_status("Select one or more of your listings first.")
            return
        targets = [self.my_listings_by_id[lid] for lid in sel if lid in self.my_listings_by_id]
        self._queue_my_listings_for_audit(targets, "selected listing(s)")

    # ------------------------------------------------------------------
    # Queue & Inspector Rendering
    # ------------------------------------------------------------------
    def _row_values(self, entry: QueueEntry) -> Tuple[str, ...]:
        div_rate = float(self.config.currency_rates.get("divine", 120.0) or 120.0)
        price_str = entry.estimate.format_display(div_rate) if entry.estimate else "—"
        if entry.estimate and entry.listed_amount > 0 and entry.listed_currency:
            delta = compute_reprice_delta(
                entry.listed_amount, entry.listed_currency, entry.estimate, self.config
            )
            if delta:
                price_str = f"{price_str} ({delta['short_tag']})"
        range_str = entry.estimate.format_range(div_rate) if entry.estimate else "—"
        comps_str = str(entry.search_result.total_matches) if entry.search_result else "—"
        tier_str = get_value_tier(entry.estimate, self.config)[0] if entry.estimate else "—"
        done_str = "✓" if entry.done else ""
        return (
            str(entry.entry_id),
            entry.item.display_name,
            tier_str,
            price_str,
            range_str,
            comps_str,
            entry.status,
            done_str,
        )

    def _row_tags(self, entry: QueueEntry) -> Tuple[str, ...]:
        if entry.done:
            return ("done_row",)
        if entry.status == "Error":
            return ("error_row",)
        if entry.estimate:
            tier, _, _ = get_value_tier(entry.estimate, self.config)
            if tier == "BIG HIT":
                return ("tier_bighit",)
            if tier == "GOOD":
                return ("tier_good",)
        rkey = entry.item.rarity.lower()
        return (f"rarity_{rkey}" if rkey in RARITY_COLORS else "rarity_normal",)

    def _insert_queue_row(self, entry: QueueEntry) -> None:
        self.queue_tree.insert(
            "",
            "end",
            iid=str(entry.entry_id),
            values=self._row_values(entry),
            tags=self._row_tags(entry),
        )
        self.queue_tree.see(str(entry.entry_id))

    @staticmethod
    def _update_sort_headers(
        tree: ttk.Treeview,
        base_headings: Dict[str, str],
        active_col: Optional[str],
        descending: bool,
    ) -> None:
        arrow = " ▼" if descending else " ▲"
        for cid, label in base_headings.items():
            tree.heading(cid, text=f"{label}{arrow}" if cid == active_col else label)

    def _sort_queue_by(self, col: str, *, toggle: bool = True) -> None:
        prev_col, prev_desc = self._queue_sort
        if toggle:
            if prev_col == col:
                desc = not prev_desc
            else:
                # Numeric/value columns default to highest-first; text/# default to ascending
                desc = col in ("tier", "price", "range", "comps")
        else:
            desc = prev_desc
        self._queue_sort = (col, desc)

        tier_rank = {"BIG HIT": 4, "GOOD": 3, "MID": 2, "DUMP": 1}

        def _key(entry: QueueEntry):
            if col == "idx":
                return entry.entry_id
            if col == "item":
                return entry.item.display_name.lower()
            if col == "tier":
                if not entry.estimate:
                    return -1
                return tier_rank.get(get_value_tier(entry.estimate, self.config)[0], 0)
            if col == "price":
                if not entry.estimate:
                    return -1.0
                return entry.estimate.suggested_exalted * max(1, entry.estimate.stack_size)
            if col == "range":
                return entry.estimate.median_exalted if entry.estimate else -1.0
            if col == "comps":
                return entry.search_result.total_matches if entry.search_result else -1
            if col == "status":
                return entry.status.lower()
            if col == "done":
                return 1 if entry.done else 0
            return entry.entry_id

        self.entries.sort(key=_key, reverse=desc)
        for pos, entry in enumerate(self.entries):
            iid = str(entry.entry_id)
            if self.queue_tree.exists(iid):
                self.queue_tree.move(iid, "", pos)
        self._update_sort_headers(self.queue_tree, self._queue_headings, col, desc)

    def _sort_my_listings_by(self, col: str, *, toggle: bool = True) -> None:
        prev_col, prev_desc = self._listings_sort
        if toggle:
            if prev_col == col:
                desc = not prev_desc
            else:
                desc = col in ("price", "age", "health")
        else:
            desc = prev_desc
        self._listings_sort = (col, desc)
        rates = self.config.currency_rates

        def _key(ml: MyListing):
            if col == "item":
                return ml.display_name.lower()
            if col == "price":
                return ml.amount * float(rates.get(ml.currency.lower(), 1.0)) if ml.amount > 0 else -1.0
            if col == "tab":
                return ml.stash_name.lower()
            if col == "method":
                return ml.listing_type_label.lower()
            if col == "age":
                hrs = _age_hours(ml.indexed)
                return hrs if hrs is not None else -1.0
            if col == "health":
                hrs = _age_hours(ml.indexed)
                return 1 if (hrs is not None and hrs >= float(self.config.stale_hours)) else 0
            return ml.display_name.lower()

        self.my_listings.sort(key=_key, reverse=desc)
        for pos, ml in enumerate(self.my_listings):
            if self.my_listings_tree.exists(ml.listing_id):
                self.my_listings_tree.move(ml.listing_id, "", pos)
        self._update_sort_headers(self.my_listings_tree, self._listings_headings, col, desc)

    def _sort_comps_by(self, col: str, *, toggle: bool = True) -> None:
        entry = self._current_entry()
        if not entry or not entry.search_result:
            return
        prev_col, prev_desc = self._comps_sort
        if toggle:
            if prev_col == col:
                desc = not prev_desc
            else:
                desc = col in ("ilvl",)
        else:
            desc = prev_desc
        self._comps_sort = (col, desc)
        rates = self.config.currency_rates

        def _key(listing):
            if col == "price":
                return listing.amount * float(rates.get(listing.currency.lower(), 1.0))
            if col == "seller":
                return listing.account_name.lower()
            if col == "age":
                hrs = _age_hours(listing.indexed)
                return hrs if hrs is not None else 1e9
            if col == "ilvl":
                return listing.item_level or 0
            return 0

        ordered = sorted(entry.search_result.listings, key=_key, reverse=desc)
        self._populate_comps_tree(ordered)
        self._update_sort_headers(self.comps_tree, self._comps_headings, col, desc)

    def _populate_comps_tree(self, listings: List[TradeListing]) -> None:
        self._comps_by_iid.clear()
        self._comps_order = list(listings)
        for iid in self.comps_tree.get_children():
            self.comps_tree.delete(iid)
        for r_idx, listing in enumerate(listings):
            amt = int(listing.amount) if listing.amount.is_integer() else round(listing.amount, 2)
            iid = f"comp_{r_idx}"
            self._comps_by_iid[iid] = listing
            self.comps_tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    f"{amt} {listing.currency}",
                    listing.account_name,
                    _relative_age(listing.indexed),
                    listing.item_level or "—",
                ),
                tags=("odd_row" if r_idx % 2 else "even_row",),
            )

    def _close_context_popup(self) -> None:
        if self._context_popup is not None:
            try:
                if self._context_popup.winfo_exists():
                    self._context_popup.destroy()
            except tk.TclError:
                pass
            self._context_popup = None

    def _show_context_popup(
        self,
        x_root: int,
        y_root: int,
        items: List[Optional[Tuple[str, object, bool]]],
    ) -> None:
        """Display a dark borderless topmost context menu that never falls behind Pin Top."""
        self._close_context_popup()

        popup = tk.Toplevel(self.root)
        self._context_popup = popup
        popup.withdraw()
        popup.overrideredirect(True)
        popup.configure(bg=COLORS["border_bright"])
        popup.attributes("-topmost", True)

        inner = tk.Frame(popup, bg=COLORS["card"], padx=4, pady=4)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        def _invoke(cmd) -> None:
            self._close_context_popup()
            if callable(cmd):
                cmd()

        for entry in items:
            if entry is None:
                tk.Frame(inner, bg=COLORS["border"], height=1).pack(fill="x", padx=6, pady=4)
                continue
            label, cmd, enabled = entry
            if enabled:
                btn = tk.Label(
                    inner,
                    text=label,
                    bg=COLORS["card"],
                    fg=COLORS["text"],
                    font=("Segoe UI", 9),
                    anchor="w",
                    padx=12,
                    pady=5,
                    cursor="hand2",
                )
                btn.pack(fill="x")
                btn.bind(
                    "<Enter>",
                    lambda _e, b=btn: b.configure(bg="#273552", fg=COLORS["gold_bright"]),
                )
                btn.bind(
                    "<Leave>",
                    lambda _e, b=btn: b.configure(bg=COLORS["card"], fg=COLORS["text"]),
                )
                btn.bind("<Button-1>", lambda _e, c=cmd: _invoke(c))
            else:
                lbl = tk.Label(
                    inner,
                    text=label,
                    bg=COLORS["card"],
                    fg=COLORS["muted"],
                    font=("Segoe UI", 9),
                    anchor="w",
                    padx=12,
                    pady=5,
                )
                lbl.pack(fill="x")

        popup.update_idletasks()
        pw = popup.winfo_reqwidth()
        ph = popup.winfo_reqheight()
        area = None
        if sys.platform == "win32":
            try:
                area = get_monitor_work_area(self.root.winfo_id())
            except Exception:
                area = None
        if area:
            left, top, right, bottom = area
        else:
            left, top = 0, 0
            right = self.root.winfo_screenwidth()
            bottom = self.root.winfo_screenheight()

        px = max(left + 4, min(int(x_root), right - pw - 6))
        py = max(top + 4, min(int(y_root), bottom - ph - 6))
        popup.geometry(f"{pw}x{ph}+{px}+{py}")
        popup.deiconify()
        popup.update()

        if sys.platform == "win32":
            try:
                position_popup_topmost(popup.winfo_id(), px, py)
            except Exception:
                pass
        popup.lift()
        popup.focus_force()
        popup.bind("<Escape>", lambda _e: self._close_context_popup())

        def _arm_focus_out() -> None:
            if self._context_popup is popup:
                try:
                    if popup.winfo_exists():
                        popup.bind(
                            "<FocusOut>",
                            lambda e: self._close_context_popup() if e.widget is popup else None,
                        )
                except tk.TclError:
                    pass

        self.root.after(80, _arm_focus_out)

    def _open_item_inspect_dialog(
        self,
        *,
        your_entry: Optional[QueueEntry],
        comparables: Optional[List[TradeListing]] = None,
        comp_index: int = 0,
        mode: str = "single_yours",
    ) -> None:
        self._close_context_popup()
        if self._inspect_dialog is not None:
            try:
                if self._inspect_dialog.winfo_exists():
                    self._inspect_dialog.destroy()
            except tk.TclError:
                pass
            self._inspect_dialog = None

        dlg = ItemInspectDialog(
            self,
            your_entry=your_entry,
            comparables=comparables,
            comp_index=comp_index,
            mode=mode,
        )
        self._inspect_dialog = dlg

    def _on_queue_right_click(self, event: tk.Event) -> None:
        row_id = self.queue_tree.identify_row(event.y)
        if not row_id:
            return
        try:
            eid = int(row_id)
        except ValueError:
            return

        current_sel = self.queue_tree.selection()
        if row_id not in current_sel:
            self._select_entry(eid)
        else:
            self._selected_entry_id = eid
            self.queue_tree.focus(row_id)

        selected = self._selected_entries()
        if not selected:
            return

        if len(selected) > 1:
            n = len(selected)
            has_any_est = any(e.estimate is not None for e in selected)
            self._show_context_popup(
                event.x_root,
                event.y_root,
                [
                    (f"Mark {n} Selected Done ✓", self._mark_done_and_next, True),
                    (f"Mark {n} Selected Undone", self._mark_selected_undone, True),
                    (f"Re-check {n} Selected", self._recheck_selected, True),
                    None,
                    (
                        f"Nudge {n} Selected Prices -10%",
                        lambda: self._nudge_selected_batch(delta_pct=-10.0),
                        has_any_est,
                    ),
                    (
                        f"Nudge {n} Selected Prices +10%",
                        lambda: self._nudge_selected_batch(delta_pct=10.0),
                        has_any_est,
                    ),
                    (f"Copy Price Summary ({n} items)", self._copy_batch_summary, has_any_est),
                    (f"Export {n} Selected to CSV", self._export_csv, True),
                    None,
                    (f"Remove {n} Selected", self._remove_selected, True),
                ],
            )
            return

        entry = selected[0]
        comps = list(self._comps_order) if self._comps_order else (
            list(entry.search_result.listings) if entry.search_result else []
        )
        self._show_context_popup(
            event.x_root,
            event.y_root,
            [
                (
                    "Inspect Item",
                    lambda e=entry, c=comps: self._open_item_inspect_dialog(
                        your_entry=e, comparables=c, comp_index=0, mode="single_yours"
                    ),
                    True,
                ),
                (
                    "Compare Side-by-Side with Top Comparable",
                    lambda e=entry, c=comps: self._open_item_inspect_dialog(
                        your_entry=e, comparables=c, comp_index=0, mode="compare"
                    ),
                    bool(comps),
                ),
                None,
                (
                    "Copy Item Name (Stash Search)",
                    self._copy_selected_name,
                    True,
                ),
                (
                    "Copy Suggested Price",
                    lambda: self._copy_selected_price("number"),
                    entry.estimate is not None,
                ),
                (
                    "Mark as Undone" if entry.done else "Mark Done ✓ & Copy Next",
                    self._mark_selected_undone if entry.done else self._mark_done_and_next,
                    True,
                ),
                ("Re-check Price", self._recheck_selected, True),
                (
                    "Open on poe2trade ↗",
                    self._open_selected_trade_url,
                    bool(entry.search_result and entry.search_result.trade_url),
                ),
                None,
                ("Remove from Queue", self._remove_selected, True),
            ],
        )

    def _on_comps_double_click(self, event: tk.Event) -> None:
        row_id = self.comps_tree.identify_row(event.y)
        if not row_id or row_id not in self._comps_by_iid:
            return
        entry = self._current_entry()
        if not entry:
            return
        listing = self._comps_by_iid[row_id]
        idx = self._comps_order.index(listing) if listing in self._comps_order else 0
        self._open_item_inspect_dialog(
            your_entry=entry,
            comparables=self._comps_order,
            comp_index=idx,
            mode="compare",
        )

    def _on_comps_right_click(self, event: tk.Event) -> None:
        row_id = self.comps_tree.identify_row(event.y)
        if not row_id or row_id not in self._comps_by_iid:
            return
        self.comps_tree.selection_set(row_id)
        self.comps_tree.focus(row_id)
        entry = self._current_entry()
        if not entry:
            return
        listing = self._comps_by_iid[row_id]
        idx = self._comps_order.index(listing) if listing in self._comps_order else 0

        self._show_context_popup(
            event.x_root,
            event.y_root,
            [
                (
                    "Compare Side-by-Side with Your Item",
                    lambda e=entry, c=list(self._comps_order), i=idx: self._open_item_inspect_dialog(
                        your_entry=e, comparables=c, comp_index=i, mode="compare"
                    ),
                    True,
                ),
                (
                    "Inspect Comparable Item",
                    lambda e=entry, c=list(self._comps_order), i=idx: self._open_item_inspect_dialog(
                        your_entry=e, comparables=c, comp_index=i, mode="single_comp"
                    ),
                    True,
                ),
                None,
                (
                    "Open Search on poe2trade ↗",
                    self._open_selected_trade_url,
                    bool(entry.search_result and entry.search_result.trade_url),
                ),
            ],
        )

    def _refresh_entry_ui(self, entry_id: int) -> None:
        entry = self.entries_by_id.get(entry_id)
        if not entry:
            return
        iid = str(entry_id)
        if self.queue_tree.exists(iid):
            self.queue_tree.item(iid, values=self._row_values(entry), tags=self._row_tags(entry))
        if self._selected_entry_id == entry_id:
            self._render_inspector(entry)
            self._render_hud(entry)
        self._update_totals()

    def _select_entry(self, entry_id: int) -> None:
        self._selected_entry_id = entry_id
        iid = str(entry_id)
        self._programmatic_select = True
        try:
            if self.queue_tree.exists(iid):
                self.queue_tree.selection_set(iid)
                self.queue_tree.focus(iid)
                self.queue_tree.see(iid)
        finally:
            self._programmatic_select = False
        entry = self.entries_by_id.get(entry_id)
        if entry:
            self._render_inspector(entry)
            self._render_hud(entry)
        self._refresh_selection_ui()

    def _select_all_queue(self, _event=None) -> str:
        children = self.queue_tree.get_children()
        if children:
            self.queue_tree.selection_set(children)
            self._on_queue_select()
        return "break"

    def _selected_entries(self) -> List[QueueEntry]:
        """Return all selected QueueEntry objects in display order (falling back to current entry)."""
        sel = self.queue_tree.selection()
        entries: List[QueueEntry] = []
        for iid in sel:
            try:
                eid = int(iid)
            except ValueError:
                continue
            entry = self.entries_by_id.get(eid)
            if entry is not None:
                entries.append(entry)
        if not entries:
            cur = self._current_entry()
            if cur is not None:
                entries.append(cur)
        return entries

    def _refresh_selection_ui(self) -> None:
        """Update batch count badge and action button labels based on multi-selection."""
        sel_entries = [
            self.entries_by_id[int(iid)]
            for iid in self.queue_tree.selection()
            if iid.isdigit() and int(iid) in self.entries_by_id
        ]
        n = len(sel_entries)
        if n > 1:
            sel_ex = sum(
                (e.estimate.suggested_exalted * e.estimate.stack_size)
                for e in sel_entries
                if e.estimate is not None
            )
            div_rate = float(self.config.currency_rates.get("divine", 120.0) or 120.0)
            val_part = f" (~{format_compact_ex(sel_ex, divine_rate=div_rate)})" if sel_ex > 0 else ""
            if hasattr(self, "queue_sel_badge_lbl"):
                self.queue_sel_badge_lbl.configure(text=f"·  {n} selected{val_part}")
            if hasattr(self, "q_done_btn"):
                self.q_done_btn.configure(text=f"Mark {n} Done ✓")
            if hasattr(self, "q_recheck_btn"):
                self.q_recheck_btn.configure(text=f"Re-check ({n})")
            if hasattr(self, "q_remove_btn"):
                self.q_remove_btn.configure(text=f"Remove ({n})")
            if hasattr(self, "q_export_btn"):
                self.q_export_btn.configure(text=f"Export CSV ({n})")
        else:
            if hasattr(self, "queue_sel_badge_lbl"):
                self.queue_sel_badge_lbl.configure(text="")
            if hasattr(self, "q_done_btn"):
                self.q_done_btn.configure(text="Done ✓ & Copy Next")
            if hasattr(self, "q_recheck_btn"):
                self.q_recheck_btn.configure(text="Re-check")
            if hasattr(self, "q_remove_btn"):
                self.q_remove_btn.configure(text="Remove")
            if hasattr(self, "q_export_btn"):
                self.q_export_btn.configure(text="Export CSV")

    def _on_queue_select(self, _event=None) -> None:
        sel = self.queue_tree.selection()
        if not sel:
            self._refresh_selection_ui()
            return
        focus_iid = self.queue_tree.focus()
        target_iid = focus_iid if focus_iid in sel else sel[-1]
        try:
            eid = int(target_iid)
        except ValueError:
            return
        self._selected_entry_id = eid
        entry = self.entries_by_id.get(eid)
        if entry:
            self._render_inspector(entry)
            self._render_hud(entry)
            if (
                not self._programmatic_select
                and len(sel) == 1
                and self.config.auto_copy_item_name
            ):
                self._copy_selected_name()
        self._refresh_selection_ui()

    def _render_inspector(self, entry: QueueEntry) -> None:
        item = entry.item
        rcolor = RARITY_COLORS.get(item.rarity.lower(), COLORS["text"])
        self.insp_accent.configure(bg=rcolor)
        self.insp_name_lbl.configure(text=item.display_name, fg=rcolor)

        meta_parts = [item.item_class, item.rarity]
        if item.item_level:
            meta_parts.append(f"iLvl {item.item_level}")
        if item.stack_size > 1:
            meta_parts.append(f"Stack ×{item.stack_size}")
        if item.waystone_tier:
            meta_parts.append(f"Tier {item.waystone_tier}")
        if item.corrupted:
            meta_parts.append("Corrupted")
        self.insp_meta_lbl.configure(text=" • ".join(meta_parts))

        craft_summary = item.open_affix_summary
        if craft_summary:
            craft_fg = COLORS["green"] if "Open" in craft_summary else COLORS["muted"]
            craft_bg = "#123426" if "Open" in craft_summary else COLORS["card"]
            self.insp_craft_lbl.configure(text=craft_summary, fg=craft_fg, bg=craft_bg)
        else:
            self.insp_craft_lbl.configure(text="", bg=COLORS["panel"])

        if entry.status == "Searching":
            self.insp_price_lbl.configure(text="Searching...", fg=COLORS["amber"])
            self.insp_conf_lbl.configure(text="", bg=COLORS["card"])
            self.insp_tier_lbl.configure(text="", bg=COLORS["card"])
            self.insp_conv_lbl.configure(text="")
            self.insp_range_lbl.configure(text="Querying official poe2trade API...")
            self.copy_num_btn.configure(text="Copy Price")
        elif entry.status == "Error":
            self.insp_price_lbl.configure(text="Lookup Error", fg=COLORS["red"])
            self.insp_conf_lbl.configure(text="Error", fg=COLORS["red"], bg="#3b1d20")
            self.insp_tier_lbl.configure(text="", bg=COLORS["card"])
            self.insp_conv_lbl.configure(text="")
            self.insp_range_lbl.configure(text=entry.error_message[:140])
            self.copy_num_btn.configure(text="Copy Price")
        elif entry.estimate:
            est = entry.estimate
            div_rate = float(self.config.currency_rates.get("divine", 120.0) or 120.0)
            self.insp_price_lbl.configure(text=est.format_display(div_rate), fg=COLORS["gold_bright"])
            conf_colors = {
                "High": (COLORS["green"], "#1b3a28"),
                "Medium": (COLORS["amber"], "#3d3118"),
                "Low": (COLORS["red"], "#3b1d20"),
            }
            cfg, cbg = conf_colors.get(est.confidence, (COLORS["muted"], COLORS["card"]))
            self.insp_conf_lbl.configure(text=f"{est.confidence} conf.", fg=cfg, bg=cbg)
            t_lbl, t_fg, t_bg = get_value_tier(est, self.config)
            self.insp_tier_lbl.configure(text=t_lbl, fg=t_fg, bg=t_bg)
            self.insp_conv_lbl.configure(text=format_currency_equivalents(est, self.config))
            range_extra = f"Range: {est.format_range(div_rate)} • {est.unique_sellers} unique sellers"
            if est.note:
                range_extra += f" • {est.note}"
            self.insp_range_lbl.configure(text=range_extra)
            self.copy_num_btn.configure(text=f"Copy Price ({est.paste_number})")
        else:
            self.insp_price_lbl.configure(text="No Comps", fg=COLORS["muted"])
            self.insp_conf_lbl.configure(text="0 matches", fg=COLORS["muted"], bg=COLORS["card"])
            self.insp_tier_lbl.configure(text="", bg=COLORS["card"])
            self.insp_conv_lbl.configure(text="")
            note = entry.search_result.note if entry.search_result else "Uncheck niche mods and click Re-check."
            self.insp_range_lbl.configure(text=note)
            self.copy_num_btn.configure(text="Copy Price")

        # Update Shop Reprice Delta Banner (only visible for Merchant Shop audit entries)
        if entry.listed_amount > 0 and entry.listed_currency:
            tab_prefix = f"Tab: {entry.listed_stash}  ·  " if entry.listed_stash and entry.listed_stash != "—" else ""
            listed_lbl = format_listed_price(entry.listed_amount, entry.listed_currency)
            delta = (
                compute_reprice_delta(
                    entry.listed_amount, entry.listed_currency, entry.estimate, self.config
                )
                if entry.estimate
                else None
            )
            if delta:
                div_rate = float(self.config.currency_rates.get("divine", 120.0) or 120.0)
                new_lbl = entry.estimate.format_display(div_rate) if entry.estimate else "—"
                act = delta["action"]
                fg = COLORS["amber"] if act == "lower" else (COLORS["green"] if act == "raise" else COLORS["muted"])
                bg = "#2b2212" if act == "lower" else ("#122e23" if act == "raise" else COLORS["panel"])
                self.insp_shop_lbl.configure(
                    text=f"{tab_prefix}Listed: {listed_lbl}  →  Now: {new_lbl} ({delta['guidance']})",
                    fg=fg,
                    bg=bg,
                )
            else:
                self.insp_shop_lbl.configure(
                    text=f"{tab_prefix}Currently listed at {listed_lbl}",
                    fg=COLORS["accent"],
                    bg="#182236",
                )
            if not self.insp_shop_lbl.winfo_manager():
                self.insp_shop_lbl.pack(fill="x", pady=(4, 0), before=self.price_cluster_canvas)
        else:
            if self.insp_shop_lbl.winfo_manager():
                self.insp_shop_lbl.pack_forget()

        # Rebuild mod checkboxes
        for child in self.mods_inner.winfo_children():
            child.destroy()
        self._mod_vars.clear()
        self.mods_canvas.yview_moveto(0)

        if not item.mods:
            tk.Label(
                self.mods_inner,
                text="Exact item search (no individual stat filters needed).",
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                font=("Segoe UI", 8),
            ).pack(anchor="w")
        else:
            for idx, mod in enumerate(item.mods):
                var = tk.BooleanVar(value=mod.enabled)
                self._mod_vars.append((idx, var))
                tags: List[str] = []
                if mod.affix_slot:
                    slot_lbl = "P" if mod.affix_slot == "prefix" else "S"
                    tags.append(f"{slot_lbl} {mod.tier}".strip())
                elif mod.tier:
                    tags.append(mod.tier)
                if mod.kind != "explicit":
                    tags.append(mod.kind)
                tag_suffix = f" [{' · '.join(tags)}]" if tags else ""
                cb = tk.Checkbutton(
                    self.mods_inner,
                    text=f"{mod.text}{tag_suffix}",
                    variable=var,
                    command=lambda m=mod, v=var: setattr(m, "enabled", v.get()),
                    bg=COLORS["panel"],
                    fg=COLORS["text"],
                    selectcolor=COLORS["card"],
                    activebackground=COLORS["panel"],
                    activeforeground=COLORS["gold"],
                    font=("Segoe UI", 8),
                    anchor="w",
                )
                cb.pack(fill="x", anchor="w")
                cb.bind("<MouseWheel>", self._on_mousewheel)

        self.mods_inner.update_idletasks()
        bbox = self.mods_canvas.bbox("all")
        if bbox:
            self.mods_canvas.configure(scrollregion=bbox)

        # Rebuild comparable listings table
        if entry.search_result:
            self._populate_comps_tree(entry.search_result.listings)
        else:
            self._populate_comps_tree([])
        self._render_price_cluster(entry)

    def _render_price_cluster(self, entry: Optional[QueueEntry]) -> None:
        """Draw a compact horizontal scatter of comparable prices vs outliers and suggested price."""
        if not hasattr(self, "price_cluster_canvas"):
            return
        c = self.price_cluster_canvas
        c.delete("all")
        w = max(120, c.winfo_width())
        h = max(18, c.winfo_height())

        if not entry or not entry.estimate or not entry.search_result or not entry.search_result.listings:
            c.create_text(
                w / 2,
                h / 2,
                text="Price cluster appears once comparable listings load",
                fill=COLORS["muted"],
                font=("Segoe UI", 7),
            )
            return

        rates = self.config.currency_rates
        vals: List[float] = []
        seen_accts = set()
        for listing in entry.search_result.listings:
            acct = listing.account_name.lower()
            if acct != "unknown" and acct in seen_accts:
                continue
            seen_accts.add(acct)
            rate = float(rates.get(listing.currency.lower(), 0.0) or 0.0)
            if rate > 0 and listing.amount > 0:
                vals.append(listing.amount * rate)

        if len(vals) < 2:
            c.create_text(
                w / 2,
                h / 2,
                text=f"{len(vals)} comparable listing",
                fill=COLORS["muted"],
                font=("Segoe UI", 7),
            )
            return

        vals.sort()
        skip = self.config.skip_outliers if len(vals) >= 4 else 0
        suggested_ex = entry.estimate.suggested_exalted
        all_pts = vals + ([suggested_ex] if suggested_ex > 0 else [])
        vmin, vmax = min(all_pts), max(all_pts)
        span = max(1e-6, vmax - vmin)

        pad_x = 12
        usable_w = max(40, w - pad_x * 2)
        cy = h / 2

        def _x(v: float) -> float:
            return pad_x + usable_w * ((v - vmin) / span)

        # Baseline track
        c.create_line(pad_x, cy, pad_x + usable_w, cy, fill=COLORS["border_bright"], width=1)

        # Shaded market cluster band (min_exalted .. max_exalted from estimate)
        if entry.estimate.min_exalted > 0 and entry.estimate.max_exalted >= entry.estimate.min_exalted:
            bx0 = _x(entry.estimate.min_exalted)
            bx1 = _x(entry.estimate.max_exalted)
            c.create_rectangle(bx0, cy - 5, max(bx0 + 2, bx1), cy + 5, fill="#1a2c4a", outline="")

        # Comparable dots (red for skipped outliers, blue for cluster comps)
        for i, v in enumerate(vals):
            px = _x(v)
            if i < skip:
                c.create_oval(px - 3, cy - 3, px + 3, cy + 3, fill=COLORS["panel"], outline=COLORS["red"], width=1.5)
            else:
                c.create_oval(px - 3, cy - 3, px + 3, cy + 3, fill=COLORS["accent"], outline=COLORS["panel"], width=1)

        # Suggested price gold diamond marker
        if suggested_ex > 0:
            sx = _x(suggested_ex)
            c.create_line(sx, 2, sx, h - 2, fill=COLORS["gold"], width=1)
            c.create_polygon(
                sx, cy - 5, sx + 5, cy, sx, cy + 5, sx - 5, cy,
                fill=COLORS["gold_bright"],
                outline="#0d1016",
                width=1,
            )

    def _render_hud(self, entry: QueueEntry) -> None:
        rcolor = RARITY_COLORS.get(entry.item.rarity.lower(), COLORS["text"])
        self.hud_accent.configure(bg=rcolor)
        self.hud_item_lbl.configure(text=entry.item.display_name, fg=rcolor)
        if entry.status == "Searching":
            self.hud_price_lbl.configure(text="Searching...", fg=COLORS["amber"])
            self.hud_meta_lbl.configure(text="")
            self.hud_tier_lbl.configure(text="", bg=COLORS["panel"])
            self.hud_copy_btn.configure(text="Copy")
        elif entry.status == "Error":
            self.hud_price_lbl.configure(text="API Error", fg=COLORS["red"])
            self.hud_meta_lbl.configure(text="Expand for details")
            self.hud_tier_lbl.configure(text="", bg=COLORS["panel"])
            self.hud_copy_btn.configure(text="Copy")
        elif entry.estimate:
            est = entry.estimate
            div_rate = float(self.config.currency_rates.get("divine", 120.0) or 120.0)
            self.hud_price_lbl.configure(text=est.format_display(div_rate), fg=COLORS["gold_bright"])
            hud_meta = f"{est.format_range(div_rate)} ({est.confidence})"
            if est.suggested_currency != "divine" and div_rate > 0 and (est.suggested_exalted / div_rate) >= 0.45:
                div_eq = est.suggested_exalted / div_rate
                div_str = f"{div_eq:.2f}".rstrip("0").rstrip(".")
                hud_meta = f"≈ {div_str} div · {est.confidence}"
            if entry.listed_amount > 0 and entry.listed_currency:
                delta = compute_reprice_delta(
                    entry.listed_amount, entry.listed_currency, est, self.config
                )
                if delta:
                    tab_tag = f"[{entry.listed_stash}] " if entry.listed_stash and entry.listed_stash != "—" else ""
                    hud_meta = f"{tab_tag}Was {delta['listed_label']} ({delta['short_tag']})"
            self.hud_meta_lbl.configure(text=hud_meta)
            t_lbl, t_fg, t_bg = get_value_tier(est, self.config)
            self.hud_tier_lbl.configure(text=t_lbl, fg=t_fg, bg=t_bg)
            self.hud_copy_btn.configure(text=f"Copy {est.paste_number}")
        else:
            self.hud_price_lbl.configure(text="No Comps", fg=COLORS["muted"])
            self.hud_meta_lbl.configure(text="Try relaxing mods")
            self.hud_tier_lbl.configure(text="", bg=COLORS["panel"])
            self.hud_copy_btn.configure(text="Copy")

    def _update_totals(self) -> None:
        total_items = len(self.entries)
        done_items = sum(1 for e in self.entries if e.done)
        total_ex = sum(
            (e.estimate.suggested_exalted * e.estimate.stack_size)
            for e in self.entries
            if e.estimate is not None
        )
        div_rate = float(self.config.currency_rates.get("divine", 120.0))
        total_str = format_compact_ex(total_ex, divine_rate=div_rate)
        self.totals_lbl.configure(
            text=f"Queue: {total_items} | Priced: {done_items}/{total_items} | Est. Total: ~{total_str}"
        )
        self.hud_progress_lbl.configure(text=f"{done_items}/{total_items} priced")

    # ------------------------------------------------------------------
    # User Actions
    # ------------------------------------------------------------------
    def _current_entry(self) -> Optional[QueueEntry]:
        if self._selected_entry_id is None:
            return None
        return self.entries_by_id.get(self._selected_entry_id)

    def _nudge_selected_price(
        self,
        *,
        delta_amount: float = 0.0,
        delta_pct: float = 0.0,
        cycle_currency: bool = False,
    ) -> None:
        entry = self._current_entry()
        if not entry or not entry.estimate:
            self._set_status("No price estimate to adjust yet.")
            return
        entry.estimate = nudge_estimate(
            entry.estimate,
            self.config,
            delta_amount=delta_amount,
            delta_pct=delta_pct,
            cycle_currency=cycle_currency,
        )
        self._refresh_entry_ui(entry.entry_id)
        self._save_queue()
        text = (
            entry.estimate.paste_note
            if self.config.copy_format == "note"
            else entry.estimate.paste_number
        )
        self._write_clipboard(text)
        self._set_status(
            f"Adjusted to {entry.estimate.display_price} — copied '{text}' to clipboard"
        )

    def _copy_selected_name(self) -> None:
        entry = self._current_entry()
        if not entry:
            return
        name = entry.item.stash_search_name
        if not name:
            return
        self._write_clipboard(name)
        self._set_status(
            f"Copied name '{name}' — paste into PoE 2 stash/inventory search (Ctrl+F)"
        )

    def _copy_selected_price(self, mode: str = "number") -> None:
        entry = self._current_entry()
        if not entry or not entry.estimate:
            self._set_status("No price estimate available to copy yet.")
            return
        text = entry.estimate.paste_note if mode == "note" else entry.estimate.paste_number
        self._write_clipboard(text)
        self._set_status(f"Copied '{text}' to clipboard — paste into PoE 2 price box (Ctrl+V)")

    def _open_selected_trade_url(self) -> None:
        entry = self._current_entry()
        if not entry or not entry.search_result or not entry.search_result.trade_url:
            self._set_status("No poe2trade search URL available for this item yet.")
            return
        webbrowser.open(entry.search_result.trade_url)

    def _mark_done_and_next(self) -> None:
        selected = self._selected_entries()
        if not selected:
            return

        for entry in selected:
            entry.done = True
            self._refresh_entry_ui(entry.entry_id)

        last_entry = selected[-1]
        idx = self.entries.index(last_entry)
        candidates = self.entries[idx + 1 :] + self.entries[:idx]
        next_entry = next((e for e in candidates if not e.done), None)

        prefix = f"Marked {len(selected)} items done ✓" if len(selected) > 1 else "Done ✓"
        if next_entry:
            self._select_entry(next_entry.entry_id)
            if self.config.auto_copy_item_name:
                name = next_entry.item.stash_search_name
                self._write_clipboard(name)
                div_rate = float(self.config.currency_rates.get("divine", 120.0) or 120.0)
                price_hint = f" ({next_entry.estimate.format_display(div_rate)})" if next_entry.estimate else ""
                tab_hint = (
                    f" [{next_entry.listed_stash}]"
                    if next_entry.listed_stash and next_entry.listed_stash != "—"
                    else ""
                )
                self._set_status(
                    f"{prefix} Next{tab_hint}: {next_entry.item.display_name}{price_hint} — copied '{name}' for Ctrl+F (Alt+E copies price)"
                )
            elif next_entry.estimate:
                text = (
                    next_entry.estimate.paste_note
                    if self.config.copy_format == "note"
                    else next_entry.estimate.paste_number
                )
                self._write_clipboard(text)
                self._set_status(
                    f"{prefix} Next: {next_entry.item.display_name} — copied '{text}' to clipboard"
                )
            else:
                self._set_status(f"{prefix} Selected next: {next_entry.item.display_name}")
        else:
            self._set_status(
                f"{prefix} All items in the stash queue are marked priced ✓"
                if len(selected) > 1
                else "All items in the stash queue are marked priced ✓"
            )
        self._refresh_selection_ui()
        self._save_queue()

    def _mark_selected_undone(self) -> None:
        selected = self._selected_entries()
        if not selected:
            return
        for entry in selected:
            entry.done = False
            self._refresh_entry_ui(entry.entry_id)
        self._refresh_selection_ui()
        self._save_queue()
        self._set_status(
            f"Marked {len(selected)} items as undone."
            if len(selected) > 1
            else f"Marked {selected[0].item.display_name} as undone."
        )

    def _nudge_selected_batch(self, *, delta_pct: float) -> None:
        selected = [e for e in self._selected_entries() if e.estimate is not None]
        if not selected:
            self._set_status("No priced items in selection to adjust.")
            return
        for entry in selected:
            assert entry.estimate is not None
            entry.estimate = nudge_estimate(entry.estimate, self.config, delta_pct=delta_pct)
            self._refresh_entry_ui(entry.entry_id)
        self._refresh_selection_ui()
        self._save_queue()
        sign = "+" if delta_pct > 0 else ""
        self._set_status(f"Adjusted {len(selected)} selected item(s) by {sign}{delta_pct:g}%.")

    def _copy_batch_summary(self) -> None:
        selected = [e for e in self._selected_entries() if e.estimate is not None]
        if not selected:
            self._set_status("No priced items in selection to copy.")
            return
        div_rate = float(self.config.currency_rates.get("divine", 120.0) or 120.0)
        lines = [
            f"{e.item.display_name} — {e.estimate.format_display(div_rate)}"
            for e in selected
            if e.estimate is not None
        ]
        self._write_clipboard("\n".join(lines))
        self._set_status(f"Copied price summary for {len(lines)} selected items to clipboard.")

    def _recheck_selected(self) -> None:
        selected = self._selected_entries()
        if not selected:
            return
        for entry in selected:
            entry.status = "Queued"
            entry.error_message = ""
            self._refresh_entry_ui(entry.entry_id)
            self._work_queue.put(entry.entry_id)
        if len(selected) > 1:
            self._set_status(f"Queued {len(selected)} selected items for re-check...")

    def _remove_selected(self) -> None:
        selected = self._selected_entries()
        if not selected:
            return
        removed_ids = {e.entry_id for e in selected}
        first_idx = min(self.entries.index(e) for e in selected)
        for entry in selected:
            iid = str(entry.entry_id)
            if self.queue_tree.exists(iid):
                self.queue_tree.delete(iid)
            self.entries.remove(entry)
            self.entries_by_id.pop(entry.entry_id, None)
        self._selected_entry_id = None
        if self.entries:
            next_idx = min(first_idx, len(self.entries) - 1)
            self._select_entry(self.entries[next_idx].entry_id)
        else:
            self.insp_name_lbl.configure(text="No item selected", fg=COLORS["gold"])
            self.insp_meta_lbl.configure(text="Copy any item in Path of Exile 2 with Ctrl+C to appraise it.")
            self.insp_price_lbl.configure(text="—", fg=COLORS["gold_bright"])
            self.insp_conf_lbl.configure(text="", bg=COLORS["card"])
            self.insp_tier_lbl.configure(text="", bg=COLORS["card"])
            self.insp_conv_lbl.configure(text="")
            self.insp_range_lbl.configure(text="")
            self.hud_item_lbl.configure(text="Waiting for Ctrl+C item...", fg=COLORS["text"])
            self.hud_price_lbl.configure(text="—", fg=COLORS["gold_bright"])
            self.hud_meta_lbl.configure(text="")
            self.hud_tier_lbl.configure(text="", bg=COLORS["panel"])
            self._populate_comps_tree([])
            self._refresh_selection_ui()
        self._update_totals()
        self._save_queue()
        if len(removed_ids) > 1:
            self._set_status(f"Removed {len(removed_ids)} selected items from queue.")

    def _clear_dump_items(self) -> None:
        """Remove all priced DUMP-tier items from the queue in one click (dump-tab triage)."""
        dump_entries = [
            e
            for e in self.entries
            if e.estimate is not None and get_value_tier(e.estimate, self.config)[0] == "DUMP"
        ]
        if not dump_entries:
            self._set_status(f"No DUMP items (≤ {self.config.dump_threshold_ex:g} ex) in the queue.")
            return
        for entry in dump_entries:
            iid = str(entry.entry_id)
            if self.queue_tree.exists(iid):
                self.queue_tree.delete(iid)
            self.entries.remove(entry)
            self.entries_by_id.pop(entry.entry_id, None)
        self._selected_entry_id = None
        if self.entries:
            self._select_entry(self.entries[0].entry_id)
        else:
            self.insp_name_lbl.configure(text="Queue cleared", fg=COLORS["gold"])
            self.insp_meta_lbl.configure(text="Only non-dump hits remain.")
            self.insp_craft_lbl.configure(text="", bg=COLORS["panel"])
            self.insp_price_lbl.configure(text="—", fg=COLORS["gold_bright"])
            self.insp_conf_lbl.configure(text="", bg=COLORS["card"])
            self.insp_tier_lbl.configure(text="", bg=COLORS["card"])
            self.insp_conv_lbl.configure(text="")
            if self.insp_shop_lbl.winfo_manager():
                self.insp_shop_lbl.pack_forget()
            self.insp_range_lbl.configure(text="")
            self._populate_comps_tree([])
            self._render_price_cluster(None)
            self._refresh_selection_ui()
        self._update_totals()
        self._save_queue()
        self._set_status(
            f"Cleared {len(dump_entries)} DUMP item(s) (≤ {self.config.dump_threshold_ex:g} ex)."
        )

    def _skip_fair_shop_items(self) -> None:
        """Mark already-fair shop-audit items (±15%) Done ✓ and jump to the first item needing repricing."""
        fair_count = 0
        first_needs: Optional[QueueEntry] = None
        for entry in self.entries:
            if entry.done or entry.estimate is None or entry.listed_amount <= 0 or not entry.listed_currency:
                continue
            delta = compute_reprice_delta(
                entry.listed_amount, entry.listed_currency, entry.estimate, self.config
            )
            if delta is None:
                continue
            if not delta["needs_reprice"]:
                entry.done = True
                fair_count += 1
                self._refresh_entry_ui(entry.entry_id)
            elif first_needs is None:
                first_needs = entry

        if fair_count == 0 and first_needs is None:
            self._set_status(
                "No priced shop-audit items within ±15% to skip (use Audit All Stale / Audit Entire Shop in My Listings)."
            )
            return

        if first_needs is not None:
            self._select_entry(first_needs.entry_id)
            if self.config.auto_copy_item_name:
                self._write_clipboard(first_needs.item.stash_search_name)
            tab_hint = (
                f" [{first_needs.listed_stash}]"
                if first_needs.listed_stash and first_needs.listed_stash != "—"
                else ""
            )
            self._set_status(
                f"Skipped {fair_count} fair item(s) (±15%) — Next to reprice{tab_hint}: {first_needs.item.display_name} (name copied for Ctrl+F, Alt+E copies price)"
            )
        else:
            self._set_status(
                f"Skipped {fair_count} fair item(s) (±15%) — all remaining shop items look fairly priced ✓"
            )
        self._refresh_selection_ui()
        self._save_queue()

    def _clear_queue(self) -> None:
        if not self.entries:
            return
        for iid in self.queue_tree.get_children():
            self.queue_tree.delete(iid)
        self.entries.clear()
        self.entries_by_id.clear()
        self._selected_entry_id = None
        self.insp_name_lbl.configure(text="Queue cleared", fg=COLORS["gold"])
        self.insp_meta_lbl.configure(text="Hover an item in PoE 2 and press Ctrl+C to start a new batch.")
        self.insp_price_lbl.configure(text="—", fg=COLORS["gold_bright"])
        self.insp_conf_lbl.configure(text="", bg=COLORS["card"])
        self.insp_tier_lbl.configure(text="", bg=COLORS["card"])
        self.insp_conv_lbl.configure(text="")
        if self.insp_shop_lbl.winfo_manager():
            self.insp_shop_lbl.pack_forget()
        self.insp_range_lbl.configure(text="")
        self.hud_item_lbl.configure(text="Waiting for Ctrl+C item...", fg=COLORS["text"])
        self.hud_price_lbl.configure(text="—", fg=COLORS["gold_bright"])
        self.hud_meta_lbl.configure(text="")
        self.hud_tier_lbl.configure(text="", bg=COLORS["panel"])
        self._populate_comps_tree([])
        for child in self.mods_inner.winfo_children():
            child.destroy()
        self._update_totals()
        self._refresh_selection_ui()
        self._save_queue()

    def on_settings_saved(self) -> None:
        if hasattr(self, "my_account_var"):
            self.my_account_var.set(self.config.account_name)
        self._refresh_rates_badge()
        self._schedule_periodic_update_check(initial=False)
        self._schedule_periodic_rate_sync()
        self._schedule_periodic_listings_refresh()
        self._apply_global_hotkeys()
        record_rate_snapshot(self.config.league, self.config.currency_rates)
        self.recalculate_all_estimates(quiet=False)

    def _apply_global_hotkeys(self) -> None:
        if not self.config.enable_global_hotkeys:
            self._hotkey_manager.unregister_all()
            return
        self._hotkey_manager.register_all(
            {
                "toggle_hud": self.config.hotkey_toggle_hud,
                "done_next": self.config.hotkey_done_next,
                "copy_price": self.config.hotkey_copy_price,
            }
        )

    def _poll_hotkeys(self) -> None:
        try:
            for action in self._hotkey_manager.poll():
                self._handle_hotkey_action(action)
        except Exception:
            pass
        self.root.after(100, self._poll_hotkeys)

    def _handle_hotkey_action(self, action: str) -> None:
        if action == "toggle_hud":
            if self.root.state() in ("withdrawn", "iconic"):
                self._restore_from_tray()
            else:
                self._apply_view_mode(not self.config.compact_mode)
        elif action == "done_next":
            self._mark_done_and_next()
        elif action == "copy_price":
            self._copy_selected_price("number")

    def _start_system_tray(self) -> None:
        if sys.platform != "win32":
            return
        icon_path = RESOURCE_DIR / "assets" / "poe2_companion.ico"
        self._tray_icon = SystemTrayIcon(
            tooltip=f"{APP_NAME} v{__version__}",
            icon_path=icon_path if icon_path.exists() else None,
            on_action=lambda act: self.root.after(0, self._on_tray_action, act),
            is_watching_cb=lambda: self._watching,
        )
        self._tray_icon.start()

    def _restore_from_tray(self) -> None:
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()
        if self.config.compact_mode or self.config.always_on_top:
            self._enforce_win32_topmost(True)

    def _on_tray_action(self, action: str) -> None:
        if action == "open":
            self._restore_from_tray()
        elif action == "toggle_hud":
            self._restore_from_tray()
            self._apply_view_mode(not self.config.compact_mode)
        elif action == "toggle_watch":
            self._toggle_watching()
        elif action == "rate_history":
            self._restore_from_tray()
            self._open_rate_history()
        elif action == "check_updates":
            self._restore_from_tray()
            self.check_for_updates_async(manual=True)
        elif action == "quit":
            self._quit_app()

    def recalculate_all_estimates(self, quiet: bool = False) -> None:
        """Re-run pricing math on all fetched items after settings change (no extra API calls)."""
        for entry in self.entries:
            if entry.search_result:
                entry.estimate = estimate_price(entry.item, entry.search_result, self.config)
                entry.status = "Priced" if entry.estimate else "No Comps"
                self._refresh_entry_ui(entry.entry_id)
        self._save_queue()
        if not quiet:
            self._set_status("Settings saved & price estimates recalculated.")

    def _export_csv(self) -> None:
        selected = self._selected_entries()
        export_items = selected if len(selected) > 1 else list(self.entries)
        if not export_items:
            self._modal_open = True
            self._enforce_win32_topmost(False)
            try:
                messagebox.showinfo("Export CSV", "Your queue is empty.", parent=self.root)
            finally:
                self._modal_open = False
                if self.config.compact_mode or self.config.always_on_top:
                    self._enforce_win32_topmost(True)
            return

        self._modal_open = True
        self._enforce_win32_topmost(False)
        try:
            path_str = filedialog.asksaveasfilename(
                parent=self.root,
                title=(
                    f"Export {len(export_items)} Selected Items"
                    if len(selected) > 1
                    else "Export Stash Appraisal Queue"
                ),
                defaultextension=".csv",
                initialfile=f"poe2_stash_prices_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
                filetypes=[("CSV files", "*.csv")],
            )
        finally:
            self._modal_open = False
            if self.config.compact_mode or self.config.always_on_top:
                self._enforce_win32_topmost(True)
        if not path_str:
            return
        with Path(path_str).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "Index",
                    "Item",
                    "Rarity",
                    "Class",
                    "Stack",
                    "Suggested Amount",
                    "Currency",
                    "Suggested Exalted (Each)",
                    "Confidence",
                    "Priced",
                    "Trade URL",
                ]
            )
            for e in export_items:
                writer.writerow(
                    [
                        e.entry_id,
                        e.item.display_name,
                        e.item.rarity,
                        e.item.item_class,
                        e.item.stack_size,
                        e.estimate.paste_number if e.estimate else "",
                        e.estimate.suggested_currency if e.estimate else "",
                        round(e.estimate.suggested_exalted, 2) if e.estimate else "",
                        e.estimate.confidence if e.estimate else "",
                        "Yes" if e.done else "No",
                        e.search_result.trade_url if e.search_result else "",
                    ]
                )
        scope = "selected items" if len(selected) > 1 else "items"
        self._set_status(f"Exported {len(export_items)} {scope} to {Path(path_str).name}")

    def _set_status(self, message: str) -> None:
        if hasattr(self, "status_lbl"):
            self.status_lbl.configure(text=message)
        entry = self._current_entry()
        if entry and entry.status == "Searching" and hasattr(self, "hud_meta_lbl"):
            self.hud_meta_lbl.configure(text=message[:44])
            if hasattr(self, "insp_range_lbl"):
                self.insp_range_lbl.configure(text=message)

    def _on_close(self) -> None:
        if self.config.minimize_to_tray and self._tray_icon is not None:
            self._capture_full_window_size()
            self._save_queue()
            self.config.save()
            self.root.withdraw()
            return
        self._quit_app()

    def _quit_app(self) -> None:
        for attr in (
            "_update_check_after_id",
            "_rate_sync_after_id",
            "_listings_refresh_after_id",
            "_sold_verify_after_id",
        ):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        self._hotkey_manager.unregister_all()
        if self._tray_icon is not None:
            self._tray_icon.stop()
            self._tray_icon = None
        self._capture_full_window_size()
        self._stop_event.set()
        self._save_queue()
        self.config.save()
        if self._instance_mutex is not None:
            release_single_instance_mutex(self._instance_mutex)
            self._instance_mutex = None
        self.root.destroy()


def main() -> None:
    start_minimized = any(arg in ("--minimized", "-m") for arg in sys.argv[1:])
    mutex_handle: Optional[int] = None
    if sys.platform == "win32":
        set_app_user_model_id(APP_ID)
        mutex_handle, already_running = acquire_single_instance_mutex(APP_MUTEX_NAME)
        if already_running:
            focus_existing_window(APP_NAME)
            return
    try:
        root = tk.Tk()
        PoE2CompanionApp(
            root,
            instance_mutex=mutex_handle,
            start_minimized=start_minimized,
        )
        root.mainloop()
    finally:
        release_single_instance_mutex(mutex_handle)
