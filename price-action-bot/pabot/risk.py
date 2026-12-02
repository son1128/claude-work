"""Risk limits that no signal can override.

- position size from a fixed % of equity (stop distance + estimated costs)
- skip setups whose stop is so tight that costs eat the edge
- daily loss limit in R, loss-streak halt, entry blackout windows
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import CostConfig, RiskConfig

DAY = 86_400


@dataclass(frozen=True)
class Sizing:
    qty: float  # whole contracts unless RiskConfig.fractional (research)
    risk_usd: float  # qty * stop distance * multiplier (costs excluded)
    est_cost_usd: float  # qty * round-trip cost


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def load_news(path: str) -> list[int]:
    if not path:
        return []
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if not row or row[0].startswith("#"):
                continue
            dt = datetime.fromisoformat(row[0].strip())
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            out.append(int(dt.timestamp()))
    return sorted(out)


class RiskManager:
    def __init__(self, risk: RiskConfig, costs: CostConfig, news: list[int] | None = None):
        self.cfg = risk
        self.costs = costs
        self.equity = risk.starting_equity
        self.news = news if news is not None else load_news(risk.news_file)
        self.day: int | None = None
        self.day_r = 0.0
        self.streak = 0
        self.halted_until = 0
        self.halts = 0

    # -- checks before an entry ----------------------------------------
    def blocked(self, ts: int) -> str | None:
        if ts < self.halted_until:
            return "streak_halt"
        if self.day == ts // DAY and self.day_r <= -self.cfg.daily_loss_limit_r:
            return "daily_loss_limit"
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        minute = dt.hour * 60 + dt.minute
        for wd, frm, to in self.cfg.blackout:
            if dt.weekday() == int(wd) and _hm(frm) <= minute <= _hm(to):
                return "session_blackout"
        w = self.cfg.news_window_min * 60
        for t in self.news:
            if t - w <= ts <= t + w:
                return "news_blackout"
            if t > ts + w:
                break
        return None

    def size(self, entry: float, stop: float) -> tuple[Sizing | None, str | None]:
        per_unit = abs(entry - stop)
        if per_unit <= 0:
            return None, "stop_beyond_entry"
        risk_per_contract = per_unit * self.costs.multiplier
        cost = self.costs.round_trip_usd()
        floor = self.cfg.min_risk_usd if self.cfg.min_risk_usd > 0 else self.cfg.min_risk_to_cost * cost
        if risk_per_contract < floor:
            return None, "risk_too_small_vs_cost"
        budget = self.equity * self.cfg.risk_pct
        qty = budget / (risk_per_contract + cost)
        if not self.cfg.fractional:
            qty = math.floor(qty)
        if qty <= 0 or (not self.cfg.fractional and qty < 1):
            return None, "size_below_one"
        return Sizing(qty, qty * risk_per_contract, qty * cost), None

    # -- bookkeeping after an exit -------------------------------------
    def on_close(self, ts: int, pnl_usd: float, r: float) -> str | None:
        self.equity += pnl_usd
        d = ts // DAY
        if d != self.day:
            self.day, self.day_r = d, 0.0
        self.day_r += r
        self.streak = self.streak + 1 if pnl_usd < 0 else 0
        if self.streak >= self.cfg.max_loss_streak:
            # Live: a human must review and reset. Backtest: resume next UTC day.
            self.halted_until = (d + 1) * DAY
            self.halts += 1
            self.streak = 0
            return "streak_halt"
        return None
