"""Tests for the ORB strategy, its backtest and the Zerodha cost model.

Run from the repo root: python -m unittest discover -s tests
"""

import unittest
from datetime import date

import pandas as pd

from backtesting.costs import intraday_charges
from backtesting.orb_backtest import simulate
from config.market import load_config
from data_handlers.candles import add_features
from strategies.orb_strategy import find_trade

CONFIG = load_config()


def make_day(bars, day=date(2026, 6, 1)):
    """Build one session of 1-minute bars starting 9:15 IST from (o, h, l, c, v) tuples."""
    start = pd.Timestamp(day).tz_localize("Asia/Kolkata") + pd.Timedelta(hours=9, minutes=15)
    rows = []
    for i, (o, h, l, c, v) in enumerate(bars):
        rows.append({"ts": start + pd.Timedelta(minutes=i), "open": o, "high": h, "low": l,
                     "close": c, "volume": v, "minute": i, "date": day})
    return add_features(pd.DataFrame(rows), CONFIG["strategy"]["rel_volume_lookback_days"])


def opening_range():
    # 15 bars between 1000 and 1006: range 0.6%, midpoint 1003.
    bars = []
    for i in range(15):
        lo, hi = (1000.0, 1004.0) if i % 2 == 0 else (1002.0, 1006.0)
        bars.append((lo + 1, hi, lo, hi - 1, 1000))
    return bars


def params(**overrides):
    p = dict(CONFIG["strategy"], rel_volume_min=0)
    p.update(overrides)
    return p


def flat(price, n):
    return [(price, price + 0.5, price - 0.5, price, 1000)] * n


class StrategyTests(unittest.TestCase):
    def test_long_breakout_hits_target(self):
        bars = opening_range() + [
            (1005.0, 1007.5, 1004.8, 1007.0, 5000),   # 9:30 signal: close above 1006
            (1007.0, 1008.0, 1006.5, 1007.5, 3000),   # fill at open 1007.0, target 1015.0
            (1008.0, 1015.10, 1007.5, 1014.0, 3000),  # trades through target
        ] + flat(1014, 10)
        trade = find_trade(make_day(bars), params(), CONFIG["execution"], 0.05)
        self.assertIsNotNone(trade)
        self.assertEqual(trade.side, 1)
        self.assertAlmostEqual(trade.entry, 1007.0)
        self.assertAlmostEqual(trade.stop, 1003.0)
        self.assertAlmostEqual(trade.target, 1015.0)
        self.assertEqual(trade.reason, "target")
        self.assertAlmostEqual(trade.exit, 1015.0)

    def test_bar_touching_stop_and_target_counts_as_stop(self):
        bars = opening_range() + [
            (1005.0, 1007.5, 1004.8, 1007.0, 5000),
            (1007.0, 1008.0, 1006.5, 1007.5, 3000),
            (1008.0, 1016.0, 1002.0, 1010.0, 3000),
        ] + flat(1010, 10)
        trade = find_trade(make_day(bars), params(), CONFIG["execution"], 0.05)
        self.assertEqual(trade.reason, "stop")
        self.assertAlmostEqual(trade.exit, 1002.95)  # stop minus one tick of slippage

    def test_time_exit_after_20_minutes(self):
        bars = opening_range() + [
            (1005.0, 1007.5, 1004.8, 1007.0, 5000),
            (1007.0, 1008.0, 1006.5, 1007.5, 3000),
        ] + flat(1008, 30)
        trade = find_trade(make_day(bars), params(), CONFIG["execution"], 0.05)
        self.assertEqual(trade.reason, "time")
        self.assertEqual(trade.exit_ts - trade.entry_ts, pd.Timedelta(minutes=19))
        self.assertAlmostEqual(trade.exit, 1007.95)

    def test_short_breakdown(self):
        bars = opening_range() + [
            (1001.0, 1001.5, 998.5, 999.0, 5000),    # close below 1000
            (999.0, 999.5, 998.0, 998.5, 3000),      # limit 998.95, open 999.0 >= limit, fill 999.0
            (998.0, 998.5, 990.0, 991.0, 3000),      # target 999 - 2 * 4 = 991.0, low 990 trades through
        ] + flat(991, 10)
        trade = find_trade(make_day(bars), params(), CONFIG["execution"], 0.05)
        self.assertEqual(trade.side, -1)
        self.assertAlmostEqual(trade.entry, 999.0)
        self.assertEqual(trade.reason, "target")
        self.assertAlmostEqual(trade.exit, 991.0)

    def test_unfilled_limit_is_skipped(self):
        bars = opening_range() + [
            (1005.0, 1007.5, 1004.8, 1007.0, 5000),
            (1008.0, 1009.0, 1007.5, 1008.5, 3000),  # opens above the 1007.05 limit, never trades there
        ] + flat(1008.5, 5)
        trade = find_trade(make_day(bars), params(), CONFIG["execution"], 0.05)
        # The 9:31 close of 1008.5 is a fresh signal and fills at the next bar's open.
        self.assertIsNotNone(trade)
        self.assertEqual(trade.signal_ts.strftime("%H:%M"), "09:31")
        self.assertAlmostEqual(trade.entry, 1008.5)

    def test_wide_range_day_is_skipped(self):
        bars = [(1000, 1020, 995, 1010, 1000)] * 15 + flat(1025, 20)
        self.assertIsNone(find_trade(make_day(bars), params(), CONFIG["execution"], 0.05))

    def test_no_signal_after_last_entry_time(self):
        bars = opening_range() + flat(1004, 110) + [(1005.0, 1007.5, 1004.8, 1007.0, 5000)] + flat(1007, 10)
        self.assertIsNone(find_trade(make_day(bars), params(), CONFIG["execution"], 0.05))


class CostTests(unittest.TestCase):
    def test_fifty_thousand_round_trip(self):
        c = intraday_charges(50_000, 50_000, CONFIG["costs"])
        self.assertAlmostEqual(c.brokerage, 30.0)
        self.assertAlmostEqual(c.stt, 12.5)
        self.assertAlmostEqual(c.stamp, 1.5)
        self.assertAlmostEqual(c.total, 53.14, places=2)

    def test_brokerage_is_capped_at_20_per_order(self):
        c = intraday_charges(100_000, 100_000, CONFIG["costs"])
        self.assertAlmostEqual(c.brokerage, 40.0)
        self.assertAlmostEqual(c.total, 82.68, places=2)


class SimulationTests(unittest.TestCase):
    def test_position_sizing_and_pnl(self):
        bars = opening_range() + [
            (1005.0, 1007.5, 1004.8, 1007.0, 5000),
            (1007.0, 1008.0, 1006.5, 1007.5, 3000),
            (1008.0, 1015.10, 1007.5, 1014.0, 3000),
        ] + flat(1014, 10)
        trade = find_trade(make_day(bars), params(), CONFIG["execution"], 0.05)
        trades = simulate(CONFIG, [{"date": date(2026, 6, 1), "symbol": "TEST", "trade": trade}])
        row = trades.iloc[0]
        self.assertEqual(row["qty"], 25)  # ₹100 risk / ₹4 stop distance
        self.assertAlmostEqual(row["gross_pnl"], 200.0)
        self.assertAlmostEqual(row["net_pnl"], 200.0 - row["charges"])


if __name__ == "__main__":
    unittest.main()
