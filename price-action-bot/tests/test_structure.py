import unittest

from pabot.models import Swing
from pabot.structure import StructureTracker, classify
from tests.helpers import bars, from_closes, zigzag


def run(candles, n=2):
    t = StructureTracker(n)
    return t, [t.update(c) for c in candles]


class SwingTests(unittest.TestCase):
    def test_swing_low_is_only_known_n_bars_later(self):
        closes = [10, 9, 8, 7, 8, 9, 10]
        _, states = run(from_closes(closes, wick=0.1), n=2)
        found = [(s.idx, st.idx) for st in states for s in st.new_swings if s.kind == "L"]
        self.assertEqual(found, [(3, 5)])  # low at bar 3, confirmed at the close of bar 5
        for st in states[:5]:
            self.assertFalse(any(s.kind == "L" for s in st.new_swings))

    def test_equal_highs_produce_a_single_swing(self):
        rows = [(1, 2, 0.5, 1.5), (1.5, 3, 1, 2), (2, 3, 1.5, 2), (2, 2.5, 1, 1.2), (1.2, 1.5, 0.8, 1)]
        _, states = run(bars(rows), n=1)
        highs = [s for st in states for s in st.new_swings if s.kind == "H"]
        self.assertEqual([h.idx for h in highs], [1])


class DirectionTests(unittest.TestCase):
    def S(self, kind, idx, price):
        return Swing(kind, idx, price, idx)

    def test_classify(self):
        H, L = "H", "L"
        up = classify([self.S(H, 1, 10), self.S(H, 5, 12)], [self.S(L, 3, 8), self.S(L, 7, 9)])
        down = classify([self.S(H, 1, 12), self.S(H, 5, 10)], [self.S(L, 3, 9), self.S(L, 7, 8)])
        mixed = classify([self.S(H, 1, 10), self.S(H, 5, 12)], [self.S(L, 3, 9), self.S(L, 7, 8)])
        self.assertEqual((up, down, mixed), ("up", "down", "none"))
        self.assertEqual(classify([self.S(H, 1, 10)], []), "none")

    def test_uptrend_then_choch(self):
        closes = zigzag([100, 110, 105, 115, 108, 120, 112], 4)
        _, states = run(from_closes(closes), n=2)
        ups = [st for st in states if st.direction == "up"]
        self.assertTrue(ups, "staircase up should read as up")
        key = ups[-1].key
        # now close well below the last higher low
        more = zigzag([112, 100], 4)[1:]
        t = StructureTracker(2)
        allc = from_closes(closes + more)
        sts = [t.update(c) for c in allc]
        chochs = [st for st in sts if st.choch]
        self.assertEqual(len(chochs), 1)
        self.assertLess(allc[chochs[0].idx].close, key.price)
        self.assertEqual(sts[-1].direction, "none")


class BosTests(unittest.TestCase):
    def test_bos_needs_a_close_not_a_wick(self):
        rows = [(10, 10.4, 9.6, 10), (10, 10.5, 9.5, 10), (10, 12, 9.8, 11.8), (11.8, 11.9, 10.5, 10.6),
                (10.6, 10.8, 9.9, 10), (10, 10.4, 9.6, 10.1),
                (10.1, 12.5, 10, 11.9),   # wick above 12, close below -> no BOS
                (11.9, 12.6, 11.7, 12.3)]  # close above 12 -> BOS
        t, states = run(bars(rows), n=2)
        bos = [(st.idx, st.bos) for st in states if st.bos]
        self.assertEqual(bos, [(7, "up")])
        self.assertEqual(states[7].bos_swing.price, 12)
        self.assertEqual(states[7].leg_start, 5)  # lowest low (9.6) between the swing and the BOS bar

    def test_each_swing_breaks_once(self):
        rows = [(10, 10.4, 9.6, 10), (10, 10.5, 9.5, 10), (10, 12, 9.8, 11.8), (11.8, 11.9, 10.5, 10.6),
                (10.6, 10.8, 9.9, 10), (10, 12.4, 9.9, 12.3), (12.3, 12.5, 11.5, 11.6), (11.6, 12.6, 11.5, 12.5)]
        _, states = run(bars(rows), n=2)
        self.assertEqual(sum(1 for st in states if st.bos == "up"), 1)


if __name__ == "__main__":
    unittest.main()
