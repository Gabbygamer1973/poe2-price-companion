"""Per-league currency exchange rate history storage and trend statistics."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .config import RATE_HISTORY_PATH

MAX_POINTS_PER_LEAGUE = 1000
MIN_APPEND_INTERVAL_SECONDS = 600  # 10 minutes if rates haven't changed

PAIR_OPTIONS: Tuple[Tuple[str, str, str], ...] = (
    ("divine_ex", "Divine → Ex", "ex"),
    ("chaos_ex", "Chaos → Ex", "ex"),
    ("divine_chaos", "Divine → Chaos", "chaos"),
    ("annul_ex", "Annul → Ex", "ex"),
)

TIMEFRAME_HOURS: Dict[str, Optional[float]] = {
    "24h": 24.0,
    "7d": 24.0 * 7,
    "30d": 24.0 * 30,
    "All": None,
}


@dataclass
class RatePoint:
    timestamp: datetime
    value: float


@dataclass
class RateStats:
    points: List[RatePoint]
    current: Optional[float]
    min_val: Optional[float]
    max_val: Optional[float]
    avg_val: Optional[float]
    delta: float
    delta_pct: float


def _load_raw_history(path: Path = RATE_HISTORY_PATH) -> Dict[str, Any]:
    if not path.exists():
        return {"leagues": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("leagues"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"leagues": {}}


def _save_raw_history(data: Dict[str, Any], path: Path = RATE_HISTORY_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def record_rate_snapshot(
    league: str,
    rates: Dict[str, float],
    *,
    now: Optional[datetime] = None,
    path: Path = RATE_HISTORY_PATH,
) -> Dict[str, Any]:
    """Append (or refresh) a currency rate snapshot for `league`."""
    league_key = (league or "Standard").strip() or "Standard"
    ts = now or datetime.now()
    entry: Dict[str, Any] = {"ts": ts.isoformat(timespec="seconds")}
    for key in ("divine", "chaos", "annul"):
        val = rates.get(key)
        if isinstance(val, (int, float)) and val > 0:
            entry[key] = round(float(val), 3)

    if len(entry) <= 1:
        return entry

    data = _load_raw_history(path)
    rows: List[Dict[str, Any]] = list(data["leagues"].get(league_key, []))

    replaced = False
    if rows:
        last = rows[-1]
        try:
            last_dt = datetime.fromisoformat(str(last.get("ts", "")))
            age_s = abs((ts - last_dt).total_seconds())
        except ValueError:
            age_s = MIN_APPEND_INTERVAL_SECONDS + 1
        same_vals = all(
            last.get(k) == entry.get(k) for k in ("divine", "chaos", "annul")
        )
        if same_vals and age_s < MIN_APPEND_INTERVAL_SECONDS:
            rows[-1] = entry
            replaced = True

    if not replaced:
        rows.append(entry)
        if len(rows) > MAX_POINTS_PER_LEAGUE:
            rows = rows[-MAX_POINTS_PER_LEAGUE:]

    data["leagues"][league_key] = rows
    _save_raw_history(data, path)
    return entry


def parse_poe_ninja_currency_history(
    payload: Dict[str, Any],
    *,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Reconstruct up to 7 days of daily (divine, chaos, annul) snapshots in Exalted from poe.ninja."""
    if not isinstance(payload, dict):
        return []
    core = payload.get("core") or {}
    primary = str(core.get("primary") or "exalted").lower()
    core_rates = core.get("rates") or {}

    # Convert primaryValue into Exalted Orbs
    primary_to_ex = 1.0
    if primary != "exalted":
        ex_per_primary = core_rates.get("exalted")
        if isinstance(ex_per_primary, (int, float)) and ex_per_primary > 0:
            primary_to_ex = float(ex_per_primary)
        else:
            return []

    lines = payload.get("lines")
    if not isinstance(lines, list):
        return []

    ref_now = (now or datetime.now()).replace(minute=0, second=0, microsecond=0)
    by_day_offset: Dict[int, Dict[str, float]] = {}

    for row in lines:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("id") or "").lower().strip()
        if cid not in ("divine", "chaos", "annul"):
            continue
        pval = row.get("primaryValue")
        if not isinstance(pval, (int, float)) or pval <= 0:
            continue
        curr_ex = float(pval) * primary_to_ex

        spark = row.get("sparkline") or {}
        sdata = spark.get("data") if isinstance(spark, dict) else None
        if isinstance(sdata, list) and sdata:
            # Find last non-null percentage to anchor baseline
            last_pct: Optional[float] = None
            for v in reversed(sdata):
                if isinstance(v, (int, float)):
                    last_pct = float(v)
                    break
            denom = 1.0 + (last_pct / 100.0) if last_pct is not None else 1.0
            if denom <= 0.01:
                denom = 1.0
            baseline = curr_ex / denom
            n = len(sdata)
            for idx, pct in enumerate(sdata):
                if not isinstance(pct, (int, float)):
                    continue
                val = baseline * (1.0 + float(pct) / 100.0)
                if val > 0:
                    days_ago = n - 1 - idx
                    by_day_offset.setdefault(days_ago, {})[cid] = round(val, 3)
        else:
            by_day_offset.setdefault(0, {})[cid] = round(curr_ex, 3)

    snapshots: List[Dict[str, Any]] = []
    for days_ago in sorted(by_day_offset.keys(), reverse=True):
        day_dt = ref_now - timedelta(days=days_ago)
        snap: Dict[str, Any] = {"ts": day_dt.isoformat(timespec="seconds"), "source": "poe.ninja"}
        snap.update(by_day_offset[days_ago])
        snapshots.append(snap)
    return snapshots


