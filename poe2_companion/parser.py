"""Parser for Path of Exile 2 Ctrl+C and Ctrl+Alt+C item clipboard text."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

SEPARATOR = "--------"

# Lines that indicate a block is descriptive/help text rather than item modifiers.
NON_MOD_PREFIXES = (
    "Item Class:",
    "Rarity:",
    "Requirements:",
    "Item Level:",
    "Sockets:",
    "Quality:",
    "Stack Size:",
    "Armour:",
    "Evasion Rating:",
    "Energy Shield:",
    "Block chance:",
    "Physical Damage:",
    "Elemental Damage:",
    "Chaos Damage:",
    "Fire Damage:",
    "Cold Damage:",
    "Lightning Damage:",
    "Critical Hit Chance:",
    "Attacks per Second:",
    "Weapon Range:",
    "Reload Time:",
    "Waystone Tier:",
    "Waystone Drop Chance:",
    "Monster Pack Size:",
    "Item Rarity:",
    "Item Quantity:",
    "Experience:",
    "Level:",
    "Cost:",
    "Reservation:",
    "Cast Time:",
    "Attack Speed:",
    "Attack Damage:",
    "Radius:",
    "Spirit:",
    "Charges:",
    "Duration:",
    "Recovers ",
    "Consumes ",
    "Currently has ",
    "Note:",
    "Place into ",
    "Right click ",
    "Right-click ",
    "Shift click ",
    "Hold Ctrl ",
    "Can be ",
    "Socketed ",
    "Requires ",
    "Requires:",
    "Travel to ",
    "Combine ",
    "Splits ",
    "Reforges ",
    "Upgrades ",
    "Removes ",
    "Corrupts ",
    "Modifies ",
    "Restores ",
    "Grants ",
)

SINGLE_WORD_FLAGS = {
    "Corrupted",
    "Unidentified",
    "Mirrored",
    "Split",
    "Foil",
    "Sanctified",
}

MOD_TAG_RE = re.compile(
    r"\s*\((implicit|enchant|rune|fractured|desecrated|crafted|scourge|mutated)\)\s*$",
    re.IGNORECASE,
)

# Matches Ctrl+Alt+C inline roll ranges such as 78(70-89) or +15(12-18)%
INLINE_RANGE_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\(\s*[+-]?\d+(?:\.\d+)?\s*-\s*[+-]?\d+(?:\.\d+)?\s*\)")

# Matches numbers (optionally signed) for stat template extraction
NUMBER_RE = re.compile(r"(?<![A-Za-z])([+-]?\d+(?:\.\d+)?)")

# Map PoE 2 "Item Class" values to official trade2 category filter options.
ITEM_CLASS_TO_CATEGORY: Dict[str, str] = {
    "Body Armours": "armour.chest",
    "Boots": "armour.boots",
    "Gloves": "armour.gloves",
    "Helmets": "armour.helmet",
    "Shields": "armour.shield",
    "Bucklers": "armour.buckler",
    "Foci": "armour.focus",
    "Quivers": "armour.quiver",
    "Amulets": "accessory.amulet",
    "Rings": "accessory.ring",
    "Belts": "accessory.belt",
    "Bows": "weapon.bow",
    "Crossbows": "weapon.crossbow",
    "Quarterstaves": "weapon.warstaff",
    "Staves": "weapon.staff",
    "Wands": "weapon.wand",
    "Sceptres": "weapon.sceptre",
    "One Hand Maces": "weapon.onemace",
    "Two Hand Maces": "weapon.twomace",
    "One Hand Swords": "weapon.onesword",
    "Two Hand Swords": "weapon.twosword",
    "One Hand Axes": "weapon.oneaxe",
    "Two Hand Axes": "weapon.twoaxe",
    "Spears": "weapon.spear",
    "Daggers": "weapon.dagger",
    "Claws": "weapon.claw",
    "Flails": "weapon.flail",
    "Jewels": "jewel",
    "Waystones": "map.waystone",
    "Tablets": "map.tablet",
    "Skill Gems": "gem.activegem",
    "Support Gems": "gem.supportgem",
    "Spirit Gems": "gem.metagem",
    "Life Flasks": "flask.life",
    "Mana Flasks": "flask.mana",
    "Charms": "flask.charm",
    "Stackable Currency": "currency",
    "Currency": "currency",
    "Socketable": "currency.rune",
    "Omen": "currency.omen",
    "Expedition Logbooks": "map.logbook",
    "Relics": "sanctum.relic",
}

STACKABLE_CLASSES = {
    "Stackable Currency",
    "Currency",
    "Socketable",
    "Omen",
    "Map Fragments",
    "Pinnacle Keys",
    "Trial Coins",
    "Inscribed Ultimatum",
    "Divination Cards",
    "Uncut Skill Gems",
    "Uncut Support Gems",
    "Uncut Spirit Gems",
    "Distilled Emotions",
    "Catalysts",
    "Essences",
}


@dataclass
class ParsedMod:
    raw: str
    text: str
    template: str
    values: List[float]
    kind: str = "explicit"  # explicit | implicit | enchant | rune | fractured | desecrated
    enabled: bool = True
    stat_id: Optional[str] = None
    affix_slot: str = ""  # prefix | suffix | ""
    tier: str = ""  # e.g. T1, T2

    @property
    def representative_value(self) -> Optional[float]:
        if not self.values:
            return None
        if len(self.values) == 1:
            return abs(self.values[0])
        return sum(abs(v) for v in self.values) / len(self.values)


@dataclass
class ParsedItem:
    raw_text: str
    fingerprint: str
    item_class: str
    rarity: str
    name: str
    base_type: str
    item_level: Optional[int] = None
    quality: Optional[int] = None
    stack_size: int = 1
    waystone_tier: Optional[int] = None
    gem_level: Optional[int] = None
    sockets: int = 0
    corrupted: bool = False
    unidentified: bool = False
    mirrored: bool = False
    armour: Optional[int] = None
    evasion: Optional[int] = None
    energy_shield: Optional[int] = None
    existing_note: Optional[str] = None
    prefix_count: Optional[int] = None
    suffix_count: Optional[int] = None
    mods: List[ParsedMod] = field(default_factory=list)

    @property
    def max_affixes_per_side(self) -> int:
        r = self.rarity.lower()
        if r == "magic":
            return 1
        if r == "rare":
            if "jewel" in self.item_class.lower():
                return 2
            return 3
        return 0

    @property
    def open_affix_summary(self) -> str:
        """Return crafting affix summary when Ctrl+Alt+C Prefix/Suffix headers were present."""
        if self.prefix_count is None or self.suffix_count is None:
            return ""
        cap = self.max_affixes_per_side
        if cap <= 0:
            return ""
        p = self.prefix_count
        s = self.suffix_count
        open_p = max(0, cap - p)
        open_s = max(0, cap - s)
        base = f"{p}P / {s}S"
        if self.corrupted or self.mirrored:
            return base
        if open_p and open_s:
            return f"{base} · Open P+S"
        if open_p:
            return f"{base} · Open Prefix"
        if open_s:
            return f"{base} · Open Suffix"
        return f"{base} · Full"

    @property
    def display_name(self) -> str:
        if self.name and self.base_type and self.name != self.base_type:
            return f"{self.name} ({self.base_type})"
        return self.name or self.base_type

    @property
    def stash_search_name(self) -> str:
        """Clean name for pasting into PoE 2's stash/inventory search bar (Ctrl+F)."""
        return (self.name or self.base_type).strip()

    @property
    def is_currency_like(self) -> bool:
        return (
            self.rarity.lower() in {"currency", "divination card"}
            or self.item_class in STACKABLE_CLASSES
        )

    @property
    def is_unique(self) -> bool:
        return self.rarity.lower() == "unique"

    @property
    def is_gem(self) -> bool:
        return self.rarity.lower() == "gem" or "gem" in self.item_class.lower()

    @property
    def is_waystone(self) -> bool:
        return self.item_class == "Waystones" or self.waystone_tier is not None

    @property
    def trade_category(self) -> Optional[str]:
        return ITEM_CLASS_TO_CATEGORY.get(self.item_class)


