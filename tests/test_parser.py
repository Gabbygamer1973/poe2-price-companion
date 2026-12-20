"""Unit tests for the PoE 2 clipboard item parser."""

import unittest

from poe2_companion.parser import is_poe2_item_text, normalize_mod_line, parse_item_text


class TestParser(unittest.TestCase):
    def test_rejects_non_item_text(self):
        self.assertFalse(is_poe2_item_text("hello world"))
        self.assertIsNone(parse_item_text("just some random clipboard string"))

    def test_parses_unique_item(self):
        raw = """Item Class: Belts
Rarity: Unique
Ingenuity
Utility Belt
--------
Requirements:
Level: 56
--------
Item Level: 81
--------
20% of Flask Recovery applied Instantly (implicit)
--------
58% increased bonuses gained from Equipped Rings
--------
The simplest ideas are often the most profound."""
        item = parse_item_text(raw)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.item_class, "Belts")
        self.assertEqual(item.rarity, "Unique")
        self.assertEqual(item.name, "Ingenuity")
        self.assertEqual(item.stash_search_name, "Ingenuity")
        self.assertEqual(item.base_type, "Utility Belt")
        self.assertEqual(item.item_level, 81)
        self.assertTrue(item.is_unique)
        self.assertEqual(item.trade_category, "accessory.belt")
        # Flavour text should not appear as a mod
        self.assertEqual(len(item.mods), 2)
        self.assertEqual(item.mods[0].kind, "implicit")
        self.assertEqual(item.mods[1].values, [58.0])

    def test_parses_prefix_suffix_counts_tiers_and_open_affix_summary(self):
        raw = """Item Class: Boots
Rarity: Rare
Brimstone Stride
Sekhema Sandals
--------
Item Level: 81
--------
{ Prefix Modifier "Vivid" (Tier: 1) — Life }
+88(80-89) to maximum Life
{ Prefix Modifier "Cheetah's" (Tier: 1) — Speed }
30% increased Movement Speed
{ Suffix Modifier "of the Furnace" (Tier: 2) — Elemental, Fire, Resistance }
+34(30-35)% to Fire Resistance
{ Suffix Modifier "of the Tempest" (Tier: 3) — Elemental, Lightning, Resistance }
+28(25-29)% to Lightning Resistance
{ Suffix Modifier "of the Walrus" (Tier: 2) — Elemental, Cold, Resistance }
+33(30-35)% to Cold Resistance"""
        item = parse_item_text(raw)
        assert item is not None
        self.assertEqual(item.prefix_count, 2)
        self.assertEqual(item.suffix_count, 3)
        self.assertEqual(item.open_affix_summary, "2P / 3S · Open Prefix")
        self.assertEqual(item.mods[0].affix_slot, "prefix")
        self.assertEqual(item.mods[0].tier, "T1")
        self.assertEqual(item.mods[2].affix_slot, "suffix")
        self.assertEqual(item.mods[2].tier, "T2")

    def test_parses_rare_with_advanced_ctrl_alt_c_mods(self):
        raw = """Item Class: Boots
Rarity: Rare
Brimstone Stride
Sekhema Sandals
--------
Energy Shield: 84 (augmented)
--------
Requirements:
Level: 65
Int: 109
--------
Item Level: 79
--------
{ Prefix Modifier "Vigorous" (Tier: 2) — Life }
+68(65-79) to maximum Life
{ Prefix Modifier "Cheetah's" (Tier: 1) — Speed }
30(30-30)% increased Movement Speed
{ Suffix Modifier "of the Furnace" (Tier: 2) — Elemental, Fire, Resistance }
+34(31-35)% to Fire Resistance
--------
Corrupted"""
        item = parse_item_text(raw)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.name, "Brimstone Stride")
        self.assertEqual(item.base_type, "Sekhema Sandals")
        self.assertTrue(item.corrupted)
        self.assertEqual(item.energy_shield, 84)
        self.assertEqual(len(item.mods), 3)
        self.assertEqual(item.mods[0].text, "+68 to maximum Life")
        self.assertEqual(item.mods[0].template, "+# to maximum Life")
        self.assertEqual(item.mods[0].values, [68.0])
        self.assertEqual(item.mods[1].text, "30% increased Movement Speed")
        self.assertEqual(item.mods[2].text, "+34% to Fire Resistance")

    def test_parses_currency_stack(self):
        raw = """Item Class: Stackable Currency
Rarity: Currency
Divine Orb
--------
Stack Size: 12/20
--------
Randomises the numeric values of the random modifiers on an item"""
        item = parse_item_text(raw)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertTrue(item.is_currency_like)
        self.assertEqual(item.base_type, "Divine Orb")
        self.assertEqual(item.stack_size, 12)
        self.assertEqual(item.mods, [])

    def test_parses_waystone(self):
        raw = """Item Class: Waystones
Rarity: Rare
Blighted Path
Waystone (Tier 15)
--------
Waystone Tier: 15
Waystone Drop Chance: +180% (augmented)
--------
Item Level: 80
--------
Area contains 12 additional packs of Monsters"""
        item = parse_item_text(raw)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertTrue(item.is_waystone)
        self.assertEqual(item.waystone_tier, 15)

    def test_parses_ctrl_alt_c_implicit_header_and_requires_colon(self):
        raw = """Item Class: Rings
Rarity: Rare
Mind Coil
Amethyst Ring
--------
Requires: Level 48
--------
Item Level: 70
--------
{ Implicit Modifier — Chaos, Resistance }
+13(7-13)% to Chaos Resistance
--------
{ Prefix Modifier "Razor-sharp" (Tier: 3) — Damage, Physical, Attack }
Adds 10(7-11) to 19(14-20) Physical Damage to Attacks
{ Prefix Modifier "Snapping" (Tier: 7) — Damage, Elemental, Lightning, Attack }
Adds 1 to 22(16-22) Lightning damage to Attacks
{ Suffix Modifier "of the Storm" (Tier: 6) — Elemental, Lightning, Resistance }
+16(16-20)% to Lightning Resistance
{ Suffix Modifier "of Elation" (Tier: 4) — Mana }
30(30-39)% increased Mana Regeneration Rate"""
        item = parse_item_text(raw)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(len(item.mods), 5)
        self.assertEqual(item.mods[0].kind, "implicit")
        self.assertEqual(item.mods[0].text, "+13% to Chaos Resistance")
        self.assertEqual(item.mods[1].kind, "explicit")
        self.assertEqual(item.mods[1].values, [10.0, 19.0])

    def test_normalize_mod_line_two_values(self):
        clean, template, values, kind = normalize_mod_line("Adds 14 to 26 Fire Damage (rune)")
        self.assertEqual(clean, "Adds 14 to 26 Fire Damage")
        self.assertEqual(template, "Adds # to # Fire Damage")
        self.assertEqual(values, [14.0, 26.0])
        self.assertEqual(kind, "rune")


if __name__ == "__main__":
    unittest.main()