def backfill_league_history_from_poe_ninja(
    league: str,
    *,
    path: Path = RATE_HISTORY_PATH,
    timeout: float = 10.0,
) -> int:
    """Fetch 7-day currency sparkline history from poe.ninja and merge older days into local history.

    Returns the number of historical snapshots added (0 on failure or if already populated).
    """
    league_key = (league or "Standard").strip() or "Standard"
    url = (
        "https://poe.ninja/poe2/api/economy/exchange/current/overview?"
        + urllib.parse.urlencode({"league": league_key, "type": "Currency"})
    )
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": f"poe2-price-companion/{__version__} (local-desktop-tool)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError, UnicodeDecodeError):
        return 0

    incoming = parse_poe_ninja_currency_history(payload)
    if not incoming:
        return 0

    data = _load_raw_history(path)
    existing: List[Dict[str, Any]] = list(data["leagues"].get(league_key, []))

    # Keep all local snapshots intact; only insert poe.ninja daily points on days not already covered
    covered_days = set()
    for row in existing:
        ts_str = str(row.get("ts") or "")
        if len(ts_str) >= 10:
            covered_days.add(ts_str[:10])

    added = 0
    for snap in incoming:
        day_key = str(snap.get("ts") or "")[:10]
        if day_key and day_key not in covered_days:
            existing.append(snap)
            covered_days.add(day_key)
            added += 1

    if added > 0:
        existing.sort(key=lambda r: str(r.get("ts") or ""))
        if len(existing) > MAX_POINTS_PER_LEAGUE:
            existing = existing[-MAX_POINTS_PER_LEAGUE:]
        data["leagues"][league_key] = existing
        _save_raw_history(data, path)
    return added


def load_league_history(
    league: str,
    *,
    path: Path = RATE_HISTORY_PATH,
) -> List[Dict[str, Any]]:
    """Return raw snapshot dictionaries for `league` sorted chronologically."""
    league_key = (league or "Standard").strip() or "Standard"
    data = _load_raw_history(path)
    rows = data["leagues"].get(league_key, [])
    return [r for r in rows if isinstance(r, dict) and r.get("ts")]


def _extract_pair_value(row: Dict[str, Any], pair_key: str) -> Optional[float]:
    if pair_key == "divine_ex":
        v = row.get("divine")
        return float(v) if isinstance(v, (int, float)) and v > 0 else None
    if pair_key == "chaos_ex":
        v = row.get("chaos")
        return float(v) if isinstance(v, (int, float)) and v > 0 else None
    if pair_key == "annul_ex":
        v = row.get("annul")
        return float(v) if isinstance(v, (int, float)) and v > 0 else None
    if pair_key == "divine_chaos":
        div = row.get("divine")
        ch = row.get("chaos")
        if isinstance(div, (int, float)) and isinstance(ch, (int, float)) and div > 0 and ch > 0:
            return round(float(div) / float(ch), 2)
        return None
    return None


def compute_rate_stats(
    rows: List[Dict[str, Any]],
    pair_key: str,
    timeframe: str = "7d",
    *,
    now: Optional[datetime] = None,
    fallback_rates: Optional[Dict[str, float]] = None,
) -> RateStats:
    """Filter history by timeframe and compute min/max/avg/delta stats for `pair_key`."""
    ref_now = now or datetime.now()
    window_hrs = TIMEFRAME_HOURS.get(timeframe)
    cutoff = (ref_now - timedelta(hours=window_hrs)) if window_hrs is not None else None

    points: List[RatePoint] = []
    for row in rows:
        try:
            dt = datetime.fromisoformat(str(row.get("ts", "")))
        except ValueError:
            continue
        if cutoff is not None and dt < cutoff:
            continue
        val = _extract_pair_value(row, pair_key)
        if val is not None:
            points.append(RatePoint(timestamp=dt, value=val))

    points.sort(key=lambda p: p.timestamp)

    # If no points in window, seed a live point from fallback_rates so UI always shows current value
    if not points and fallback_rates:
        val = _extract_pair_value(fallback_rates, pair_key)
        if val is not None:
            points.append(RatePoint(timestamp=ref_now, value=val))

    if not points:
        return RateStats([], None, None, None, None, 0.0, 0.0)

    vals = [p.value for p in points]
    first_v = vals[0]
    curr_v = vals[-1]
    delta = curr_v - first_v
    delta_pct = (delta / first_v * 100.0) if first_v > 0 else 0.0
    return RateStats(
        points=points,
        current=curr_v,
        min_val=min(vals),
        max_val=max(vals),
        avg_val=sum(vals) / len(vals),
        delta=delta,
        delta_pct=delta_pct,
    )
