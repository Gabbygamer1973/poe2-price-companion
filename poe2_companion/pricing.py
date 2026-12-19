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

    @property
    def display_price(self) -> str:
        base = f"{self.paste_number} {self.short_currency}"
        if self.stack_size > 1:
            total_ex = self.suggested_exalted * self.stack_size
            return f"{base}/ea (~{format_compact_ex(total_ex)} total)"
        return base

    @property
    def market_range_text(self) -> str:
        return f"{format_compact_ex(self.min_exalted)} – {format_compact_ex(self.max_exalted)}"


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


def _round_clean_price(amount: float, currency: str) -> float:
    if currency == "divine":
        if amount >= 10:
            return float(max(1, round(amount)))
        if amount >= 5:
            return max(0.5, round(amount * 2) / 2)
        return max(0.5, round(amount, 1))
    # Exalted / Chaos / other orbs: clean integers >= 1
    if amount >= 1:
        return float(max(1, round(amount)))
    return 1.0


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

    if target_ex >= divine_rate * 0.90 or (dominant_currency == "divine" and target_ex >= divine_rate * 0.5):
        out_currency = "divine"
        out_amount = _round_clean_price(target_ex / divine_rate, "divine")
        out_ex = out_amount * divine_rate
    elif dominant_currency in rates and dominant_currency not in ("exalted", "exalt", "divine") and currency_counts[dominant_currency] == len(trimmed):
        out_currency = dominant_currency
        out_amount = _round_clean_price(target_ex / rates[dominant_currency], dominant_currency)
        out_ex = out_amount * rates[dominant_currency]
    else:
        out_currency = "exalted"
        out_amount = _round_clean_price(target_ex, "exalted")
        out_ex = out_amount

    # Confidence calculation
    spread_ratio = (max_ex / min_ex) if min_ex > 0 else 99.0
    if unique_sellers >= 5 and not search_result.relaxed and spread_ratio <= 4.0:
        confidence = "High"
    elif unique_sellers >= 2 and spread_ratio <= 8.0:
        confidence = "Medium"
    else:
        confidence = "Low"

    notes: List[str] = []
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

    if total_ex >= big_threshold and total_ex > 0:
        return ("BIG HIT", "#f7dc9c", "#3b2f16")
    if total_ex >= config.high_value_ex and total_ex > 0:
        return ("GOOD", "#34d399", "#123426")
    if total_ex <= 1.5 and total_ex > 0:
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

    if cycle_currency:
        ex_val = estimate.suggested_exalted
        if ex_val <= 0:
            ex_val = to_exalted(amt, cur, rates) or 1.0
        idx = CYCLE_CURRENCIES.index(cur) if cur in CYCLE_CURRENCIES else -1
        new_cur = CYCLE_CURRENCIES[(idx + 1) % len(CYCLE_CURRENCIES)]
        rate = float(rates.get(new_cur, 1.0)) or 1.0
        new_amt = _round_clean_price(ex_val / rate, new_cur)
        new_ex = new_amt * rate
    else:
        if delta_pct != 0.0:
            raw_amt = amt * (1.0 + delta_pct / 100.0)
            new_amt = _round_clean_price(raw_amt, cur)
            # Ensure a +/-10% click visibly moves small integers by at least 1 step
            if new_amt == amt:
                step = 0.5 if cur == "divine" and amt < 5 else 1.0
                new_amt = max(0.5 if cur == "divine" else 1.0, amt + (step if delta_pct > 0 else -step))
        else:
            step = (0.5 if cur == "divine" and amt < 5 else 1.0) * (1 if delta_amount >= 0 else -1)
            if abs(delta_amount) != 1.0 and delta_amount != 0.0:
                step = delta_amount
            min_floor = 0.5 if cur == "divine" else 1.0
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
