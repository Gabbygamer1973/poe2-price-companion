"""Unit tests for value tiers, price nudging, queue auto-save, sold diff, and category rules."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from poe2_companion.config import AppConfig
from poe2_companion.hotkeys_win import MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, parse_hotkey
from poe2_companion.parser import parse_item_text
from poe2_companion.pricing import PriceEstimate, get_value_tier, nudge_estimate
from poe2_companion.storage import (
    diff_and_save_listings_snapshot,
    load_queue_state,
    save_queue_state,
)
from poe2_companion.trade_api import (
    MyListing,
    PoE2TradeClient,
    StatIndex,
    TradeListing,
    TradeSearchResult,
    parsed_item_from_my_listing,
)


class TestNewFeatures(unittest.TestCase):
    def test_value_tiers(self):
        cfg = AppConfig(dump_threshold_ex=3.0, high_value_ex=15.0, big_hit_ex=90.0)
        cfg.currency_rates["divine"] = 100.0
        dump = PriceEstimate(3, "exalted", 3.0, 2, 3, 4, 5, 5, "High")
        mid = PriceEstimate(5, "exalted", 5.0, 4, 5, 6, 5, 5, "High")
        good = PriceEstimate(20, "exalted", 20.0, 18, 20, 25, 5, 5, "High")
        bighit = PriceEstimate(1.5, "divine", 150.0, 130, 150, 180, 5, 5, "High")
        self.assertEqual(get_value_tier(dump, cfg)[0], "DUMP")
        self.assertEqual(get_value_tier(mid, cfg)[0], "MID")
        self.assertEqual(get_value_tier(good, cfg)[0], "GOOD")
        self.assertEqual(get_value_tier(bighit, cfg)[0], "BIG HIT")

    def test_parse_global_hotkey_specs(self):
        self.assertEqual(parse_hotkey("Alt+Q"), (MOD_ALT | MOD_NOREPEAT, ord("Q")))
        self.assertEqual(
            parse_hotkey("Ctrl+Alt+D"), (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("D"))
        )
        self.assertEqual(parse_hotkey("F6"), (MOD_NOREPEAT, 0x75))
        # Rejects bare letters so normal typing can never be hijacked
        self.assertIsNone(parse_hotkey("Q"))
        self.assertIsNone(parse_hotkey(""))

    def test_nudge_estimate_amount_percent_and_currency_cycle(self):
        cfg = AppConfig()
        cfg.currency_rates["divine"] = 50.0
        cfg.currency_rates["chaos"] = 2.0
        base = PriceEstimate(10, "exalted", 10.0, 8, 10, 12, 5, 5, "High")

        up1 = nudge_estimate(base, cfg, delta_amount=1.0)
        self.assertEqual(up1.suggested_amount, 11.0)
        self.assertEqual(up1.suggested_currency, "exalted")

        down10 = nudge_estimate(base, cfg, delta_pct=-10.0)
        self.assertEqual(down10.suggested_amount, 9.0)

        as_chaos = nudge_estimate(base, cfg, cycle_currency=True)
        self.assertEqual(as_chaos.suggested_currency, "chaos")
        self.assertEqual(as_chaos.suggested_amount, 5.0)

        as_div = nudge_estimate(as_chaos, cfg, cycle_currency=True)
        self.assertEqual(as_div.suggested_currency, "divine")
        self.assertGreaterEqual(as_div.suggested_amount, 0.5)

    def test_queue_save_and_load_roundtrip(self):
        raw = """Item Class: Belts
