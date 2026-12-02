"""Candle storage and downloaders (stdlib only).

Sources
- ``binance``: Binance public market-data mirror. PAXGUSDT (a gold-backed
  token) is a free 24/7 stand-in for gold while the rules are being built. It
  is NOT the instrument we will trade: it trades on weekends and its spread
  and volume differ from CME gold.
- ``dukascopy``: spot XAUUSD 1-minute BID candles, one file per day. Closer to
  real gold but heavily rate-limited (HTTP 429); the downloader sleeps between
  requests and caches every day file so it can be resumed.
- CSV: anything else, e.g. IBKR historical bars for MGC (planned for P2).
  Columns: ts,open,high,low,close,volume with ts = bar open, unix seconds UTC.
"""

from __future__ import annotations

import csv
import json
import lzma
import os
import struct
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterable

from .models import Candle

USER_AGENT = "pabot/0.1 (research backtester)"
BINANCE = "https://data-api.binance.vision"
DUKASCOPY = "https://datafeed.dukascopy.com/datafeed"


class FetchError(RuntimeError):
    def __init__(self, url: str, status: int | None, msg: str = ""):
        super().__init__(f"HTTP {status} for {url}: {msg[:200]}")
        self.status = status


def http_get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise FetchError(url, e.code, e.read().decode("utf-8", "replace") if e.fp else "") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise FetchError(url, None, str(e)) from e


# -- CSV ------------------------------------------------------------------
def save_csv(path: str, candles: Iterable[Candle]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ts", "open", "high", "low", "close", "volume"])
        for c in candles:
            w.writerow([c.ts, repr(c.open), repr(c.high), repr(c.low), repr(c.close), repr(c.volume)])


def load_csv(path: str) -> list[Candle]:
    out: list[Candle] = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            out.append(Candle(int(float(row["ts"])), float(row["open"]), float(row["high"]),
                              float(row["low"]), float(row["close"]), float(row.get("volume") or 0)))
    return clean(out)


def clean(candles: list[Candle]) -> list[Candle]:
    """Sort, de-duplicate by ts, drop malformed bars."""
    seen: dict[int, Candle] = {}
    for c in candles:
        if c.high < max(c.open, c.close) or c.low > min(c.open, c.close) or c.low <= 0:
            continue
        seen[c.ts] = c
    return [seen[k] for k in sorted(seen)]


def resample(candles: list[Candle], minutes: int) -> list[Candle]:
    span = minutes * 60
    out: list[Candle] = []
    cur: list[float] | None = None
    for c in candles:
        b = c.ts - c.ts % span
        if cur is not None and cur[0] == b:
            cur[2] = max(cur[2], c.high)
            cur[3] = min(cur[3], c.low)
            cur[4] = c.close
            cur[5] += c.volume
        else:
            if cur is not None:
                out.append(Candle(int(cur[0]), cur[1], cur[2], cur[3], cur[4], cur[5]))
            cur = [b, c.open, c.high, c.low, c.close, c.volume]
    if cur is not None:
        out.append(Candle(int(cur[0]), cur[1], cur[2], cur[3], cur[4], cur[5]))
    return out


# -- Binance --------------------------------------------------------------
_INTERVALS = {1: "1m", 3: "3m", 5: "5m", 15: "15m", 30: "30m", 60: "1h", 240: "4h", 1440: "1d"}


def fetch_binance(symbol: str, minutes: int, start: int, end: int,
                  get: Callable[[str], bytes] = http_get, pause: float = 0.2,
                  log: Callable[[str], None] = print) -> list[Candle]:
    interval = _INTERVALS[minutes]
    out: list[Candle] = []
    t = start
    while t < end:
        url = (f"{BINANCE}/api/v3/klines?symbol={symbol}&interval={interval}"
               f"&startTime={t * 1000}&endTime={end * 1000 - 1}&limit=1000")
        rows = json.loads(get(url))
        if not rows:
            break
        for r in rows:
            out.append(Candle(int(r[0]) // 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
        t = int(rows[-1][0]) // 1000 + minutes * 60
        log(f"  binance {symbol} {interval}: {len(out):,} bars (~{_iso(t)})")
        time.sleep(pause)
    return clean(out)


# -- Dukascopy ------------------------------------------------------------
_DUKA_POINT = {"XAUUSD": 1000.0, "XAGUSD": 1000.0}


def decode_dukascopy_day(raw: bytes, day: date, point: float) -> list[Candle]:
    """Day file of 1-minute candles: LZMA, records of
    >IIIIIf = seconds-from-midnight, open, close, low, high, volume."""
    if not raw:
        return []
    data = lzma.decompress(raw)
    base = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
    out = []
    for off in range(0, len(data) - len(data) % 24, 24):
        sec, o, c, lo, h, v = struct.unpack(">IIIIIf", data[off:off + 24])
        if v <= 0:  # market closed: flat filler bars
            continue
        out.append(Candle(base + sec, o / point, h / point, lo / point, c / point, float(v)))
    return out


def fetch_dukascopy(symbol: str, start: date, end: date, cache_dir: str,
                    get: Callable[[str], bytes] = http_get, pause: float = 2.0,
                    sleep: Callable[[float], None] = time.sleep,
                    log: Callable[[str], None] = print) -> list[Candle]:
    point = _DUKA_POINT.get(symbol, 100000.0)
    os.makedirs(cache_dir, exist_ok=True)
    out: list[Candle] = []
    d = start
    while d < end:
        if d.weekday() == 5:  # Saturday: no gold trading
            d += timedelta(days=1)
            continue
        path = os.path.join(cache_dir, f"{symbol}_{d.isoformat()}.bi5")
        if not os.path.exists(path):
            url = f"{DUKASCOPY}/{symbol}/{d.year}/{d.month - 1:02d}/{d.day:02d}/BID_candles_min_1.bi5"
            raw = None
            for attempt in range(6):
                try:
                    raw = get(url)
                    break
                except FetchError as e:
                    if e.status == 404:
                        raw = b""
                        break
                    wait = 30 * 2 ** attempt
                    log(f"  dukascopy {d}: HTTP {e.status}, {wait}s 대기")
                    sleep(wait)
            if raw is None:
                raise FetchError(url, 429, "gave up; rerun later to resume from cache")
            with open(path, "wb") as f:
                f.write(raw)
            sleep(pause)
        with open(path, "rb") as f:
            out.extend(decode_dukascopy_day(f.read(), d, point))
        log(f"  dukascopy {symbol} {d}: total {len(out):,} bars")
        d += timedelta(days=1)
    return clean(out)


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
