"""Typed configuration loaded from TOML (stdlib tomllib, Python 3.11+).

Every tunable number of the strategy lives here so that a backtest records
exactly which rules produced it. Keep the tunable set small (see README:
"과최적화를 막는 원칙").
"""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field, fields
from typing import Any


@dataclass
class StrategyConfig:
    htf_minutes: int = 240  # question 1: direction timeframe
    ltf_minutes: int = 15  # question 2: entry timeframe
    swing_n_htf: int = 3  # TUNABLE: fractal half-width on HTF
    swing_n_ltf: int = 3  # TUNABLE: fractal half-width on LTF
    atr_len: int = 14
    fvg_min_atr: float = 0.3  # TUNABLE: ignore gaps smaller than this * ATR
    reaction_bars: int = 3  # TUNABLE: bars allowed after first touch
    fvg_max_age_bars: int = 96  # armed gap expires after this many LTF bars
    stop_buffer_atr: float = 0.1  # TUNABLE: stop = gap far edge - buffer * ATR
    rr: float = 3.0  # target = entry + rr * risk
    entry_mode: str = "next_open"  # next_open (market) | limit_mid (limit at the gap middle)
    limit_valid_bars: int = 4  # limit_mid: cancel if not filled within this many bars
    allow_short: bool = True


@dataclass
class CostConfig:
    """Costs in PRICE units per unit plus commission in USD per contract.

    Defaults approximate CME Micro Gold (MGC): 10 oz, tick 0.10 = $1.
    Check IBKR's current commission schedule before relying on them.
    """

    multiplier: float = 10.0
    tick: float = 0.1
    spread: float = 0.1  # full bid/ask spread, paid half on entry, half on exit
    slippage: float = 0.1  # extra adverse fill on market orders (entry, stop)
    commission_per_side: float = 1.0  # USD per contract per side

    def round_trip_usd(self) -> float:
        return (self.spread + 2 * self.slippage) * self.multiplier + 2 * self.commission_per_side


@dataclass
class RiskConfig:
    starting_equity: float = 10_000.0
    risk_pct: float = 0.005  # 0.5% of equity per trade
    daily_loss_limit_r: float = 2.0  # stop for the UTC day after -2R
    max_loss_streak: int = 6  # halt after this many losses in a row
    min_risk_to_cost: float = 8.0  # risk $ per contract must be >= this * round-trip cost
    min_risk_usd: float = 0.0  # absolute floor instead (used by P2 so cost variants trade the same setups)
    max_positions: int = 1
    # Research only: allow fractional contracts so every signal is measured in R
    # even when the account is too small for 1 contract. Never for paper/live.
    fractional: bool = False
    # Entry blackout: (weekday 0=Mon, "HH:MM" UTC from, "HH:MM" UTC to)
    blackout: list[list[Any]] = field(
        default_factory=lambda: [[4, "20:00", "23:59"], [5, "00:00", "23:59"], [6, "00:00", "23:59"]]
    )
    news_file: str = ""  # optional CSV of UTC event times: "2026-12-10T13:30"
    news_window_min: int = 30


@dataclass
class Config:
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    costs: CostConfig = field(default_factory=CostConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    mode: str = "paper"  # paper | live  (live is gated, see execution.py)
    data_dir: str = "data"
    holdout_from: str = "2026-01-01"  # bars from here on are locked until P3 ("" = off)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _fill(cls: type, raw: dict[str, Any]) -> Any:
    names = {f.name for f in fields(cls)}
    unknown = set(raw) - names
    if unknown:
        raise ValueError(f"unknown {cls.__name__} keys: {sorted(unknown)}")
    return cls(**raw)


def load(path: str | None) -> Config:
    if not path:
        return Config()
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    general = raw.get("general", {})
    return Config(
        strategy=_fill(StrategyConfig, raw.get("strategy", {})),
        costs=_fill(CostConfig, raw.get("costs", {})),
        risk=_fill(RiskConfig, raw.get("risk", {})),
        mode=general.get("mode", "paper"),
        data_dir=general.get("data_dir", "data"),
        holdout_from=general.get("holdout_from", "2026-01-01"),
    )
