"""Market price estimation, price-fixer filtering, and formatting."""

from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .config import AppConfig
from .parser import ParsedItem
from .trade_api import TradeListing, TradeSearchResult

CURRENCY_SHORT_LABELS: Dict[str, str] = {
    "exalted": "ex",
    "exalt": "ex",
    "divine": "div",
    "chaos": "chaos",
    "annul": "annul",
    "chance": "chance",
    "alch": "alch",
    "alchemy": "alch",
    "regal": "regal",
    "vaal": "vaal",
    "mirror": "mirror",
}


@dataclass
class PriceEstimate:
    suggested_amount: float
    suggested_currency: str
    suggested_exalted: float
    min_exalted: float
    median_exalted: float
    max_exalted: float
    sample_size: int
    unique_sellers: int
    confidence: str  # High | Medium | Low
    stack_size: int = 1
    note: str = ""

    @property
    def short_currency(self) -> str:
        return CURRENCY_SHORT_LABELS.get(self.suggested_currency, self.suggested_currency)

    @property
    def paste_number(self) -> str:
        if float(self.suggested_amount).is_integer():
            return str(int(self.suggested_amount))
        return f"{self.suggested_amount:.2f}".rstrip("0").rstrip(".")

    @property
    def paste_note(self) -> str:
        return f"~price {self.paste_number} {self.suggested_currency}"

    def format_display(self, divine_rate: float = 120.0) -> str:
        base = f"{self.paste_number} {self.short_currency}"
        if self.stack_size > 1:
            total_ex = self.suggested_exalted * self.stack_size
            return f"{base}/ea (~{format_compact_ex(total_ex, divine_rate=divine_rate)} total)"
        return base

    def format_range(self, divine_rate: float = 120.0) -> str:
        return (
            f"{format_compact_ex(self.min_exalted, divine_rate=divine_rate)} – "
            f"{format_compact_ex(self.max_exalted, divine_rate=divine_rate)}"
        )

    @property
    def display_price(self) -> str:
        return self.format_display()

    @property
    def market_range_text(self) -> str:
        return self.format_range()


def format_compact_ex(exalted_value: float, divine_rate: float = 120.0) -> str:
    if exalted_value >= divine_rate * 0.95 and divine_rate > 0:
        div_val = exalted_value / divine_rate
        if div_val >= 10:
            return f"{round(div_val):.0f} div"
        return f"{div_val:.1f} div".replace(".0 ", " ")
    if exalted_value >= 1:
        return f"{round(exalted_value):.0f} ex"
    return f"{exalted_value:.2f} ex"


def to_exalted(amount: float, currency: str, rates: Dict[str, float]) -> Optional[float]:
    key = currency.lower().strip()
    rate = rates.get(key)
    if rate is None:
        return None
    return amount * rate


def _round_clean_price(amount: float, currency: str, *, whole_numbers: bool = False) -> float:
    if currency == "divine":
        if whole_numbers or amount >= 10:
            return float(max(1, round(amount)))
        if amount >= 5:
            return max(0.5, round(amount * 2) / 2)
        return max(0.5, round(amount, 1))
    # Exalted / Chaos / other orbs: clean integers >= 1
    if amount >= 1:
        return float(max(1, round(amount)))
    return 1.0


def format_currency_equivalents(estimate: PriceEstimate, config: AppConfig) -> str:
    """Return a concise conversion string showing equivalent prices in other major currencies."""
    ex_val = estimate.suggested_exalted
    if ex_val <= 0:
        return ""
    rates = config.currency_rates
    cur = estimate.suggested_currency.lower()
    div_rate = float(rates.get("divine", 0.0) or 0.0)
    chaos_rate = float(rates.get("chaos", 0.0) or 0.0)
    vaal_rate = float(rates.get("vaal", 0.0) or 0.0)
    alch_rate = float(rates.get("alch", 0.0) or 0.0)

    parts: List[str] = []
    if cur != "divine" and div_rate > 0 and (ex_val / div_rate) >= 0.1:
        div_eq = ex_val / div_rate
        div_str = f"{div_eq:.2f}".rstrip("0").rstrip(".") if div_eq < 10 else f"{round(div_eq):.0f}"
        parts.append(f"{div_str} div")
    if cur not in ("exalted", "exalt"):
        if ex_val >= 1.0:
            ex_whole = max(1, int(round(ex_val)))
            parts.append(f"{ex_whole} ex")
        else:
            ex_str = f"{ex_val:.2f}".rstrip("0").rstrip(".")
            parts.append(f"{ex_str} ex")
    if cur != "chaos" and chaos_rate > 0 and (ex_val / chaos_rate) >= 1.0:
        chaos_whole = max(1, int(round(ex_val / chaos_rate)))
        parts.append(f"{chaos_whole} chaos")
    if ex_val < 1.0:
        if cur != "vaal" and vaal_rate > 0 and (ex_val / vaal_rate) >= 0.75:
            parts.append(f"{max(1, int(round(ex_val / vaal_rate)))} vaal")
        if cur != "alch" and alch_rate > 0 and (ex_val / alch_rate) >= 0.75:
            parts.append(f"{max(1, int(round(ex_val / alch_rate)))} alch")

    if not parts:
        return ""
    return "≈ " + "  ·  ".join(parts)


