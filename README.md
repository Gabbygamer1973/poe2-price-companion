<p align="center">
  <img src="assets/github_social_banner.jpg" alt="PoE 2 Price Companion" width="100%" />
</p>

# PoE 2 Price Companion

A fast, lightweight, **ToS-compliant** native Windows desktop companion and always-on-top HUD for **Path of Exile 2**.

## Why It's ToS-Safe
Grinding Gear Games prohibits automated in-game clicking, stash sweeping, or memory reading. **PoE 2 Price Companion** never injects into the game, never reads memory, and never sends automated inputs to PoE 2:
1. Hover items in your stash or Ange's market and press **`Ctrl+C`** (or **`Ctrl+Alt+C`**) yourself.
2. The app reads the copied item text via Windows' lock-free clipboard sequence API, queries the official **`pathofexile.com/api/trade2`** endpoints with automatic rate-limit pacing, filters duplicate price-fixers and outliers, and calculates a suggested price.
3. Click **`Copy Price`** (or **`Done ✓ & Copy Next`**) and paste (`Ctrl+V`) into your in-game Merchant / Premium stash tab.

---

## Features

- **Modern Windows 11 Dark UI + Compact Always-on-Top HUD**
  - Native Windows 11 dark title bar & rounded corners, upper-right corner snapping when toggling **Compact HUD** ↔ **Expand ⤢**, and persistent custom expanded window size across sessions.
- **Stash Appraisal Queue & Smart Parsing**
  - Supports Uniques, Rares, Magics, Currency stacks, Waystones, and Gems—including `Ctrl+Alt+C` `{ Implicit Modifier }` headers and PoE 2 `(Local)` armour/weapon stat IDs.
  - Toggle individual parsed mods and click **Re-check**, with automatic multi-tier fallback if exact Rare rolls have `< 3` comps.
  - Click any column header to sort numerically by value, tier, comps, age, or status.
- **Value Tiers, Audio Chime & Quick Price Nudges**
  - `BIG HIT`, `GOOD`, `MID`, and `DUMP` badges with optional sound chime on high-value hits.
  - One-click **`-10%`**, **`-1`**, **`+1`**, **`+10%`**, and **`⇄ ex/ch/div`** nudge buttons that immediately re-copy the adjusted price to your clipboard.
- **My Listings & Sales Tracker Tab**
  - Loads your live `poe2trade` listings (auto-detecting your account via `POESESSID`), flags **Stale (>24h)** items, detects **Recently Sold** items between refreshes, and lets you 1-click **Re-price Selected in Queue**.
- **Live League Exchange Rates & Per-Category Rules**
  - Auto-syncs current league `Divine ↔ Exalted` and `Chaos ↔ Exalted` rates, supports **Instant Buyout Only** for Uniques & Currency, custom priority mod keywords, auto-saved queues across restarts, and CSV export.

---

## Running the App

### Option A: Download Standalone Windows `.exe` (Recommended — No Python Required)
👉 **[Download latest `PoE2PriceCompanion.exe` from GitHub Releases](https://github.com/Gabbygamer1973/poe2-price-companion/releases/latest)**

Double-click `PoE2PriceCompanion.exe` to run. *(If Windows SmartScreen warns on an unsigned open-source `.exe`, click **More info → Run anyway** — releases are built directly from this repository via GitHub Actions and include a `.sha256` checksum.)*

### Option B: Run From Source (Python 3.10+, Zero Runtime Dependencies)
Double-click `launch_poe2_companion.bat` or run:

```powershell
python run.py
```

---

## Building the Standalone `.exe`

```powershell
pip install pyinstaller
.\build_exe.bat
```

Output: `dist\PoE2PriceCompanion.exe` (portable—stores `config.json`, cache, and queue state in a `data\` folder next to the `.exe`, or `%LOCALAPPDATA%\PoE2PriceCompanion` if placed in a read-only folder).

---

## Running Tests

```powershell
python -m unittest discover -s tests -t . -v
```

---

## License
MIT — see [LICENSE](LICENSE).
