import json
import lzma
import os
import struct
import tempfile
import unittest
from datetime import date

from pabot import data
from pabot.models import Candle
from tests.helpers import T0, from_closes


class CsvResampleTests(unittest.TestCase):
    def test_roundtrip_and_clean(self):
        cs = from_closes([1, 2, 3])
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.csv")
            data.save_csv(p, list(reversed(cs)) + [cs[0]])  # unsorted + duplicate
            self.assertEqual(data.load_csv(p), cs)

    def test_drops_malformed(self):
        bad = Candle(T0, 10, 9, 8, 9.5)  # high below open
        self.assertEqual(data.clean([bad]), [])

    def test_resample_15_to_60(self):
        cs = from_closes([1, 2, 3, 4, 5], minutes=15)
        out = data.resample(cs, 60)
        self.assertEqual(len(out), 2)
        self.assertEqual((out[0].open, out[0].close, out[1].close), (1, 4, 5))
        self.assertAlmostEqual(out[0].low, 0.8)


class DukascopyTests(unittest.TestCase):
    def blob(self):
        recs = [(0, 3607176, 3608725, 3602775, 3608785, 0.11),
                (60, 3608725, 3608725, 3608725, 3608725, 0.0)]  # flat filler bar, dropped
        return lzma.compress(b"".join(struct.pack(">IIIIIf", *r) for r in recs), format=lzma.FORMAT_ALONE)

    def test_decode(self):
        out = data.decode_dukascopy_day(self.blob(), date(2026, 11, 20), 1000.0)
        self.assertEqual(len(out), 1)
        c = out[0]
        self.assertEqual(c.ts, 1_795_132_800)  # 2026-11-20 00:00 UTC
        self.assertEqual((c.open, c.high, c.low, c.close), (3607.176, 3608.785, 3602.775, 3608.725))

    def test_fetch_backs_off_on_429_and_caches(self):
        calls, sleeps = [], []
        blob = self.blob()

        def get(url):
            calls.append(url)
            if len(calls) == 1:
                raise data.FetchError(url, 429)
            return blob

        with tempfile.TemporaryDirectory() as d:
            kw = dict(get=get, sleep=sleeps.append, log=lambda s: None)
            out = data.fetch_dukascopy("XAUUSD", date(2026, 11, 20), date(2026, 11, 21), d, **kw)
            self.assertEqual(len(out), 1)
            self.assertIn("/2026/10/20/", calls[0])  # month is zero-based
            self.assertEqual(sleeps[0], 30)
            data.fetch_dukascopy("XAUUSD", date(2026, 11, 20), date(2026, 11, 21), d, **kw)
            self.assertEqual(len(calls), 2)  # served from cache the second time


class BinanceTests(unittest.TestCase):
    def test_pages_until_end(self):
        def row(t):
            return [t * 1000, "1", "2", "0.5", "1.5", "10", 0, "0", 0, "0", "0", "0"]

        def get(url):
            start = int(url.split("startTime=")[1].split("&")[0]) // 1000
            return json.dumps([row(start + k * 900) for k in range(3)] if start < T0 + 5 * 900 else []).encode()

        out = data.fetch_binance("PAXGUSDT", 15, T0, T0 + 6 * 900, get=get, pause=0, log=lambda s: None)
        self.assertEqual([c.ts for c in out], [T0 + k * 900 for k in range(6)])


if __name__ == "__main__":
    unittest.main()
