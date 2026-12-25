"""Official Path of Exile 2 Trade API client with dynamic rate-limit pacing."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import CACHE_DIR, DATA_DIR, AppConfig
from .parser import ParsedItem, ParsedMod, normalize_mod_line, parse_item_text

BASE_URL = "https://www.pathofexile.com"
CACHE_TTL_SECONDS = 24 * 60 * 60  # 24 hours
LOOKUP_LOG_PATH = DATA_DIR / "last_lookups.log"

# High-value mod keywords prioritized when choosing which rare mods to search first.
HIGH_VALUE_MOD_KEYWORDS = (
    "level of all",
    "movement speed",
    "spirit",
    "maximum life",
    "maximum energy shield",
    "evasion rating",
    "armour",
    "maximum mana",
    "critical hit chance",
    "critical damage bonus",
    "attack speed",
    "cast speed",
    "physical damage",
    "elemental damage",
    "spell damage",
    "fire resistance",
    "cold resistance",
    "lightning resistance",
    "chaos resistance",
    "all elemental resistances",
    "rarity of items found",
    "all attributes",
    "to strength",
    "to dexterity",
    "to intelligence",
)

LOW_VALUE_MOD_KEYWORDS = (
    "attribute requirements",
    "light radius",
    "thorns",
    "reflects",
    "stun recovery",
    "reduced requirements",
)


@dataclass
class TradeListing:
    listing_id: str
    amount: float
    currency: str
    account_name: str
    indexed: str
    price_type: str = "~price"
    item_name: str = ""
    item_level: Optional[int] = None
    corrupted: bool = False
    base_type: str = ""
    rarity: str = ""
    item_class: str = ""
    properties: List[str] = field(default_factory=list)
    requirements: List[str] = field(default_factory=list)
    enchant_mods: List[str] = field(default_factory=list)
    rune_mods: List[str] = field(default_factory=list)
    implicit_mods: List[str] = field(default_factory=list)
    fractured_mods: List[str] = field(default_factory=list)
    desecrated_mods: List[str] = field(default_factory=list)
    explicit_mods: List[str] = field(default_factory=list)
    sockets_count: int = 0


@dataclass
class TradeSearchResult:
    query_id: str
    trade_url: str
    total_matches: int
    listings: List[TradeListing] = field(default_factory=list)
    used_mod_texts: List[str] = field(default_factory=list)
    relaxed: bool = False
    note: str = ""


@dataclass
class MyListing:
    listing_id: str
    display_name: str
    name: str
    base_type: str
    rarity: str
    amount: float
    currency: str
    stash_name: str
    method: str  # psapi | ...
    indexed: str
    item_level: Optional[int] = None
    corrupted: bool = False
    is_instant_buyout: bool = False
    gold_fee: Optional[int] = None
    raw_item: Dict[str, Any] = field(default_factory=dict)
    item_id: str = ""

    @property
    def listing_type_label(self) -> str:
        if self.is_instant_buyout:
            return "Instant Buyout"
        m = self.method.lower()
        if "merchant" in m or "securable" in m or "instant" in m:
            return "Instant Buyout"
        return "Whisper (Tab)"

    @property
    def price_label(self) -> str:
        if self.amount <= 0 or not self.currency:
            return "Unpriced"
        amt = int(self.amount) if float(self.amount).is_integer() else round(self.amount, 2)
        return f"{amt} {self.currency}"


FRAME_TYPE_TO_RARITY: Dict[int, str] = {
    0: "Normal",
    1: "Magic",
    2: "Rare",
    3: "Unique",
    4: "Gem",
    5: "Currency",
    6: "Divination Card",
}


POE2_MARKUP_RE = re.compile(r"\[(?:[^|\]]+\|)?([^\]]+)\]")


_POESESSID_BARE_RE = re.compile(r"^\s*['\"]?([0-9a-fA-F]{32})['\"]?\s*$")
_POESESSID_KV_RE = re.compile(
    r"poesessid[\s:=,\"']+([0-9a-fA-F]{32})\b",
    re.IGNORECASE,
)


def extract_poesessid(text: str) -> Optional[str]:
    """Extract a valid 32-character hex POESESSID from bare hex, DevTools rows, or Cookie headers."""
    if not text or not isinstance(text, str):
        return None
    bare = _POESESSID_BARE_RE.match(text)
    if bare:
        return bare.group(1).lower()
    kv = _POESESSID_KV_RE.search(text)
    if kv:
        return kv.group(1).lower()
    return None


def _clean_poe2_markup(text: str) -> str:
    """Strip PoE 2 trade JSON markup like '[Resistances|Lightning Resistance]' -> 'Lightning Resistance'."""
    return POE2_MARKUP_RE.sub(r"\1", text).strip()


def parsed_item_from_my_listing(ml: MyListing) -> Optional[ParsedItem]:
    """Convert a fetched trade2 listing (dict or string mods) into a ParsedItem for accurate re-pricing."""
    raw = ml.raw_item or {}
    rarity = ml.rarity or FRAME_TYPE_TO_RARITY.get(int(raw.get("frameType", 2)), "Rare")
    base_type = str(raw.get("baseType") or raw.get("typeLine") or ml.base_type or ml.display_name)
    name = str(raw.get("name") or ml.name or base_type)
    item_class = _item_class_from_icon_url(str(raw.get("icon") or "")) or _guess_item_class(
        base_type, rarity
    )

    lines: List[str] = [f"Item Class: {item_class}", f"Rarity: {rarity}"]
    if name and name != base_type and rarity.lower() in {"rare", "unique"}:
        lines.append(name)
    lines.append(base_type)
    lines.append("--------")
    if ml.item_level:
        lines.append(f"Item Level: {ml.item_level}")
        lines.append("--------")

    extracted_mods: List[ParsedMod] = []

    def _collect_group(key: str, default_kind: str) -> None:
        mods_raw = raw.get(key) or []
        if not mods_raw:
            return
        added_line = False
        for entry in mods_raw:
            stat_id: Optional[str] = None
            kind = default_kind
            if isinstance(entry, dict):
                desc = _clean_poe2_markup(str(entry.get("description") or ""))
                if not desc:
                    continue
                domain = str(entry.get("domain") or "").lower().strip()
                if domain in {"explicit", "implicit", "enchant", "rune", "fractured", "desecrated", "crafted"}:
                    kind = domain
                raw_hash = str(entry.get("hash") or "")
                if raw_hash.startswith("stat."):
                    stat_id = raw_hash[len("stat.") :]
                elif raw_hash:
                    stat_id = raw_hash
            else:
                desc = _clean_poe2_markup(str(entry))
                if not desc:
                    continue

            clean, tmpl, vals, parsed_kind = normalize_mod_line(desc)
            if not clean:
                continue
            final_kind = parsed_kind if parsed_kind != "explicit" else kind
            extracted_mods.append(
                ParsedMod(
                    raw=desc,
                    text=clean,
                    template=tmpl,
                    values=vals,
                    kind=final_kind,
                    enabled=(final_kind in {"explicit", "implicit", "fractured", "desecrated"}),
                    stat_id=stat_id,
                )
            )
            suffix = f" ({final_kind})" if final_kind != "explicit" else ""
            lines.append(f"{clean}{suffix}")
            added_line = True
        if added_line:
            lines.append("--------")

    _collect_group("enchantMods", "enchant")
    _collect_group("runeMods", "rune")
    _collect_group("implicitMods", "implicit")
    _collect_group("fracturedMods", "fractured")
    _collect_group("desecratedMods", "desecrated")
    _collect_group("explicitMods", "explicit")
    if ml.corrupted:
        lines.append("Corrupted")

    raw_text = "\n".join(lines)
    fp = hashlib.sha1(raw_text.encode("utf-8")).hexdigest()[:12]
    return ParsedItem(
        raw_text=raw_text,
        fingerprint=fp,
        item_class=item_class,
        rarity=rarity,
        name=name,
        base_type=base_type,
        item_level=ml.item_level,
        corrupted=ml.corrupted,
        mods=extracted_mods,
    )


def _extract_poe2_mod_texts(raw_list: Any) -> List[str]:
    """Extract clean human-readable mod lines from GGG's string or dict-based PoE 2 mod arrays."""
    out: List[str] = []
    if not isinstance(raw_list, list):
        return out
    for entry in raw_list:
        if isinstance(entry, dict):
            desc = _clean_poe2_markup(str(entry.get("description") or ""))
        else:
            desc = _clean_poe2_markup(str(entry or ""))
        if desc:
            out.append(desc)
    return out


