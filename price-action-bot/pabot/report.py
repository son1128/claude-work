"""Summary statistics for a backtest, in R multiples and USD."""

from __future__ import annotations

import math
import random
from datetime import datetime, timezone
from typing import Any

from .backtest import Result


def _date(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d") if ts else "-"


def _ci(rs: list[float]) -> tuple[float, float]:
    n = len(rs)
    if n < 2:
        return (math.nan, math.nan)
    m = sum(rs) / n
    sd = math.sqrt(sum((r - m) ** 2 for r in rs) / (n - 1))
    h = 1.96 * sd / math.sqrt(n)
    return (m - h, m + h)


def max_streak(rs: list[float]) -> int:
    best = cur = 0
    for r in rs:
        cur = cur + 1 if r < 0 else 0
        best = max(best, cur)
    return best


def max_drawdown_r(rs: list[float]) -> float:
    peak = eq = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    return dd


def monte_carlo(rs: list[float], runs: int = 2000, seed: int = 7) -> dict[str, float]:
    """Reshuffle the trade order to see how bad streaks and drawdowns can get
    with the same trades. Returns the 50th and 95th percentile."""
    if len(rs) < 2:
        return {}
    rng = random.Random(seed)
    dds, sts = [], []
    xs = list(rs)
    for _ in range(runs):
        rng.shuffle(xs)
        dds.append(max_drawdown_r(xs))
        sts.append(max_streak(xs))
    dds.sort()
    sts.sort()
    return {
        "dd_r_p50": dds[runs // 2],
        "dd_r_p95": dds[int(runs * 0.05)],  # more negative = worse
        "streak_p50": sts[runs // 2],
        "streak_p95": sts[int(runs * 0.95)],
    }


def summarize(res: Result, mc: bool = True) -> dict[str, Any]:
    closed = [t for t in res.trades if t.exit_reason != "open_at_end"]
    rs = [t.r for t in closed]
    n = len(rs)
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    avg_w = sum(wins) / len(wins) if wins else 0.0
    avg_l = sum(losses) / len(losses) if losses else 0.0
    out: dict[str, Any] = {
        "period": f"{_date(res.first_ts)} ~ {_date(res.last_ts)}",
        "bars": res.bars,
        "trades": n,
        "win_rate": len(wins) / n if n else 0.0,
        "avg_win_r": avg_w,
        "avg_loss_r": avg_l,
        "expectancy_r": sum(rs) / n if n else 0.0,
        # normal-approximation 95% interval of the mean R: is it even distinguishable from 0?
        "expectancy_ci95": _ci(rs),
        "total_r": sum(rs),
        # win rate needed to break even with the ACTUAL average win/loss (costs included)
        "breakeven_win_rate": (-avg_l / (avg_w - avg_l)) if wins and losses else math.nan,
        "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else math.nan,
        "max_loss_streak": max_streak(rs),
        "max_drawdown_r": max_drawdown_r(rs),
        "final_equity": res.final_equity,
        "streak_halts": res.halts,
        "exits": {k: sum(1 for t in closed if t.exit_reason == k) for k in ("target", "stop", "stop_gap")},
        "skips": dict(sorted(res.skips.items(), key=lambda kv: -kv[1])),
        "signals": sum(1 for e in res.events if e.kind == "signal"),
    }
    if mc and n >= 2:
        out["monte_carlo"] = monte_carlo(rs)
    return out


def gate(s: dict[str, Any], min_trades: int = 200, min_exp: float = 0.1, margin: float = 0.03) -> dict[str, Any]:
    """P2 pass criteria from the plan. Informational in P1."""
    be = s.get("breakeven_win_rate", math.nan)
    checks = {
        f"trades >= {min_trades}": s["trades"] >= min_trades,
        f"expectancy >= +{min_exp}R (costs in)": s["expectancy_r"] >= min_exp,
        f"win rate >= breakeven + {margin:.0%}": (not math.isnan(be)) and s["win_rate"] >= be + margin,
    }
    return {"checks": checks, "passed": all(checks.values())}


def format_text(s: dict[str, Any], g: dict[str, Any] | None = None) -> str:
    pct = lambda x: "-" if isinstance(x, float) and math.isnan(x) else f"{x:.1%}"  # noqa: E731
    lines = [
        f"기간            {s['period']}  ({s['bars']:,} bars)",
        f"신호 / 거래     {s['signals']} / {s['trades']}",
        f"승률            {pct(s['win_rate'])}   (손익분기 {pct(s['breakeven_win_rate'])}, 실제 평균 손익 기준)",
        f"평균 이익/손실  {s['avg_win_r']:+.2f}R / {s['avg_loss_r']:+.2f}R",
        f"기대값          {s['expectancy_r']:+.3f}R / 거래   (95% 구간 {s['expectancy_ci95'][0]:+.2f} ~ {s['expectancy_ci95'][1]:+.2f}, 합계 {s['total_r']:+.1f}R)",
        f"Profit factor   {s['profit_factor']:.2f}" if not math.isnan(s["profit_factor"]) else "Profit factor   -",
        f"최장 연패       {s['max_loss_streak']}   최대 낙폭 {s['max_drawdown_r']:.1f}R   연패 정지 {s['streak_halts']}회",
        f"최종 자산       ${s['final_equity']:,.0f}",
        f"청산 사유       {s['exits']}",
    ]
    mc = s.get("monte_carlo")
    if mc:
        lines.append(
            f"몬테카를로      낙폭 중앙 {mc['dd_r_p50']:.1f}R / 최악5% {mc['dd_r_p95']:.1f}R, "
            f"연패 중앙 {mc['streak_p50']} / 최악5% {mc['streak_p95']}"
        )
    lines.append("거절(참은 자리) " + ", ".join(f"{k} {v}" for k, v in s["skips"].items()))
    if g:
        lines.append("P2 기준          " + ("통과" if g["passed"] else "미달"))
        for k, ok in g["checks"].items():
            lines.append(f"  [{'x' if ok else ' '}] {k}")
    return "\n".join(lines)