def choose_whole_number_price(
    target_ex: float,
    preferred_currency: str,
    rates: Dict[str, float],
    *,
    dominant_currency: str = "",
    snap_tolerance: float = 0.05,
) -> Tuple[str, float, float, Optional[Tuple[str, float]]]:
    """Choose the lowest numerical whole-number currency & amount across the live currency ladder.

    Evaluates liquid trade currencies (mirror, divine, chaos, exalted — plus dominant_currency
    if mapped, and vaal/alch/regal when target_ex < 1 ex) sorted by descending live exchange rate
    (highest value per orb = lowest numerical quantity). Picks the first currency that yields a
    whole number >= 1 within `snap_tolerance` (5%) of `target_ex` (or >= 10 units).

    Examples (at live rates 1 div = 250 ex, 1 chaos = 10 ex):
      - 450 ex (1.8 div) -> 45 chaos (instead of 450 ex)
      - 250 ex (1.0 div) -> 1 div
      - 40 ex            -> 4 chaos (instead of 40 ex)
      - 25 ex (2.5 ch)   -> 25 ex (2.5 chaos is not close to whole)
      - 0.5 ex           -> 1 vaal

    Returns:
        (currency, amount, exalted_value, converted_from)
        where `converted_from` is `(orig_currency, orig_fractional_amount)` if converted.
    """
    pref = preferred_currency.lower().strip()
    pref_rate = float(rates.get(pref, 0.0) or 0.0)
    if target_ex <= 0:
        amt = _round_clean_price(1.0, "exalted", whole_numbers=True)
        return "exalted", amt, amt, None

    # Liquid trade pool (tie-breaker priority prefers standard liquid currencies on equal rates)
    tie_priority = {
        "mirror": 0,
        "divine": 1,
        "exalted": 2,
        "chaos": 3,
        "annul": 4,
        "vaal": 5,
        "alch": 6,
        "regal": 7,
    }
    pool: List[str] = ["mirror", "divine", "chaos", "exalted"]
    dom = dominant_currency.lower().strip()
    if dom and dom not in pool and float(rates.get(dom, 0.0) or 0.0) > 0:
        pool.append(dom)
    if pref and pref not in pool and pref_rate > 0:
        pool.append(pref)
    if target_ex < 0.95:
        for sub_cur in ("vaal", "alch", "regal"):
            if sub_cur not in pool:
                pool.append(sub_cur)

    # Filter to currencies with positive live rates and sort descending by rate (= lowest number first)
    ranked = [
        (float(rates[c]), tie_priority.get(c, 99), c)
        for c in pool
        if float(rates.get(c, 0.0) or 0.0) > 0
    ]
    ranked.sort(key=lambda item: (-item[0], item[1]))

    best_fallback: Optional[Tuple[float, float, int, str, float, float]] = None
    for rate, prio, cur in ranked:
        raw_amt = target_ex / rate
        if raw_amt < 0.75:
            continue
        nearest = max(1, round(raw_amt))
        rel_err = abs(raw_amt - nearest) / raw_amt

        if raw_amt >= 0.95 and (rel_err <= snap_tolerance or raw_amt >= 10.0):
            converted: Optional[Tuple[str, float]] = None
            if pref and cur != pref and pref_rate > 0:
                converted = (pref, round(target_ex / pref_rate, 2))
            return cur, float(nearest), float(nearest) * rate, converted

        # Track lowest-error whole fallback (tie-break by highest rate / lowest number)
        cand = (round(rel_err, 4), -rate, prio, cur, float(nearest), float(nearest) * rate)
        if best_fallback is None or cand[:3] < best_fallback[:3]:
            best_fallback = cand

    if best_fallback is not None:
        _, _, _, cur, amt, ex_val = best_fallback
        converted = (
            (pref, round(target_ex / pref_rate, 2))
            if pref and cur != pref and pref_rate > 0
            else None
        )
        return cur, amt, ex_val, converted

    amt = _round_clean_price(max(1.0, target_ex), "exalted", whole_numbers=True)
    return "exalted", amt, amt, None


