# PoE 2 Price Companion — User Guide

Welcome to **PoE 2 Price Companion**, a fast, lightweight, **ToS-compliant** native Windows desktop companion and always-on-top HUD for **Path of Exile 2**.

---

## Table of Contents

1. [Quick Start](#1-quick-start)
2. [Why It's ToS-Safe](#2-why-its-tos-safe)
3. [Full View vs. Compact HUD](#3-full-view-vs-compact-hud)
4. [Stash Appraisal Queue & Modifier Tuning](#4-stash-appraisal-queue--modifier-tuning)
5. [Item Inspection & Side-by-Side Comparison](#5-item-inspection--side-by-side-comparison)
6. [Pricing Engine, Live Rates & Whole-Number Conversions](#6-pricing-engine-live-rates--whole-number-conversions)
7. [My Listings & Sales Tracker](#7-my-listings--sales-tracker)
8. [Settings Reference](#8-settings-reference)
9. [Updates & Data Storage](#9-updates--data-storage)
10. [Troubleshooting & FAQ](#10-troubleshooting--faq)
11. [Support Development & Donations](#support-development--donations)

---

## 1. Quick Start

1. **Install & Launch**:
   - Run `PoE2PriceCompanion-Setup-X.Y.Z.exe` from [GitHub Releases](https://github.com/Gabbygamer1973/poe2-price-companion/releases/latest) (no admin prompt required — installs cleanly for your Windows user account).
   - Launch **PoE 2 Price Companion** from the Start Menu or Desktop shortcut.
2. **Confirm Your League**:
   - On launch, the app automatically selects the active PoE 2 challenge league and syncs live **Divine**, **Chaos**, and **Annulment** exchange rates.
3. **Appraise Items In-Game**:
   - Switch to **Path of Exile 2** (Windowed Fullscreen recommended if using **Pin Top** / **Compact HUD**).
   - Hover over any item in your stash or inventory and press **`Ctrl+C`** (or **`Ctrl+Alt+C`** for advanced modifier info).
   - The app automatically detects the copied item, queries the official `poe2trade` API, filters price-fixers and outliers, and displays a suggested listing price.
4. **List Your Items Quickly**:
   - Click any item in the queue (or click **`Done ✓ & Copy Next`**) to automatically copy its **item name** to your clipboard — press **`Ctrl+F` → `Ctrl+V`** in PoE 2 to highlight it instantly in your stash or inventory.
   - Click **`Copy Price`** (or double-click the queue row) and paste (**`Ctrl+V`**) into your Merchant / Premium stash tab price box.

> **Tip:** You can batch-scan 10–20 items from a dump tab by pressing `Ctrl+C` across each item in sequence. The app queues and paces lookups automatically without tripping GGG rate limits.

---

## 2. Why It's ToS-Safe

Grinding Gear Games prohibits automated clicking, stash sweeping, and memory reading. **PoE 2 Price Companion**:
- Never injects into the PoE 2 process or reads game memory.
- Never sends automated keyboard/mouse inputs to PoE 2.
- Only reads item text that **you manually copy** with `Ctrl+C` / `Ctrl+Alt+C`, queries the official `pathofexile.com/api/trade2` endpoints respecting GGG's dynamic rate-limit headers, and writes a price string back to your clipboard when you click a button.

---

## 3. Full View vs. Compact HUD

- **Full View**: Shows your full **Stash Appraisal Queue**, **Selected Item Inspector**, **Parsed Modifiers**, **Live Comparable Listings**, and the **My Listings** tab. Resize the window freely — your expanded dimensions are saved automatically.
- **Compact HUD**: Click **`Compact HUD`** in the top toolbar to collapse into a small always-on-top overlay snapped to the upper-right corner of your active monitor. It displays the latest appraised item, value tier badge, suggested price, equivalent divine value, and 1-click **`Copy Price`**, **`Note`**, **`Trade ↗`**, and **`Done & Next ✓`** controls. Click **`Expand ⤢`** to return to Full View.
- **Pin Top**: Keeps the window above PoE 2 (in Windowed Fullscreen mode) without stealing focus from the game.
- **Global Hotkeys (Zero Alt-Tabbing)**: Customizable in **Settings → Global Hotkeys** (only controls the companion window, never sends inputs to PoE 2):
  - **`Alt+Q`** — Toggle **Compact HUD ↔ Full View** (or restore from the system tray).
  - **`Alt+D`** — **`Done ✓ & Copy Next`**.
  - **`Alt+E`** — **`Copy Suggested Price`**.
- **Windows System Tray**: The app runs cleanly in the Windows notification area (right-click the tray icon to Open, Toggle HUD, Pause/Resume `Ctrl+C`, open Currency History, Check Updates, or Exit). Enable **`Close button minimizes to Windows system tray`** in Settings if you'd like closing the window to tuck it into the tray.

---

## 4. Stash Appraisal Queue & Modifier Tuning

### Supported Item Types
- **Uniques**, **Rares**, **Magics**, **Stackable Currency** (with stack total calculation), **Waystones**, and **Skill Gems**.
- Supports both standard `Ctrl+C` and advanced `Ctrl+Alt+C` copies (including `{ Implicit Modifier }`, fractured, desecrated, rune, and PoE 2 `(Local)` weapon/armour stats).

### Tuning Rare Searches
- For Rare items, the app selects the highest-value modifiers first and searches for rolls at or above your **Rare mod min roll %** (default `80%`).
- If fewer than 3 comparables match your exact roll combination, the app automatically broadens the search in staged fallback steps so you still get a reliable market signal (noted in the Inspector).
- To refine any estimate manually, check or uncheck individual lines under **PARSED MODIFIERS** and click **`Re-check`**.

### Queue Controls & Batch Processing
- **Click any column header** (`#`, `Item`, `Tier`, `Suggested`, `Market Range`, `Comps`, `Status`, `✓`) to sort.
- **Double-click a row** to copy its suggested price immediately.
- **Multi-select for batch actions**: Use **`Ctrl+Click`**, **`Shift+Click`**, or **`Ctrl+A`** to select multiple appraisals (a live count & estimated value badge appears in the queue header). Action buttons and right-click menus automatically switch to batch mode:
  - **Mark N Done ✓ / Undone**, **Re-check (N)**, **Remove (N)** (or press **`Delete`**), **Nudge Selected Prices ±10%**, **Copy Price Summary**, and **Export Selected to CSV**.
- **Right-click a single row** to inspect the item card, compare side-by-side with the top comparable, copy price, re-check, open on `poe2trade`, or remove it.
- **Open Prefix / Suffix & Mod Tiers**: Copy items with **`Ctrl+Alt+C`** to see a crafting badge right in the Inspector and Side-by-Side Comparison header (e.g. **`2P / 3S · Open Prefix`**) plus `[P T1]` / `[S T2]` tags next to each parsed modifier.
- **Dump-Tab Triage (`Clear Dump`)**: Set your **`DUMP threshold (ex)`** in Settings (default `3 ex`), then click **`Clear Dump`** in the queue action bar to purge low-value clutter in one click so only `MID` / `GOOD` / `BIG HIT` items remain.
- **Price-Cluster Visual Bar**: Inside the Inspector's Price Callout Card, a compact horizontal cluster bar plots skipped low outliers (red hollow dots), market comps (blue dots), and your suggested price (gold diamond).

---

## 5. Item Inspection & Side-by-Side Comparison

You can inspect items in a PoE 2-style dark tooltip card — or compare your item **side-by-side** against live market listings — without leaving the app or opening a browser:

- **From Live Comparable Listings**:
  - **Double-click** any comparable row, or **Right-click → `Compare Side-by-Side with Your Item`**.
  - **Right-click → `Inspect Comparable Item`** to view just the comparable item card.
- **From Stash Appraisal Queue**:
  - **Right-click → `Inspect Item`** to preview your item card.
  - **Right-click → `Compare Side-by-Side with Top Comparable`** to jump straight into comparison.

### Reading the Side-by-Side Diff Badges
When comparing **Your Item** (left) against a **Comparable Listing** (right):
- **`+N`** (Green) — Higher numeric roll on that side.
- **`-N`** (Red) — Lower numeric roll on that side.
- **`=`** (Blue) — Equal roll on both items.
- **`★`** (Gold / Amber) — Modifier present only on that item.
- **`iLvl +N / -N`** — Highlights Item Level differences in the header.

### Navigation Shortcuts
- Click **`◀ Prev` / `Next ▶`** (or press your **`←` / `→`** arrow keys) to flip through all fetched comparables against your item without closing the window.
- Press **`Esc`** to close.

---

## 6. Pricing Engine, Live Rates & Whole-Number Conversions

### Price-Fixer & Outlier Protection
- Deduplicates listings by seller account (keeping only each seller's lowest listing so bulk price-fixers can't skew the median).
- Skips the bottom outlier(s) when enough sellers exist (`Skip lowest outliers`, default `1`) and drops extreme lowballs (`< 35%` of preliminary median).

### Whole-Number Currency Conversion (Live League Rates)
Because PoE 2 Merchant / buyout tabs require **whole-number** currency amounts, the app converts fractional prices using your **live synced league rates** and automatically selects the **lowest numerical whole-number conversion** across liquid currencies (`Mirror → Divine → Chaos ↔ Exalted`, and `Vaal / Alch / Regal` below `1 ex`):
- Example (at live rates `1 div = 250 ex`, `1 chaos = 10 ex`):
  - `250 ex` (`1.0 div`) → **`1 div`**
  - `450 ex` (`1.8 div`) → **`45 chaos`** *(instead of listing `1.8 div` or `450 ex`)*
  - `25 ex` (`2.5 chaos`) → **`25 ex`** *(since `2.5 chaos` isn't a whole number)*
- Equivalent values in the other currencies are displayed right underneath the price (e.g., `≈ 1.8 div · 450 ex`).
- Prefer fractional Divines? Uncheck **`Whole-number listing prices`** in **Settings**.

### Currency Exchange History Graph & Quick Converter
Click the **`📈 1 div = ... · 1 chaos = ...`** live rates badge in the tab bar to open the **Currency Exchange History** window:
- **Interactive Histogram & Trend Line**: Switch between **`Divine → Ex`**, **`Chaos → Ex`**, **`Divine → Chaos`**, and **`Annul → Ex`** across **`24h`**, **`7d`**, **`30d`**, or **`All`** timeframes.
- **Hover Crosshair & Stats**: Hover over any bar/point to inspect the exact timestamp, rate, and `%` change vs. period start, alongside Current, Period Change, Low/High, and Average cards.
- **Automatic 7-Day Backfill & Hourly Tracking**: On first launch in a league, the app automatically pulls 7-day currency sparklines from `poe.ninja` so your chart has immediate trend context, then appends fresh live `poe2trade` snapshots hourly while the app stays open (`rate_history.json`).
- **Live Quick Converter**: Type any amount in the bottom converter bar (e.g. `1.8 Divine`) to instantly see exact conversions across Divine, Chaos, Exalted, and Annulment Orbs.

### Quick Price Nudges
Right inside the Inspector, use **`-10%`**, **`-1`**, **`+1`**, **`+10%`**, or **`⇄ ex/ch/div`** to tweak the suggested price — each click immediately copies the adjusted price to your clipboard.

### Value Tiers & Audio Chime
Items are automatically badged **`BIG HIT`** (gold), **`GOOD`** (green), **`MID`** (blue), or **`DUMP`** (muted) based on your configurable thresholds in Settings, with an optional soft chime on `GOOD` and `BIG HIT` appraisals.

---

## 7. My Listings & Sales Tracker

Switch to the **`My Listings`** tab to monitor your live `poe2trade` items:
- **Account Setup**: Enter your PoE account (`Name#1234`), or add your `POESESSID` cookie in **Settings** to auto-detect your account and receive higher trade API rate limits.
- **Listing Health**: Flags **Instant Buyout** vs. **Whisper (Tab)** listings and highlights **Stale** items listed longer than your configured threshold (default `24h`).
- **Sold Item Alerts & Profit Tracker**: Enable **`Auto-refresh My Listings`** in Settings (e.g. every 15 minutes) to receive a non-focus-stealing bottom-right **`💰 Item Sold!`** toast + optional chime whenever a listed item sells. Filter **Recently Sold** by **`Today`**, **`7d`**, or **`All`** for live revenue totals, or click **`Export CSV`** to export your sales log.
- **Batch Re-Price**: Select one or multiple stale listings (`Ctrl+Click` / `Shift+Click` / `Ctrl+A`) and click **`Re-price Selected in Queue`** to queue all of them for fresh appraisal at once.

### Connecting Your `POESESSID` (Guided 1-Copy Setup — Optional)
You don't have to hunt for cookies manually — the app includes a built-in guided setup:
1. Click **`Connect POESESSID`** in the **My Listings** tab (or **`Get...`** next to `POESESSID Cookie` in **Settings**).
2. Click **`Open pathofexile.com/my-account ↗`** and make sure you're signed in.
3. Follow the 3-step prompt for **Chrome / Edge / Brave** or **Firefox** (`F12` → **Application** or **Storage** → **Cookies** → `https://www.pathofexile.com`) and press **`Ctrl+C`** on `POESESSID` (even copying the entire cookie row works!).
4. The app **automatically captures the cookie from your clipboard**, verifies it live against `pathofexile.com`, and auto-fills your PoE account (`Name#1234`) when you click **`Save & Connect`**.

> **Privacy:** Your `POESESSID` is stored strictly on your own PC in `%LOCALAPPDATA%\PoE2PriceCompanion\config.json` and is only sent as a cookie header to official `pathofexile.com` endpoints.

---

## 8. Settings Reference

| Setting | Description | Default |
|---|---|---|
| **Strategy** | `Undercut Median` (fast sales), `Market Median`, or `Lowest Reliable` | `Undercut Median` |
| **Undercut %** | Percentage undercut below market median | `10%` |
| **Skip lowest outliers** | Number of cheapest unique sellers ignored when `>= 4` comps exist | `1` |
| **Rare mod min roll %** | Minimum rolled stat threshold when searching Rare comps | `80%` |
| **Max mods in rare search** | Maximum modifiers included in the initial Rare query | `5` |
| **Instant Buyout Only for Uniques & Currency** | Restricts Unique & Currency searches to Instant Buyout (`securable`) listings | `On` |
| **Whole-number listing prices** | Auto-converts fractional prices to the lowest whole-number liquid currency | `On` |
| **Priority mods (comma)** | Custom keywords always prioritized when picking Rare search mods | *(empty)* |
| **Auto-sync live rates** | Fetches live league Divine, Chaos, and Annulment rates automatically | `On` |
| **GOOD / BIG HIT thresholds** | Exalted-value cutoffs for tier badges and optional audio chime | `15 ex` / `90 ex` |
| **Auto-copy item name on select / Next** | Copies the clean item name when selecting a row or advancing via Done & Next (for `Ctrl+F` stash search) | `On` |
| **Auto-copy suggested price** | Automatically copies the price to clipboard as soon as a lookup finishes | `Off` |
| **Auto-copy format** | `number` (e.g. `45` for Merchant tabs) or `note` (`~price 45 chaos`) | `number` |
| **Stale listing alert (hrs)** | Age threshold before My Listings flags an item as Stale | `24 hrs` |
| **Launch automatically when Windows starts** | Registers the app to start automatically on Windows sign-in (`HKCU\...\Run`) | `Off` |
| **Start minimized to system tray** | Launches quietly into the Windows system tray when started with Windows (`--minimized`) | `Off` |
| **Close button minimizes to tray** | Clicking `X` hides the app to the system tray instead of exiting | `Off` |
| **Auto-check updates & interval** | Checks GitHub Releases on startup and periodically in the background | `On` / `4 hrs` |

---

## 9. Updates & Data Storage

### Automatic In-App Updates
- The app checks GitHub Releases on startup and quietly in the background every **4 hours** (configurable in Settings).
- You can also check manually anytime by clicking the **`vX.Y.Z`** label in the bottom-right status bar or **Settings → Check for Updates**.
- Clicking **`Install & Restart`** downloads the release binary, verifies its **SHA-256 checksum**, installs silently, and restarts automatically while preserving your settings and queue.

### Where Files Are Stored
- **Installed App** (`PoE2PriceCompanion-Setup-X.Y.Z.exe`):
  - Program files: `%LOCALAPPDATA%\Programs\PoE 2 Price Companion`
  - Settings, queue state, cache & lookup log: `%LOCALAPPDATA%\PoE2PriceCompanion`
- **Portable `.exe`** (`PoE2PriceCompanion.exe`):
  - Stores settings and cache in a `data\` folder next to the `.exe` (falling back to `%LOCALAPPDATA%\PoE2PriceCompanion` if placed in a read-only folder).

---

## 10. Troubleshooting & FAQ

- **Windows SmartScreen warns when running the installer/exe**:
  - Open-source releases without a paid code-signing certificate trigger SmartScreen on first run. Click **More info → Run anyway**. Every release is built directly from this public repository via GitHub Actions and includes a `.sha256` checksum.
- **Lookups pause briefly or mention rate limits**:
  - `pathofexile.com/api/trade2` enforces strict rate limits, especially without a session cookie. The app automatically reads GGG's rate-limit headers and paces requests safely. Adding your `POESESSID` increases your allowed request rate.
- **A Rare item shows `No Comps` or `Low conf.`**:
  - Niche mod combinations can be rare on trade. Uncheck 1–2 less important mods in **PARSED MODIFIERS** and click **`Re-check`**.
- **Comparable item says *"Detailed stats were not cached for this older lookup"***:
  - Items saved in the queue from versions prior to `v1.2.0` didn't cache full comparable mod lists. Click **`Re-check`** to fetch fresh comparable stats.
- **Compact HUD isn't staying over PoE 2**:
  - Make sure Path of Exile 2 is set to **Windowed Fullscreen** (exclusive Fullscreen blocks desktop overlays).

---

## Support Development & Donations

**PoE 2 Price Companion** is 100% free and open-source. If it's saving you time pricing stash tabs and you'd like to support ongoing updates and new features, you can chip in anytime via the **`♥ Support`** button in the app toolbar or directly on Buy Me a Coffee:

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-gabbygamer-e2ba6c?style=for-the-badge&logo=buy-me-a-coffee&logoColor=0d1016)](https://buymeacoffee.com/gabbygamer)

- **Donation Link:** https://buymeacoffee.com/gabbygamer
- **Bug Reports & Feature Requests:** [GitHub Issues](https://github.com/Gabbygamer1973/poe2-price-companion/issues)
