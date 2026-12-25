# Changelog

All notable changes to **PoE 2 Price Companion** are documented in this file.

## [1.6.1] - 2026-12-25
### Fixed
- **Prevented 1800s (30-Minute) Rate-Limit Penalty Jumps**: Upgraded `RateLimiter` to full sliding-window timestamp tracking:
  - Keeps 2 slots of safety headroom on heavy-penalty/long windows (`penalty >= 300s` or `period >= 120s`, such as `30:300:1800`) and waits for the exact oldest slot to age out instead of blindly firing after 12s.
  - Smoothly ramps pacing on large batches (**Audit Entire Shop** / **Audit All Stale**) while keeping normal 1–12 item appraisals at full speed.
  - Formats waits ≥60s cleanly as `Xm Ys` and fails fast with a readable countdown if an external `>60s` GGG cooldown is already active instead of freezing the queue silently.

## [1.6.0] - 2026-12-25
### Added
- **Shop Reprice Audit Mode (100% ToS-Safe)**: Audit and reprice your Merchant Shop without pulling items out in-game:
  - Added **Audit All Stale** and **Audit Entire Shop** buttons in **My Listings** to queue your live shop listings with their current listed price and stash tab attached.
  - Shows **Old vs. New Price Deltas** (`-38%`, `Fair ✓`, `+100%`) directly in the Queue table, a color-coded **Shop Reprice Banner** in the Inspector, and shop tab + old price in Compact HUD.
  - Added 1-click **Skip Fair** button in the Queue action bar to mark items already within **±15%** of their listed price as Done ✓ and jump straight to the first item needing repricing (auto-copying its name for `Ctrl+F` search; press `Alt+E` to copy the new price and `Alt+D` to advance).

### Improved
- **HTTP 502 / 503 / 504 Resilience**: Automatically retries transient GGG `poe2trade` server blips once before surfacing a clear server-unavailable message.
- **Inspector Layout Polish**: Tightened copy-row buttons and added dynamic text wrapping on the Range line so `poe2trade ↗` and conversion notes never clip on narrower window widths.

## [1.5.2] - 2026-12-21
### Fixed
- **False "Item Sold!" Popups**: Overhauled My Listings sold-item detection with 5 layers of protection:
  - Checks all live `poe2trade` search IDs (up to 100) instead of only the top 40 fetched rows, and ignores older tail items rolling past #100 on large shops (>100 listings).
  - Deduplicates re-priced, moved, and re-indexed items using GGG's stable `item_id` and item fingerprints so changing a price never triggers a fake sale.
  - Requires **2-poll confirmation** with an automatic 45-second follow-up verification check so transient GGG trade indexer blips recover silently.
  - Guards against empty API responses, ≥50% sudden drops, and bulk stash-tab unlisting (≥5 items from the same tab disappearing at once).
  - Self-heals **Sold History** automatically if a previously mis-logged `listing_id` shows up live again.

## [1.5.1] - 2026-12-19
### Added
- **In-App Start with Windows Toggle**: Enable or disable launching automatically on Windows sign-in directly under **Settings → Windows Startup & System Tray** (`HKCU\...\Run`, synced with the Windows installer and legacy Startup shortcuts).
- **Start Minimized to System Tray**: Optional setting (`--minimized`) to start silently in the Windows notification area on sign-in without flashing over your desktop.
- **Formatted Patch Notes in Update Dialog**: Releases now publish curated patch notes automatically and render Markdown headings, bold highlights, inline code, and bullets cleanly in the **Update Available** window.

### Fixed
- Prevented the background topmost refresh tick from touching the window while hidden in the system tray.

## [1.5.0] - 2026-12-19
### Added
- **7-Day Currency History Backfill**: Automatically pulls 7-day `Divine`, `Chaos`, and `Annul` sparkline trends from `poe.ninja` on first launch in a league and merges them behind live hourly `poe2trade` snapshots.
- **Customizable Global Hotkeys**: Control the companion from in-game via Win32 `RegisterHotKey` (`Alt+Q` Toggle HUD/Restore, `Alt+D` Done & Next, `Alt+E` Copy Suggested Price) — configurable in **Settings → Global Hotkeys**.
- **Inspector Price-Cluster Visual Bar**: Plots skipped price-fixers (red), market cluster comps (blue), and your suggested price (gold diamond) inside the Price Callout Card.
- **Auto-Refresh Sold Alerts & Profit Tracker**: Optional periodic My Listings refresh with non-focus-stealing bottom-right **Item Sold!** toasts, chime alerts, **Today / 7d / All** sales totals, and **Export CSV** for sales history.
- **Dump-Tab Triage**: Configurable **DUMP threshold (ex)** in Settings plus a 1-click **Clear Dump** button in the queue action bar.
- **Native Windows System Tray Icon**: Notification-area icon with quick menu (`Open`, `Toggle Compact HUD`, `Pause/Resume Ctrl+C`, `Currency Exchange History`, `Check for Updates`, `Exit`) and optional minimize-to-tray on close.
- **Open Prefix / Suffix & Mod Tiers**: Parses `Ctrl+Alt+C` Prefix/Suffix headers & tiers (including hybrid mods), showing crafting badges like `2P / 3S · Open Prefix` in the Inspector and Side-by-Side Comparison cards.

