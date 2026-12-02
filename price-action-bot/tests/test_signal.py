import unittest

from pabot.config import StrategyConfig
from pabot.signal import HTFAggregator, SignalEngine
from tests.helpers import T0, from_closes, zigzag

CFG = StrategyConfig(htf_minutes=60, ltf_minutes=15, swing_n_htf=1, swing_n_ltf=2,
                     atr_len=5, fvg_min_atr=0.3, reaction_bars=3)
STAIRS = zigzag([100, 112, 106, 118, 111, 124, 117, 130], 8)  # 57 bars, ends at 130
PULLBACK = [128.5, 127, 125.5, 124.2, 123.4]  # bar 61 touches the gap 122.08-123.30


def run(closes, cfg=CFG):
    e = SignalEngine(cfg)
    evs = []
    for c in from_closes(closes):
        evs.extend(e.on_bar(c))
    return e, evs


class AggregatorTests(unittest.TestCase):
    def test_htf_bar_closes_with_its_last_ltf_bar(self):
        agg = HTFAggregator(60, 15)
        cs = from_closes([1, 2, 3, 4, 5, 6])
        closed = [agg.update(c) for c in cs]
        self.assertEqual([len(x) for x in closed], [0, 0, 0, 1, 0, 0])
        h = closed[3][0]
        self.assertEqual((h.ts, h.open, h.close), (T0, 1, 4))
        self.assertAlmostEqual(h.high, 4.2)

    def test_gap_in_data_closes_partial_bucket(self):
        agg = HTFAggregator(60, 15)
        cs = from_closes([1, 2, 3, 4, 5, 6])
        self.assertEqual(agg.update(cs[0]), [])
        out = agg.update(cs[5])  # next bucket, bars 1-3 missing
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].close, 1)


class EngineTests(unittest.TestCase):
    def test_three_questions_produce_a_long(self):
        e, evs = run(STAIRS + PULLBACK + [125.5, 127.5])
        sig = [x for x in evs if x.kind == "signal"]
        self.assertEqual(len(sig), 1)
        s = sig[0]
        self.assertEqual((s.idx, s.side, s.fvg.idx), (62, "long", 52))
        self.assertLess(s.stop, s.fvg.bottom)
        self.assertAlmostEqual(s.key_price, 116.8)  # HTF last higher low = invalidation
        bos = [x.idx for x in evs if x.kind == "bos"]
        self.assertIn(53, bos)
        self.assertTrue(all(b < s.idx for b in bos if b <= s.idx))

    def test_touch_without_reaction_is_skipped(self):
        _, evs = run(STAIRS + PULLBACK + [123.0, 122.8, 122.7])
        self.assertFalse([x for x in evs if x.kind == "signal"])
        skips = [(x.idx, x.reason, x.fvg.idx) for x in evs if x.kind == "skip" and x.idx > 53]
        self.assertIn((63, "no_reaction", 52), skips)

    def test_close_through_the_gap_kills_it(self):
        _, evs = run(STAIRS + PULLBACK + [121.9])
        skips = [(x.reason, x.fvg.idx) for x in evs if x.kind == "skip" and x.idx == 62]
        self.assertIn(("fvg_broken", 52), skips)

    def test_closing_below_the_key_level_blocks_longs(self):
        crash = zigzag([123.4, 114], 3)[1:]
        e, evs = run(STAIRS + PULLBACK + crash + [118, 121, 124])
        ch = [x for x in evs if x.kind == "choch"]
        self.assertEqual(len(ch), 1)
        self.assertAlmostEqual(ch[0].key_price, 116.8)
        self.assertFalse([x for x in evs if x.kind == "signal"])
        self.assertEqual(e.armed, [])
        self.assertEqual(e.direction, "none")  # stays off after the bounce back above 116.8
        reasons = {x.reason for x in evs if x.kind == "skip" and x.idx > 61}
        self.assertTrue(reasons <= {"scenario_invalidated", "fvg_broken", "direction_lost", "htf_not_aligned"}, reasons)

    def test_counter_trend_bos_is_not_traded(self):
        _, evs = run(STAIRS + PULLBACK + [125.5, 127.5])
        self.assertFalse([x for x in evs if x.kind == "signal" and x.side == "short"])

    def test_no_lookahead(self):
        """Events up to bar k must not change when later bars are appended."""
        full = STAIRS + PULLBACK + [125.5, 127.5, 126, 129, 131]
        _, all_ev = run(full)
        for k in (40, 55, 62):
            _, part = run(full[: k + 1])
            key = lambda x: (x.kind, x.idx, x.reason, x.side)  # noqa: E731
            self.assertEqual([key(x) for x in part], [key(x) for x in all_ev if x.ts <= T0 + k * 900])


if __name__ == "__main__":
    unittest.main()


class EndToEndTests(unittest.TestCase):
    def test_backtest_review_and_cli_on_the_scenario(self):
        import io
        import os
        import tempfile
        from contextlib import redirect_stdout

        from pabot import __main__ as cli
        from pabot import backtest, data, review
        from pabot.config import Config, RiskConfig

        closes = STAIRS + PULLBACK + [125.5, 127.5, 130, 133, 137, 141, 146]
        cs = from_closes(closes)
        cfg = Config(strategy=CFG, risk=RiskConfig(blackout=[], min_risk_to_cost=0, fractional=True))
        res = backtest.run(cs, cfg)
        self.assertEqual(len(res.trades), 1)
        t = res.trades[0]
        self.assertEqual((t.entry_idx, t.exit_reason), (63, "target"))
        page = review.build(cs, res, "scenario")
        self.assertIn('class="card sig"', page)
        self.assertNotIn("%CARDS%", page)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.csv")
            data.save_csv(p, cs)
            cfg_path = os.path.join(d, "c.toml")
            with open(cfg_path, "w") as f:
                f.write(f'[general]\ndata_dir = "{d}"\nholdout_from = ""\n[strategy]\nhtf_minutes = 60\nltf_minutes = 15\n')
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(cli.main(["-c", cfg_path, "backtest", p, "--json"]), 0)
                self.assertEqual(cli.main(["-c", cfg_path, "review", p]), 0)
            self.assertIn("기대값", buf.getvalue())
            self.assertTrue(os.path.exists(os.path.join(d, "review-s.html")))

    def test_holdout_is_locked_by_default(self):
        import os
        import tempfile

        from pabot import __main__ as cli
        from pabot import data
        from pabot.config import Config

        cs = from_closes(STAIRS)  # dated 2026-01-01, inside the default holdout
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.csv")
            data.save_csv(p, cs)
            with self.assertRaises(SystemExit):
                cli._load_ltf(p, Config())
            self.assertEqual(len(cli._load_ltf(p, Config(), unlock=True)), len(cs))