def is_poe2_item_text(text: str) -> bool:
    """Fast check to tell whether clipboard text is a PoE 2 item copy."""
    if not text or len(text) < 20 or len(text) > 16000:
        return False
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").strip()
    return cleaned.startswith("Item Class:") and "\nRarity:" in cleaned[:500]


def normalize_mod_line(line: str) -> Tuple[str, str, List[float], str]:
    """Strip advanced ranges & tags and return (clean_text, template, values, kind)."""
    kind = "explicit"
    m_tag = MOD_TAG_RE.search(line)
    if m_tag:
        kind = m_tag.group(1).lower()
        line = line[: m_tag.start()].strip()

    # Strip Ctrl+Alt+C roll ranges like 42(35-49) -> 42
    clean = INLINE_RANGE_RE.sub(r"\1", line).strip()

    values: List[float] = []

    def _replace_num(match: re.Match[str]) -> str:
        raw_num = match.group(1)
        try:
            values.append(float(raw_num))
        except ValueError:
            pass
        if raw_num.startswith("+"):
            return "+#"
        if raw_num.startswith("-"):
            return "-#"
        return "#"

    template = NUMBER_RE.sub(_replace_num, clean)
    template = re.sub(r"\s+", " ", template).strip()
    return clean, template, values, kind


def _extract_first_int(line: str) -> Optional[int]:
    m = re.search(r"(\d+)", line)
    return int(m.group(1)) if m else None