def estimate_price(
    item: ParsedItem,
    search_result: TradeSearchResult,
    config: AppConfig,
) -> Optional[PriceEstimate]:
    """Compute a robust suggested sell price from comparable poe2trade listings."""
    rates = config.currency_rates
    divine_rate = float(rates.get("divine", 120.0))

    # Deduplicate by seller account (keeps each seller's lowest listing to thwart price-fixing)
    seen_accounts = set()
    normalized: List[Tuple[float, TradeListing]] = []
    fallback_by_currency: Dict[str, List[TradeListing]] = {}
    for listing in search_result.listings:
        acct = listing.account_name.lower()
        if acct != "unknown" and acct in seen_accounts:
            continue
        seen_accounts.add(acct)
        fallback_by_currency.setdefault(listing.currency, []).append(listing)
        ex_val = to_exalted(listing.amount, listing.currency, rates)
        if ex_val is None or ex_val <= 0:
            continue
        normalized.append((ex_val, listing))

    # Fallback when listings exist, but in a currency not in our exchange-rate table
    if not normalized and fallback_by_currency:
        dom_curr, dom_listings = max(fallback_by_currency.items(), key=lambda kv: len(kv[1]))
        amounts = sorted(l.amount for l in dom_listings if l.amount > 0)
        if not amounts:
            return None
        med_raw = float(statistics.median(amounts))
        out_amt = _round_clean_price(med_raw, dom_curr)
        return PriceEstimate(
            suggested_amount=out_amt,
            suggested_currency=dom_curr,
            suggested_exalted=0.0,
            min_exalted=0.0,
            median_exalted=0.0,
            max_exalted=0.0,
            sample_size=len(amounts),
            unique_sellers=len(amounts),
            confidence="Medium" if len(amounts) >= 3 else "Low",
            stack_size=item.stack_size if item.is_currency_like else 1,
            note=f"Priced directly in {dom_curr} (add exchange rate in Settings for total value)",
        )

    if not normalized:
        return None

    normalized.sort(key=lambda pair: pair[0])
    unique_sellers = len(normalized)
    raw_values = [v for v, _ in normalized]

    # Skip bottom price-fixer outliers when we have enough comps
    skip = config.skip_outliers if unique_sellers >= 4 else 0
    trimmed = normalized[skip:] if skip < len(normalized) else normalized

    # Drop extreme lowballs (< 35% of preliminary median) if >= 4 items remain
    if len(trimmed) >= 4:
        prelim_median = statistics.median(v for v, _ in trimmed)
        filtered = [pair for pair in trimmed if pair[0] >= prelim_median * 0.35]
        if len(filtered) >= 2:
            trimmed = filtered

    values = [v for v, _ in trimmed]
    med_ex = float(statistics.median(values))
    min_ex = float(values[0])
    max_ex = float(values[-1])

    # Apply chosen strategy
    strategy = config.pricing_strategy
    if strategy == "lowest_reliable":
        target_ex = min_ex
    elif strategy == "median":
        target_ex = med_ex
    else:  # undercut_median
        factor = max(0.5, 1.0 - (config.undercut_percent / 100.0))
        target_ex = max(min_ex * 0.95, med_ex * factor)

    # Choose best currency to display/list in
    currency_counts = Counter(listing.currency for _, listing in trimmed)
    dominant_currency = currency_counts.most_common(1)[0][0]
    whole_only = bool(getattr(config, "whole_number_prices", True))
    converted_from: Optional[Tuple[str, float]] = None

    mirror_rate = float(rates.get("mirror", 0.0) or 0.0)
    if mirror_rate > 0 and (target_ex >= mirror_rate * 0.90 or (dominant_currency == "mirror" and target_ex >= mirror_rate * 0.5)):
        preferred_currency = "mirror"
    elif divine_rate > 0 and (
        target_ex >= divine_rate * 0.90
        or (dominant_currency == "divine" and target_ex >= divine_rate * 0.5)
    ):
        preferred_currency = "divine"
    elif (
        dominant_currency in rates
        and dominant_currency not in ("exalted", "exalt", "divine")
        and currency_counts[dominant_currency] >= max(1, int(len(trimmed) * 0.6 + 0.999))
    ):
        preferred_currency = dominant_currency
    else:
        preferred_currency = "exalted"

    if whole_only:
        out_currency, out_amount, out_ex, converted_from = choose_whole_number_price(
            target_ex,
            preferred_currency,
            rates,
            dominant_currency=dominant_currency,
        )
    else:
        out_currency = preferred_currency
        pref_rate = float(rates.get(out_currency, 1.0) or 1.0)
        out_amount = _round_clean_price(target_ex / pref_rate, out_currency, whole_numbers=False)
        out_ex = out_amount * pref_rate

    # Confidence calculation
    spread_ratio = (max_ex / min_ex) if min_ex > 0 else 99.0
    if unique_sellers >= 5 and not search_result.relaxed and spread_ratio <= 4.0:
        confidence = "High"
    elif unique_sellers >= 2 and spread_ratio <= 8.0:
        confidence = "Medium"
    else:
        confidence = "Low"

    notes: List[str] = []
    if converted_from is not None:
        orig_cur, orig_amt = converted_from
        orig_lbl = CURRENCY_SHORT_LABELS.get(orig_cur, orig_cur)
        amt_txt = f"{orig_amt:.2f}".rstrip("0").rstrip(".")
        notes.append(f"Whole-number conversion from ~{amt_txt} {orig_lbl}")
    if search_result.note:
        notes.append(search_result.note)
    if skip > 0:
        notes.append(f"Skipped {skip} lowest outlier(s)")
    if len(search_result.listings) > unique_sellers:
        dupes = len(search_result.listings) - unique_sellers
        notes.append(f"Filtered {dupes} duplicate-seller listing(s)")

    return PriceEstimate(
        suggested_amount=out_amount,
        suggested_currency=out_currency,
        suggested_exalted=out_ex,
        min_exalted=min_ex,
        median_exalted=med_ex,
        max_exalted=max_ex,
        sample_size=len(raw_values),
        unique_sellers=unique_sellers,
        confidence=confidence,
        stack_size=item.stack_size if item.is_currency_like else 1,
        note=" • ".join(notes),
    )


