"""Fill-engine checks on hand-made bars: python -m unittest discover -s tests -t ."""
import unittest

import pandas as pd

import backtest as b


def make_sim(bars, **over):
    df = pd.DataFrame(bars, columns=["open", "high", "low", "close"])
    df["volume"] = 1.0
    df["open_time"] = range(0, 300000 * len(df), 300000)
    x = pd.DataFrame({"atr": [5e-6] * len(df)})
    return b.Sim(df, x, None, dict(b.BASE, **over), set())


T = b.TICK


class FillTests(unittest.TestCase):
    def plan(self, sl):
        return dict(setup="L1", dir=1, sl_struct=sl, risk=0.005, sig_bar=0)

    def test_stop_loss_costs_about_one_r(self):
        e = 1000 * T
        sim = make_sim([[e, e + 2 * T, e - 30 * T, e - 25 * T]])
        pos = sim._open(self.plan(e - 20 * T), 0, 1000.0)
        self.assertTrue(sim.manage_bar(pos, 0))
        self.assertEqual(pos["exits"], ["SL"])
        # stop slip and fees are inside the sizing, so a full stop is ~ -1R
        self.assertAlmostEqual(pos["pnl"] / pos["risk_usd"], -1.0, delta=0.02)

    def test_stop_floor_widens_tight_structure(self):
        e = 1000 * T
        sim = make_sim([[e, e, e, e]], stop_ticks=12)
        pos = sim._open(self.plan(e - 3 * T), 0, 1000.0)
        self.assertAlmostEqual(pos["sl"], e - 12 * T)

    def test_pessimistic_vs_optimistic_same_bar(self):
        e = 1000 * T
        bar = [e, e + 40 * T, e - 1 * T, e]  # reaches TP1 and back below BE
        pes = make_sim([bar]); pp = pes._open(self.plan(e - 20 * T), 0, 1000.0)
        self.assertTrue(pes.manage_bar(pp, 0))
        self.assertEqual(pp["exits"], ["TP1", "BE/LOCK"])
        opt = make_sim([bar], intrabar="optimistic"); po = opt._open(self.plan(e - 20 * T), 0, 1000.0)
        self.assertFalse(opt.manage_bar(po, 0))
        self.assertTrue(po["tp1"] and po["tp2"])
        self.assertAlmostEqual(po["sl"], po["tp1_px"])

    def test_gap_through_stop_fills_at_open(self):
        e = 1000 * T
        sim = make_sim([[e, e, e, e], [e - 50 * T, e - 40 * T, e - 60 * T, e - 45 * T]])
        pos = sim._open(self.plan(e - 20 * T), 0, 1000.0)
        self.assertFalse(sim.manage_bar(pos, 0))
        self.assertTrue(sim.manage_bar(pos, 1))
        self.assertLess(pos["pnl"] / pos["risk_usd"], -2.0)


if __name__ == "__main__":
    unittest.main()
