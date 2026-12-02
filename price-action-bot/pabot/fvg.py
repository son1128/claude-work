"""Question 2 (reaction): Fair Value Gaps, ATR, and the reaction candle."""

from __future__ import annotations

from .models import FVG, Candle


def detect_fvg(c0: Candle, c1: Candle, c2: Candle, idx_mid: int) -> FVG | None:
    """Check the three most recent closed candles (c2 is the newest)."""
    if c0.high < c2.low:
        return FVG("long", idx_mid, idx_mid + 1, c0.high, c2.low)
    if c0.low > c2.high:
        return FVG("short", idx_mid, idx_mid + 1, c2.high, c0.low)
    return None


def detect_all(candles: list[Candle]) -> list[FVG]:
    out = []
    for i in range(2, len(candles)):
        g = detect_fvg(candles[i - 2], candles[i - 1], candles[i], i - 1)
        if g:
            out.append(g)
    return out


class ATR:
    """Wilder ATR. ``value`` is None until ``length`` bars have been seen."""

    def __init__(self, length: int = 14):
        self.length = length
        self.prev_close: float | None = None
        self.trs: list[float] = []
        self.value: float | None = None

    def update(self, c: Candle) -> float | None:
        if self.prev_close is None:
            tr = c.high - c.low
        else:
            tr = max(c.high - c.low, abs(c.high - self.prev_close), abs(c.low - self.prev_close))
        self.prev_close = c.close
        if self.value is None:
            self.trs.append(tr)
            if len(self.trs) == self.length:
                self.value = sum(self.trs) / self.length
        else:
            self.value = (self.value * (self.length - 1) + tr) / self.length
        return self.value


def touched(g: FVG, c: Candle) -> bool:
    return c.low <= g.top if g.side == "long" else c.high >= g.bottom


def broken(g: FVG, c: Candle) -> bool:
    """A close through the far side of the gap kills it."""
    return c.close < g.bottom if g.side == "long" else c.close > g.top


def is_reaction(g: FVG, c: Candle) -> bool:
    """The side we want to buy with won the bar: bullish close above the gap
    middle (long) / bearish close below it (short)."""
    if g.side == "long":
        return c.bullish and c.close > g.mid
    return c.bearish and c.close < g.mid