def _extract_poe2_properties(raw_props: Any) -> List[str]:
    """Format GGG item properties/requirements arrays into readable tooltip lines."""
    out: List[str] = []
    if not isinstance(raw_props, list):
        return out
    for prop in raw_props:
        if not isinstance(prop, dict):
            continue
        raw_name = _clean_poe2_markup(str(prop.get("name") or "")).strip()
        raw_vals = prop.get("values") or []
        val_parts: List[str] = []
        if isinstance(raw_vals, list):
            for v in raw_vals:
                if isinstance(v, (list, tuple)) and v:
                    s = _clean_poe2_markup(str(v[0] or "")).strip()
                    if s:
                        val_parts.append(s)
                elif isinstance(v, str) and v.strip():
                    val_parts.append(_clean_poe2_markup(v).strip())
        if not raw_name:
            continue
        if "{0}" in raw_name:
            formatted = raw_name
            for idx, vp in enumerate(val_parts):
                formatted = formatted.replace(f"{{{idx}}}", vp)
            out.append(formatted)
        elif val_parts:
            clean_name = raw_name.rstrip(":")
            out.append(f"{clean_name}: {', '.join(val_parts)}")
        else:
            out.append(raw_name)
    return out


def _listing_from_fetch_entry(entry: Dict[str, Any]) -> Optional[TradeListing]:
    """Build a rich TradeListing (including item properties and mods) from a /trade2/fetch entry."""
    if not isinstance(entry, dict):
        return None
    listing = entry.get("listing") or {}
    price = listing.get("price") or {}
    amount = price.get("amount")
    currency = price.get("currency")
    if amount is None or not currency:
        return None
    try:
        amount_f = float(amount)
    except (TypeError, ValueError):
        return None
    if amount_f <= 0:
        return None

    item_data = entry.get("item") or {}
    account = (listing.get("account") or {}).get("name", "unknown")
    name = _clean_poe2_markup(str(item_data.get("name") or "")).strip()
    base_type = _clean_poe2_markup(
        str(item_data.get("baseType") or item_data.get("typeLine") or "")
    ).strip()
    rarity = FRAME_TYPE_TO_RARITY.get(int(item_data.get("frameType", 2) or 2), "Rare")
    item_class = (
        _item_class_from_icon_url(str(item_data.get("icon") or ""))
        or _guess_item_class(base_type, rarity)
    )
    sockets = item_data.get("sockets")
    sockets_count = len(sockets) if isinstance(sockets, list) else 0

    return TradeListing(
        listing_id=str(entry.get("id", "")),
        amount=amount_f,
        currency=str(currency).lower(),
        account_name=str(account),
        indexed=str(listing.get("indexed", "")),
        price_type=str(price.get("type", "~price")),
        item_name=name or base_type,
        item_level=item_data.get("ilvl"),
        corrupted=bool(item_data.get("corrupted", False)),
        base_type=base_type,
        rarity=rarity,
        item_class=item_class,
        properties=_extract_poe2_properties(item_data.get("properties")),
        requirements=_extract_poe2_properties(item_data.get("requirements")),
        enchant_mods=_extract_poe2_mod_texts(item_data.get("enchantMods")),
        rune_mods=_extract_poe2_mod_texts(item_data.get("runeMods")),
        implicit_mods=_extract_poe2_mod_texts(item_data.get("implicitMods")),
        fractured_mods=_extract_poe2_mod_texts(item_data.get("fracturedMods")),
        desecrated_mods=_extract_poe2_mod_texts(item_data.get("desecratedMods")),
        explicit_mods=_extract_poe2_mod_texts(item_data.get("explicitMods")),
        sockets_count=sockets_count,
    )


def _item_class_from_icon_url(icon_url: str) -> Optional[str]:
    """Extract the exact PoE 2 Item Class from the Base64 metadata in GGG's CDN icon URL."""
    if not icon_url or "/gen/image/" not in icon_url:
        return None
    try:
        b64_part = icon_url.split("/gen/image/", 1)[1].split("/", 1)[0]
        # Add missing base64 padding if needed
        pad = (-len(b64_part)) % 4
        decoded = base64.urlsafe_b64decode(b64_part + ("=" * pad)).decode("utf-8", errors="ignore")
        payload = json.loads(decoded)
        path_str = ""
        if isinstance(payload, list):
            for elem in payload:
                if isinstance(elem, dict) and isinstance(elem.get("f"), str):
                    path_str = elem["f"]
                    break
        if not path_str:
            return None
        low = path_str.lower()
        icon_rules = (
            ("/armours/boots/", "Boots"),
            ("/armours/gloves/", "Gloves"),
            ("/armours/helmets/", "Helmets"),
            ("/armours/bodyarmours/", "Body Armours"),
            ("/armours/bucklers/", "Bucklers"),
            ("/armours/shields/", "Shields"),
            ("/armours/foci/", "Foci"),
            ("/armours/focus/", "Foci"),
            ("/quivers/", "Quivers"),
            ("/rings/", "Rings"),
            ("/amulets/", "Amulets"),
            ("/belts/", "Belts"),
            ("/daggers/", "Daggers"),
            ("/claws/", "Claws"),
            ("/onehandswords/", "One Hand Swords"),
            ("/onehandaxes/", "One Hand Axes"),
            ("/onehandmaces/", "One Hand Maces"),
            ("/wands/", "Wands"),
            ("/sceptres/", "Sceptres"),
            ("/spears/", "Spears"),
            ("/flails/", "Flails"),
            ("/crossbows/", "Crossbows"),
            ("/bows/", "Bows"),
            ("/quarterstaves/", "Quarterstaves"),
            ("/warstaves/", "Quarterstaves"),
            ("/staves/", "Staves"),
            ("/twohandswords/", "Two Hand Swords"),
            ("/twohandaxes/", "Two Hand Axes"),
            ("/twohandmaces/", "Two Hand Maces"),
            ("/jewels/", "Jewels"),
            ("/currency/", "Stackable Currency"),
            ("/gems/", "Skill Gems"),
        )
        for token, cls_name in icon_rules:
            if token in low:
                return cls_name
        if "/maps/" in low:
            return "Tablets" if "tablet" in low else "Waystones"
        if "/flasks/" in low:
            return "Charms" if "charm" in low else "Life Flasks"
    except Exception:
        return None
    return None


