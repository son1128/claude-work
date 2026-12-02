"""Command line.

python -m pabot fetch binance --symbol PAXGUSDT --minutes 15 --days 730
python -m pabot fetch dukascopy --symbol XAUUSD --start 2025-01-01 --end 2025-07-01
python -m pabot fetch histdata --years 2021:2025 --months 2026-01:2026-11
python -m pabot fetch ibkr --port 7497 --months-back 24   # on the PC running TWS / IB Gateway
python -m pabot backtest data/XAUUSD_15m.csv [-c config.toml] [--json] [--fractional]
python -m pabot review   data/XAUUSD_15m.csv [-c config.toml] [--out data/review.html]
python -m pabot p2       data/XAUUSD_15m.csv            # the full P2 study + report

Bars at or after [general] holdout_from are cut off unless --unlock-holdout
(the plan keeps the last year untouched until P3 is finished).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timezone

from . import backtest, config, data, p2, report, review


def _load_ltf(path: str, cfg: config.Config, unlock: bool = False) -> list:
    candles = data.load_csv(path)
    if not candles:
        sys.exit(f"no candles in {path}")
    span = candles[1].ts - candles[0].ts if len(candles) > 1 else 0
    if span and span < cfg.strategy.ltf_minutes * 60:
        candles = data.resample(candles, cfg.strategy.ltf_minutes)
    if cfg.holdout_from and not unlock:
        cut = int(datetime.fromisoformat(cfg.holdout_from).replace(tzinfo=timezone.utc).timestamp())
        kept = [c for c in candles if c.ts < cut]
        if len(kept) < len(candles):
            print(f"[보관 구간 잠금] {cfg.holdout_from} 이후 {len(candles) - len(kept):,}개 봉 제외 "
                  f"(P3 전에는 열지 않음, --unlock-holdout)", file=sys.stderr)
        candles = kept
        if not candles:
            sys.exit("all bars are inside the holdout period")
    return candles


def _months(spec: str) -> list[str]:
    a, b = spec.split(":")
    y, m = map(int, a.split("-"))
    y2, m2 = map(int, b.split("-"))
    out = []
    while (y, m) <= (y2, m2):
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pabot")
    p.add_argument("-c", "--config", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="download candles to CSV")
    f.add_argument("source", choices=["binance", "dukascopy", "histdata", "ibkr"])
    f.add_argument("--port", type=int, default=7497, help="ibkr: TWS paper 7497, Gateway paper 4002")
    f.add_argument("--months-back", type=int, default=24, help="ibkr: how far back")
    f.add_argument("--years", default=None, help="histdata: 2021:2025")
    f.add_argument("--months", default=None, help="histdata, current year: 2026-01:2026-11")
    f.add_argument("--symbol", default=None)
    f.add_argument("--minutes", type=int, default=15, help="binance interval / resample target")
    f.add_argument("--days", type=int, default=365)
    f.add_argument("--start", default=None, help="YYYY-MM-DD (dukascopy)")
    f.add_argument("--end", default=None, help="YYYY-MM-DD, exclusive (dukascopy)")
    f.add_argument("--out", default=None)

    for name in ("backtest", "review", "p2"):
        s = sub.add_parser(name)
        s.add_argument("csv")
        s.add_argument("--unlock-holdout", action="store_true", help="include the holdout period (P3 only)")
        s.add_argument("--fractional", action="store_true",
                       help="research: fractional contracts so every signal is measured in R")
        if name == "backtest":
            s.add_argument("--json", action="store_true", help="also write data/backtest-*.json")
        elif name == "review":
            s.add_argument("--out", default=None)
            s.add_argument("--signals", type=int, default=30)
            s.add_argument("--skips", type=int, default=20)

    a = p.parse_args(argv)
    cfg = config.load(a.config)
    os.makedirs(cfg.data_dir, exist_ok=True)

    if a.cmd == "fetch":
        if a.source == "binance":
            sym = a.symbol or "PAXGUSDT"
            end = int(time.time()) // 60 * 60
            candles = data.fetch_binance(sym, a.minutes, end - a.days * 86400, end)
        elif a.source == "ibkr":
            from . import ibkr
            sym = a.symbol or "MGC"
            candles = data.resample(ibkr.fetch(port=a.port, months_back=a.months_back, symbol=sym), a.minutes)
        elif a.source == "histdata":
            sym = a.symbol or "XAUUSD"
            periods = []
            if a.years:
                y1, y2 = map(int, a.years.split(":"))
                periods += [str(y) for y in range(y1, y2 + 1)]
            if a.months:
                periods += _months(a.months)
            if not periods:
                sys.exit("give --years and/or --months")
            raw = data.fetch_histdata(sym, periods, os.path.join(cfg.data_dir, "cache"))
            candles = data.resample(raw, a.minutes)
        else:
            sym = a.symbol or "XAUUSD"
            end_d = date.fromisoformat(a.end) if a.end else date.today()
            start_d = date.fromisoformat(a.start) if a.start else date.fromordinal(end_d.toordinal() - a.days)
            raw = data.fetch_dukascopy(sym, start_d, end_d, os.path.join(cfg.data_dir, "cache"))
            candles = data.resample(raw, a.minutes)
        out = a.out or os.path.join(cfg.data_dir, f"{sym}_{a.minutes}m.csv")
        data.save_csv(out, candles)
        print(f"{len(candles):,} bars -> {out}")
        return 0

    candles = _load_ltf(a.csv, cfg, a.unlock_holdout)
    base = os.path.splitext(os.path.basename(a.csv))[0]
    if a.cmd == "p2":
        rep = p2.study(candles, cfg)
        md = p2.markdown(rep, base)
        for ext, body in (("json", json.dumps(rep, ensure_ascii=False, indent=1)), ("md", md)):
            with open(os.path.join(cfg.data_dir, f"p2-{base}.{ext}"), "w", encoding="utf-8") as fh:
                fh.write(body)
        print(md)
        print(f"-> {cfg.data_dir}/p2-{base}.md / .json")
        return 0
    if a.fractional:
        cfg.risk.fractional = True
    res = backtest.run(candles, cfg)
    if a.cmd == "backtest":
        s = report.summarize(res)
        g = report.gate(s)
        print(report.format_text(s, g))
        if a.json:
            path = os.path.join(cfg.data_dir, f"backtest-{base}{'-frac' if a.fractional else ''}.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"config": cfg.to_dict(), "summary": s, "gate": g,
                           "trades": [t.to_dict() for t in res.trades]}, fh, ensure_ascii=False, indent=1)
            print(f"-> {path}")
        return 0

    out = a.out or os.path.join(cfg.data_dir, f"review-{base}.html")
    page = review.build(candles, res, f"{base} · 3가지 질문 검수", a.signals, a.skips)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