Rarity: Unique
Ingenuity
Utility Belt
--------
Item Level: 81
--------
58% increased bonuses gained from Equipped Rings"""
        item = parse_item_text(raw)
        assert item is not None
        item.mods[0].enabled = False
        sr = TradeSearchResult(
            query_id="qid1",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/qid1",
            total_matches=42,
            listings=[TradeListing("l1", 5.0, "exalted", "Seller1", "2026-12-19T10:00:00Z")],
        )
        est = PriceEstimate(5.0, "exalted", 5.0, 4.0, 5.0, 6.0, 5, 5, "High")
        fake_entry = SimpleNamespace(
            item=item,
            status="Priced",
            error_message="",
            done=True,
            added_at="12:00:00",
            search_result=sr,
            estimate=est,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "queue_state.json"
            save_queue_state([fake_entry], path=path)
            restored = load_queue_state(path=path)

        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0]["item"].name, "Ingenuity")
        self.assertFalse(restored[0]["item"].mods[0].enabled)
        self.assertTrue(restored[0]["done"])
        self.assertEqual(restored[0]["estimate"].suggested_amount, 5.0)
        self.assertEqual(restored[0]["search_result"].total_matches, 42)

    def test_sold_listings_diff_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "snap.json"
            initial = [
                {
                    "listing_id": "a",
                    "item_id": "item_a",
                    "display_name": "Ring A",
                    "base_type": "Ruby Ring",
                    "item_level": 80,
                    "indexed": "2026-12-20T12:00:00Z",
                    "amount": 5,
                    "currency": "exalted",
                    "stash_name": "Tab1",
                },
                {
                    "listing_id": "b",
                    "item_id": "item_b",
                    "display_name": "Belt B",
                    "base_type": "Utility Belt",
                    "item_level": 82,
                    "indexed": "2026-12-20T12:05:00Z",
                    "amount": 20,
                    "currency": "exalted",
                    "stash_name": "Tab1",
                },
            ]
            sold1, hist1 = diff_and_save_listings_snapshot(
                "Conquerors", "Acct#1234", initial, all_live_ids=["a", "b"], total_live=2, path=snap
            )
            self.assertEqual(sold1, [])
            self.assertEqual(hist1, [])

            # 1st miss -> pending verification (does not immediately fire false toast)
            after = [initial[0]]
            sold_pending, hist_pending = diff_and_save_listings_snapshot(
                "Conquerors", "Acct#1234", after, all_live_ids=["a"], total_live=1, path=snap
            )
            self.assertEqual(sold_pending, [])
            self.assertEqual(hist_pending, [])

            # 2nd consecutive miss -> confirmed sold!
            sold2, hist2 = diff_and_save_listings_snapshot(
                "Conquerors", "Acct#1234", after, all_live_ids=["a"], total_live=1, path=snap
            )
            self.assertEqual(len(sold2), 1)
            self.assertEqual(sold2[0]["display_name"], "Belt B")
            self.assertEqual(len(hist2), 1)

            # Self-healing: if listing_id "b" ever shows up live again, prune it from sold_history
            sold_heal, hist_heal = diff_and_save_listings_snapshot(
                "Conquerors", "Acct#1234", initial, all_live_ids=["a", "b"], total_live=2, path=snap
            )
            self.assertEqual(sold_heal, [])
            self.assertEqual(hist_heal, [])

    def test_sold_detection_ignores_false_positives(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "snap.json"
            base_items = [
                {
                    "listing_id": f"lid_{i}",
                    "item_id": f"iid_{i}",
                    "display_name": f"Item {i}",
                    "base_type": "Ruby Ring",
                    "item_level": 75 + i,
                    "indexed": f"2026-12-20T12:{i:02d}:00Z",
                    "amount": 10 + i,
                    "currency": "exalted",
                    "stash_name": "Shop",
                }
                for i in range(1, 6)
            ]
            all_ids = [x["listing_id"] for x in base_items]
            diff_and_save_listings_snapshot(
                "Conquerors", "Acct#1234", base_items, all_live_ids=all_ids, total_live=5, path=snap
            )

            # 1. Item pushed past top-40 fetch cap but STILL in all_live_ids -> NOT sold
            sold, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                base_items[1:],  # lid_1 not fetched in top 40
                all_live_ids=all_ids,  # still live in search results!
                total_live=5,
                confirm_misses=1,
                path=snap,
            )
            self.assertEqual(sold, [])

            # 2. Item re-priced (new listing_id, same item_id) -> NOT sold
            repriced = list(base_items[1:]) + [{**base_items[0], "listing_id": "lid_1_repriced", "amount": 8}]
            sold, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                repriced,
                all_live_ids=[x["listing_id"] for x in repriced],
                total_live=5,
                confirm_misses=1,
                path=snap,
            )
            self.assertEqual(sold, [])

            # 3. Item re-indexed with no item_id match but same fingerprint -> NOT sold
            reindexed = list(repriced[:-1]) + [
                {**repriced[-1], "listing_id": "lid_1_reindexed", "item_id": "new_iid"}
            ]
            sold, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                reindexed,
                all_live_ids=[x["listing_id"] for x in reindexed],
                total_live=5,
                confirm_misses=1,
                path=snap,
            )
            self.assertEqual(sold, [])

            # 4. Transient empty API outage -> NOT sold, snapshot preserved
            sold, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                [],
                all_live_ids=[],
                total_live=0,
                confirm_misses=1,
                path=snap,
            )
            self.assertEqual(sold, [])

            # 5. Transient 1-poll blip recovers cleanly on 2nd poll -> NOT sold
            without_one = reindexed[1:]
            sold_a, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                without_one,
                all_live_ids=[x["listing_id"] for x in without_one],
                total_live=4,
                confirm_misses=2,
                path=snap,
            )
            self.assertEqual(sold_a, [])
            sold_b, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                reindexed,
                all_live_ids=[x["listing_id"] for x in reindexed],
                total_live=5,
                confirm_misses=2,
                path=snap,
            )
            self.assertEqual(sold_b, [])

            # 6. >100 listing truncation: oldest item (lid_1_reindexed, 12:01) rolls past slot #100 -> NOT sold
            newer_only = reindexed[:-1]
            sold_trunc, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                newer_only,
                all_live_ids=[x["listing_id"] for x in newer_only],
                total_live=150,  # truncated search!
                confirm_misses=1,
                path=snap,
            )
            self.assertEqual(sold_trunc, [])

            # 7. Bulk stash-tab drop (>=50% of tracked listings vanish at once) -> NOT sold
            sold_bulk, _ = diff_and_save_listings_snapshot(
                "Conquerors",
                "Acct#1234",
                [newer_only[0]],
                all_live_ids=[newer_only[0]["listing_id"]],
                total_live=1,
                confirm_misses=1,
                path=snap,
            )
            self.assertEqual(sold_bulk, [])

    def test_per_category_instant_rule_and_custom_priority_mods(self):
        cfg = AppConfig(
            trade_status="available",
            unique_currency_instant_only=True,
            custom_priority_mods=["mana regeneration"],
            max_mods_in_query=1,
        )
        with tempfile.TemporaryDirectory() as tmp:
            client = PoE2TradeClient(cfg, cache_dir=Path(tmp))
            idx = StatIndex()
            idx.load_from_api_payload(
                {
                    "result": [
                        {
                            "id": "explicit",
                            "label": "Explicit",
                            "entries": [
                                {"id": "explicit.stat_life", "text": "# to maximum Life"},
                                {"id": "explicit.stat_mreg", "text": "#% increased Mana Regeneration Rate"},
                            ],
                        }
                    ]
                }
            )
            client.stats = idx

            uniq = parse_item_text(
                "Item Class: Belts\nRarity: Unique\nIngenuity\nUtility Belt\n--------\nItem Level: 80"
            )
            rare = parse_item_text(
                "Item Class: Rings\nRarity: Rare\nTest\nRuby Ring\n--------\nItem Level: 80\n--------\n+70 to maximum Life\n35% increased Mana Regeneration Rate"
            )
            assert uniq is not None and rare is not None

            uq, _ = client.build_search_query(uniq)
            self.assertEqual(uq["query"]["status"]["option"], "securable")

            rq, used = client.build_search_query(rare)
            self.assertEqual(rq["query"]["status"]["option"], "available")
            self.assertEqual(used, ["35% increased Mana Regeneration Rate"])

    def test_parsed_item_from_my_listing(self):
        ml = MyListing(
            listing_id="x1",
            display_name="Ghoul Cord (Long Belt)",
            name="Ghoul Cord",
            base_type="Long Belt",
            rarity="Rare",
            amount=2.0,
            currency="exalted",
            stash_name="Charms",
            method="psapi",
            indexed="2026-12-19T19:00:00Z",
            item_level=79,
            raw_item={
                "name": "Ghoul Cord",
                "baseType": "Long Belt",
                "frameType": 2,
                "explicitMods": ["+68 to maximum Life", "+32% to Cold Resistance"],
            },
        )
        parsed = parsed_item_from_my_listing(ml)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.item_class, "Belts")
        self.assertEqual(parsed.name, "Ghoul Cord")
        self.assertEqual(len(parsed.mods), 2)


    def test_parsed_item_from_my_listing_poe2_dict_mods(self):
        ml = MyListing(
            listing_id="rk1",
            display_name="Rift Keep (Adorned Coat)",
            name="Rift Keep",
            base_type="Adorned Coat",
            rarity="Rare",
            amount=4.0,
            currency="divine",
            stash_name="Market",
            method="merchant",
            indexed="2026-12-19T19:00:00Z",
            item_level=82,
            raw_item={
                "name": "Rift Keep",
                "baseType": "Adorned Coat",
                "frameType": 2,
                "explicitMods": [
                    {
                        "description": "+261 to [Evasion] Rating",
                        "domain": "explicit",
                        "hash": "stat.explicit.stat_53045048",
                    },
                    {
                        "description": "+46 to [Spirit|Spirit]",
                        "domain": "explicit",
                        "hash": "stat.explicit.stat_3981240776",
                    },
                    {
                        "description": "+33% to [Resistances|Lightning Resistance]",
                        "domain": "explicit",
                        "hash": "stat.explicit.stat_1671376347",
                    },
                    {
                        "description": "84% increased [Evasion|Evasion] Rating",
                        "domain": "desecrated",
                        "hash": "stat.desecrated.stat_124859000",
                    },
                ],
                "runeMods": [
                    {
                        "description": "+12 to [Dexterity|Dexterity]",
                        "domain": "rune",
                        "hash": "stat.rune.stat_3261801346",
                    }
                ],
            },
        )
        parsed = parsed_item_from_my_listing(ml)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.item_class, "Body Armours")
        enabled = [m for m in parsed.mods if m.enabled]
        self.assertEqual(len(enabled), 4)
        self.assertEqual(enabled[0].text, "+261 to Evasion Rating")
        self.assertEqual(enabled[0].stat_id, "explicit.stat_53045048")
        self.assertEqual(enabled[1].text, "+46 to Spirit")
        self.assertEqual(enabled[1].stat_id, "explicit.stat_3981240776")
        self.assertEqual(enabled[3].kind, "desecrated")
        self.assertEqual(enabled[3].stat_id, "desecrated.stat_124859000")
        # Rune mod should be parsed cleanly and disabled by default
        rune_mods = [m for m in parsed.mods if m.kind == "rune"]
        self.assertEqual(len(rune_mods), 1)
        self.assertFalse(rune_mods[0].enabled)

    def test_instant_buyout_label_from_psapi_fee_flag(self):
        instant = MyListing(
            listing_id="i1",
            display_name="Rift Keep",
            name="Rift Keep",
            base_type="Adorned Coat",
            rarity="Rare",
            amount=4.0,
            currency="divine",
            stash_name="1",
            method="psapi",
            indexed="2026-12-19T20:35:11Z",
            is_instant_buyout=True,
            gold_fee=50166,
        )
        whisper = MyListing(
            listing_id="w1",
            display_name="Viper Hoof",
            name="Viper Hoof",
            base_type="Fortress Sabatons",
            rarity="Rare",
            amount=7.0,
            currency="exalted",
            stash_name="~price 50 exalted",
            method="psapi",
            indexed="2026-12-18T20:46:02Z",
            is_instant_buyout=False,
        )
        self.assertEqual(instant.listing_type_label, "Instant Buyout")
        self.assertEqual(whisper.listing_type_label, "Whisper (Tab)")

    def test_low_ilvl_fractured_boot_uses_explicit_and_caps_movement_speed(self):
        raw = """Item Class: Boots