def _guess_item_class(base_type: str, rarity: str) -> str:
    low = base_type.lower()
    if rarity.lower() == "currency":
        return "Stackable Currency"
    if rarity.lower() == "gem":
        return "Skill Gems"
    rules = (
        ("ring", "Rings"),
        ("amulet", "Amulets"),
        ("belt", "Belts"),
        ("sash", "Belts"),
        ("boots", "Boots"),
        ("greaves", "Boots"),
        ("sandals", "Boots"),
        ("slippers", "Boots"),
        ("shoes", "Boots"),
        ("leggings", "Boots"),
        ("sabatons", "Boots"),
        ("sollerets", "Boots"),
        ("gloves", "Gloves"),
        ("gauntlets", "Gloves"),
        ("mitts", "Gloves"),
        ("bracers", "Gloves"),
        ("wraps", "Gloves"),
        ("helm", "Helmets"),
        ("hood", "Helmets"),
        ("mask", "Helmets"),
        ("crown", "Helmets"),
        ("circlet", "Helmets"),
        ("cap", "Helmets"),
        ("tiara", "Helmets"),
        ("shield", "Shields"),
        ("buckler", "Bucklers"),
        ("focus", "Foci"),
        ("quiver", "Quivers"),
        ("crossbow", "Crossbows"),
        ("bow", "Bows"),
        ("quarterstaff", "Quarterstaves"),
        ("staff", "Staves"),
        ("wand", "Wands"),
        ("sceptre", "Sceptres"),
        ("spear", "Spears"),
        ("mace", "One Hand Maces"),
        ("hammer", "Two Hand Maces"),
        ("maul", "Two Hand Maces"),
        ("sword", "One Hand Swords"),
        ("blade", "One Hand Swords"),
        ("axe", "One Hand Axes"),
        ("jewel", "Jewels"),
        ("waystone", "Waystones"),
        ("tablet", "Tablets"),
        ("charm", "Charms"),
        ("flask", "Life Flasks"),
        ("vest", "Body Armours"),
        ("armour", "Body Armours"),
        ("plate", "Body Armours"),
        ("robe", "Body Armours"),
        ("coat", "Body Armours"),
        ("jacket", "Body Armours"),
        ("garb", "Body Armours"),
        ("cuirass", "Body Armours"),
        ("mail", "Body Armours"),
        ("mantle", "Body Armours"),
        ("raiment", "Body Armours"),
        ("regalia", "Body Armours"),
        ("tunic", "Body Armours"),
        ("brigandine", "Body Armours"),
    )
    for kw, cls_name in rules:
        if kw in low:
            return cls_name
    return "Body Armours"


class TradeAPIError(Exception):
    """Raised when the PoE 2 trade API returns an error or network failure."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class RateLimiter:
    """Sliding-window GGG X-Rate-Limit-* tracker that prevents triggering long 300s/1800s penalties."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_allowed_by_bucket: Dict[str, float] = {}
        self._penalty_until_by_bucket: Dict[str, float] = {}
        self._history_by_bucket: Dict[str, deque[float]] = {}
        self.last_status: str = "API Ready"

    @staticmethod
    def _format_wait(seconds: float) -> str:
        secs = max(0, int(math.ceil(seconds)))
        if secs >= 60:
            mins, rem = divmod(secs, 60)
            return f"{mins}m {rem:02d}s"
        return f"{seconds:.1f}s"

    def record_request(self, bucket: str = "default") -> None:
        """Record the timestamp of an outgoing request for accurate sliding-window expiry math."""
        now = time.monotonic()
        with self._lock:
            hist = self._history_by_bucket.setdefault(bucket, deque())
            hist.append(now)
            # Retain up to 15 minutes of timestamps per bucket
            cutoff = now - 900.0
            while hist and hist[0] < cutoff:
                hist.popleft()

    def wait_if_needed(
        self, bucket: str = "default", status_cb: Optional[Callable[[str], None]] = None
    ) -> None:
        while True:
            now = time.monotonic()
            with self._lock:
                penalty_rem = self._penalty_until_by_bucket.get(bucket, 0.0) - now
                delay = self._next_allowed_by_bucket.get(bucket, 0.0) - now
            # If GGG already imposed a long penalty (>60s, e.g. 1800s from external requests),
            # fail fast with a clear countdown instead of wedging the worker thread for 30 minutes.
            if penalty_rem > 60.0:
                raise TradeAPIError(
                    f"GGG rate-limit cooldown active ({self._format_wait(penalty_rem)} remaining) — "
                    "wait for it to clear, then click Re-check.",
                    status_code=429,
                )
            if delay <= 0:
                return
            if status_cb:
                status_cb(f"Rate-limit pacing ({self._format_wait(delay)})...")
            time.sleep(min(delay, 0.5))

    def update_from_headers(self, headers: Any, bucket: str = "default") -> None:
        """Inspect GGG rate-limit headers and compute exact sliding-window spacing for this bucket."""
        if headers is None:
            return

        now = time.monotonic()
        min_gap = 0.85  # Conservative baseline spacing between calls in the same bucket
        required_wait = min_gap
        penalty_wait = 0.0
        status_parts: List[str] = []

        retry_after = headers.get("Retry-After")
        if retry_after:
            try:
                ra = float(retry_after) + 1.0
                required_wait = max(required_wait, ra)
                penalty_wait = max(penalty_wait, ra)
                status_parts.append(f"Cooldown {self._format_wait(ra)}")
            except ValueError:
                pass

        with self._lock:
            hist_snapshot = list(self._history_by_bucket.get(bucket, ()))

        for rule_hdr, state_hdr in (
            ("X-Rate-Limit-Ip", "X-Rate-Limit-Ip-State"),
            ("X-Rate-Limit-Account", "X-Rate-Limit-Account-State"),
        ):
            rules_raw = headers.get(rule_hdr)
            state_raw = headers.get(state_hdr)
            if not rules_raw or not state_raw:
                continue

            rules = self._parse_triples(rules_raw)
            states = self._parse_triples(state_raw)
            for (max_hits, period, penalty), (cur_hits, _s_period, active_penalty) in zip(
                rules, states
            ):
                if max_hits <= 0 or period <= 0:
                    continue

                # Keep 2 slots of headroom on heavy-penalty/long windows (e.g. 30:300:1800) so we
                # never hit max_hits and trigger GGG's 300s/1800s penalty ban.
                if penalty >= 300 or period >= 120:
                    safe_cap = max(1, max_hits - 2)
                elif max_hits >= 4:
                    safe_cap = max(1, max_hits - 1)
                else:
                    safe_cap = max_hits

                steady_pace = float(period) / float(safe_cap)

                if active_penalty > 0:
                    pen = float(active_penalty) + 1.0
                    required_wait = max(required_wait, pen)
                    penalty_wait = max(penalty_wait, pen)
                elif cur_hits >= safe_cap:
                    # Wait until enough requests actually age out of this sliding window (never
                    # cap blindly to 12s, which previously caused request #max_hits+1 -> 1800s ban!).
                    recent = [t for t in hist_snapshot if (now - t) < float(period)]
                    slots_needed = (cur_hits - safe_cap) + 1
                    if len(recent) >= slots_needed and len(recent) >= max(1, cur_hits - 2):
                        expire_at = recent[slots_needed - 1] + float(period) + 1.5
                        exact_wait = max(steady_pace, expire_at - now)
                    elif cur_hits >= max_hits:
                        # External hits filled the window and we don't know their exact timestamps
                        exact_wait = max(steady_pace * 2.0, min(float(period) + 1.0, 45.0))
                    else:
                        exact_wait = max(steady_pace * 1.25, min(float(period) * 0.25, 30.0))
                    required_wait = max(required_wait, exact_wait)
                elif period >= 60:
                    # Smooth progressive pacing on long windows so large shop audits stay fast on
                    # small batches (<45% full) and cruise sustainably without hitting the ceiling.
                    fill_ratio = float(cur_hits) / float(max_hits)
                    if fill_ratio >= 0.70:
                        required_wait = max(required_wait, steady_pace * 1.08)
                    elif fill_ratio >= 0.45:
                        required_wait = max(required_wait, max(2.0, steady_pace * 0.65))
                elif max_hits >= 2 and cur_hits >= max_hits - 1:
                    pace = min(6.0, max(2.0, steady_pace))
                    required_wait = max(required_wait, pace)
                elif max_hits >= 4 and cur_hits >= max_hits - 2:
                    pace = min(3.5, steady_pace)
                    required_wait = max(required_wait, pace)

                status_parts.append(f"{cur_hits}/{max_hits} ({period}s)")

        with self._lock:
            prev = self._next_allowed_by_bucket.get(bucket, 0.0)
            self._next_allowed_by_bucket[bucket] = max(prev, now + required_wait)
            if penalty_wait > 0:
                prev_pen = self._penalty_until_by_bucket.get(bucket, 0.0)
                self._penalty_until_by_bucket[bucket] = max(prev_pen, now + penalty_wait)
            if status_parts:
                self.last_status = "Rate: " + ", ".join(status_parts[:3])

    @staticmethod
    def _parse_triples(raw: str) -> List[Tuple[int, int, int]]:
        triples: List[Tuple[int, int, int]] = []
        for part in raw.split(","):
            nums = part.strip().split(":")
            if len(nums) == 3:
                try:
                    triples.append((int(nums[0]), int(nums[1]), int(nums[2])))
                except ValueError:
                    continue
        return triples


