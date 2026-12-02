import unittest
from datetime import datetime, timezone

from pabot import ibkr
from pabot.models import Candle


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


class ScheduleTests(unittest.TestCase):
    def test_rolls_before_delivery_on_liquid_months_only(self):
        months = ["202602", "202603", "202604", "202606"]  # 202603 is not a liquid month
        legs = ibkr.schedule(months, utc(2026, 1, 1), utc(2026, 5, 1))
        self.assertEqual([(l.month, l.start, l.end) for l in legs], [
            ("202602", utc(2026, 1, 1), utc(2026, 1, 25)),
            ("202604", utc(2026, 1, 25), utc(2026, 3, 25)),
            ("202606", utc(2026, 3, 25), utc(2026, 5, 1)),
        ])

    def test_january_contract_rolls_in_december(self):
        self.assertEqual(ibkr.roll_time("202702"), utc(2027, 1, 25))
        self.assertEqual(ibkr.roll_time("202701"), utc(2026, 12, 25))

    def test_weekly_request_ends_cover_the_leg(self):
        leg = ibkr.Leg("202604", utc(2026, 1, 25), utc(2026, 3, 25))
        ends = ibkr.weekly_ends(leg)
        self.assertEqual(ends[-1], leg.end)
        self.assertLessEqual((ends[0] - leg.start).days, 7)


class BackAdjustTests(unittest.TestCase):
    def test_older_contracts_shift_to_meet_the_newest(self):
        a = [Candle(0, 100, 101, 99, 100), Candle(900, 100, 102, 99, 101)]
        b = [Candle(1800, 111, 112, 110, 111)]   # +10 contango at the roll
        c = [Candle(2700, 115, 116, 114, 115)]   # +3 at the next roll
        out = ibkr.back_adjust([a, b, c])
        self.assertEqual([x.close for x in out], [114, 115, 115, 115])
        self.assertEqual(out[-1].close, 115)  # newest contract keeps real prices
        self.assertEqual(out[1].close, out[2].open)  # no gap at the a->b roll
        self.assertEqual(out[2].close, out[3].open)  # no gap at the b->c roll
        self.assertEqual(out[1].high - out[1].low, 3)  # ranges (and so R) unchanged


if __name__ == "__main__":
    unittest.main()