Rarity: Rare
Ambush Goad
Secured Leggings
--------
Item Level: 21
--------
{ Fractured Prefix Modifier "Stallion's" (Tier: 4) — Speed }
20% increased Movement Speed
{ Prefix Modifier "Healthy" (Tier: 8) — Life }
+26(20-29) to maximum Life"""
        item = parse_item_text(raw)
        assert item is not None
        cfg = AppConfig()
        with tempfile.TemporaryDirectory() as tmp:
            client = PoE2TradeClient(cfg, cache_dir=Path(tmp))
            idx = StatIndex()
            idx.load_from_api_payload(
                {
                    "result": [
                        {
                            "id": "explicit",
                            "label": "Explicit",
                            "entries": [
                                {"id": "explicit.stat_2250533757", "text": "#% increased Movement Speed"},
                                {"id": "explicit.stat_3299347043", "text": "# to maximum Life"},
                            ],
                        },
                        {
                            "id": "fractured",
                            "label": "Fractured",
                            "entries": [
                                {"id": "fractured.stat_2250533757", "text": "#% increased Movement Speed"},
                            ],
                        },
                    ]
                }
            )
            client.stats = idx
            q, _ = client.build_search_query(item)
        stat_filters = q["query"]["stats"][0]["filters"]
        ms = next(f for f in stat_filters if "2250533757" in f["id"])
        self.assertEqual(ms["id"], "explicit.stat_2250533757")
        self.assertEqual(ms["value"]["max"], 20)

    def test_item_class_decoded_from_poe2_cdn_icon_url(self):
        boots = MyListing(
            listing_id="ph1",
            display_name="Pandemonium Hoof (Gilt Leggings)",
            name="Pandemonium Hoof",
            base_type="Gilt Leggings",
            rarity="Rare",
            amount=6.0,
            currency="exalted",
            stash_name="1",
            method="psapi",
            indexed="2026-12-19T20:00:00Z",
            item_level=79,
            raw_item={
                "name": "Pandemonium Hoof",
                "baseType": "Gilt Leggings",
                "frameType": 2,
                "icon": "https://web.poecdn.com/gen/image/WzI1LDE0LHsiZiI6IjJESXRlbXMvQXJtb3Vycy9Cb290cy9CYXNldHlwZXMvQm9vdHNJbnRTdHIwNSIsInciOjIsImgiOjIsInNjYWxlIjoxLCJyZWFsbSI6InBvZTIifV0/0df385334f/BootsIntStr05.png",
            },
        )
        dagger = MyListing(
            listing_id="hb1",
            display_name="Maelstrom Thirst (Hexed Blade)",
            name="Maelstrom Thirst",
            base_type="Hexed Blade",
            rarity="Rare",
            amount=1.0,
            currency="exalted",
            stash_name="1",
            method="psapi",
            indexed="2026-12-19T20:00:00Z",
            item_level=70,
            raw_item={
                "name": "Maelstrom Thirst",
                "baseType": "Hexed Blade",
                "frameType": 2,
                "icon": "https://web.poecdn.com/gen/image/WzI1LDE0LHsiZiI6IjJESXRlbXMvV2VhcG9ucy9PbmVIYW5kV2VhcG9ucy9EYWdnZXJzL0Jhc2V0eXBlcy9EYWdnZXIwMiIsInciOjEsImgiOjMsInNjYWxlIjoxLCJyZWFsbSI6InBvZTIifV0/9504f9904b/Dagger02.png",
            },
        )
        p_boots = parsed_item_from_my_listing(boots)
        p_dagger = parsed_item_from_my_listing(dagger)
        assert p_boots is not None and p_dagger is not None
        self.assertEqual(p_boots.item_class, "Boots")
        self.assertEqual(p_boots.trade_category, "armour.boots")
        self.assertEqual(p_dagger.item_class, "Daggers")
        self.assertEqual(p_dagger.trade_category, "weapon.dagger")


if __name__ == "__main__":
    unittest.main()
