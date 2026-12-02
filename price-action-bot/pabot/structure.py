"""Question 1 (direction) and question 3 (where am I wrong): market structure.

Everything here is incremental: feed one closed candle at a time and read the
state for that bar. Nothing ever looks at a bar that has not closed yet, so a
backtest and a live loop see exactly the same thing.

Definitions (see README, "규칙 명세"):
- Swing high at j: high[j] is strictly above the n bars before it and at
  least as high as the n bars after it. Confirmed at the close of j + n.
- Direction: last two confirmed swing highs AND last two confirmed swing lows.
  HH + HL -> "up", LH + LL -> "down", anything else -> "none".
- Key level (invalidation / CHoCH): in "up" the last confirmed swing low, in
  "down" the last confirmed swing high. A candle that CLOSES beyond it kills
  the scenario: direction stays "none" until a new swing of that kind is
  confirmed and the pattern is re-evaluated.
- BOS: the first candle that CLOSES beyond the last confirmed swing high
  (up) / low (down). Wicks do not count. Each swing can be broken once.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Candle, Swing


@dataclass(frozen=True, slots=True)
class StructureState:
    idx: int
    direction: str  # "up" | "down" | "none"
    raw_direction: str  # pattern before invalidation is applied
    key: Swing | None  # invalidation swing for the raw direction
    bos: str | None  # "up" | "down" when THIS bar closed through a swing
    bos_swing: Swing | None
    leg_start: int | None  # extreme bar of the leg that produced the BOS
    choch: bool  # THIS bar closed through the key level
    new_swings: tuple[Swing, ...]


def classify(highs: list[Swing], lows: list[Swing]) -> str:
    if len(highs) < 2 or len(lows) < 2:
        return "none"
    hh = highs[-1].price > highs[-2].price
    hl = lows[-1].price > lows[-2].price
    lh = highs[-1].price < highs[-2].price
    ll = lows[-1].price < lows[-2].price
    if hh and hl:
        return "up"
    if lh and ll:
        return "down"
    return "none"


class StructureTracker:
    def __init__(self, swing_n: int = 3, keep: int = 2000):
        if swing_n < 1:
            raise ValueError("swing_n must be >= 1")
        self.n = swing_n
        self.keep = keep  # bars kept for leg look-back
        self.candles: list[Candle] = []
        self.offset = 0  # absolute index of self.candles[0]
        self.highs: list[Swing] = []
        self.lows: list[Swing] = []
        self.broken: set[tuple[str, int]] = set()
        self.invalidated: set[tuple[str, int]] = set()
        self.state: StructureState | None = None

    def _bar(self, i: int) -> Candle:
        return self.candles[i - self.offset]

    def _detect(self, j: int, now: int) -> list[Swing]:
        n = self.n
        if j - n < self.offset:
            return []
        c = self._bar(j)
        left = [self._bar(k) for k in range(j - n, j)]
        right = [self._bar(k) for k in range(j + 1, j + n + 1)]
        out: list[Swing] = []
        if all(c.high > b.high for b in left) and all(c.high >= b.high for b in right):
            out.append(Swing("H", j, c.high, now))
        if all(c.low < b.low for b in left) and all(c.low <= b.low for b in right):
            out.append(Swing("L", j, c.low, now))
        return out

    def update(self, candle: Candle) -> StructureState:
        self.candles.append(candle)
        i = self.offset + len(self.candles) - 1
        if len(self.candles) > self.keep:
            drop = len(self.candles) - self.keep
            del self.candles[:drop]
            self.offset += drop

        new = self._detect(i - self.n, i)
        for s in new:
            (self.highs if s.kind == "H" else self.lows).append(s)
        del self.highs[:-4]
        del self.lows[:-4]

        raw = classify(self.highs, self.lows)
        key = self.lows[-1] if raw == "up" else self.highs[-1] if raw == "down" else None

        choch = False
        direction = raw
        if key is not None:
            if key.key in self.invalidated:
                direction = "none"
            elif (raw == "up" and candle.close < key.price) or (
                raw == "down" and candle.close > key.price
            ):
                self.invalidated.add(key.key)
                choch = True
                direction = "none"

        bos, bos_swing, leg_start = None, None, None
        if self.highs:
            h = self.highs[-1]
            if candle.close > h.price and h.key not in self.broken:
                self.broken.add(h.key)
                bos, bos_swing = "up", h
                leg_start = self._extreme(h.idx, i, lowest=True)
        if bos is None and self.lows:
            lo = self.lows[-1]
            if candle.close < lo.price and lo.key not in self.broken:
                self.broken.add(lo.key)
                bos, bos_swing = "down", lo
                leg_start = self._extreme(lo.idx, i, lowest=False)

        self.state = StructureState(
            idx=i,
            direction=direction,
            raw_direction=raw,
            key=key,
            bos=bos,
            bos_swing=bos_swing,
            leg_start=leg_start,
            choch=choch,
            new_swings=tuple(new),
        )
        return self.state

    def _extreme(self, start: int, end: int, lowest: bool) -> int:
        """Index of the lowest low (or highest high) in [start, end]."""
        lo = max(start, self.offset)
        best = lo
        for k in range(lo, end + 1):
            b, cur = self._bar(k), self._bar(best)
            if (lowest and b.low < cur.low) or (not lowest and b.high > cur.high):
                best = k
        return best
