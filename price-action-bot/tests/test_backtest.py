import unittest

from pabot import backtest, report
from pabot.config import Config, CostConfig, RiskConfig
from pabot.models import FVG
from pabot.risk import RiskManager
from pabot.signal import Event
from tests.helpers import bars


class FakeEngine:
    """Emits a long signal at the close of the given bars."""

    def __init__(self, at: dict[int, float], side: str = "long"):
        self.at, self.side, self.i = at, side, -1

    def on_bar(self, c):
        self.i += 1
        if self.i in self.at:
            g = FVG(self.side, self.i - 1, self.i, 98.0, 99.0)
            return [Event("signal", self.i, c.ts, side=self.side, fvg=g, stop=self.at[self.i], key_price=95.0)]
        return []


def cfg(**risk):
    r = RiskConfig(blackout=[], min_risk_to_cost=0.0, risk_pct=0.01, **risk)
    c = Config(costs=CostConfig(multiplier=10, spread=0.2, slippage=0.1, commission_per_side=1.0), risk=r)
    c.strategy.rr = 3.0
    return c


def go(rows, at, side="long", **risk):
    c = cfg(**risk)
    return backtest.run(bars(rows), c, engine=FakeEngine(at, side), risk=RiskManager(c.risk, c.costs, news=[]))


FLAT = (100, 100.5, 99.5, 100)


class FillTests(unittest.TestCase):
    def test_enters_next_open_with_costs_and_hits_target(self):
        # signal at bar 0, stop 98 -> entry at bar 1 open 100 + 0.1 + 0.1 = 100.2, risk 2.2, target 106.8
        res = go([FLAT, FLAT, (100, 107, 99.5, 106.5)], {0: 98.0})
        t = res.trades[0]
        self.assertAlmostEqual(t.entry, 100.2)
        self.assertAlmostEqual(t.target, 106.8)
        self.assertEqual(t.exit_reason, "target")
        self.assertAlmostEqual(t.exit, 106.7)  # pays half spread
        # qty = floor(100 / (22 + (0.2+0.2)*10 + 2)) = 3
        self.assertEqual(t.qty, 3)
        self.assertAlmostEqual(t.pnl_usd, (106.7 - 100.2) * 3 * 10 - 6)
        self.assertGreater(t.r, 2.5)

    def test_stop_and_target_in_one_bar_counts_as_loss(self):
        res = go([FLAT, FLAT, (100, 107, 97, 101)], {0: 98.0})
        t = res.trades[0]
        self.assertEqual(t.exit_reason, "stop")
        self.assertAlmostEqual(t.exit, 98.0 - 0.1 - 0.1)
        self.assertLess(t.r, -1.0)

    def test_gap_through_stop_fills_at_open(self):
        res = go([FLAT, FLAT, (100, 100.5, 99.8, 100), (95, 96, 94.5, 95.5)], {0: 98.0})
        t = res.trades[0]
        self.assertEqual(t.exit_reason, "stop_gap")
        self.assertAlmostEqual(t.exit, 95 - 0.2)

    def test_open_below_stop_on_entry_bar_is_refused(self):
        res = go([FLAT, (97, 97.5, 96, 97)], {0: 98.0})
        self.assertEqual(res.trades, [])
        self.assertEqual(res.skips.get("stop_beyond_entry"), 1)

    def test_second_signal_while_in_a_trade_is_skipped(self):
        res = go([FLAT, FLAT, FLAT, FLAT], {0: 98.0, 2: 98.0})
        self.assertEqual(res.skips.get("position_open"), 1)

    def test_short_mirror(self):
        res = go([FLAT, FLAT, (100, 100.5, 93, 94)], {0: 102.0}, side="short")
        t = res.trades[0]
        self.assertAlmostEqual(t.entry, 99.8)
        self.assertAlmostEqual(t.target, 99.8 - 3 * 2.2)
        self.assertEqual(t.exit_reason, "target")

    def test_open_position_at_end_is_flagged_not_counted(self):
        res = go([FLAT, FLAT, FLAT], {0: 98.0})
        self.assertEqual(res.trades[0].exit_reason, "open_at_end")
        self.assertEqual(report.summarize(res)["trades"], 0)


class ReportTests(unittest.TestCase):
    def test_streak_and_drawdown(self):
        rs = [1, -1, -1, -1, 3, -1, -1]
        self.assertEqual(report.max_streak(rs), 3)
        self.assertEqual(report.max_drawdown_r(rs), -3)

    def test_breakeven_math_for_1_to_3(self):
        # the video's "2 of 10 is break-even" is wrong: 2*3 - 8*1 = -2
        self.assertEqual(2 * 3 - 8 * 1, -2)
        res = backtest.Result()
        for r in [3.0] * 3 + [-1.0] * 7:
            res.trades.append(backtest.Trade("long", 0, 0, 0, 0, 0, 0, 1, 1, None, 0, 0, exit_reason="x", r=r))
        s = report.summarize(res, mc=False)
        self.assertAlmostEqual(s["breakeven_win_rate"], 0.25)
        self.assertAlmostEqual(s["expectancy_r"], 0.2)


if __name__ == "__main__":
    unittest.main()
