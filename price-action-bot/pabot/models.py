"""Plain data types shared by every module."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Candle:
    ts: int  # bar OPEN time, unix seconds, UTC
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @property
    def bullish(self) -> bool:
        return self.close > self.open

    @property
    def bearish(self) -> bool:
        return self.close < self.open


@dataclass(frozen=True, slots=True)
class Swing:
    """A fractal swing point.

    ``idx`` is the bar that made the extreme. It is only *known* once ``n``
    more bars have closed, i.e. at the close of bar ``confirmed_at``. Using a
    swing before that bar would be look-ahead bias.
    """

    kind: str  # "H" | "L"
    idx: int
    price: float
    confirmed_at: int

    @property
    def key(self) -> tuple[str, int]:
        return (self.kind, self.idx)


@dataclass(frozen=True, slots=True)
class FVG:
    """Fair Value Gap made by candles idx-1, idx, idx+1 (``idx`` = middle).

    Bullish: candle[idx-1].high < candle[idx+1].low -> gap [bottom, top].
    Bearish: candle[idx-1].low  > candle[idx+1].high.
    Known at the close of ``formed_at`` (= idx + 1).
    """

    side: str  # "long" (bullish gap) | "short" (bearish gap)
    idx: int
    formed_at: int
    bottom: float
    top: float

    @property
    def mid(self) -> float:
        return (self.bottom + self.top) / 2.0

    @property
    def size(self) -> float:
        return self.top - self.bottom
