<p align="center">
  <img src="assets/github_social_banner.jpg" alt="PoE 2 Price Companion" width="100%" />
</p>

# PoE 2 Price Companion

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Support%20Development-e2ba6c?style=for-the-badge&logo=buy-me-a-coffee&logoColor=0d1016)](https://buymeacoffee.com/gabbygamer)

A fast, lightweight, **ToS-compliant** native Windows desktop companion and always-on-top HUD for **Path of Exile 2**.

📖 **[Read the Full User Guide](USER_GUIDE.md)** — quick start, side-by-side item comparison, live whole-number currency conversions, My Listings setup, and Settings reference.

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

- **Native Windows Installer & In-App Auto-Updater**
  - Installs cleanly per-user (no UAC admin prompt) with Start Menu / Desktop shortcuts, optional Launch at Windows Startup, proper taskbar pinning, single-instance focus, and Add/Remove Programs uninstaller.
  - Checks GitHub Releases automatically, displays release notes, verifies SHA-256 checksums before applying, and updates & restarts in one click.

---

## Installing & Running the App

### Option A: Windows Installer (Recommended — No Python Required)
👉 **[Download latest `PoE2PriceCompanion-Setup-X.Y.Z.exe` from GitHub Releases](https://github.com/Gabbygamer1973/poe2-price-companion/releases/latest)**

Run the installer — it installs cleanly to `%LOCALAPPDATA%\Programs\PoE 2 Price Companion` (no admin UAC prompt required), creates Start Menu & Desktop shortcuts, stores your settings in `%LOCALAPPDATA%\PoE2PriceCompanion`, and supports 1-click **in-app auto-updates** with SHA-256 verification.

### Option B: Portable Standalone `.exe`
Download `PoE2PriceCompanion.exe` from **[GitHub Releases](https://github.com/Gabbygamer1973/poe2-price-companion/releases/latest)** and double-click to run. Settings and cache are stored in a `data\` folder next to the `.exe` (or `%LOCALAPPDATA%\PoE2PriceCompanion` if placed in a read-only folder).

*(If Windows SmartScreen warns on an unsigned open-source `.exe`, click **More info → Run anyway** — releases are built directly from this repository via GitHub Actions and include `.sha256` checksums.)*

### Option C: Run From Source (Python 3.10+, Zero Runtime Dependencies)
Double-click `launch_poe2_companion.bat` or run:

```powershell
python run.py
```

---

## Building the Windows Installer & Portable `.exe`

### Build Windows Installer (`.exe` Setup via PyInstaller + Inno Setup 6)
```powershell
pip install pyinstaller
winget install JRSoftware.InnoSetup
.\build_installer.bat
```
Output: `dist\installer\PoE2PriceCompanion-Setup-<version>.exe` (plus `.sha256` checksum).

### Build Standalone Portable `.exe`
```powershell
pip install pyinstaller
.\build_exe.bat
```
Output: `dist\PoE2PriceCompanion.exe` (plus `.sha256` checksum).

---

## Running Tests

```powershell
python -m unittest discover -s tests -t . -v
```

---

## Support Development

**PoE 2 Price Companion** is 100% free and open-source. If it's saving you time pricing stash tabs in Wraeclast and you'd like to support ongoing updates:

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-gabbygamer-e2ba6c?style=for-the-badge&logo=buy-me-a-coffee&logoColor=0d1016)](https://buymeacoffee.com/gabbygamer)

---

## License
MIT — see [LICENSE](LICENSE).
