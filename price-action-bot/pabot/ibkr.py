"""IBKR historical bars for CME Micro Gold (MGC) -> one continuous CSV.

Run on the computer where TWS or IB Gateway is running (paper account is fine):

    pip install -r requirements-ibkr.txt
    python -m pabot fetch ibkr --port 7497 --months 24      # TWS paper = 7497, Gateway paper = 4002

What it does
1. Lists MGC contracts including expired ones (IBKR keeps expired futures
   data for about two years).
2. Builds a roll schedule on the liquid months (Feb, Apr, Jun, Aug, Oct, Dec):
   each contract is used until the ``roll_day`` of the month before its
   delivery month, i.e. before first notice day.
3. Downloads 15-minute TRADES bars week by week (IBKR pacing: <= 60 requests
   per 10 minutes, so it waits ``pause`` seconds between requests).
4. Back-adjusts older contracts by the price difference at each roll, so a
   roll does not look like a gap/BOS to the strategy. Price levels before the
   last roll are therefore shifted; distances (stops, R) are what matter.

The schedule and back-adjust logic are pure functions with offline tests.
The IBKR calls themselves have NOT been run from this repository (no TWS in
the development environment): try it once and check the CSV before trusting it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from .models import Candle

ACTIVE_MONTHS = (2, 4, 6, 8, 10, 12)


@dataclass(frozen=True)
class Leg:
    month: str  # contract month "YYYYMM"
    start: datetime  # UTC, inclusive
    end: datetime  # UTC, exclusive (roll time)


def roll_time(contract_month: str, roll_day: int = 25) -> datetime:
    """Roll out of a contract at 00:00 UTC on ``roll_day`` of the month before delivery."""
    y, m = int(contract_month[:4]), int(contract_month[4:6])
    y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return datetime(y, m, roll_day, tzinfo=timezone.utc)


def schedule(months: list[str], start: datetime, end: datetime, roll_day: int = 25) -> list[Leg]:
    """Legs covering [start, end) using only liquid contract months."""
    ms = sorted({m[:6] for m in months if int(m[4:6]) in ACTIVE_MONTHS})
    legs: list[Leg] = []
    prev = None
    for m in ms:
        r = roll_time(m, roll_day)
        lo = prev if prev is not None else start
        prev = r
        lo, hi = max(lo, start), min(r, end)
        if lo < hi:
            legs.append(Leg(m, lo, hi))
    return legs


def back_adjust(segments: list[list[Candle]]) -> list[Candle]:
    """Join contract segments oldest -> newest. Each older segment is shifted
    by (first open of the next segment - last close of the older one), applied
    cumulatively, so the newest contract keeps its real prices."""
    segs = [s for s in segments if s]
    out: list[Candle] = []
    shift = 0.0
    adjusted: list[list[Candle]] = []
    for k in range(len(segs) - 1, -1, -1):
        s = segs[k]
        adjusted.append([Candle(c.ts, c.open + shift, c.high + shift, c.low + shift, c.close + shift, c.volume)
                         for c in s])
        if k > 0:
            shift += s[0].open - segs[k - 1][-1].close
    for s in reversed(adjusted):
        out.extend(s)
    return out


def weekly_ends(leg: Leg) -> list[datetime]:
    """Request end times walking back from the leg end in 1-week steps."""
    ends = []
    t = leg.end
    while t > leg.start:
        ends.append(t)
        t -= timedelta(days=7)
    return list(reversed(ends))


def fetch(port: int = 7497, host: str = "127.0.0.1", client_id: int = 17, months_back: int = 24,
          symbol: str = "MGC", exchange: str = "COMEX", roll_day: int = 25, pause: float = 11.0,
          log: Callable[[str], None] = print) -> list[Candle]:
    try:
        from ib_async import IB, Future  # type: ignore[import-not-found]
    except ImportError as e:  # pragma: no cover - needs the optional dependency
        raise SystemExit("ib_async is not installed: pip install -r requirements-ibkr.txt") from e

    ib = IB()
    ib.connect(host, port, clientId=client_id, readonly=True)
    try:
        details = ib.reqContractDetails(Future(symbol=symbol, exchange=exchange, currency="USD",
                                               includeExpired=True))
        by_month = {d.contract.lastTradeDateOrContractMonth[:6]: d.contract for d in details}
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=30 * months_back)
        legs = schedule(list(by_month), start, end, roll_day)
        log(f"{len(legs)} contracts: " + ", ".join(l.month for l in legs))
        segments = []
        for leg in legs:
            con = by_month[leg.month]
            con.includeExpired = True
            bars: dict[int, Candle] = {}
            for t_end in weekly_ends(leg):
                rows = ib.reqHistoricalData(con, endDateTime=t_end, durationStr="1 W",
                                            barSizeSetting="15 mins", whatToShow="TRADES",
                                            useRTH=False, formatDate=2)
                for b in rows:
                    ts = int(b.date.timestamp()) if isinstance(b.date, datetime) else \
                        int(datetime(b.date.year, b.date.month, b.date.day, tzinfo=timezone.utc).timestamp())
                    if leg.start.timestamp() <= ts < leg.end.timestamp():
                        bars[ts] = Candle(ts, float(b.open), float(b.high), float(b.low), float(b.close),
                                          float(b.volume))
                log(f"  {leg.month} -> {t_end:%Y-%m-%d}: {len(bars):,} bars")
                time.sleep(pause)
            segments.append([bars[k] for k in sorted(bars)])
        return back_adjust(segments)
    finally:
        ib.disconnect()