def _looks_like_property_block(lines: List[str]) -> bool:
    if not lines:
        return False
    prop_hits = 0
    for line in lines:
        if any(line.startswith(p) for p in NON_MOD_PREFIXES):
            prop_hits += 1
        elif line in SINGLE_WORD_FLAGS:
            prop_hits += 1
    return prop_hits >= max(1, len(lines) // 2 + (len(lines) % 2))


def _looks_like_flavour_text(block_lines: List[str], item_rarity: str) -> bool:
    """Unique items end with lore/flavour text containing no numbers and no mod tags."""
    if item_rarity.lower() != "unique":
        return False
    if any(MOD_TAG_RE.search(line) for line in block_lines):
        return False
    joined = " ".join(block_lines)
    if re.search(r"\d", joined):
        return False
    # Most non-numeric mods mention gameplay keywords; flavour text is poetic prose
    gameplay_keywords = (
        "cannot",
        "always",
        "immune",
        "unaffected",
        "grants",
        "skills",
        "damage",
        "armour",
        "evasion",
        "energy shield",
        "resistance",
        "critical",
        "flask",
        "charm",
        "mana",
        "life",
        "spirit",
    )
    lower = joined.lower()
    return not any(kw in lower for kw in gameplay_keywords)


def parse_item_text(raw_text: str) -> Optional[ParsedItem]:
    """Parse PoE 2 Ctrl+C / Ctrl+Alt+C clipboard text into a structured ParsedItem."""
    if not is_poe2_item_text(raw_text):
        return None

    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff").strip()
    blocks: List[List[str]] = []
    current: List[str] = []
    for line in normalized.split("\n"):
        stripped = line.strip()
        if stripped == SEPARATOR:
            if current:
                blocks.append(current)
                current = []
        elif stripped:
            current.append(stripped)
    if current:
        blocks.append(current)

    if not blocks:
        return None

    header = blocks[0]
    item_class = ""
    rarity = ""
    name_lines: List[str] = []

    for line in header:
        if line.startswith("Item Class:"):
            item_class = line.split(":", 1)[1].strip()
        elif line.startswith("Rarity:"):
            rarity = line.split(":", 1)[1].strip()
        else:
            name_lines.append(line)

    if not item_class or not rarity or not name_lines:
        return None

    # Clean Superior / Blighted prefixes on base types when single line
    if len(name_lines) >= 2:
        name = name_lines[0]
        base_type = name_lines[1]
    else:
        name = name_lines[0]
        base_type = name_lines[0]
        if rarity.lower() == "normal" and base_type.startswith("Superior "):
            base_type = base_type[len("Superior ") :].strip()

    item_level: Optional[int] = None
    quality: Optional[int] = None
    stack_size = 1
    waystone_tier: Optional[int] = None
    gem_level: Optional[int] = None
    sockets = 0
    corrupted = False
    unidentified = False
    mirrored = False
    armour: Optional[int] = None
    evasion: Optional[int] = None
    energy_shield: Optional[int] = None
    existing_note: Optional[str] = None
    mods: List[ParsedMod] = []
    seen_affix_headers = False
    prefix_headers = 0
    suffix_headers = 0

    seen_item_level = False

    for idx, block in enumerate(blocks[1:], start=1):
        # Extract known scalar metadata from any block
        if block[0] == "Requirements:":
            continue

        block_is_meta_only = True
        candidate_mod_lines: List[Tuple[str, Optional[str], str, str]] = []
        active_header_kind: Optional[str] = None
        active_affix_slot: str = ""
        active_tier: str = ""

        for line in block:
            # Parse Ctrl+Alt+C modifier group headers: { Implicit Modifier ... } / { Prefix Modifier ... }
            if line.startswith("{") and line.endswith("}"):
                hdr_low = line.lower()
                active_affix_slot = ""
                active_tier = ""
                m_tier = re.search(r"tier\s*:\s*(\d+)", hdr_low)
                if m_tier:
                    active_tier = f"T{m_tier.group(1)}"

                if "prefix modifier" in hdr_low:
                    active_affix_slot = "prefix"
                    prefix_headers += 1
                    seen_affix_headers = True
                elif "suffix modifier" in hdr_low:
                    active_affix_slot = "suffix"
                    suffix_headers += 1
                    seen_affix_headers = True

                if "implicit" in hdr_low:
                    active_header_kind = "implicit"
                elif "enchant" in hdr_low:
                    active_header_kind = "enchant"
                elif "rune" in hdr_low:
                    active_header_kind = "rune"
                elif "fractured" in hdr_low:
                    active_header_kind = "fractured"
                elif "desecrated" in hdr_low:
                    active_header_kind = "desecrated"
                else:
                    active_header_kind = "explicit"
                continue

            if line == "Corrupted":
                corrupted = True
                continue
            if line == "Unidentified":
                unidentified = True
                continue
            if line == "Mirrored":
                mirrored = True
                continue
            if line in SINGLE_WORD_FLAGS:
                continue

            if line.startswith("Item Level:"):
                item_level = _extract_first_int(line)
                seen_item_level = True
                continue
            if line.startswith("Quality:"):
                quality = _extract_first_int(line)
                continue
            if line.startswith("Stack Size:"):
                m_stack = re.search(r"(\d[\d,]*)\s*/", line)
                if m_stack:
                    stack_size = int(m_stack.group(1).replace(",", ""))
                else:
                    val = _extract_first_int(line)
                    if val:
                        stack_size = val
                continue
            if line.startswith("Waystone Tier:"):
                waystone_tier = _extract_first_int(line)
                continue
            if line.startswith("Level:") and ("gem" in item_class.lower() or rarity.lower() == "gem"):
                gem_level = _extract_first_int(line)
                continue
            if line.startswith("Sockets:"):
                sock_part = line.split(":", 1)[1].strip()
                sockets = len(re.findall(r"[A-Za-z]", sock_part))
                continue
            if line.startswith("Armour:"):
                armour = _extract_first_int(line)
                continue
            if line.startswith("Evasion Rating:"):
                evasion = _extract_first_int(line)
                continue
            if line.startswith("Energy Shield:"):
                energy_shield = _extract_first_int(line)
                continue
            if line.startswith("Note:"):
                existing_note = line.split(":", 1)[1].strip()
                continue

            if any(line.startswith(p) for p in NON_MOD_PREFIXES):
                continue

            block_is_meta_only = False
            candidate_mod_lines.append((line, active_header_kind, active_affix_slot, active_tier))

        if block_is_meta_only or not candidate_mod_lines:
            continue

        raw_candidates = [ln for ln, _, _, _ in candidate_mod_lines]

        # Skip descriptive blocks on currencies/gems or flavour text on uniques
        if rarity.lower() in {"currency", "gem", "divination card"} or item_class in STACKABLE_CLASSES:
            continue
        if _looks_like_property_block(block):
            continue
        if idx == len(blocks) - 1 and _looks_like_flavour_text(raw_candidates, rarity):
            continue
        # Only collect mods once we're past properties (or if explicitly tagged)
        if not seen_item_level and not any(MOD_TAG_RE.search(l) for l in raw_candidates):
            # Could still be a jewel/flask/waystone without Item Level block shown
            if idx == 1 and not any(re.search(r"\d", l) for l in raw_candidates):
                continue

        for line, header_kind, affix_slot, tier in candidate_mod_lines:
            clean, template, values, kind = normalize_mod_line(line)
            if not clean:
                continue
            if kind == "explicit" and header_kind:
                kind = header_kind
            mods.append(
                ParsedMod(
                    raw=line,
                    text=clean,
                    template=template,
                    values=values,
                    kind=kind,
                    enabled=(kind in {"explicit", "implicit", "fractured", "desecrated"}),
                    affix_slot=affix_slot,
                    tier=tier,
                )
            )

    fingerprint = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:12]

    return ParsedItem(
        raw_text=normalized,
        fingerprint=fingerprint,
        item_class=item_class,
        rarity=rarity,
        name=name,
        base_type=base_type,
        item_level=item_level,
        quality=quality,
        stack_size=stack_size,
        waystone_tier=waystone_tier,
        gem_level=gem_level,
        sockets=sockets,
        corrupted=corrupted,
        unidentified=unidentified,
        mirrored=mirrored,
        armour=armour,
        evasion=evasion,
        energy_shield=energy_shield,
        existing_note=existing_note,
        prefix_count=prefix_headers if seen_affix_headers else None,
        suffix_count=suffix_headers if seen_affix_headers else None,
        mods=mods,
    )
