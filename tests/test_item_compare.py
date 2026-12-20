"""Unit tests for comparable item stat extraction, item cards, and side-by-side mod diffing."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from poe2_companion.item_compare import (
    build_card_from_parsed_item,
    build_card_from_trade_listing,
    compare_item_cards,
)
from poe2_companion.parser import parse_item_text
from poe2_companion.pricing import PriceEstimate
from poe2_companion.storage import load_queue_state, save_queue_state
from poe2_companion.trade_api import TradeSearchResult, _listing_from_fetch_entry

YOUR_BOOTS_RAW = """Item Class: Boots
Rarity: Rare
Brimstone Stride
Sekhema Sandals
--------
Quality: +20% (augmented)
Energy Shield: 96 (augmented)
--------
Requirements:
Level: 65
Int: 109
--------
Item Level: 81
--------
+82 to maximum Life
30% increased Movement Speed
+34% to Fire Resistance
+28% to Cold Resistance"""


class TestItemCompare(unittest.TestCase):
    def test_fetch_entry_extracts_full_poe2_item_stats_and_mods(self) -> None:
        fetch_entry = {
            "id": "list_1",
            "listing": {
                "indexed": "2026-12-19T12:00:00Z",
                "account": {"name": "ExileSeller#1234"},
                "price": {"type": "~price", "amount": 45, "currency": "chaos"},
            },
            "item": {
                "name": "Storm Tread",
                "baseType": "Sekhema Sandals",
                "frameType": 2,
                "ilvl": 79,
                "corrupted": True,
                "sockets": [{"group": 0}, {"group": 1}],
                "properties": [
                    {"name": "Quality", "values": [["+15%", 1]]},
                    {"name": "Energy Shield", "values": [["84", 1]]},
                ],
                "requirements": [
                    {"name": "Level", "values": [["65", 0]]},
                    {"name": "Int", "values": [["109", 0]]},
                ],
                "fracturedMods": ["30% increased [MovementSpeed|Movement Speed]"],
                "explicitMods": [
                    {"description": "+64 to maximum [Life|Life]", "domain": "explicit"},
                    "+40% to Fire Resistance",
                    "+18% to Lightning Resistance",
                ],
            },
        }
        listing = _listing_from_fetch_entry(fetch_entry)
        self.assertIsNotNone(listing)
        assert listing is not None
        self.assertEqual(listing.item_name, "Storm Tread")
        self.assertEqual(listing.base_type, "Sekhema Sandals")
        self.assertEqual(listing.rarity, "Rare")
        self.assertEqual(listing.sockets_count, 2)
        self.assertTrue(listing.corrupted)
        self.assertIn("Quality: +15%", listing.properties)
        self.assertIn("Energy Shield: 84", listing.properties)
        self.assertEqual(listing.fractured_mods, ["30% increased Movement Speed"])
        self.assertEqual(
            listing.explicit_mods,
            ["+64 to maximum Life", "+40% to Fire Resistance", "+18% to Lightning Resistance"],
        )

    def test_side_by_side_mod_diff_highlights_better_worse_equal_and_unique(self) -> None:
        yours_item = parse_item_text(YOUR_BOOTS_RAW)
        assert yours_item is not None
        yours_card = build_card_from_parsed_item(yours_item, price_text="Suggested: 40 chaos")

        comp_listing = _listing_from_fetch_entry(
            {
                "id": "list_2",
                "listing": {
                    "indexed": "2026-12-19T12:00:00Z",
                    "account": {"name": "Seller2"},
                    "price": {"type": "~price", "amount": 45, "currency": "chaos"},
                },
                "item": {
                    "name": "Storm Tread",
                    "baseType": "Sekhema Sandals",
                    "frameType": 2,
                    "ilvl": 79,
                    "explicitMods": [
                        "+64 to maximum Life",
                        "30% increased Movement Speed",
                        "+40% to Fire Resistance",
                        "+18% to Lightning Resistance",
                    ],
                },
            }
        )
        assert comp_listing is not None
        comp_card = build_card_from_trade_listing(comp_listing, relative_age="2h ago")

        self.assertIn("Quality: +20% (augmented)", yours_card.properties)
        self.assertIn("Energy Shield: 96 (augmented)", yours_card.properties)

        y_diffs, c_diffs = compare_item_cards(yours_card, comp_card)
        y_by_text = {d.text: d for d in y_diffs["explicit"]}
        c_by_text = {d.text: d for d in c_diffs["explicit"]}

        # Life: 82 vs 64 -> +18 better on yours, -18 worse on comp
        self.assertEqual(y_by_text["+82 to maximum Life"].status, "better")
        self.assertEqual(y_by_text["+82 to maximum Life"].delta_label, "+18")
        self.assertEqual(c_by_text["+64 to maximum Life"].status, "worse")
        self.assertEqual(c_by_text["+64 to maximum Life"].delta_label, "-18")

        # Movement speed: 30 vs 30 -> equal
        self.assertEqual(y_by_text["30% increased Movement Speed"].status, "equal")
        self.assertEqual(y_by_text["30% increased Movement Speed"].delta_label, "=")

        # Fire res: 34 vs 40 -> -6 worse on yours, +6 better on comp
        self.assertEqual(y_by_text["+34% to Fire Resistance"].status, "worse")
        self.assertEqual(y_by_text["+34% to Fire Resistance"].delta_label, "-6")
        self.assertEqual(c_by_text["+40% to Fire Resistance"].status, "better")
        self.assertEqual(c_by_text["+40% to Fire Resistance"].delta_label, "+6")

        # Unique mods on each side
        self.assertEqual(y_by_text["+28% to Cold Resistance"].status, "only_here")
        self.assertEqual(c_by_text["+18% to Lightning Resistance"].status, "only_here")

    def test_queue_persistence_preserves_comparable_item_mods(self) -> None:
        yours_item = parse_item_text(YOUR_BOOTS_RAW)
        assert yours_item is not None
        comp_listing = _listing_from_fetch_entry(
            {
                "id": "list_3",
                "listing": {
                    "indexed": "2026-12-19T12:00:00Z",
                    "account": {"name": "Seller3"},
                    "price": {"type": "~price", "amount": 50, "currency": "chaos"},
                },
                "item": {
                    "name": "Gale March",
                    "baseType": "Sekhema Sandals",
                    "frameType": 2,
                    "ilvl": 82,
                    "explicitMods": ["+90 to maximum Life", "30% increased Movement Speed"],
                },
            }
        )
        assert comp_listing is not None
        entry = SimpleNamespace(
            item=yours_item,
            status="Priced",
            error_message="",
            done=False,
            added_at="12:00:00",
            search_result=TradeSearchResult("q1", "https://example.test", 1, [comp_listing]),
            estimate=PriceEstimate(45.0, "chaos", 90.0, 80.0, 90.0, 100.0, 1, 1, "Low"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "queue_state.json"
            save_queue_state([entry], path=p)
            restored = load_queue_state(path=p)
        self.assertEqual(len(restored), 1)
        restored_listing = restored[0]["search_result"].listings[0]
        self.assertEqual(restored_listing.base_type, "Sekhema Sandals")
        self.assertEqual(
            restored_listing.explicit_mods,
            ["+90 to maximum Life", "30% increased Movement Speed"],
        )


if __name__ == "__main__":
    unittest.main()
