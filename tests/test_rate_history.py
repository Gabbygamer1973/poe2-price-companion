"""Unit tests for per-league currency rate history persistence and trend statistics."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from poe2_companion.rate_history import (
    compute_rate_stats,
    load_league_history,
    parse_poe_ninja_currency_history,
    record_rate_snapshot,
)


class TestRateHistory(unittest.TestCase):
    def test_record_deduplicates_unchanged_and_tracks_per_league(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = Path(tmp) / "rate_history.json"
            t0 = datetime(2026, 12, 19, 10, 0, 0)

            record_rate_snapshot(
                "League A", {"divine": 200.0, "chaos": 10.0, "annul": 30.0}, now=t0, path=hist_path
            )
            # Same rates 2 minutes later -> updates timestamp in place (no duplicate clutter)
            record_rate_snapshot(
                "League A",
                {"divine": 200.0, "chaos": 10.0, "annul": 30.0},
                now=t0 + timedelta(minutes=2),
                path=hist_path,
            )
            self.assertEqual(len(load_league_history("League A", path=hist_path)), 1)

            # Changed rate 3 minutes later -> appends new snapshot immediately
            record_rate_snapshot(
                "League A",
                {"divine": 220.0, "chaos": 11.0, "annul": 32.0},
                now=t0 + timedelta(minutes=3),
                path=hist_path,
            )
            self.assertEqual(len(load_league_history("League A", path=hist_path)), 2)

            # Separate league is isolated
            record_rate_snapshot(
                "Standard", {"divine": 400.0, "chaos": 20.0}, now=t0, path=hist_path
            )
            self.assertEqual(len(load_league_history("Standard", path=hist_path)), 1)
            self.assertEqual(len(load_league_history("League A", path=hist_path)), 2)

    def test_compute_rate_stats_pairs_and_timeframes(self) -> None:
        now = datetime(2026, 12, 19, 18, 0, 0)
        rows = [
            {
                "ts": (now - timedelta(days=10)).isoformat(timespec="seconds"),
                "divine": 100.0,
                "chaos": 5.0,
                "annul": 20.0,
            },
            {
                "ts": (now - timedelta(hours=12)).isoformat(timespec="seconds"),
                "divine": 200.0,
                "chaos": 10.0,
                "annul": 30.0,
            },
            {
                "ts": (now - timedelta(hours=1)).isoformat(timespec="seconds"),
                "divine": 250.0,
                "chaos": 10.0,
                "annul": 35.0,
            },
        ]

        # 24h window includes only last 2 points (200 -> 250 = +25%)
        st_24h = compute_rate_stats(rows, "divine_ex", "24h", now=now)
        self.assertEqual(len(st_24h.points), 2)
        self.assertEqual(st_24h.current, 250.0)
        self.assertEqual(st_24h.min_val, 200.0)
        self.assertEqual(st_24h.max_val, 250.0)
        self.assertAlmostEqual(st_24h.avg_val or 0.0, 225.0)
        self.assertAlmostEqual(st_24h.delta, 50.0)
        self.assertAlmostEqual(st_24h.delta_pct, 25.0)

        # Divine -> Chaos derived pair (200/10=20 -> 250/10=25)
        st_dc = compute_rate_stats(rows, "divine_chaos", "24h", now=now)
        self.assertEqual(st_dc.min_val, 20.0)
        self.assertEqual(st_dc.current, 25.0)
        self.assertAlmostEqual(st_dc.delta_pct, 25.0)

        # All window includes all 3 points (100 -> 250 = +150%)
        st_all = compute_rate_stats(rows, "divine_ex", "All", now=now)
        self.assertEqual(len(st_all.points), 3)
        self.assertEqual(st_all.min_val, 100.0)
        self.assertAlmostEqual(st_all.delta_pct, 150.0)

        # Empty history falls back to live rates
        st_fb = compute_rate_stats(
            [], "divine_chaos", "24h", now=now, fallback_rates={"divine": 240.0, "chaos": 12.0}
        )
        self.assertEqual(len(st_fb.points), 1)
        self.assertEqual(st_fb.current, 20.0)

    def test_parse_poe_ninja_currency_history_reconstructs_sparkline_days(self) -> None:
        now = datetime(2026, 12, 19, 18, 0, 0)
        payload = {
            "core": {"primary": "exalted", "rates": {"divine": 0.005, "chaos": 0.1}},
            "lines": [
                {
                    "id": "divine",
                    "primaryValue": 220.0,
                    "sparkline": {"totalChange": 10.0, "data": [None, 0.0, 5.0, 10.0]},
                },
                {
                    "id": "chaos",
                    "primaryValue": 10.0,
                    "sparkline": {"totalChange": 0.0, "data": [None, 0.0, 0.0, 0.0]},
                },
            ],
        }
        snaps = parse_poe_ninja_currency_history(payload, now=now)
        self.assertEqual(len(snaps), 3)
        # 220 / 1.10 = 200 baseline -> day -2: 200, day -1: 210, day 0: 220
        self.assertAlmostEqual(snaps[0]["divine"], 200.0, places=1)
        self.assertAlmostEqual(snaps[1]["divine"], 210.0, places=1)
        self.assertAlmostEqual(snaps[2]["divine"], 220.0, places=1)
        self.assertAlmostEqual(snaps[2]["chaos"], 10.0, places=1)


if __name__ == "__main__":
    unittest.main()
