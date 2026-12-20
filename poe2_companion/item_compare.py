"""PoE 2 item tooltip card builder and side-by-side comparable mod diff engine."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .parser import ParsedItem, normalize_mod_line
from .trade_api import TradeListing

_PROP_LINE_RE = re.compile(
    r"^(Quality|Armour|Evasion Rating|Energy Shield|Block chance|Spirit|"
    r"Physical Damage|Elemental Damage|Fire Damage|Cold Damage|Lightning Damage|Chaos Damage|"
    r"Critical Hit Chance|Attacks per Second|Weapon Range|Reload Time|"
    r"Stack Size|Waystone Tier|Waystone Drop Chance|Monster Pack Size|Item Rarity|Item Quantity|"
    r"Level|Gem Level|Sockets)\s*:",
    re.IGNORECASE,
)

_REQ_LINE_RE = re.compile(r"^(Level|Str|Dex|Int|Strength|Dexterity|Intelligence)\s*:", re.IGNORECASE)

MOD_GROUP_ORDER: Tuple[Tuple[str, str], ...] = (
    ("enchant", "Enchant"),
    ("rune", "Rune"),
    ("implicit", "Implicit"),
    ("fractured", "Fractured"),
    ("desecrated", "Desecrated"),
    ("explicit", "Explicit"),
)


@dataclass
class ModDiffLine:
    text: str
    kind: str  # enchant | rune | implicit | fractured | desecrated | explicit
    status: str = "neutral"  # neutral | better | worse | equal | only_here
    delta_label: str = ""  # e.g. "+12", "-5", "="


@dataclass
class ItemCardData:
    title: str
    subtitle: str
    rarity: str
    item_class: str
    item_level: Optional[int] = None
    corrupted: bool = False
    sockets_count: int = 0
    badge_text: str = ""
    price_text: str = ""
    properties: List[str] = field(default_factory=list)
    requirements: List[str] = field(default_factory=list)
    mod_groups: Dict[str, List[str]] = field(default_factory=dict)
    crafting_summary: str = ""
    missing_details_hint: str = ""

    @property
    def has_any_mods(self) -> bool:
        return any(bool(v) for v in self.mod_groups.values())


def _extract_properties_from_raw_text(raw_text: str) -> Tuple[List[str], List[str]]:
    """Parse key stats (defences, weapon DPS, quality, requirements) from copied PoE 2 text."""
    props: List[str] = []
    reqs: List[str] = []
    in_reqs = False
    for raw_line in (raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("{"):
            continue
        if line == "--------":
            in_reqs = False
            continue
        if line.lower() == "requirements:":
            in_reqs = True
            continue
        if line.lower().startswith("requires:"):
            reqs.append(line)
            continue
        if in_reqs:
            if _REQ_LINE_RE.match(line):
                reqs.append(line)
            continue
        if line.lower().startswith(("item class:", "rarity:", "item level:")):
            continue
        if _PROP_LINE_RE.match(line):
            props.append(line)
    return props, reqs


def build_card_from_parsed_item(
    item: ParsedItem,
    *,
    price_text: str = "",
    badge_text: str = "YOUR ITEM",
) -> ItemCardData:
    """Create an ItemCardData representation for a user's copied ParsedItem."""
    props, reqs = _extract_properties_from_raw_text(item.raw_text)
    groups: Dict[str, List[str]] = {k: [] for k, _ in MOD_GROUP_ORDER}
    for mod in item.mods:
        kind = mod.kind if mod.kind in groups else "explicit"
        groups[kind].append(mod.text)

    title = item.name or item.base_type or "Unknown Item"
    subtitle = item.base_type if (item.base_type and item.base_type != title) else ""

    return ItemCardData(
        title=title,
        subtitle=subtitle,
        rarity=item.rarity or "Normal",
        item_class=item.item_class or "",
        item_level=item.item_level,
        corrupted=item.corrupted,
        badge_text=badge_text,
        price_text=price_text,
        properties=props,
        requirements=reqs,
        mod_groups=groups,
        crafting_summary=item.open_affix_summary,
    )


