"""P2: backtest the rules as written, with costs, and judge them against the
plan's gate. No parameter is tuned here (that would be P3, and tuning on the
same data that judges the result is exactly the over-fitting the video warns
about).

Runs:
- account : whole MGC contracts on a $10k account (what a real account could do)
- r       : fractional size, every signal measured in R  <- the gate is judged here
- limit   : same, entering with a limit at the gap middle instead of next open
- cost0/2 : the "r" run with no costs / doubled costs (how much do costs matter?)
"""

from __future__ import annotations

import copy
import math
from datetime import datetime, timezone
from typing import Any

from . import backtest, report
from .config import Config
from .models import Candle


def _year(ts: int) -> int:
    return datetime.fromtimestamp(ts, tz=timezone.utc).year


def _group(trades: list[backtest.Trade], key) -> dict[str, dict[str, float]]:
    out: dict[str, list[float]] = {}
    for t in trades:
        if t.exit_reason != "open_at_end":
            out.setdefault(str(key(t)), []).append(t.r)
    return {k: {"trades": len(rs), "win_rate": sum(r > 0 for r in rs) / len(rs),
                "expectancy_r": sum(rs) / len(rs), "total_r": sum(rs)}
            for k, rs in sorted(out.items())}


def _variant(cfg: Config, fractional: bool = True, entry: str = "next_open", cost_x: float = 1.0) -> Config:
    c = copy.deepcopy(cfg)
    # Freeze the tight-stop filter at its base-cost dollar value: otherwise changing
    # costs would also change WHICH setups are traded and the comparison is moot.
    if c.risk.min_risk_usd <= 0:
        c.risk.min_risk_usd = c.risk.min_risk_to_cost * cfg.costs.round_trip_usd()
    c.risk.fractional = fractional
    c.strategy.entry_mode = entry
    c.costs.spread *= cost_x
    c.costs.slippage *= cost_x
    c.costs.commission_per_side *= cost_x
    return c


def study(candles: list[Candle], cfg: Config) -> dict[str, Any]:
    runs = {
        "account": _variant(cfg, fractional=False),
        "r": _variant(cfg),
        "limit": _variant(cfg, entry="limit_mid"),
        "cost0": _variant(cfg, cost_x=0.0),
        "cost2": _variant(cfg, cost_x=2.0),
    }
    out: dict[str, Any] = {"config": cfg.to_dict(), "runs": {}}
    for name, c in runs.items():
        res = backtest.run(candles, c, keep_events=name in ("r", "limit"))
        s = report.summarize(res, mc=name in ("r", "limit"))
        entry: dict[str, Any] = {"summary": s, "gate": report.gate(s)}
        if name == "limit":
            entry["limit_not_filled"] = res.skips.get("limit_not_filled", 0)
        if name in ("r", "limit"):
            entry["by_year"] = _group(res.trades, lambda t: _year(t.entry_ts))
            entry["by_side"] = _group(res.trades, lambda t: t.side)
            entry["by_exit"] = s["exits"]
        out["runs"][name] = entry
    return out


def _f(x: float, fmt: str) -> str:
    return "-" if isinstance(x, float) and math.isnan(x) else format(x, fmt)


def markdown(rep: dict[str, Any], name: str) -> str:
    R = rep["runs"]
    labels = {
        "account": "실계좌 ($10k, MGC 정수 계약)",
        "r": "**규칙 측정 (R, 기준)**",
        "limit": "지정가 진입 (빈칸 중간)",
        "cost0": "비용 0 (참고)",
        "cost2": "비용 2배",
    }
    lines = [f"# P2 백테스트 — {name}", "",
             f"기간: {R['r']['summary']['period']} · 15분봉 {R['r']['summary']['bars']:,}개 · 파라미터 조정 없음 (기본값 그대로)",
             "", "## 실행별 요약", "",
             "| 실행 | 거래 | 승률 | 손익분기 | 기대값 (95% 구간) | 합계 | PF | 최장연패 | 최대낙폭 | P2 기준 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for k, lab in labels.items():
        s, g = R[k]["summary"], R[k]["gate"]
        lines.append(
            f"| {lab} | {s['trades']} | {_f(s['win_rate'], '.1%')} | {_f(s['breakeven_win_rate'], '.1%')} | "
            f"{s['expectancy_r']:+.3f}R ({_f(s['expectancy_ci95'][0], '+.2f')} ~ {_f(s['expectancy_ci95'][1], '+.2f')}) | {s['total_r']:+.1f}R | {_f(s['profit_factor'], '.2f')} | "
            f"{s['max_loss_streak']} | {s['max_drawdown_r']:.1f}R | {'통과' if g['passed'] else '미달'} |")
    acct = R["account"]["summary"]
    lines += ["", f"실계좌 실행 최종 자산: ${acct['final_equity']:,.0f} (시작 $10,000)",
              f"지정가 진입: 신호 {R['limit']['summary']['signals']}건 중 {R['limit'].get('limit_not_filled', 0)}건 미체결", ""]

    for k in ("r", "limit"):
        lines += [f"## {labels[k].strip('*')} — 연도별", "",
                  "| 연도 | 거래 | 승률 | 기대값 | 합계 |", "|---|---:|---:|---:|---:|"]
        for y, v in R[k]["by_year"].items():
            lines.append(f"| {y} | {v['trades']} | {v['win_rate']:.1%} | {v['expectancy_r']:+.3f}R | {v['total_r']:+.1f}R |")
        lines += ["", "| 방향 | 거래 | 승률 | 기대값 | 합계 |", "|---|---:|---:|---:|---:|"]
        for sd, v in R[k]["by_side"].items():
            lines.append(f"| {'매수' if sd == 'long' else '매도'} | {v['trades']} | {v['win_rate']:.1%} | "
                         f"{v['expectancy_r']:+.3f}R | {v['total_r']:+.1f}R |")
        mc = R[k]["summary"].get("monte_carlo")
        if mc:
            lines += ["", f"몬테카를로(거래 순서 섞기 2,000회): 최대낙폭 중앙 {mc['dd_r_p50']:.1f}R, "
                          f"최악 5% {mc['dd_r_p95']:.1f}R · 최장연패 중앙 {mc['streak_p50']}, 최악 5% {mc['streak_p95']}"]
        lines.append("")

    sk = R["r"]["summary"]["skips"]
    lines += ["## 거절된 자리 (규칙 측정 실행)", "", "| 사유 | 건수 |", "|---|---:|"]
    lines += [f"| {k} | {v:,} |" for k, v in sk.items()]
    lines += ["", "## P2 기준 (규칙 측정 실행)", ""]
    for k, ok in R["r"]["gate"]["checks"].items():
        lines.append(f"- [{'x' if ok else ' '}] {k}")
    return "\n".join(lines) + "\n"