## [1.4.0] - 2026-12-19
### Added
- **Currency Exchange History Graph & Quick Converter**: Click the live rates badge (`📈 1 div = ...`) to view interactive histogram + trend line charts for `Divine → Ex`, `Chaos → Ex`, `Divine → Chaos`, and `Annul → Ex` (`24h / 7d / 30d / All`), hover crosshair tooltips, KPI cards, automatic hourly per-league tracking, and a live multi-currency quick converter.

## [1.3.1] - 2026-12-19
### Added
- **Auto-Copy Item Name for Stash Search**: Selecting a queue row or clicking **Done ✓ & Copy Next** automatically copies the clean item name so you can immediately press `Ctrl+F` → `Ctrl+V` in PoE 2 to highlight it in your stash/inventory.
- Added 1-click **Copy Name** controls across the Inspector, Side-by-Side Comparison footer, queue right-click menu, and clickable item titles.

## [1.3.0] - 2026-12-19
### Added
- **Multi-Select & Batch Processing**: Select multiple appraisals (`Ctrl+Click`, `Shift+Click`, `Ctrl+A`, `Delete`) to batch Mark Done/Undone, Re-check, Nudge ±10%, Copy Price Summary, Export Selected CSV, or Remove.
- Multi-select support in **My Listings** to batch **Re-price Selected in Queue**.

## [1.2.3] - 2026-12-19
### Fixed
- Eliminated 750ms Z-order flicker when the Side-by-Side Comparison window is open while **Pin Top** is active.

## [1.2.2] - 2026-12-19
### Fixed
- Fixed right-click context menu cursor positioning and multi-monitor work-area clamping.

## [1.2.1] - 2026-12-19
### Fixed
- Kept right-click context menus and the Side-by-Side Comparison window pinned above the main window when **Pin Top** is enabled.

## [1.2.0] - 2026-12-19
### Added
- **Side-by-Side Item Comparison & PoE 2 Item Cards**: Double-click or right-click any comparable listing (or queued item) to inspect items and compare mod rolls side-by-side (`+N` / `-N` / `=` / `★` diffs, `iLvl` delta, `◀ Prev` / `Next ▶` navigation).
- **Guided POESESSID Helper**: Built-in 3-step setup wizard with automatic clipboard capture (handles bare tokens, DevTools cookie rows, and Cookie headers) and live `pathofexile.com` verification.
- **Complete User Guide**: Added `USER_GUIDE.md` with a direct **User Guide ↗** link in Settings.

## [1.1.4] - 2026-12-19
### Added
- Added **♥ Support** (Buy Me a Coffee) button in the top toolbar and README badges.

## [1.1.3] - 2026-12-19
### Added
- Added quiet periodic background update checks (default every 4 hours, configurable in Settings).

## [1.1.2] - 2026-12-19
### Changed
- Whole-number price conversion now automatically selects the lowest numerical whole-number liquid currency using live league rates (e.g., `45 chaos` instead of `450 ex`).

## [1.1.1] - 2026-12-19
### Added
- Whole-number currency ladder conversion (`Mirror → Divine → Chaos ↔ Exalted → Vaal/Alch/Regal`), live equivalent conversion display, and live `Orb of Annulment` rate syncing.

## [1.1.0] - 2026-12-19
### Added
- **Native Windows Installer** (`PoE2PriceCompanion-Setup-X.Y.Z.exe` via Inno Setup 6) with per-user install (no UAC prompt), Start Menu / Desktop / Startup shortcuts, single-instance focus, taskbar AppUserModelID, and `%LOCALAPPDATA%` storage.
- **In-App SHA-256 Verified Auto-Updater** powered by GitHub Releases.
