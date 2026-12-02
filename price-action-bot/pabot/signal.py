"""The three questions combined into one incremental signal engine.

Feed closed LTF candles with ``on_bar``. The engine builds HTF candles itself
(an HTF bar only counts once its last LTF bar has closed), so it can be driven
identically by a backtest, a paper loop, or a live loop.

Flow for a long (short is the mirror image):
1. HTF direction must be "up" and the HTF key level (last swing low) must not
   have been closed through on the LTF.                         -> question 1
2. An LTF BOS up "arms" the bullish FVGs that formed inside the leg that made
   it, if each is at least ``fvg_min_atr`` * ATR wide.
3. After arming: first touch of the gap, then within ``reaction_bars`` bars a
   bullish candle must close above the gap middle.            -> question 2
4. The signal carries a stop below the gap; the invalidation level (HTF key)
   is tracked separately and blocks all new longs once broken. -> question 3

Every gap that does not become a signal ends with a ``skip`` event and a
reason, which is the "참은 자리" count from the video.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from . import fvg as F
from .config import StrategyConfig
from .models import FVG, Candle
from .structure import StructureState, StructureTracker


@dataclass
class Event:
    kind: str  # signal | skip | bos | choch | htf_choch | swing | htf_swing
    idx: int
    ts: int
    side: str | None = None
    reason: str | None = None
    fvg: FVG | None = None
    stop: float | None = None
    key_price: float | None = None
    price: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Armed:
    fvg: FVG
    armed_at: int
    touch: int | None = None


class HTFAggregator:
    def __init__(self, htf_minutes: int, ltf_minutes: int):
        if htf_minutes % ltf_minutes:
            raise ValueError("htf_minutes must be a multiple of ltf_minutes")
        self.span = htf_minutes * 60
        self.ltf_span = ltf_minutes * 60
        self.cur: list[float] | None = None  # bucket, o, h, l, c, v

    def _emit(self) -> Candle:
        b, o, h, lo, c, v = self.cur  # type: ignore[misc]
        self.cur = None
        return Candle(int(b), o, h, lo, c, v)

    def update(self, c: Candle) -> list[Candle]:
        closed: list[Candle] = []
        b = c.ts - c.ts % self.span
        if self.cur is not None and self.cur[0] != b:
            closed.append(self._emit())  # data gap: previous bucket never completed
        if self.cur is None:
            self.cur = [b, c.open, c.high, c.low, c.close, c.volume]
        else:
            self.cur[2] = max(self.cur[2], c.high)
            self.cur[3] = min(self.cur[3], c.low)
            self.cur[4] = c.close
            self.cur[5] += c.volume
        if c.ts + self.ltf_span >= b + self.span:
            closed.append(self._emit())
        return closed


class SignalEngine:
    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg
        self.agg = HTFAggregator(cfg.htf_minutes, cfg.ltf_minutes)
        self.htf = StructureTracker(cfg.swing_n_htf)
        self.ltf = StructureTracker(cfg.swing_n_ltf)
        self.atr = F.ATR(cfg.atr_len)
        self.htf_state: StructureState | None = None
        self.htf_bars = 0
        self.invalid_keys: set[tuple[str, int]] = set()
        self.window: deque[Candle] = deque(maxlen=3)
        self.pending: list[FVG] = []
        self.armed: list[_Armed] = []
        self.i = -1
        self.direction = "none"
        self.key_price: float | None = None

    # ------------------------------------------------------------------
    def _effective_direction(self, c: Candle, events: list[Event]) -> str:
        st = self.htf_state
        self.key_price = None
        if st is None or st.direction == "none" or st.key is None:
            return "none"
        key = st.key
        self.key_price = key.price
        if key.key in self.invalid_keys:
            return "none"
        if (st.direction == "up" and c.close < key.price) or (
            st.direction == "down" and c.close > key.price
        ):
            self.invalid_keys.add(key.key)
            events.append(
                Event("choch", self.i, c.ts, side="long" if st.direction == "up" else "short",
                      reason="scenario_invalidated", key_price=key.price, price=c.close)
            )
            return "none"
        return st.direction

    def on_bar(self, c: Candle) -> list[Event]:
        self.i += 1
        i, cfg = self.i, self.cfg
        ev: list[Event] = []

        for hb in self.agg.update(c):
            self.htf_state = self.htf.update(hb)
            self.htf_bars += 1
            for s in self.htf_state.new_swings:
                ev.append(Event("htf_swing", i, c.ts, reason=s.kind, price=s.price))
            if self.htf_state.choch:
                ev.append(Event("htf_choch", i, c.ts, key_price=self.htf_state.key.price if self.htf_state.key else None))

        st = self.ltf.update(c)
        atr = self.atr.update(c)
        for s in st.new_swings:
            ev.append(Event("swing", s.idx, c.ts, reason=s.kind, price=s.price))
        direction = self._effective_direction(c, ev)
        self.direction = direction

        # -- new gaps ---------------------------------------------------
        self.window.append(c)
        if len(self.window) == 3:
            g = F.detect_fvg(self.window[0], self.window[1], self.window[2], i - 1)
            if g:
                self.pending.append(g)
        self.pending = [
            g for g in self.pending
            if i - g.formed_at <= cfg.fvg_max_age_bars and not (g.formed_at < i and F.broken(g, c))
        ]

        # -- BOS arms the gaps of its leg -------------------------------
        if st.bos:
            side = "long" if st.bos == "up" else "short"
            ev.append(Event("bos", i, c.ts, side=side, price=st.bos_swing.price if st.bos_swing else None,
                            detail={"leg_start": st.leg_start}))
            in_leg = [g for g in self.pending
                      if g.side == side and st.leg_start is not None and st.leg_start < g.idx <= i]
            for g in in_leg:
                self.pending.remove(g)
            if side == "short" and not cfg.allow_short:
                for g in in_leg:
                    ev.append(Event("skip", i, c.ts, side=side, reason="short_disabled", fvg=g))
            elif direction != st.bos:
                for g in in_leg:
                    ev.append(Event("skip", i, c.ts, side=side, reason="htf_not_aligned", fvg=g,
                                    detail={"htf": direction}))
            else:
                for g in in_leg:
                    if atr is None or self.htf_state is None:
                        ev.append(Event("skip", i, c.ts, side=side, reason="warmup", fvg=g))
                    elif g.size < cfg.fvg_min_atr * atr:
                        ev.append(Event("skip", i, c.ts, side=side, reason="fvg_too_small", fvg=g,
                                        detail={"size": g.size, "atr": atr}))
                    else:
                        self.armed.append(_Armed(g, i))

        # -- armed gaps: touch, reaction, or give up ---------------------
        fired = False
        for a in list(self.armed):
            if a.armed_at == i:
                continue
            g = a.fvg
            want = "up" if g.side == "long" else "down"
            reason = None
            if direction != want:
                reason = "scenario_invalidated" if self.htf_state and self.htf_state.direction == want else "direction_lost"
            elif F.broken(g, c):
                reason = "fvg_broken"
            elif i - a.armed_at > cfg.fvg_max_age_bars:
                reason = "no_reaction" if a.touch is not None else "fvg_expired"
            else:
                if a.touch is None and F.touched(g, c):
                    a.touch = i
                if a.touch is not None:
                    if not fired and F.is_reaction(g, c):
                        buf = cfg.stop_buffer_atr * (atr or 0.0)
                        stop = g.bottom - buf if g.side == "long" else g.top + buf
                        ev.append(Event("signal", i, c.ts, side=g.side, fvg=g, stop=stop,
                                        key_price=self.key_price, price=c.close))
                        self.armed.remove(a)
                        fired = True
                        continue
                    if i - a.touch + 1 >= cfg.reaction_bars:
                        reason = "no_reaction"
            if reason:
                ev.append(Event("skip", i, c.ts, side=g.side, reason=reason, fvg=g))
                self.armed.remove(a)
        return ev
