import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

from pabot.config import CostConfig, RiskConfig
from pabot.execution import (LIVE_CONFIRM_ENV, LIVE_CONFIRM_VALUE, Bracket, LiveNotAllowed,
                             OrderRejected, assert_live_allowed, move_stop)
from pabot.risk import DAY, RiskManager


def ts(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


def rm(**kw):
    return RiskManager(RiskConfig(**kw), CostConfig(), news=[])


class RiskTests(unittest.TestCase):
    def test_size_from_half_percent(self):
        r = rm()  # $10k, 0.5% = $50; MGC 4.5 stop = $45 + cost $5 -> 1 contract
        sz, why = r.size(4063.5, 4059.0)
        self.assertIsNone(why)
        self.assertEqual(sz.qty, 1)
        self.assertAlmostEqual(sz.risk_usd, 45.0)

    def test_tight_stop_rejected_when_costs_dominate(self):
        sz, why = rm().size(4063.5, 4063.0)  # $5 risk vs $5 round trip
        self.assertEqual((sz, why), (None, "risk_too_small_vs_cost"))

    def test_too_wide_for_account(self):
        sz, why = rm(min_risk_to_cost=0).size(4100, 4000)
        self.assertEqual(why, "size_below_one")

    def test_weekend_blackout(self):
        r = rm()
        self.assertEqual(r.blocked(ts("2026-12-05T10:00")), "session_blackout")  # Saturday
        self.assertEqual(r.blocked(ts("2026-12-04T21:00")), "session_blackout")  # Friday late
        self.assertIsNone(r.blocked(ts("2026-12-03T10:00")))

    def test_news_window(self):
        r = RiskManager(RiskConfig(blackout=[]), CostConfig(), news=[ts("2026-12-10T13:30")])
        self.assertEqual(r.blocked(ts("2026-12-10T13:10")), "news_blackout")
        self.assertIsNone(r.blocked(ts("2026-12-10T14:10")))

    def test_daily_loss_limit(self):
        r = rm(blackout=[])
        t = ts("2026-12-02T10:00")
        r.on_close(t, -50, -1.0)
        self.assertIsNone(r.blocked(t + 60))
        r.on_close(t + 60, -50, -1.0)
        self.assertEqual(r.blocked(t + 120), "daily_loss_limit")
        self.assertIsNone(r.blocked(t + DAY))

    def test_loss_streak_halt(self):
        r = rm(blackout=[], max_loss_streak=3, daily_loss_limit_r=99)
        t = ts("2026-12-02T10:00")
        self.assertIsNone(r.on_close(t, -1, -1))
        self.assertIsNone(r.on_close(t, 5, 3))  # a win resets the streak
        for _ in range(2):
            self.assertIsNone(r.on_close(t, -1, -1))
        self.assertEqual(r.on_close(t, -1, -1), "streak_halt")
        self.assertEqual(r.blocked(t + 10), "streak_halt")
        self.assertIsNone(r.blocked(t + DAY))


class ExecutionTests(unittest.TestCase):
    def test_bracket_must_be_coherent(self):
        Bracket("long", 1, 100, 98, 106)
        with self.assertRaises(OrderRejected):
            Bracket("long", 1, 100, 101, 106)
        with self.assertRaises(OrderRejected):
            Bracket("short", 1, 100, 98, 94)
        with self.assertRaises(OrderRejected):
            Bracket("long", 0, 100, 98, 106)

    def test_stop_can_tighten_never_widen(self):
        b = Bracket("long", 1, 100, 98, 106)
        self.assertEqual(move_stop(b, 99).stop, 99)
        with self.assertRaises(OrderRejected):
            move_stop(b, 97)
        s = Bracket("short", 1, 100, 102, 94)
        with self.assertRaises(OrderRejected):
            move_stop(s, 103)

    def test_live_gates(self):
        with tempfile.TemporaryDirectory() as d:
            rep = os.path.join(d, "paper.json")
            env = {LIVE_CONFIRM_ENV: LIVE_CONFIRM_VALUE}
            with self.assertRaises(LiveNotAllowed):
                assert_live_allowed("live", rep, env, d)  # no report
            with open(rep, "w") as f:
                json.dump({"passed": False}, f)
            with self.assertRaises(LiveNotAllowed):
                assert_live_allowed("live", rep, env, d)
            with open(rep, "w") as f:
                json.dump({"passed": True}, f)
            with self.assertRaises(LiveNotAllowed):
                assert_live_allowed("paper", rep, env, d)
            with self.assertRaises(LiveNotAllowed):
                assert_live_allowed("live", rep, {}, d)
            assert_live_allowed("live", rep, env, d)  # all gates pass
            open(os.path.join(d, "STOP"), "w").close()
            with self.assertRaises(LiveNotAllowed):
                assert_live_allowed("live", rep, env, d)


if __name__ == "__main__":
    unittest.main()
