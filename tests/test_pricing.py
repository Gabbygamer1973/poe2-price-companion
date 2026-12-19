"""Unit tests for market price estimation and price-fixer filtering."""

import unittest

from poe2_companion.config import AppConfig
from poe2_companion.parser import parse_item_text
from poe2_companion.pricing import estimate_price
from poe2_companion.trade_api import TradeListing, TradeSearchResult

SAMPLE_UNIQUE = """Item Class: Belts
Rarity: Unique
Ingenuity
Utility Belt
--------
Item Level: 81
--------
58% increased bonuses gained from Equipped Rings"""


class TestPricing(unittest.TestCase):
    def setUp(self):
        self.item = parse_item_text(SAMPLE_UNIQUE)
        assert self.item is not None
        self.config = AppConfig(
            pricing_strategy="undercut_median",
            undercut_percent=10.0,
            skip_outliers=1,
        )

    def test_filters_duplicate_seller_price_fixers_and_outliers(self):
        # Price fixer lists 4 fake 1-exalt copies; real market is ~20 ex
        listings = [
            TradeListing("1", 1, "exalted", "PriceFixerBot", "2026-12-19T10:00:00Z"),
            TradeListing("2", 1, "exalted", "PriceFixerBot", "2026-12-19T10:01:00Z"),
            TradeListing("3", 1, "exalted", "PriceFixerBot", "2026-12-19T10:02:00Z"),
            TradeListing("4", 18, "exalted", "RealSeller1", "2026-12-19T10:03:00Z"),
            TradeListing("5", 20, "exalted", "RealSeller2", "2026-12-19T10:04:00Z"),
            TradeListing("6", 20, "exalted", "RealSeller3", "2026-12-19T10:05:00Z"),
            TradeListing("7", 22, "exalted", "RealSeller4", "2026-12-19T10:06:00Z"),
            TradeListing("8", 25, "exalted", "RealSeller5", "2026-12-19T10:07:00Z"),
        ]
        result = TradeSearchResult(
            query_id="abc",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/abc",
            total_matches=25,
            listings=listings,
        )
        est = estimate_price(self.item, result, self.config)
        self.assertIsNotNone(est)
        assert est is not None
        # Deduplicated to 6 sellers, skipped lowest 1 (PriceFixerBot), median of [18,20,20,22,25]=20, -10% = 18
        self.assertEqual(est.suggested_currency, "exalted")
        self.assertEqual(est.suggested_amount, 18.0)
        self.assertEqual(est.paste_number, "18")
        self.assertEqual(est.paste_note, "~price 18 exalted")
        self.assertEqual(est.confidence, "High")

    def test_formats_high_value_items_in_divines(self):
        listings = [
            TradeListing("1", 2.0, "divine", "SellerA", "2026-12-19T10:00:00Z"),
            TradeListing("2", 2.5, "divine", "SellerB", "2026-12-19T10:01:00Z"),
            TradeListing("3", 3.0, "divine", "SellerC", "2026-12-19T10:02:00Z"),
            TradeListing("4", 3.0, "divine", "SellerD", "2026-12-19T10:03:00Z"),
            TradeListing("5", 3.5, "divine", "SellerE", "2026-12-19T10:04:00Z"),
        ]
        result = TradeSearchResult(
            query_id="divq",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/divq",
            total_matches=12,
            listings=listings,
        )
        est = estimate_price(self.item, result, self.config)
        self.assertIsNotNone(est)
        assert est is not None
        self.assertEqual(est.suggested_currency, "divine")
        self.assertAlmostEqual(est.suggested_amount, 2.7, places=1)
        self.assertEqual(est.paste_note, "~price 2.7 divine")


    def test_falls_back_to_raw_currency_when_unmapped(self):
        listings = [
            TradeListing("1", 3.0, "some-new-orb", "SellerA", "2026-12-19T10:00:00Z"),
            TradeListing("2", 5.0, "some-new-orb", "SellerB", "2026-12-19T10:01:00Z"),
            TradeListing("3", 5.0, "some-new-orb", "SellerC", "2026-12-19T10:02:00Z"),
        ]
        result = TradeSearchResult(
            query_id="rawq",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/rawq",
            total_matches=3,
            listings=listings,
        )
        est = estimate_price(self.item, result, self.config)
        self.assertIsNotNone(est)
        assert est is not None
        self.assertEqual(est.suggested_currency, "some-new-orb")
        self.assertEqual(est.suggested_amount, 5.0)


if __name__ == "__main__":
    unittest.main()