def _normalize_stat_key(text: str) -> str:
    """Normalize a stat template for tolerant matching against GGG's stats catalog."""
    s = text.lower().strip()
    s = s.replace("\n", " ")
    # Normalize signed placeholder variations: "+#" vs "#"
    s = re.sub(r"\+#", "#", s)
    s = re.sub(r"-#", "#", s)
    s = re.sub(r"\s+", " ", s)
    return s


class StatIndex:
    """Maps parsed PoE 2 mod templates to official trade2 stat IDs."""

    def __init__(self) -> None:
        # (kind_lower, normalized_template) -> stat_id
        self._by_kind: Dict[Tuple[str, str], str] = {}
        # normalized_template -> stat_id (fallback preferring explicit)
        self._fallback: Dict[str, str] = {}
        self.loaded: bool = False

    def load_from_api_payload(self, payload: Dict[str, Any]) -> None:
        self._by_kind.clear()
        self._fallback.clear()

        for group in payload.get("result", []):
            group_label = str(group.get("label", "")).lower()
            group_id = str(group.get("id", "")).lower()
            kind = group_id or group_label
            for entry in group.get("entries", []):
                stat_id = entry.get("id")
                text = entry.get("text")
                if not stat_id or not text:
                    continue
                norm = _normalize_stat_key(str(text))
                key = (kind, norm)
                if key not in self._by_kind:
                    self._by_kind[key] = str(stat_id)
                # Prefer explicit/implicit over monster/sanctum stats in fallback
                if norm not in self._fallback or kind == "explicit":
                    self._fallback[norm] = str(stat_id)
        self.loaded = bool(self._fallback)

    def resolve(
        self,
        mod: ParsedMod,
        item_category: Optional[str] = None,
        *,
        prefer_explicit_for_fractured: bool = False,
    ) -> Optional[str]:
        if mod.stat_id:
            if prefer_explicit_for_fractured and mod.stat_id.startswith("fractured."):
                return "explicit." + mod.stat_id[len("fractured.") :]
            return mod.stat_id
        norm = _normalize_stat_key(mod.template)
        kind = "explicit" if (prefer_explicit_for_fractured and mod.kind.lower() == "fractured") else mod.kind.lower()

        # On armour and weapons, PoE 2 trade2 tags local defense/attack mods with " (local)"
        candidates = [norm]
        if item_category:
            is_armour = item_category.startswith("armour.") and item_category != "armour.quiver"
            is_weapon = item_category.startswith("weapon.")
            if (is_armour and any(k in norm for k in ("armour", "evasion", "energy shield", "block"))) or (
                is_weapon and any(k in norm for k in ("attack speed", "accuracy", "culling strike", "physical damage"))
            ):
                candidates = [f"{norm} (local)", norm]

        for key in candidates:
            stat_id = self._by_kind.get((kind, key))
            if stat_id:
                return stat_id
            stat_id = self._by_kind.get(("explicit", key))
            if stat_id:
                return stat_id
            stat_id = self._fallback.get(key)
            if stat_id:
                return stat_id
        return None


def _mod_priority(mod: ParsedMod, custom_keywords: Optional[List[str]] = None) -> Tuple[int, float]:
    lower = mod.text.lower()
    score = 0
    if custom_keywords:
        for idx, kw in enumerate(custom_keywords):
            k = kw.strip().lower()
            if k and k in lower:
                score = 200 - idx
                break
    if score == 0 and any(kw in lower for kw in LOW_VALUE_MOD_KEYWORDS):
        score = -20
    if score == 0:
        for idx, kw in enumerate(HIGH_VALUE_MOD_KEYWORDS):
            if kw in lower:
                score = len(HIGH_VALUE_MOD_KEYWORDS) - idx + 10
                break
    if mod.kind == "implicit":
        score -= 2
    val = mod.representative_value or 0.0
    return (score, val)


