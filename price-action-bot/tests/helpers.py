from __future__ import annotations

from pabot.models import Candle

T0 = 1_767_225_600  # 2026-01-01 00:00 UTC (Thursday)


def bars(rows: list[tuple[float, float, float, float]], minutes: int = 15, t0: int = T0) -> list[Candle]:
    """rows of (open, high, low, close)."""
    return [Candle(t0 + i * minutes * 60, o, h, lo, c, 1.0) for i, (o, h, lo, c) in enumerate(rows)]


def from_closes(closes: list[float], wick: float = 0.2, minutes: int = 15, t0: int = T0) -> list[Candle]:
    out = []
    prev = closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append(Candle(t0 + i * minutes * 60, o, max(o, c) + wick, min(o, c) - wick, c, 1.0))
        prev = c
    return out


def zigzag(points: list[float], steps: int) -> list[float]:
    """Linear path through the way points, ``steps`` bars per leg."""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        for k in range(1, steps + 1):
            out.append(a + (b - a) * k / steps)
    return out
