"""Persistence for appraisal queue auto-save and My Listings sold-item detection."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import LISTINGS_SNAPSHOT_PATH, QUEUE_STATE_PATH
from .parser import ParsedItem, parse_item_text
from .pricing import PriceEstimate
from .trade_api import TradeListing, TradeSearchResult


def save_queue_state(entries: List[Any], path: Path = QUEUE_STATE_PATH) -> None:
    """Serialize current appraisal queue entries to JSON so restarts keep your batch."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: List[Dict[str, Any]] = []
    for e in entries:
        sr_dict: Optional[Dict[str, Any]] = None
        if e.search_result is not None:
            sr_dict = {
                "query_id": e.search_result.query_id,
                "trade_url": e.search_result.trade_url,
                "total_matches": e.search_result.total_matches,
                "listings": [asdict(l) for l in e.search_result.listings],
                "used_mod_texts": list(e.search_result.used_mod_texts),
                "relaxed": e.search_result.relaxed,
                "note": e.search_result.note,
            }
        est_dict = asdict(e.estimate) if e.estimate is not None else None
        payload.append(
            {
                "raw_text": e.item.raw_text,
                "mod_enabled": [m.enabled for m in e.item.mods],
                "status": "Queued" if e.status == "Searching" else e.status,
                "error_message": e.error_message,
                "done": bool(e.done),
                "added_at": e.added_at,
                "listed_amount": float(getattr(e, "listed_amount", 0.0) or 0.0),
                "listed_currency": str(getattr(e, "listed_currency", "") or ""),
                "listed_stash": str(getattr(e, "listed_stash", "") or ""),
                "search_result": sr_dict,
                "estimate": est_dict,
            }
        )
    try:
        path.write_text(json.dumps({"entries": payload}, indent=2), encoding="utf-8")
    except OSError:
        pass