def get_value_tier(estimate: PriceEstimate, config: AppConfig) -> Tuple[str, str, str]:
    """Classify an item's estimated value into (label, fg_hex, bg_hex)."""
    div_rate = float(config.currency_rates.get("divine", 120.0))
    total_ex = estimate.suggested_exalted * max(1, estimate.stack_size)
    big_threshold = min(config.big_hit_ex, div_rate * 0.90) if div_rate > 0 else config.big_hit_ex
    dump_threshold = max(0.0, float(getattr(config, "dump_threshold_ex", 3.0)))

    if total_ex >= big_threshold and total_ex > 0:
        return ("BIG HIT", "#f7dc9c", "#3b2f16")
    if total_ex >= config.high_value_ex and total_ex > 0:
        return ("GOOD", "#34d399", "#123426")
    if total_ex <= dump_threshold and total_ex > 0:
        return ("DUMP", "#8793ac", "#1b2130")
    return ("MID", "#60a5fa", "#172742")


CYCLE_CURRENCIES: Tuple[str, ...] = ("exalted", "chaos", "divine")


def nudge_estimate(
    estimate: PriceEstimate,
    config: AppConfig,
    *,
    delta_amount: float = 0.0,
    delta_pct: float = 0.0,
    cycle_currency: bool = False,
) -> PriceEstimate:
    """Return a copy of PriceEstimate with adjusted amount or converted currency."""
    rates = config.currency_rates
    cur = estimate.suggested_currency
    amt = estimate.suggested_amount
    whole_only = bool(getattr(config, "whole_number_prices", True))

    if cycle_currency:
        ex_val = estimate.suggested_exalted
        if ex_val <= 0:
            ex_val = to_exalted(amt, cur, rates) or 1.0
        idx = CYCLE_CURRENCIES.index(cur) if cur in CYCLE_CURRENCIES else -1
        new_cur = CYCLE_CURRENCIES[(idx + 1) % len(CYCLE_CURRENCIES)]
        rate = float(rates.get(new_cur, 1.0)) or 1.0
        new_amt = _round_clean_price(ex_val / rate, new_cur, whole_numbers=whole_only)
        new_ex = new_amt * rate
    else:
        div_step = 1.0 if whole_only else 0.5
        if delta_pct != 0.0:
            raw_amt = amt * (1.0 + delta_pct / 100.0)
            new_amt = _round_clean_price(raw_amt, cur, whole_numbers=whole_only)
            # Ensure a +/-10% click visibly moves small integers by at least 1 step
            if new_amt == amt:
                step = div_step if cur == "divine" and amt < 5 else 1.0
                min_floor = div_step if cur == "divine" else 1.0
                new_amt = max(min_floor, amt + (step if delta_pct > 0 else -step))
        else:
            step = (div_step if cur == "divine" and amt < 5 else 1.0) * (1 if delta_amount >= 0 else -1)
            if abs(delta_amount) != 1.0 and delta_amount != 0.0:
                step = delta_amount
            min_floor = div_step if cur == "divine" else 1.0
            new_amt = round(max(min_floor, amt + step), 2)
        new_cur = cur
        rate = float(rates.get(new_cur, 0.0))
        new_ex = new_amt * rate if rate > 0 else estimate.suggested_exalted

    return PriceEstimate(
        suggested_amount=new_amt,
        suggested_currency=new_cur,
        suggested_exalted=new_ex,
        min_exalted=estimate.min_exalted,
        median_exalted=estimate.median_exalted,
        max_exalted=estimate.max_exalted,
        sample_size=estimate.sample_size,
        unique_sellers=estimate.unique_sellers,
        confidence=estimate.confidence,
        stack_size=estimate.stack_size,
        note=estimate.note,
    )


