"""
Automated unit tests for blood_orderbook_algo_lab_v2.

Verifies:
  1. Exact minute boundaries for NYC (09:29/09:30/11:00), London (07:59/08:00/10:00), Tokyo (08:59/09:00/11:00).
  2. Winter EST vs. summer EDT and GMT vs. BST DST handling.
  3. US stocks blocked outside NYC open; forex & crypto allowed in all 3 opens.
  4. TRADING_ENV=live strictly rejected (API + subprocess).
  5. Non-1:1 TP/SL orders strictly rejected; exact 1:1 accepted.
  6. Stale feed, wide spread, thin depth, cooldown, and daily kill-switch trigger properly.
  7. Zero hardcoded API keys, tokens, PEMs, or personal IPs.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

from algo_engine import build_strict_1to1_order
from assets_config import ASSET_MAP
from risk_guardrails import PaperLockError, RiskConfig, RiskGuardrails, check_one_to_one_tp_sl, enforce_paper_mode
from scenario_runner import run_multi_asset_comparison
from session_filter import (
    ASSET_NOT_ELIGIBLE_FOR_SESSION,
    OUTSIDE_SESSION_WINDOW,
    check_session_access,
    describe_session_status,
)


class TestSessionBoundariesAndDST(unittest.TestCase):
    def test_nyc_exact_boundaries_winter_est_and_summer_edt(self) -> None:
        # Winter EST (UTC-5): 09:30 EST = 14:30 UTC, 11:00 EST = 16:00 UTC
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 14, 29, tzinfo=timezone.utc), "stocks")[0], False)
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 14, 29, tzinfo=timezone.utc), "stocks")[1], OUTSIDE_SESSION_WINDOW)
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 14, 30, tzinfo=timezone.utc), "stocks"), (True, "ok", "NYC_OPEN"))
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 16, 0, tzinfo=timezone.utc), "stocks")[0], False)

        # Summer EDT (UTC-4): 09:30 EDT = 13:30 UTC, 11:00 EDT = 15:00 UTC
        self.assertEqual(check_session_access(datetime(2027, 7, 7, 13, 29, tzinfo=timezone.utc), "stocks")[0], False)
        self.assertEqual(check_session_access(datetime(2027, 7, 7, 13, 30, tzinfo=timezone.utc), "stocks"), (True, "ok", "NYC_OPEN"))
        self.assertEqual(check_session_access(datetime(2027, 7, 7, 15, 0, tzinfo=timezone.utc), "stocks")[0], False)

    def test_london_exact_boundaries_gmt_and_bst(self) -> None:
        # Winter GMT (UTC+0): 08:00 GMT = 08:00 UTC, 10:00 GMT = 10:00 UTC
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 7, 59, tzinfo=timezone.utc), "forex")[0], False)
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 8, 0, tzinfo=timezone.utc), "forex"), (True, "ok", "LONDON_OPEN"))
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 10, 0, tzinfo=timezone.utc), "forex")[0], False)

        # Summer BST (UTC+1): 08:00 BST = 07:00 UTC, 10:00 BST = 09:00 UTC
        self.assertEqual(check_session_access(datetime(2027, 7, 7, 6, 59, tzinfo=timezone.utc), "crypto")[0], False)
        self.assertEqual(check_session_access(datetime(2027, 7, 7, 7, 0, tzinfo=timezone.utc), "crypto"), (True, "ok", "LONDON_OPEN"))
        self.assertEqual(check_session_access(datetime(2027, 7, 7, 9, 0, tzinfo=timezone.utc), "crypto")[0], False)

    def test_tokyo_exact_boundaries_and_us_stock_blocking(self) -> None:
        # Tokyo JST (UTC+9 year-round): 09:00 JST = 00:00 UTC, 11:00 JST = 02:00 UTC
        self.assertEqual(check_session_access(datetime(2027, 1, 5, 23, 59, tzinfo=timezone.utc), "forex")[0], False)
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 0, 0, tzinfo=timezone.utc), "forex"), (True, "ok", "TOKYO_OPEN"))
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 0, 0, tzinfo=timezone.utc), "crypto"), (True, "ok", "TOKYO_OPEN"))
        self.assertEqual(check_session_access(datetime(2027, 1, 6, 2, 0, tzinfo=timezone.utc), "forex")[0], False)

        # US stocks MUST be blocked during Tokyo and London opens
        ok_tokyo, reason_tokyo, _ = check_session_access(datetime(2027, 1, 6, 0, 30, tzinfo=timezone.utc), "stocks")
        self.assertFalse(ok_tokyo)
        self.assertEqual(reason_tokyo, ASSET_NOT_ELIGIBLE_FOR_SESSION)

        ok_lon, reason_lon, _ = check_session_access(datetime(2027, 1, 6, 8, 30, tzinfo=timezone.utc), "stocks")
        self.assertFalse(ok_lon)
        self.assertEqual(reason_lon, ASSET_NOT_ELIGIBLE_FOR_SESSION)

    def test_status_string_reports_eastern_time(self) -> None:
        txt = describe_session_status(datetime(2027, 1, 6, 15, 0, tzinfo=timezone.utc))
        self.assertIn("ET", txt)
        self.assertIn("ACTIVE", txt)


class TestGuardrailsAndBacktest(unittest.TestCase):
    def test_live_env_rejected_api_and_subprocess(self) -> None:
        with self.assertRaises(PaperLockError):
            enforce_paper_mode(env_value="live", exit_on_fail=False)

        env = dict(os.environ)
        env["TRADING_ENV"] = "live"
        proc = subprocess.run(
            [sys.executable, "scenario_runner.py"],
            cwd=Path(__file__).parent,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("HARD PAPER LOCK", proc.stderr)

    def test_one_to_one_tp_sl_invariant(self) -> None:
        ok, r_mult, _ = check_one_to_one_tp_sl("LONG", 100.0, 101.0, 99.0, tick_tolerance=0.01)
        self.assertTrue(ok)
        self.assertAlmostEqual(r_mult, 1.0, places=6)

        bad, _, reason = check_one_to_one_tp_sl("LONG", 100.0, 102.0, 99.0, tick_tolerance=0.01)
        self.assertFalse(bad)
        self.assertIn("tp_sl_not_1_to_1", reason)

        entry, tp, sl = build_strict_1to1_order("SHORT", 1.0450, 40.0, tick_size=0.0001)
        self.assertAlmostEqual(abs(tp - entry), abs(entry - sl), places=6)

    def test_stale_spread_depth_cooldown_kill_switch(self) -> None:
        # Wed Jan 6 2027 15:00 UTC = 10:00 AM EST (inside NYC_OPEN)
        inside_ts = datetime(2027, 1, 6, 15, 0, tzinfo=timezone.utc).timestamp()
        g = RiskGuardrails(RiskConfig(max_consecutive_losses=3, cooldown_bars=2, max_daily_drawdown_usd=15.0))

        self.assertTrue(
            g.evaluate_entry(
                side="LONG", entry=100.0, tp=101.0, sl=99.0,
                spread_bps=2.0, l2_depth_usd=50000.0,
                data_timestamp=inside_ts - 15.0, now_timestamp=inside_ts,
                proposed_risk_usd=4.0, asset_class="crypto", env_value="paper",
            ).reason.startswith("stale_data")
        )
        self.assertTrue(
            g.evaluate_entry(
                side="LONG", entry=100.0, tp=101.0, sl=99.0,
                spread_bps=18.0, l2_depth_usd=50000.0,
                data_timestamp=inside_ts, now_timestamp=inside_ts,
                proposed_risk_usd=4.0, asset_class="crypto", env_value="paper",
            ).reason.startswith("wide_spread")
        )
        self.assertTrue(
            g.evaluate_entry(
                side="LONG", entry=100.0, tp=101.0, sl=99.0,
                spread_bps=2.0, l2_depth_usd=5000.0,
                data_timestamp=inside_ts, now_timestamp=inside_ts,
                proposed_risk_usd=4.0, asset_class="crypto", env_value="paper",
            ).reason.startswith("thin_l2_depth")
        )

        # Trip cooldown + kill-switch
        for _ in range(4):
            g.record_trade_open()
            g.record_trade_close(-4.0)
        self.assertTrue(g.kill_switch_active)
        self.assertEqual(g.kill_switch_trips, 1)

    def test_asset_friction_ordering_crypto_higher_than_stocks_forex(self) -> None:
        spy_be = ASSET_MAP["SPY"].net_breakeven_wr_pct(40.0)
        eur_be = ASSET_MAP["EURUSD"].net_breakeven_wr_pct(40.0)
        btc_be = ASSET_MAP["BTC-USD"].net_breakeven_wr_pct(40.0)
        self.assertLess(spy_be, btc_be)
        self.assertLess(eur_be, btc_be)

    def test_multi_asset_session_comparison_runs(self) -> None:
        rows = run_multi_asset_comparison(days=2, stop_bps=40.0, seed=42)
        self.assertEqual(len(rows), 6)  # 3 asset classes x (ON, OFF)
        for r in rows:
            if r.session_filter_on:
                self.assertGreater(r.session_blocks, 0)

    def test_no_hardcoded_secrets_or_personal_ips(self) -> None:
        root = Path(__file__).parent
        patterns = [
            r"BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY",
            r"AKIA[0-9A-Z]{16}",
            r"sk-[A-Za-z0-9]{20,}",
            r"ghp_[A-Za-z0-9]{20,}",
            r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
        ]
        regexes = [re.compile(p) for p in patterns]
        for path in root.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".zip"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for rx in regexes:
                for match in rx.finditer(text):
                    val = match.group(0)
                    if val in ("0.0.0.0", "127.0.0.1"):
                        continue
                    self.fail(f"Potential secret/IP '{val}' in {path.name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
