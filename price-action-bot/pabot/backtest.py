"""Bar-by-bar backtest of the signal engine.

Fill rules (all deliberately pessimistic):
- A signal at the close of bar i enters at the OPEN of bar i+1 (market order):
  long fill = open + spread/2 + slippage.
- Stop and target are placed with the entry (bracket). The stop is never moved.
- Inside a bar we cannot know the path, so if the stop and the target are both
  reachable in the same bar the trade is a LOSS.
- Stop exits pay spread/2 + slippage. A bar that opens through the stop fills
  at that open (gap), not at the stop.
- Target exits are limit orders: filled at the target, paying spread/2 only.
- Commission is charged per contract per side.
- entry_mode = "limit_mid": a limit at the gap middle rests for
  ``limit_valid_bars`` bars and fills when the ask trades through it (no
  slippage). On the fill bar only the stop can trigger: we cannot know whether
  the high came before or after the fill, so a target there is not counted.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .config import Config
from .models import Candle
from .risk import RiskManager
from .signal import Event, SignalEngine


@dataclass
class Trade:
    side: str
    signal_idx: int
    entry_idx: int
    entry_ts: int
    entry: float
    stop: float
    target: float
    qty: float
    risk_usd: float
    key_price: float | None
    fvg_bottom: float
    fvg_top: float
    exit_idx: int | None = None
    exit_ts: int | None = None
    exit: float | None = None
    exit_reason: str | None = None
    pnl_usd: float = 0.0
    r: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Result:
    trades: list[Trade] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    skips: dict[str, int] = field(default_factory=dict)
    halts: int = 0
    final_equity: float = 0.0
    bars: int = 0
    first_ts: int = 0
    last_ts: int = 0


def _skip(res: Result, e: Event | None, reason: str, idx: int, ts: int) -> None:
    res.skips[reason] = res.skips.get(reason, 0) + 1
    res.events.append(Event("skip", idx, ts, side=e.side if e else None, reason=reason,
                            fvg=e.fvg if e else None, stop=e.stop if e else None))


def run(candles: list[Candle], cfg: Config, keep_events: bool = True,
        engine: Any = None, risk: RiskManager | None = None) -> Result:
    """``engine`` (anything with ``on_bar``) and ``risk`` are injectable for tests."""
    eng = engine if engine is not None else SignalEngine(cfg.strategy)
    risk = risk if risk is not None else RiskManager(cfg.risk, cfg.costs)
    c_cfg = cfg.costs
    half, slip = c_cfg.spread / 2, c_cfg.slippage
    res = Result(bars=len(candles))
    if candles:
        res.first_ts, res.last_ts = candles[0].ts, candles[-1].ts
    pos: Trade | None = None
    pending: Event | None = None

    def close(t: Trade, idx: int, ts: int, px: float, why: str) -> None:
        sign = 1 if t.side == "long" else -1
        gross = sign * (px - t.entry) * t.qty * c_cfg.multiplier
        t.exit_idx, t.exit_ts, t.exit, t.exit_reason = idx, ts, px, why
        t.pnl_usd = gross - 2 * c_cfg.commission_per_side * t.qty
        t.r = t.pnl_usd / t.risk_usd
        res.trades.append(t)
        halt = risk.on_close(ts, t.pnl_usd, t.r)
        if halt:
            res.events.append(Event("halt", idx, ts, reason=halt))

    for i, c in enumerate(candles):
        # 1) enter: market at this bar's open, or a resting limit at the gap middle
        fill: float | None = None
        e = pending
        if e is not None:
            long = e.side == "long"
            if cfg.strategy.entry_mode == "limit_mid":
                assert e.fvg is not None
                lim = e.fvg.mid
                if i - e.idx > cfg.strategy.limit_valid_bars:
                    pending = None
                    _skip(res, e, "limit_not_filled", i, c.ts)
                elif long and c.low + half <= lim:  # the ask traded down to our bid
                    fill, pending = min(c.open + half, lim), None
                elif not long and c.high - half >= lim:
                    fill, pending = max(c.open - half, lim), None
            else:
                fill, pending = (c.open + half + slip if long else c.open - half - slip), None
        if e is not None and fill is not None:
            stop = e.stop
            assert stop is not None
            blocked = risk.blocked(c.ts)
            if blocked:
                _skip(res, e, blocked, i, c.ts)
            else:
                sz, why = risk.size(fill, stop)
                if (long and fill <= stop) or (not long and fill >= stop):
                    sz, why = None, "stop_beyond_entry"
                if sz is None:
                    _skip(res, e, why or "sizing", i, c.ts)
                else:
                    dist = abs(fill - stop)
                    target = fill + cfg.strategy.rr * dist if long else fill - cfg.strategy.rr * dist
                    assert e.fvg is not None
                    pos = Trade(e.side or "long", e.idx, i, c.ts, fill, stop, target, sz.qty,
                                sz.risk_usd, e.key_price, e.fvg.bottom, e.fvg.top)

        # 2) manage the open position on this bar
        if pos is not None:
            long = pos.side == "long"
            if long:
                gap_stop = c.open <= pos.stop and i > pos.entry_idx
                hit_stop = c.low <= pos.stop
                hit_tgt = c.high >= pos.target
            else:
                gap_stop = c.open >= pos.stop and i > pos.entry_idx
                hit_stop = c.high >= pos.stop
                hit_tgt = c.low <= pos.target
            if gap_stop:
                px = c.open - half - slip if long else c.open + half + slip
                close(pos, i, c.ts, px, "stop_gap")
                pos = None
            elif hit_stop:  # includes "both in one bar" -> pessimistic loss
                px = pos.stop - half - slip if long else pos.stop + half + slip
                close(pos, i, c.ts, px, "stop")
                pos = None
            elif hit_tgt and not (cfg.strategy.entry_mode == "limit_mid" and i == pos.entry_idx):
                px = pos.target - half if long else pos.target + half
                close(pos, i, c.ts, px, "target")
                pos = None

        # 3) read this bar's close
        for e in eng.on_bar(c):
            if e.kind == "signal":
                if pos is not None or pending is not None:
                    _skip(res, e, "position_open", i, c.ts)
                elif i == len(candles) - 1:
                    _skip(res, e, "end_of_data", i, c.ts)
                else:
                    pending = e
                    if keep_events:
                        res.events.append(e)
            elif e.kind == "skip":
                res.skips[e.reason or "?"] = res.skips.get(e.reason or "?", 0) + 1
                if keep_events:
                    res.events.append(e)
            elif keep_events:
                res.events.append(e)

    if pos is not None:  # mark-to-market at the last close, flagged as open
        last = candles[-1]
        close(pos, len(candles) - 1, last.ts, last.close, "open_at_end")
    res.halts = risk.halts
    res.final_equity = risk.equity
    return res