def build_card_from_trade_listing(
    listing: TradeListing,
    *,
    relative_age: str = "",
    fallback_rarity: str = "Rare",
    fallback_class: str = "",
) -> ItemCardData:
    """Create an ItemCardData representation for a live comparable TradeListing."""
    amt_str = (
        str(int(listing.amount))
        if float(listing.amount).is_integer()
        else f"{listing.amount:.2f}".rstrip("0").rstrip(".")
    )
    price_text = f"{amt_str} {listing.currency}"
    age_part = f" · {relative_age}" if relative_age else ""
    badge = f"COMPARABLE  ·  {listing.account_name}{age_part}"

    groups: Dict[str, List[str]] = {
        "enchant": list(listing.enchant_mods),
        "rune": list(listing.rune_mods),
        "implicit": list(listing.implicit_mods),
        "fractured": list(listing.fractured_mods),
        "desecrated": list(listing.desecrated_mods),
        "explicit": list(listing.explicit_mods),
    }
    title = listing.item_name or listing.base_type or "Comparable Listing"
    subtitle = listing.base_type if (listing.base_type and listing.base_type != title) else ""
    has_details = any(groups.values()) or bool(listing.properties)
    hint = (
        ""
        if has_details
        else "Detailed stats were not cached for this older lookup — click Re-check to refresh."
    )

    return ItemCardData(
        title=title,
        subtitle=subtitle,
        rarity=listing.rarity or fallback_rarity,
        item_class=listing.item_class or fallback_class,
        item_level=listing.item_level,
        corrupted=listing.corrupted,
        sockets_count=listing.sockets_count,
        badge_text=badge,
        price_text=price_text,
        properties=list(listing.properties),
        requirements=list(listing.requirements),
        mod_groups=groups,
        missing_details_hint=hint,
    )


def _mod_signature(text: str) -> Tuple[str, Optional[float]]:
    """Normalize a mod line into (lowercase template, primary numeric value)."""
    _clean, tmpl, vals, _kind = normalize_mod_line(text)
    key = tmpl.lower().strip()
    if not vals:
        return key, None
    # Average for dual-value damage ranges ("Adds 12 to 24 ..."), single value otherwise
    val = sum(vals) / len(vals)
    return key, val


def _format_delta(delta: float) -> str:
    if abs(delta) < 1e-6:
        return "="
    sign = "+" if delta > 0 else "-"
    mag = abs(delta)
    if abs(mag - round(mag)) < 0.05:
        return f"{sign}{int(round(mag))}"
    return f"{sign}{mag:.1f}"


def compare_item_cards(
    yours: ItemCardData,
    comp: ItemCardData,
) -> Tuple[Dict[str, List[ModDiffLine]], Dict[str, List[ModDiffLine]]]:
    """Compare all mods between `yours` and `comp` and return diff-annotated mod groups."""
    # Build lookup of template -> best numeric value on each side (across all mod groups)
    yours_sigs: Dict[str, Optional[float]] = {}
    comp_sigs: Dict[str, Optional[float]] = {}

    for _k, _lbl in MOD_GROUP_ORDER:
        for line in yours.mod_groups.get(_k, []):
            sig, val = _mod_signature(line)
            if sig:
                prev = yours_sigs.get(sig)
                if prev is None or (val is not None and val > prev):
                    yours_sigs[sig] = val
        for line in comp.mod_groups.get(_k, []):
            sig, val = _mod_signature(line)
            if sig:
                prev = comp_sigs.get(sig)
                if prev is None or (val is not None and val > prev):
                    comp_sigs[sig] = val

    def _annotate(card: ItemCardData, other_sigs: Dict[str, Optional[float]]) -> Dict[str, List[ModDiffLine]]:
        out: Dict[str, List[ModDiffLine]] = {}
        for kind, _lbl in MOD_GROUP_ORDER:
            lines = card.mod_groups.get(kind, [])
            if not lines:
                continue
            annotated: List[ModDiffLine] = []
            for line in lines:
                sig, val = _mod_signature(line)
                if sig and sig in other_sigs:
                    other_val = other_sigs[sig]
                    if val is not None and other_val is not None:
                        delta = val - other_val
                        if abs(delta) < 1e-6:
                            status = "equal"
                        elif delta > 0:
                            status = "better"
                        else:
                            status = "worse"
                        annotated.append(
                            ModDiffLine(text=line, kind=kind, status=status, delta_label=_format_delta(delta))
                        )
                    else:
                        annotated.append(ModDiffLine(text=line, kind=kind, status="equal", delta_label="="))
                else:
                    annotated.append(ModDiffLine(text=line, kind=kind, status="only_here", delta_label="★"))
            out[kind] = annotated
        return out

    return _annotate(yours, comp_sigs), _annotate(comp, yours_sigs)
