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
                "search_result": sr,
                "estimate": est,
            }
        )
    return restored


def load_listings_snapshot(path: Path = LISTINGS_SNAPSHOT_PATH) -> Dict[str, Any]:
    """Load the saved My Listings snapshot and sold history."""
    if not path.exists():
        return {"league": "", "account": "", "listings": {}, "sold_history": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("listings", {})
            data.setdefault("sold_history", [])
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"league": "", "account": "", "listings": {}, "sold_history": []}


def diff_and_save_listings_snapshot(
    league: str,
    account: str,
    current_listings: List[Dict[str, Any]],
    *,
    path: Path = LISTINGS_SNAPSHOT_PATH,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compare live listings against previous snapshot to detect sold/removed items.

    Returns:
        (newly_sold, full_sold_history)
    """
    prev = load_listings_snapshot(path)
    prev_map: Dict[str, Dict[str, Any]] = {}
    sold_history: List[Dict[str, Any]] = list(prev.get("sold_history", []))

    same_context = (
        prev.get("league", "").lower() == league.lower()
        and prev.get("account", "").lower() == account.lower()
    )
    if same_context and isinstance(prev.get("listings"), dict):
        prev_map = prev["listings"]
    else:
        sold_history = []

    current_map: Dict[str, Dict[str, Any]] = {}
    for item in current_listings:
        lid = str(item.get("listing_id", ""))
        if lid:
            current_map[lid] = item

    newly_sold: List[Dict[str, Any]] = []
    now_dt = datetime.now()
    now_str = now_dt.strftime("%H:%M")
    now_iso = now_dt.isoformat(timespec="seconds")
    if prev_map:
        for lid, old_item in prev_map.items():
            if lid not in current_map:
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
                    "listings": current_map,
                    "sold_history": sold_history,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass

    return newly_sold, sold_history
