"""Unit tests for market price estimation and price-fixer filtering."""

import unittest

from poe2_companion.config import AppConfig
from poe2_companion.parser import parse_item_text
from poe2_companion.pricing import (
    choose_whole_number_price,
    estimate_price,
    format_currency_equivalents,
)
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
        # Deduplicated to 6 sellers, skipped lowest 1 (PriceFixerBot), median of [18,20,20,22,25]=20, -10% = 18 ex
        # At default 1 chaos = 2 ex, lowest numerical whole conversion is 9 chaos (18 ex equivalent)
        self.assertEqual(est.suggested_currency, "chaos")
        self.assertEqual(est.suggested_amount, 9.0)
        self.assertEqual(est.paste_number, "9")
        self.assertEqual(est.paste_note, "~price 9 chaos")
        self.assertEqual(est.confidence, "High")

    def test_converts_fractional_divines_to_lowest_numerical_whole_currency(self):
        # After skipping lowest outlier (1.5), trimmed is [1.8, 2.0, 2.0, 2.5] -> median 2.0 div, -10% = 1.8 div (216 ex)
        # At default 1 div = 120 ex, 1 chaos = 2 ex: lowest numerical whole conversion is 108 chaos (instead of 216 ex)
        listings = [
            TradeListing("1", 1.5, "divine", "SellerA", "2026-12-19T10:00:00Z"),
            TradeListing("2", 1.8, "divine", "SellerB", "2026-12-19T10:01:00Z"),
            TradeListing("3", 2.0, "divine", "SellerC", "2026-12-19T10:02:00Z"),
            TradeListing("4", 2.0, "divine", "SellerD", "2026-12-19T10:03:00Z"),
            TradeListing("5", 2.5, "divine", "SellerE", "2026-12-19T10:04:00Z"),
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
        self.assertEqual(est.suggested_currency, "chaos")
        self.assertEqual(est.suggested_amount, 108.0)
        self.assertEqual(est.paste_number, "108")
        self.assertEqual(est.paste_note, "~price 108 chaos")
        self.assertIn("1.8 div", est.note)
        equiv = format_currency_equivalents(est, self.config)
        self.assertIn("1.8 div", equiv)
        self.assertIn("216 ex", equiv)

    def test_keeps_whole_divines_when_near_integer_or_fractional_mode_enabled(self):
        # Exact whole median with 0% undercut stays whole divines
        whole_cfg = AppConfig(
            pricing_strategy="median",
            skip_outliers=0,
            whole_number_prices=True,
        )
        listings = [
            TradeListing("1", 2.0, "divine", "SellerA", "2026-12-19T10:00:00Z"),
            TradeListing("2", 2.0, "divine", "SellerB", "2026-12-19T10:01:00Z"),
            TradeListing("3", 2.0, "divine", "SellerC", "2026-12-19T10:02:00Z"),
        ]
        result = TradeSearchResult(
            query_id="divq2",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/divq2",
            total_matches=3,
            listings=listings,
        )
        est_whole = estimate_price(self.item, result, whole_cfg)
        self.assertIsNotNone(est_whole)
        assert est_whole is not None
        self.assertEqual(est_whole.suggested_currency, "divine")
        self.assertEqual(est_whole.suggested_amount, 2.0)
        self.assertEqual(est_whole.paste_note, "~price 2 divine")
        self.assertIn("240 ex", format_currency_equivalents(est_whole, whole_cfg))

        # When whole_number_prices is disabled, fractional divines remain in divines
        frac_cfg = AppConfig(
            pricing_strategy="undercut_median",
            undercut_percent=10.0,
            skip_outliers=1,
            whole_number_prices=False,
        )
        frac_listings = [
            TradeListing("1", 2.0, "divine", "SellerA", "2026-12-19T10:00:00Z"),
            TradeListing("2", 2.5, "divine", "SellerB", "2026-12-19T10:01:00Z"),
            TradeListing("3", 3.0, "divine", "SellerC", "2026-12-19T10:02:00Z"),
            TradeListing("4", 3.0, "divine", "SellerD", "2026-12-19T10:03:00Z"),
            TradeListing("5", 3.5, "divine", "SellerE", "2026-12-19T10:04:00Z"),
        ]
        frac_result = TradeSearchResult(
            query_id="divq3",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/divq3",
            total_matches=12,
            listings=frac_listings,
        )
        est_frac = estimate_price(self.item, frac_result, frac_cfg)
        self.assertIsNotNone(est_frac)
        assert est_frac is not None
        self.assertEqual(est_frac.suggested_currency, "divine")
        self.assertAlmostEqual(est_frac.suggested_amount, 2.7, places=1)
        self.assertEqual(est_frac.paste_note, "~price 2.7 divine")

    def test_whole_number_conversion_picks_lowest_numerical_down_ladder(self):
        rates = {
            "mirror": 150000.0,
            "divine": 120.0,
            "annul": 15.0,
            "chaos": 4.0,
            "exalted": 1.0,
            "vaal": 0.5,
            "alch": 0.25,
            "regal": 0.25,
        }

        # 0.5 mirror (75,000 ex) -> 625 div (lowest numerical whole currency)
        cur, amt, _ex, conv = choose_whole_number_price(75000.0, "mirror", rates)
        self.assertEqual((cur, amt), ("divine", 625.0))
        self.assertEqual(conv, ("mirror", 0.5))

        # 1.8 div (216 ex) at 4 ex/chaos -> 54 chaos (lowest numerical, instead of 216 ex)
        cur, amt, _ex, conv = choose_whole_number_price(216.0, "divine", rates)
        self.assertEqual((cur, amt), ("chaos", 54.0))
        self.assertEqual(conv, ("divine", 1.8))

        # 1.5 annul (22.5 ex) -> 5.625 chaos (not close to whole) -> 22 ex
        cur, amt, _ex, conv = choose_whole_number_price(22.5, "annul", rates)
        self.assertEqual((cur, amt), ("exalted", 22.0))
        self.assertEqual(conv, ("annul", 1.5))

        # 2.7 chaos (10.8 ex at 4 ex/chaos) -> 2.7 chaos not whole -> 11 ex
        cur, amt, _ex, conv = choose_whole_number_price(10.8, "chaos", rates)
        self.assertEqual((cur, amt), ("exalted", 11.0))
        self.assertEqual(conv, ("chaos", 2.7))

        # 20 ex at 4 ex/chaos -> 5 chaos (lowest numerical whole currency!)
        cur, amt, _ex, conv = choose_whole_number_price(20.0, "exalted", rates)
        self.assertEqual((cur, amt), ("chaos", 5.0))
        self.assertEqual(conv, ("exalted", 20.0))

        # 0.5 ex -> 1 vaal, 0.25 ex -> 1 alch
        cur, amt, _ex, conv = choose_whole_number_price(0.5, "exalted", rates)
        self.assertEqual((cur, amt), ("vaal", 1.0))
        self.assertEqual(conv, ("exalted", 0.5))

        cur, amt, _ex, conv = choose_whole_number_price(0.25, "exalted", rates)
        self.assertEqual((cur, amt), ("alch", 1.0))
        self.assertEqual(conv, ("exalted", 0.25))

        # If league economy has chaos < exalted (e.g. 1 chaos = 0.5 ex), 1.5 ex -> 3 chaos, 10 ex -> 10 ex
        flipped_rates = {**rates, "chaos": 0.5}
        cur, amt, _ex, conv = choose_whole_number_price(1.5, "exalted", flipped_rates)
        self.assertEqual((cur, amt), ("chaos", 3.0))
        self.assertEqual(conv, ("exalted", 1.5))
        cur, amt, _ex, conv = choose_whole_number_price(10.0, "exalted", flipped_rates)
        self.assertEqual((cur, amt), ("exalted", 10.0))
        self.assertIsNone(conv)

    def test_uses_live_synced_currency_rates_for_conversions_and_ranges(self):
        cfg = AppConfig(pricing_strategy="undercut_median", undercut_percent=10.0, skip_outliers=1)
        cfg.currency_rates["divine"] = 250.0
        cfg.currency_rates["chaos"] = 10.0

        listings = [
            TradeListing("1", 1.5, "divine", "SellerA", "2026-12-19T10:00:00Z"),
            TradeListing("2", 1.8, "divine", "SellerB", "2026-12-19T10:01:00Z"),
            TradeListing("3", 2.0, "divine", "SellerC", "2026-12-19T10:02:00Z"),
            TradeListing("4", 2.0, "divine", "SellerD", "2026-12-19T10:03:00Z"),
            TradeListing("5", 2.5, "divine", "SellerE", "2026-12-19T10:04:00Z"),
        ]
        result = TradeSearchResult(
            query_id="liveq",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/liveq",
            total_matches=5,
            listings=listings,
        )
        est = estimate_price(self.item, result, cfg)
        self.assertIsNotNone(est)
        assert est is not None
        # 1.8 div at live 250 ex/div & 10 ex/chaos -> 45 chaos (lowest numerical whole conversion, vs 450 ex!)
        self.assertEqual(est.suggested_currency, "chaos")
        self.assertEqual(est.suggested_amount, 45.0)
        equiv = format_currency_equivalents(est, cfg)
        self.assertIn("1.8 div", equiv)
        self.assertIn("450 ex", equiv)
        # Market range uses live 250 ex/div (1.8 div - 2.5 div)
        self.assertEqual(est.format_range(250.0), "1.8 div – 2.5 div")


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

    def test_compute_reprice_delta_lower_raise_fair_and_cross_currency(self):
        from poe2_companion.pricing import PriceEstimate, compute_reprice_delta

        cfg = AppConfig()
        cfg.currency_rates["divine"] = 200.0

        est_25 = PriceEstimate(25.0, "exalted", 25.0, 20.0, 25.0, 30.0, 5, 5, "High")
        # Overpriced (40 ex -> 25 ex = -37.5%) -> Lower
        d_low = compute_reprice_delta(40.0, "exalted", est_25, cfg)
        assert d_low is not None
        self.assertEqual(d_low["action"], "lower")
        self.assertTrue(d_low["needs_reprice"])
        self.assertIn("-38%", str(d_low["short_tag"]))

        # Fair within ±15% (27 ex -> 25 ex = -7.4%) -> Fair
        d_fair = compute_reprice_delta(27.0, "exalted", est_25, cfg)
        assert d_fair is not None
        self.assertEqual(d_fair["action"], "fair")
        self.assertFalse(d_fair["needs_reprice"])
        self.assertEqual(d_fair["short_tag"], "Fair ✓")

        # Underpriced cross-currency (100 ex -> 1 div = 200 ex = +100%) -> Raise
        est_1div = PriceEstimate(1.0, "divine", 200.0, 180.0, 200.0, 220.0, 5, 5, "High")
        d_raise = compute_reprice_delta(100.0, "exalted", est_1div, cfg)
        assert d_raise is not None
        self.assertEqual(d_raise["action"], "raise")
        self.assertTrue(d_raise["needs_reprice"])
        self.assertIn("+100%", str(d_raise["short_tag"]))


if __name__ == "__main__":
    unittest.main()