class PoE2TradeClient:
    """Client for official pathofexile.com/api/trade2 endpoints."""

    def __init__(self, config: AppConfig, cache_dir: Path = CACHE_DIR) -> None:
        self.config = config
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.rate_limiter = RateLimiter()
        self.stats = StatIndex()
        self.valid_categories: Dict[str, str] = {}  # lower text -> category id
        self.valid_category_ids: set[str] = set()
        self.leagues: List[str] = ["Standard"]
        self.last_my_listing_ids: List[str] = []

    def _headers(self, is_post: bool = False) -> Dict[str, str]:
        headers = {
            "User-Agent": self.config.user_agent.strip()
            or "OAuth poe2-price-companion/1.0 (local-desktop-tool)",
            "Accept": "application/json",
        }
        if is_post:
            headers["Content-Type"] = "application/json"
        if self.config.poesessid.strip():
            headers["Cookie"] = f"POESESSID={self.config.poesessid.strip()}"
        return headers

    def _request_json(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        status_cb: Optional[Callable[[str], None]] = None,
        timeout: float = 15.0,
        bucket: str = "default",
        retry_on_429: bool = True,
    ) -> Dict[str, Any]:
        url = f"{BASE_URL}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None

        for attempt in range(2):
            self.rate_limiter.wait_if_needed(bucket=bucket, status_cb=status_cb)
            self.rate_limiter.record_request(bucket=bucket)
            req = urllib.request.Request(
                url,
                data=data,
                headers=self._headers(is_post=(method.upper() == "POST")),
                method=method.upper(),
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    self.rate_limiter.update_from_headers(resp.headers, bucket=bucket)
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw)
            except urllib.error.HTTPError as exc:
                self.rate_limiter.update_from_headers(exc.headers, bucket=bucket)
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="ignore")
                except Exception:
                    pass

                if exc.code == 429:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        wait_s = float(retry_after) + 1.0 if retry_after else 10.0
                    except ValueError:
                        wait_s = 10.0
                    if retry_on_429 and attempt == 0 and wait_s <= 18.0:
                        deadline = time.monotonic() + wait_s
                        while time.monotonic() < deadline:
                            rem = deadline - time.monotonic()
                            if status_cb:
                                status_cb(f"Rate limited — retrying in {rem:.0f}s...")
                            time.sleep(min(rem, 0.5))
                        continue
                    raise TradeAPIError(
                        f"GGG rate limit (wait ~{self.rate_limiter._format_wait(wait_s)}) — click Re-check shortly or add POESESSID in Settings.",
                        status_code=429,
                    ) from exc

                if exc.code == 403:
                    raise TradeAPIError(
                        "HTTP 403 from pathofexile.com (Cloudflare or auth required). "
                        "Try adding your POESESSID cookie in Settings.",
                        status_code=403,
                    ) from exc

                if exc.code in (502, 503, 504):
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        wait_s = min(6.0, max(1.5, float(retry_after))) if retry_after else 2.5
                    except ValueError:
                        wait_s = 2.5
                    if attempt == 0:
                        if status_cb:
                            status_cb(f"poe2trade HTTP {exc.code} — retrying in {wait_s:.0f}s...")
                        time.sleep(wait_s)
                        continue
                    raise TradeAPIError(
                        f"GGG's poe2trade servers are temporarily unavailable (HTTP {exc.code}). "
                        "Wait a moment and click Re-check.",
                        status_code=exc.code,
                    ) from exc

                detail = ""
                try:
                    parsed_err = json.loads(err_body)
                    detail = parsed_err.get("error", {}).get("message", "")
                except Exception:
                    detail = err_body[:160].strip()
                raise TradeAPIError(
                    f"Trade API HTTP {exc.code}: {detail or exc.reason}",
                    status_code=exc.code,
                ) from exc
            except urllib.error.URLError as exc:
                raise TradeAPIError(f"Network error contacting pathofexile.com: {exc.reason}") from exc
            except json.JSONDecodeError as exc:
                raise TradeAPIError(f"Invalid JSON returned by Trade API: {exc}") from exc

        raise TradeAPIError("Trade API request failed after retry.")

    def _load_cached_json(self, filename: str, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        path = self.cache_dir / filename
        if force_refresh or not path.exists():
            return None
        try:
            age = time.time() - path.stat().st_mtime
            if age > CACHE_TTL_SECONDS:
                return None
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _save_cached_json(self, filename: str, payload: Dict[str, Any]) -> None:
        path = self.cache_dir / filename
        try:
            path.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass

    def fetch_leagues(
        self, force_refresh: bool = False, status_cb: Optional[Callable[[str], None]] = None
    ) -> List[str]:
        cached = self._load_cached_json("leagues.json", force_refresh=force_refresh)
        if cached is None:
            cached = self._request_json("GET", "/api/trade2/data/leagues", status_cb=status_cb)
            self._save_cached_json("leagues.json", cached)

        leagues: List[str] = []
        for entry in cached.get("result", []):
            if entry.get("realm") in (None, "poe2", "pc"):
                lid = entry.get("id")
                if lid and lid not in leagues:
                    leagues.append(str(lid))
        if leagues:
            self.leagues = leagues
        return self.leagues

    def ensure_stats_loaded(
        self, force_refresh: bool = False, status_cb: Optional[Callable[[str], None]] = None
    ) -> bool:
        if self.stats.loaded and not force_refresh:
            return True
        cached = self._load_cached_json("stats.json", force_refresh=force_refresh)
        if cached is None:
            cached = self._request_json("GET", "/api/trade2/data/stats", status_cb=status_cb)
            self._save_cached_json("stats.json", cached)
        self.stats.load_from_api_payload(cached)
        return self.stats.loaded

    def ensure_filters_loaded(
        self, force_refresh: bool = False, status_cb: Optional[Callable[[str], None]] = None
    ) -> None:
        if self.valid_category_ids and not force_refresh:
            return
        cached = self._load_cached_json("filters.json", force_refresh=force_refresh)
        if cached is None:
            try:
                cached = self._request_json(
                    "GET",
                    "/api/trade2/data/filters",
                    status_cb=status_cb,
                    bucket="data",
                    retry_on_429=False,
                )
                self._save_cached_json("filters.json", cached)
            except TradeAPIError:
                return
        self.valid_categories.clear()
        self.valid_category_ids.clear()
        for group in cached.get("result", []):
            if group.get("id") != "type_filters":
                continue
            for flt in group.get("filters", []):
                if flt.get("id") != "category":
                    continue
                for opt in flt.get("option", {}).get("options", []):
                    oid = opt.get("id")
                    otext = opt.get("text")
                    if oid:
                        self.valid_category_ids.add(str(oid))
                        if otext:
                            self.valid_categories[str(otext).lower().strip()] = str(oid)

    def _resolve_category(self, item: ParsedItem) -> Optional[str]:
        """Return a verified trade2 category ID for the item, or None to fall back to base_type."""
        cat = item.trade_category
        if self.valid_category_ids:
            if cat and cat in self.valid_category_ids:
                return cat
            # Try matching Item Class text directly (singular/plural) against GGG's live options
            cls_low = item.item_class.lower().strip()
            for candidate in (cls_low, cls_low.rstrip("s"), cls_low.replace("armours", "armour")):
                if candidate in self.valid_categories:
                    return self.valid_categories[candidate]
            return None
        return cat

    def _append_lookup_log(
        self, item: ParsedItem, payload: Dict[str, Any], total: int, fetched: int, note: str
    ) -> None:
        try:
            LOOKUP_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            entry = (
                f"[{time.strftime('%H:%M:%S')}] {item.display_name} "
                f"(class={item.item_class!r}, rarity={item.rarity!r}, ilvl={item.item_level}) "
                f"-> total={total}, fetched={fetched}, note={note!r}\n"
                f"  query={json.dumps(payload)}\n"
            )
            with LOOKUP_LOG_PATH.open("a", encoding="utf-8") as fh:
                fh.write(entry)
        except OSError:
            pass

    def build_search_query(
        self,
        item: ParsedItem,
        *,
        mod_min_ratio: Optional[float] = None,
        max_mods: Optional[int] = None,
        include_corrupted_filter: bool = True,
        include_unique_type: bool = True,
    ) -> Tuple[Dict[str, Any], List[str]]:
        """Build an official PoE 2 trade search JSON payload and return (payload, used_mod_texts)."""
        ratio = self.config.mod_min_ratio if mod_min_ratio is None else mod_min_ratio
        limit_mods = self.config.max_mods_in_query if max_mods is None else max_mods

        # Per-category search status rule: optional Instant Buyout Only for Uniques & Currency
        status_opt = self.config.trade_status
        if self.config.unique_currency_instant_only and (item.is_unique or item.is_currency_like):
            status_opt = "securable"

        query: Dict[str, Any] = {
            "status": {"option": status_opt},
            "stats": [{"type": "and", "filters": []}],
        }
        filters: Dict[str, Any] = {}
        used_mods: List[str] = []

        # 1. Currency / stackables / runes / omens / fragments
        if item.is_currency_like:
            query["type"] = item.base_type

        # 2. Unique items
        elif item.is_unique:
            if not item.unidentified and item.name and item.name != item.base_type:
                query["name"] = item.name
            if include_unique_type or item.unidentified or item.name == item.base_type:
                query["type"] = item.base_type
            filters["type_filters"] = {"filters": {"rarity": {"option": "unique"}}}
            if include_corrupted_filter:
                filters["misc_filters"] = {
                    "filters": {"corrupted": {"option": "true" if item.corrupted else "false"}}
                }

        # 3. Waystones
        elif item.is_waystone:
            query["type"] = item.base_type
            if item.waystone_tier is not None:
                filters["map_filters"] = {
                    "filters": {"map_tier": {"min": item.waystone_tier, "max": item.waystone_tier}}
                }

        # 4. Gems
        elif item.is_gem:
            query["type"] = item.base_type
            type_sub_gem: Dict[str, Any] = {}
            misc: Dict[str, Any] = {}
            if item.gem_level is not None and item.gem_level >= 15:
                misc["gem_level"] = {"min": item.gem_level}
            if item.quality is not None and item.quality >= 15:
                type_sub_gem["quality"] = {"min": item.quality}
            if type_sub_gem:
                filters["type_filters"] = {"filters": type_sub_gem}
            if misc:
                filters["misc_filters"] = {"filters": misc}

        # 5. Rare / Magic / Normal equipment & jewels
        else:
            type_sub: Dict[str, Any] = {}
            resolved_cat = self._resolve_category(item)
            if resolved_cat:
                type_sub["category"] = {"option": resolved_cat}
            else:
                query["type"] = item.base_type

            if item.rarity.lower() == "normal":
                query["type"] = item.base_type
                type_sub["rarity"] = {"option": "normal"}
                if item.item_level and item.item_level >= 78:
                    type_sub["ilvl"] = {"min": item.item_level}
            elif item.rarity.lower() in {"rare", "magic"}:
                type_sub["rarity"] = {"option": "nonunique"}

            if type_sub:
                filters["type_filters"] = {"filters": type_sub}

            # Low-iLvl fractured items (< 75) aren't endgame crafting bases; match their stats as
            # regular explicit mods so a leveling boot doesn't compare against iLvl 82 fractured bases.
            low_ilvl_fractured = item.item_level is not None and item.item_level < 75

            # Map enabled mods to stat filters
            enabled_mods = [m for m in item.mods if m.enabled]
            resolved_mods: List[Tuple[ParsedMod, str]] = []
            for mod in enabled_mods:
                sid = self.stats.resolve(
                    mod,
                    item_category=item.trade_category,
                    prefer_explicit_for_fractured=low_ilvl_fractured,
                )
                if sid:
                    if not low_ilvl_fractured:
                        mod.stat_id = sid
                    resolved_mods.append((mod, sid))

            resolved_mods.sort(
                key=lambda pair: _mod_priority(pair[0], self.config.custom_priority_mods),
                reverse=True,
            )
            stat_filters: List[Dict[str, Any]] = []
            seen_ids = set()
            for mod, sid in resolved_mods:
                if sid in seen_ids:
                    continue
                seen_ids.add(sid)
                val = mod.representative_value
                filt: Dict[str, Any] = {"id": sid, "disabled": False}
                if val is not None and val > 0:
                    min_v = math.floor(val * ratio)
                    val_obj: Dict[str, Any] = {}
                    if min_v >= 1:
                        val_obj["min"] = min_v
                    # Cap upper bound on tier-cliff stats (Movement Speed, +Skill Levels) and
                    # endgame fractured stats so lower-tier rolls don't match T1 endgame bases.
                    lower_mod = mod.text.lower()
                    if "movement speed" in lower_mod or "level of all" in lower_mod:
                        val_obj["max"] = math.ceil(val)
                    elif sid.startswith("fractured."):
                        val_obj["max"] = math.ceil(val * 1.15)
                    if val_obj:
                        filt["value"] = val_obj
                stat_filters.append(filt)
                used_mods.append(mod.text)
                if len(stat_filters) >= limit_mods:
                    break

            query["stats"] = [{"type": "and", "filters": stat_filters}]

        # Collapse duplicate seller accounts server-side so top 10 listings are 10 unique sellers.
        # (Omitting sale_type defaults to priced buyout/fixed-price listings in PoE 2 trade2.)
        filters["trade_filters"] = {
            "filters": {"collapse": {"option": "true"}}
        }

        if filters:
            query["filters"] = filters

        payload = {
            "query": query,
            "sort": {"price": "asc"},
        }
        return payload, used_mods

    def search_and_fetch(
        self,
        item: ParsedItem,
        *,
        max_listings: int = 10,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> TradeSearchResult:
        """Search poe2trade for comparable items and fetch the lowest listings."""
        if not item.is_currency_like and not item.is_unique and not item.is_waystone and not item.is_gem:
            self.ensure_stats_loaded(status_cb=status_cb)
            self.ensure_filters_loaded(status_cb=status_cb)

        league_name = self.config.league or (self.leagues[0] if self.leagues else "Standard")
        league_encoded = urllib.parse.quote(league_name, safe="")
        search_path = f"/api/trade2/search/poe2/{league_encoded}"

        payload, used_mods = self.build_search_query(item)
        if status_cb:
            status_cb(f"Searching poe2trade for {item.display_name}...")
        search_resp = self._request_json(
            "POST", search_path, body=payload, status_cb=status_cb, bucket="search"
        )

        query_id = str(search_resp.get("id", ""))
        result_ids: List[str] = list(search_resp.get("result", []))
        total = int(search_resp.get("total", len(result_ids)))
        relaxed = False
        note = ""
        final_payload = payload

        # Multi-step auto-relax for Rare/Magic items when exact mod combo has too few comps
        if (
            total < 3
            and not item.is_currency_like
            and not item.is_unique
            and len(used_mods) >= 2
        ):
            relax_steps: List[Tuple[int, float]] = []
            if len(used_mods) > 3:
                relax_steps.append((3, max(0.65, self.config.mod_min_ratio - 0.15)))
            relax_steps.append((2, max(0.60, self.config.mod_min_ratio - 0.20)))

            for target_mods, target_ratio in relax_steps:
                if total >= 3:
                    break
                if status_cb:
                    status_cb(
                        f"Few comps ({total}); broadening to top {target_mods} mods..."
                    )
                relaxed_payload, relaxed_used = self.build_search_query(
                    item,
                    mod_min_ratio=target_ratio,
                    max_mods=target_mods,
                )
                relaxed_resp = self._request_json(
                    "POST", search_path, body=relaxed_payload, status_cb=status_cb, bucket="search"
                )
                relaxed_ids = list(relaxed_resp.get("result", []))
                if len(relaxed_ids) > len(result_ids):
                    query_id = str(relaxed_resp.get("id", ""))
                    result_ids = relaxed_ids
                    total = int(relaxed_resp.get("total", len(result_ids)))
                    used_mods = relaxed_used
                    final_payload = relaxed_payload
                    relaxed = True
                    note = f"Broadened to top {len(used_mods)} mods ({int(target_ratio * 100)}% min roll)"

        # Relax corrupted/type filters on uniques if 0 results
        elif total == 0 and item.is_unique:
            relaxed_payload, relaxed_used = self.build_search_query(
                item, include_corrupted_filter=False, include_unique_type=False
            )
            relaxed_resp = self._request_json(
                "POST", search_path, body=relaxed_payload, status_cb=status_cb, bucket="search"
            )
            relaxed_ids = list(relaxed_resp.get("result", []))
            if relaxed_ids:
                query_id = str(relaxed_resp.get("id", ""))
                result_ids = relaxed_ids
                total = int(relaxed_resp.get("total", len(result_ids)))
                used_mods = relaxed_used
                final_payload = relaxed_payload
                relaxed = True
                note = "Broadened unique match (all corruption states)"

        trade_url = f"{BASE_URL}/trade2/search/poe2/{league_encoded}/{query_id}" if query_id else f"{BASE_URL}/trade2/search/poe2/{league_encoded}"

        if not result_ids:
            self._append_lookup_log(item, final_payload, 0, 0, note or "no matches")
            return TradeSearchResult(
                query_id=query_id,
                trade_url=trade_url,
                total_matches=0,
                listings=[],
                used_mod_texts=used_mods,
                relaxed=relaxed,
                note=note or f"No matching listings in {league_name}",
            )

        batch_ids = result_ids[: min(max_listings, 10)]
        ids_csv = ",".join(batch_ids)
        fetch_path = f"/api/trade2/fetch/{ids_csv}?query={urllib.parse.quote(query_id, safe='')}"
        if status_cb:
            status_cb(f"Fetching top {len(batch_ids)} listings...")
        fetch_resp = self._request_json(
            "GET", fetch_path, status_cb=status_cb, bucket="fetch"
        )

        listings: List[TradeListing] = []
        for entry in fetch_resp.get("result", []):
            parsed_listing = _listing_from_fetch_entry(entry)
            if parsed_listing is not None:
                listings.append(parsed_listing)

        self._append_lookup_log(item, final_payload, total, len(listings), note or "ok")
        return TradeSearchResult(
            query_id=query_id,
            trade_url=trade_url,
            total_matches=total,
            listings=listings,
            used_mod_texts=used_mods,
            relaxed=relaxed,
            note=note,
        )

    def fetch_live_currency_rates(
        self,
        *,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, float]:
        """Fetch current league Divine, Chaos, and Annulment Orb values in Exalted Orbs from poe2trade."""
        league_name = self.config.league or (self.leagues[0] if self.leagues else "Standard")
        league_encoded = urllib.parse.quote(league_name, safe="")
        search_path = f"/api/trade2/search/poe2/{league_encoded}"
        updated: Dict[str, float] = {}
        last_error: Optional[TradeAPIError] = None

        def _query_median_price(orb_name: str, price_currency: str = "exalted") -> Optional[float]:
            if status_cb:
                status_cb(f"Syncing live {orb_name} rate...")
            payload = {
                "query": {
                    "status": {"option": "available"},
                    "type": orb_name,
                    "filters": {
                        "trade_filters": {
                            "filters": {
                                "collapse": {"option": "true"},
                                "price": {"option": price_currency},
                            }
                        }
                    },
                },
                "sort": {"price": "asc"},
            }
            sresp = self._request_json(
                "POST", search_path, body=payload, status_cb=status_cb, bucket="search", retry_on_429=False
            )
            qid = str(sresp.get("id", ""))
            ids = list(sresp.get("result", []))[:8]
            if not ids:
                return None
            fresp = self._request_json(
                "GET",
                f"/api/trade2/fetch/{','.join(ids)}?query={urllib.parse.quote(qid, safe='')}",
                status_cb=status_cb,
                bucket="fetch",
                retry_on_429=False,
            )
            vals: List[float] = []
            for entry in fresp.get("result", []):
                price = (entry.get("listing") or {}).get("price") or {}
                if str(price.get("currency", "")).lower() != price_currency:
                    continue
                try:
                    amt = float(price.get("amount"))
                except (TypeError, ValueError):
                    continue
                if amt > 0:
                    vals.append(amt)
            if not vals:
                return None
            vals.sort()
            trimmed = vals[1:] if len(vals) >= 4 else vals
            return round(float(statistics.median(trimmed)), 2)

        for key, orb_name, min_valid in (
            ("divine", "Divine Orb", 5.0),
            ("chaos", "Chaos Orb", 0.05),
            ("annul", "Orb of Annulment", 0.5),
        ):
            try:
                val_ex = _query_median_price(orb_name, "exalted")
                # If Chaos is worth < 1 ex and has no exalted listings, check Exalted priced in Chaos
                if key == "chaos" and not val_ex:
                    ex_in_chaos = _query_median_price("Exalted Orb", "chaos")
                    if ex_in_chaos and ex_in_chaos > 0:
                        val_ex = round(1.0 / ex_in_chaos, 3)
                if val_ex and val_ex >= min_valid:
                    self.config.currency_rates[key] = val_ex
                    updated[key] = val_ex
            except TradeAPIError as exc:
                last_error = exc

        if updated:
            self.config.rates_updated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.config.save()
        elif last_error is not None:
            raise last_error
        return updated

    def verify_poesessid(self, candidate: str) -> Tuple[bool, str]:
        """Verify a candidate POESESSID against pathofexile.com/my-account without saving it.

        Returns:
            (True, account_name) if valid and signed in, else (False, error_message).
        """
        cleaned = extract_poesessid(candidate)
        if not cleaned:
            return False, "Not a valid 32-character hex POESESSID."
        headers = {
            "User-Agent": self.config.user_agent,
            "Accept": "text/html,application/xhtml+xml",
            "Cookie": f"POESESSID={cleaned}",
        }
        req = urllib.request.Request(f"{BASE_URL}/my-account", headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                final_url = resp.geturl()
                body = resp.read().decode("utf-8", errors="ignore")
        except urllib.error.HTTPError as exc:
            return False, f"pathofexile.com returned HTTP {exc.code}."
        except Exception as exc:
            return False, f"Could not reach pathofexile.com: {exc}"

        if "/login" in final_url.lower():
            return False, "Session expired or invalid — make sure you are signed in on pathofexile.com."

        m = re.search(r"/account/view-profile/([^/?#]+)", final_url)
        if not m:
            m = re.search(r"/account/view-profile/([^\"'/?#]+)", body)
        if not m:
            return False, "Could not confirm login — make sure you copied the active POESESSID value."

        slug = urllib.parse.unquote(m.group(1))
        acct = re.sub(r"-(\d{4})$", r"#\1", slug) if re.search(r"-\d{4}$", slug) else slug
        return True, acct

    def detect_account_name(
        self, status_cb: Optional[Callable[[str], None]] = None
    ) -> Optional[str]:
        """Resolve the logged-in PoE account name (Name#1234) using POESESSID."""
        if not self.config.poesessid.strip():
            return self.config.account_name.strip() or None
        if status_cb:
            status_cb("Detecting PoE account from POESESSID...")
        headers = self._headers(is_post=False)
        headers["Accept"] = "text/html,application/xhtml+xml"
        req = urllib.request.Request(f"{BASE_URL}/my-account", headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                final_url = resp.geturl()
                body = resp.read().decode("utf-8", errors="ignore")
        except Exception as exc:
            raise TradeAPIError(f"Could not detect account name: {exc}") from exc

        m = re.search(r"/account/view-profile/([^/?#]+)", final_url)
        if not m:
            m = re.search(r"/account/view-profile/([^\"'/?#]+)", body)
        if not m:
            return self.config.account_name.strip() or None

        slug = urllib.parse.unquote(m.group(1))
        if re.search(r"-\d{4}$", slug):
            acct = re.sub(r"-(\d{4})$", r"#\1", slug)
        else:
            acct = slug
        self.config.account_name = acct
        self.config.save()
        return acct

    def fetch_my_listings(
        self,
        account_name: str,
        *,
        max_items: int = 40,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[int, List[MyListing], str]:
        """Fetch your currently live listings on poe2trade in the active league."""
        acct = account_name.strip()
        if not acct:
            raise TradeAPIError("Enter your PoE account name (e.g. Name#1234) or add POESESSID in Settings.")

        league_name = self.config.league or (self.leagues[0] if self.leagues else "Standard")
        league_encoded = urllib.parse.quote(league_name, safe="")
        search_path = f"/api/trade2/search/poe2/{league_encoded}"
        payload = {
            "query": {
                "status": {"option": "any"},
                "filters": {
                    "trade_filters": {
                        "filters": {
                            "account": {"input": acct},
                        }
                    }
                },
            },
            "sort": {"indexed": "desc"},
        }
        if status_cb:
            status_cb(f"Loading active listings for {acct}...")
        sresp = self._request_json(
            "POST", search_path, body=payload, status_cb=status_cb, bucket="search"
        )
        qid = str(sresp.get("id", ""))
        ids = list(sresp.get("result", []))
        self.last_my_listing_ids = list(ids)
        total = int(sresp.get("total", len(ids)))
        trade_url = (
            f"{BASE_URL}/trade2/search/poe2/{league_encoded}/{qid}"
            if qid
            else f"{BASE_URL}/trade2/search/poe2/{league_encoded}"
        )

        fetched: List[MyListing] = []
        capped_ids = ids[: min(max_items, 40)]
        for offset in range(0, len(capped_ids), 10):
            chunk = capped_ids[offset : offset + 10]
            if status_cb:
                status_cb(f"Fetching your listings ({offset + len(chunk)}/{len(capped_ids)})...")
            fresp = self._request_json(
                "GET",
                f"/api/trade2/fetch/{','.join(chunk)}?query={urllib.parse.quote(qid, safe='')}",
                status_cb=status_cb,
                bucket="fetch",
            )
            for entry in fresp.get("result", []):
                if not isinstance(entry, dict):
                    continue
                item_data = entry.get("item") or {}
                listing = entry.get("listing") or {}
                price = listing.get("price") or {}
                stash = listing.get("stash") or {}
                name = str(item_data.get("name") or "")
                base_type = str(item_data.get("baseType") or item_data.get("typeLine") or "")
                display = f"{name} ({base_type})" if (name and base_type and name != base_type) else (name or base_type)
                rarity = FRAME_TYPE_TO_RARITY.get(int(item_data.get("frameType", 2)), "Rare")
                try:
                    amt = float(price.get("amount", 0.0) or 0.0)
                except (TypeError, ValueError):
                    amt = 0.0
                fee_raw = listing.get("fee")
                gold_fee = int(fee_raw) if isinstance(fee_raw, (int, float)) else None
                is_instant = gold_fee is not None or bool(listing.get("hideout_token"))
                fetched.append(
                    MyListing(
                        listing_id=str(entry.get("id", "")),
                        display_name=display,
                        name=name or base_type,
                        base_type=base_type,
                        rarity=rarity,
                        amount=amt,
                        currency=str(price.get("currency") or "").lower(),
                        stash_name=str(stash.get("name") or "—"),
                        method=str(listing.get("method") or "psapi"),
                        indexed=str(listing.get("indexed") or ""),
                        item_level=item_data.get("ilvl"),
                        corrupted=bool(item_data.get("corrupted", False)),
                        is_instant_buyout=is_instant,
                        gold_fee=gold_fee,
                        raw_item=item_data,
                        item_id=str(item_data.get("id") or ""),
                    )
                )

        return total, fetched, trade_url