def load_queue_state(path: Path = QUEUE_STATE_PATH) -> List[Dict[str, Any]]:
    """Load saved queue state dictionaries (parsed back into ParsedItem + results)."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    restored: List[Dict[str, Any]] = []
    for row in raw.get("entries", []):
        if not isinstance(row, dict):
            continue
        item: Optional[ParsedItem] = parse_item_text(str(row.get("raw_text", "")))
        if item is None:
            continue
        enabled_flags = row.get("mod_enabled")
        if isinstance(enabled_flags, list):
            for mod, flag in zip(item.mods, enabled_flags):
                mod.enabled = bool(flag)

        sr: Optional[TradeSearchResult] = None
        sr_raw = row.get("search_result")
        if isinstance(sr_raw, dict):
            listings: List[TradeListing] = []
            for lr in sr_raw.get("listings", []):
                if isinstance(lr, dict):
                    try:
                        listings.append(TradeListing(**lr))
                    except TypeError:
                        pass
            sr = TradeSearchResult(
                query_id=str(sr_raw.get("query_id", "")),
                trade_url=str(sr_raw.get("trade_url", "")),
                total_matches=int(sr_raw.get("total_matches", 0)),
                listings=listings,
                used_mod_texts=list(sr_raw.get("used_mod_texts", [])),
                relaxed=bool(sr_raw.get("relaxed", False)),
                note=str(sr_raw.get("note", "")),
            )

        est: Optional[PriceEstimate] = None
        est_raw = row.get("estimate")
        if isinstance(est_raw, dict):
            try:
                est = PriceEstimate(**est_raw)
            except TypeError:
                est = None

        restored.append(
            {
                "item": item,
                "status": str(row.get("status", "Priced" if est else "Queued")),
                "error_message": str(row.get("error_message", "")),
                "done": bool(row.get("done", False)),
                "added_at": str(row.get("added_at", "")),
                "listed_amount": float(row.get("listed_amount", 0.0) or 0.0),
                "listed_currency": str(row.get("listed_currency", "") or ""),
                "listed_stash": str(row.get("listed_stash", "") or ""),
                "search_result": sr,
                "estimate": est,
            }
        )
    return restored


def load_listings_snapshot(path: Path = LISTINGS_SNAPSHOT_PATH) -> Dict[str, Any]:
    """Load the saved My Listings snapshot, pending misses, and sold history."""
    if not path.exists():
        return {"league": "", "account": "", "listings": {}, "pending_missing": {}, "sold_history": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("listings", {})
            data.setdefault("pending_missing", {})
            data.setdefault("sold_history", [])
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"league": "", "account": "", "listings": {}, "pending_missing": {}, "sold_history": []}


def _item_fingerprint(item: Dict[str, Any]) -> Tuple[str, Any, str]:
    """Build a stable re-price/move matching key when listing_id changes."""
    return (
        str(item.get("display_name") or "").strip().lower(),
        item.get("item_level"),
        str(item.get("base_type") or "").strip().lower(),
    )


def diff_and_save_listings_snapshot(
    league: str,
    account: str,
    current_listings: List[Dict[str, Any]],
    *,
    all_live_ids: Optional[List[str]] = None,
    total_live: Optional[int] = None,
    confirm_misses: int = 2,
    path: Path = LISTINGS_SNAPSHOT_PATH,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compare live listings against previous snapshot to detect genuinely sold items.

    Safeguards against false positives:
      1. Window truncation: honors all_live_ids (up to 100 search IDs, not just the top 40 fetched)
         and ignores items that may have rolled past slot #100 when total_live > len(all_live_ids).
      2. Re-price / move dedup: ignores a vanished listing_id when the same item_id or a newly
         appeared listing with the same (display_name, item_level, base_type) is still live.
      3. API glitch / bulk-tab drop guard: suppresses empty outages (0 results when >=3 tracked),
         >=50% mass drops, and >=5 items vanishing from the exact same stash tab in one poll.
      4. Multi-poll confirmation (default confirm_misses=2): transient GGG indexer blips recover
         silently on the next poll instead of firing fake "Item Sold!" toasts.
      5. Self-healing sold history: prunes any past sold_history entry whose exact listing_id is
         currently live again on the account.

    Returns:
        (newly_sold, full_sold_history)
    """
    from collections import Counter

    prev = load_listings_snapshot(path)
    prev_map: Dict[str, Dict[str, Any]] = {}
    prev_pending: Dict[str, Dict[str, Any]] = {}
    sold_history: List[Dict[str, Any]] = list(prev.get("sold_history", []))

    same_context = (
        prev.get("league", "").lower() == league.lower()
        and prev.get("account", "").lower() == account.lower()
    )
    if same_context and isinstance(prev.get("listings"), dict):
        prev_map = dict(prev["listings"])
        if isinstance(prev.get("pending_missing"), dict):
            prev_pending = dict(prev["pending_missing"])
    else:
        sold_history = []

    current_map: Dict[str, Dict[str, Any]] = {}
    for item in current_listings:
        lid = str(item.get("listing_id", ""))
        if lid:
            current_map[lid] = item

    live_id_set = set(current_map.keys())
    if all_live_ids is not None:
        live_id_set.update(str(x) for x in all_live_ids if x)

    effective_total = int(total_live) if total_live is not None else len(live_id_set)
    is_truncated = (all_live_ids is not None) and (effective_total > len(all_live_ids))

    # Self-heal: if an item previously logged as sold is actually still live with the same listing_id, prune it
    if sold_history and live_id_set:
        sold_history = [
            row for row in sold_history if str(row.get("listing_id", "")) not in live_id_set
        ]

    # Guard against transient empty API responses when the user previously had active listings
    if len(prev_map) >= 3 and len(live_id_set) == 0 and effective_total == 0:
        return [], sold_history

    # Preserve tracked items that moved past the top-40 fetch cap but are still live in search IDs (#41-#100)
    next_map: Dict[str, Dict[str, Any]] = dict(current_map)
    for lid, old_item in prev_map.items():
        if lid not in next_map and lid in live_id_set:
            next_map[lid] = old_item
    for lid, pend in prev_pending.items():
        if lid in live_id_set and lid not in next_map:
            old_item = pend.get("item")
            if isinstance(old_item, dict):
                next_map[lid] = old_item

    # Oldest indexed timestamp among current fetched listings (used only when total > 100)
    fetched_indexed = [str(it.get("indexed") or "") for it in current_listings if it.get("indexed")]
    oldest_fetched_indexed = min(fetched_indexed) if fetched_indexed else ""

    # Re-price / move dedup pools: exact item_id + newly appeared item fingerprints
    current_item_ids = {
        str(it.get("item_id") or "") for it in current_listings if it.get("item_id")
    }
    new_fingerprints: Counter[Tuple[str, Any, str]] = Counter()
    for lid, item in current_map.items():
        if lid not in prev_map and lid not in prev_pending:
            fp = _item_fingerprint(item)
            if fp[0]:
                new_fingerprints[fp] += 1

    # Gather every previously tracked or pending listing that is absent from live_id_set
    missing_pool: List[Tuple[str, Dict[str, Any], int]] = []
    seen_missing: set[str] = set()
    for lid, pend in prev_pending.items():
        if lid in live_id_set:
            continue
        old_item = pend.get("item")
        if isinstance(old_item, dict):
            prev_misses = max(1, int(pend.get("misses", 1) or 1))
            missing_pool.append((lid, old_item, prev_misses))
            seen_missing.add(lid)
    for lid, old_item in prev_map.items():
        if lid in live_id_set or lid in seen_missing:
            continue
        missing_pool.append((lid, old_item, 0))
        seen_missing.add(lid)

    candidates: List[Tuple[str, Dict[str, Any], int]] = []
    for lid, old_item, prev_misses in missing_pool:
        # 1. If search is truncated (>100 listings), ignore items that may have rolled past slot #100
        if is_truncated:
            old_idx = str(old_item.get("indexed") or "")
            if not old_idx or (oldest_fetched_indexed and old_idx <= oldest_fetched_indexed):
                continue

        # 2. If the same exact item_id is still live, it was re-priced or moved (not sold)
        old_item_id = str(old_item.get("item_id") or "")
        if old_item_id and old_item_id in current_item_ids:
            continue

        # 3. If a brand-new listing with the same item fingerprint appeared, it was re-priced/moved
        fp = _item_fingerprint(old_item)
        if fp[0] and new_fingerprints.get(fp, 0) > 0:
            new_fingerprints[fp] -= 1
            continue

        candidates.append((lid, old_item, prev_misses + 1))

    # 4. Bulk-drop / stash-tab-unlisted guard
    suppress_all = (
        len(prev_map) >= 4
        and len(candidates) >= 3
        and len(candidates) >= (len(prev_map) * 0.5)
    )
    if suppress_all:
        candidates = []
    elif candidates:
        tab_counts: Counter[str] = Counter()
        for _lid, old_item, _m in candidates:
            tab = str(old_item.get("stash_name") or "").strip()
            if tab and tab != "—":
                tab_counts[tab] += 1
        bulk_tabs = {tab for tab, cnt in tab_counts.items() if cnt >= 5}
        if bulk_tabs:
            candidates = [
                c
                for c in candidates
                if str(c[1].get("stash_name") or "").strip() not in bulk_tabs
            ]

    # 5. Multi-poll confirmation (default 2 consecutive misses)
    required_misses = max(1, int(confirm_misses))
    newly_sold: List[Dict[str, Any]] = []
    next_pending: Dict[str, Dict[str, Any]] = {}
    now_dt = datetime.now()
    now_str = now_dt.strftime("%H:%M")
    now_iso = now_dt.isoformat(timespec="seconds")

    for lid, old_item, misses in candidates:
        if misses >= required_misses:
            sold_entry = {
                "listing_id": lid,
                "display_name": old_item.get("display_name", "Unknown Item"),
                "amount": old_item.get("amount", 0.0),
                "currency": old_item.get("currency", ""),
                "stash_name": old_item.get("stash_name", ""),
                "detected_at": now_str,
                "sold_at_iso": now_iso,
            }
            newly_sold.append(sold_entry)
        else:
            next_pending[lid] = {"item": old_item, "misses": misses}

    if newly_sold:
        sold_history = (newly_sold + sold_history)[:200]

    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(
            json.dumps(
                {
                    "league": league,
                    "account": account,
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                    "listings": next_map,
                    "pending_missing": next_pending,
                    "sold_history": sold_history,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass

    return newly_sold, sold_history