def format_listed_price(amount: float, currency: str) -> str:
    """Format an existing shop listing price compactly (e.g. '40 ex', '1.5 div')."""
    if amount <= 0 or not currency:
        return "Unpriced"
    cur = currency.lower()
    lbl = CURRENCY_SHORT_LABELS.get(cur, cur)
    amt_str = str(int(round(amount))) if abs(amount - round(amount)) < 1e-6 else f"{amount:.2f}".rstrip("0").rstrip(".")
    return f"{amt_str} {lbl}"


def compute_reprice_delta(
    listed_amount: float,
    listed_currency: str,
    estimate: Optional[PriceEstimate],
    config: AppConfig,
    *,
    fair_band_pct: float = 15.0,
) -> Optional[Dict[str, object]]:
    """Compare a Merchant Shop item's current listed price against a fresh market estimate.

    Returns None when the item has no current listed price, no estimate, or unmapped currency.
    """
    if listed_amount <= 0 or not listed_currency or estimate is None:
        return None
    rates = config.currency_rates
    listed_ex = to_exalted(listed_amount, listed_currency, rates)
    new_ex = estimate.suggested_exalted
    if new_ex <= 0:
        new_ex = to_exalted(estimate.suggested_amount, estimate.suggested_currency, rates) or 0.0
    if listed_ex is None or listed_ex <= 0 or new_ex <= 0:
        return None

    delta_ex = new_ex - listed_ex
    delta_pct = (delta_ex / listed_ex) * 100.0
    if abs(delta_pct) < fair_band_pct:
        action = "fair"
        short_tag = "Fair ✓"
        guidance = "Fair ✓ — skip"
        needs_reprice = False
    elif delta_pct < 0:
        action = "lower"
        short_tag = f"{delta_pct:+.0f}%"
        guidance = f"{delta_pct:+.0f}% — Lower price"
        needs_reprice = True
    else:
        action = "raise"
        short_tag = f"{delta_pct:+.0f}%"
        guidance = f"{delta_pct:+.0f}% — Raise price!"
        needs_reprice = True

    return {
        "listed_ex": listed_ex,
        "new_ex": new_ex,
        "delta_ex": delta_ex,
        "delta_pct": delta_pct,
        "action": action,
        "short_tag": short_tag,
        "guidance": guidance,
        "needs_reprice": needs_reprice,
        "listed_label": format_listed_price(listed_amount, listed_currency),
    }
