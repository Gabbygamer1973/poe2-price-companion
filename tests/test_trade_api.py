"""Unit tests for Trade API query building, stat resolution, and rate-limit parsing."""

import tempfile
import unittest
from pathlib import Path

from poe2_companion.config import AppConfig
from poe2_companion.parser import parse_item_text
from poe2_companion.trade_api import (
    PoE2TradeClient,
    RateLimiter,
    StatIndex,
    extract_poesessid,
)


class TestTradeAPI(unittest.TestCase):
    def test_stat_index_resolves_explicit_and_implicit_mods(self):
        payload = {
            "result": [
                {
                    "id": "explicit",
                    "label": "Explicit",
                    "entries": [
                        {"id": "explicit.stat_life", "text": "+# to maximum Life"},
                        {"id": "explicit.stat_ms", "text": "#% increased Movement Speed"},
                        {"id": "explicit.stat_fire", "text": "+#% to Fire Resistance"},
                    ],
                },
                {
                    "id": "implicit",
                    "label": "Implicit",
                    "entries": [
                        {"id": "implicit.stat_life", "text": "+# to maximum Life"},
                    ],
                },
            ]
        }
        idx = StatIndex()
        idx.load_from_api_payload(payload)

        raw = """Item Class: Boots
Rarity: Rare
Brimstone Stride
Sekhema Sandals
--------
Item Level: 79
--------
+20 to maximum Life (implicit)
--------
+70 to maximum Life
30% increased Movement Speed
+35% to Fire Resistance"""
        item = parse_item_text(raw)
        assert item is not None

        self.assertEqual(idx.resolve(item.mods[0]), "implicit.stat_life")
        self.assertEqual(idx.resolve(item.mods[1]), "explicit.stat_life")
        self.assertEqual(idx.resolve(item.mods[2]), "explicit.stat_ms")
        self.assertEqual(idx.resolve(item.mods[3]), "explicit.stat_fire")

        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(mod_min_ratio=0.80, max_mods_in_query=3)
            client = PoE2TradeClient(cfg, cache_dir=Path(tmp))
            client.stats = idx
            query, used = client.build_search_query(item)

        self.assertEqual(query["query"]["filters"]["type_filters"]["filters"]["category"]["option"], "armour.boots")
        stat_filters = query["query"]["stats"][0]["filters"]
        self.assertEqual(len(stat_filters), 3)
        self.assertEqual(len(used), 3)
        # Movement speed (30 * 0.8 = 24) should be prioritized
        ms_filter = next(f for f in stat_filters if f["id"] == "explicit.stat_ms")
        self.assertEqual(ms_filter["value"]["min"], 24)

    def test_stat_index_prefers_local_stat_on_armour(self):
        payload = {
            "result": [
                {
                    "id": "explicit",
                    "label": "Explicit",
                    "entries": [
                        {"id": "explicit.stat_4052037485", "text": "# to maximum Energy Shield (Local)"},
                        {"id": "explicit.stat_3489782002", "text": "# to maximum Energy Shield"},
                    ],
                }
            ]
        }
        idx = StatIndex()
        idx.load_from_api_payload(payload)
        boots = parse_item_text(
            "Item Class: Boots\nRarity: Rare\nTest Boots\nSekhema Sandals\n--------\nItem Level: 80\n--------\n+42 to maximum Energy Shield"
        )
        ring = parse_item_text(
            "Item Class: Rings\nRarity: Rare\nTest Ring\nSapphire Ring\n--------\nItem Level: 80\n--------\n+42 to maximum Energy Shield"
        )
        assert boots is not None and ring is not None
        self.assertEqual(idx.resolve(boots.mods[0], item_category=boots.trade_category), "explicit.stat_4052037485")
        self.assertEqual(idx.resolve(ring.mods[0], item_category=ring.trade_category), "explicit.stat_3489782002")

    def test_rate_limiter_parses_ggg_headers(self):
        rl = RateLimiter()
        headers = {
            "X-Rate-Limit-Ip": "5:10:60,15:60:300",
            "X-Rate-Limit-Ip-State": "2:10:0,5:60:0",
        }
        rl.update_from_headers(headers)
        self.assertIn("2/5", rl.last_status)

    def test_rate_limiter_prevents_1800s_penalty_and_fails_fast_on_long_cooldown(self):
        import time as _time
        from unittest import mock

        from poe2_companion.trade_api import TradeAPIError

        rl = RateLimiter()
        # Simulate 28 requests sent over the last 240s on a 30:300:1800 heavy-penalty window
        t0 = 10_000.0
        with mock.patch("time.monotonic", return_value=t0):
            for i in range(28):
                rl._history_by_bucket.setdefault("search", __import__("collections").deque()).append(
                    t0 - 240.0 + (i * 8.0)
                )
            # At 28/30 (safe_cap = 28), oldest slot at (t0 - 240) expires in 60s + 1.5s = 61.5s
            # instead of blindly firing after 12s and triggering a 1800s ban!
            rl.update_from_headers(
                {
                    "X-Rate-Limit-Ip": "5:10:60,15:60:120,30:300:1800",
                    "X-Rate-Limit-Ip-State": "1:10:0,4:60:0,28:300:0",
                },
                bucket="search",
            )
            scheduled_wait = rl._next_allowed_by_bucket["search"] - t0
            self.assertGreaterEqual(scheduled_wait, 60.0)
            self.assertLessEqual(scheduled_wait, 65.0)

            # Progressive pacing at 75% full (23/30) keeps steady sustainable spacing (~11.5s)
            rl2 = RateLimiter()
            rl2.update_from_headers(
                {
                    "X-Rate-Limit-Ip": "5:10:60,30:300:1800",
                    "X-Rate-Limit-Ip-State": "1:10:0,23:300:0",
                },
                bucket="search",
            )
            pace_wait = rl2._next_allowed_by_bucket["search"] - t0
            self.assertGreaterEqual(pace_wait, 10.0)
            self.assertLessEqual(pace_wait, 13.0)

            # If an external 429 imposes a 1800s penalty, wait_if_needed fails fast with clear countdown
            rl3 = RateLimiter()
            rl3.update_from_headers({"Retry-After": "1800"}, bucket="search")
            with self.assertRaises(TradeAPIError) as ctx:
                rl3.wait_if_needed(bucket="search")
            self.assertEqual(ctx.exception.status_code, 429)
            self.assertIn("30m", str(ctx.exception))

    def test_extract_poesessid_handles_bare_devtools_row_and_cookie_header(self):
        expected = "0123456789abcdef0123456789abcdef"
        # Bare 32-char hex
        self.assertEqual(extract_poesessid(f"  {expected.upper()}  "), expected)
        # Chrome/Edge DevTools copied table row
        row = f"POESESSID\t{expected}\t.pathofexile.com\t/\t2027-01-01\t41\t✓\t✓"
        self.assertEqual(extract_poesessid(row), expected)
        # Cookie header / cURL snippet
        hdr = f"Cookie: cf_clearance=xyz; POESESSID={expected}; other=1"
        self.assertEqual(extract_poesessid(hdr), expected)
        # Rejects non-POESESSID text
        self.assertIsNone(extract_poesessid("Item Class: Boots\nRarity: Rare"))
        self.assertIsNone(extract_poesessid("too_short_12345"))

    def test_http_503_retries_once_and_surfaces_friendly_outage_error(self):
        import io
        import tempfile
        import urllib.error
        from pathlib import Path
        from unittest import mock

        from poe2_companion.config import AppConfig
        from poe2_companion.trade_api import PoE2TradeClient, TradeAPIError

        with tempfile.TemporaryDirectory() as tmp:
            client = PoE2TradeClient(AppConfig(), cache_dir=Path(tmp))
            calls = {"n": 0}

            def fake_urlopen(_req, timeout=15.0):
                calls["n"] += 1
                raise urllib.error.HTTPError(
                    "https://www.pathofexile.com/api/trade2/search/poe2/Standard",
                    503,
                    "Service Unavailable",
                    hdrs={},
                    fp=io.BytesIO(b'{"error":{"code":7,"message":"Temporarily Unavailable"}}'),
                )

            with (
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
                mock.patch("time.sleep"),
            ):
                with self.assertRaises(TradeAPIError) as ctx:
                    client._request_json("GET", "/api/trade2/data/leagues")

            self.assertEqual(calls["n"], 2)
            self.assertEqual(ctx.exception.status_code, 503)
            self.assertIn("temporarily unavailable", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
