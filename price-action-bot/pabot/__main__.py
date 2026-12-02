"""Command line.

python -m pabot fetch binance --symbol PAXGUSDT --minutes 15 --days 730
python -m pabot fetch dukascopy --symbol XAUUSD --start 2025-01-01 --end 2025-07-01
python -m pabot backtest data/PAXGUSDT_15m.csv [-c config.toml] [--json]
python -m pabot review   data/PAXGUSDT_15m.csv [-c config.toml] [--out data/review.html]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date

from . import backtest, config, data, report, review


def _load_ltf(path: str, cfg: config.Config) -> list:
    candles = data.load_csv(path)
    if not candles:
        sys.exit(f"no candles in {path}")
    span = candles[1].ts - candles[0].ts if len(candles) > 1 else 0
    if span and span < cfg.strategy.ltf_minutes * 60:
        candles = data.resample(candles, cfg.strategy.ltf_minutes)
    return candles


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pabot")
    p.add_argument("-c", "--config", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="download candles to CSV")
    f.add_argument("source", choices=["binance", "dukascopy"])
    f.add_argument("--symbol", default=None)
    f.add_argument("--minutes", type=int, default=15, help="binance interval / resample target")
    f.add_argument("--days", type=int, default=365)
    f.add_argument("--start", default=None, help="YYYY-MM-DD (dukascopy)")
    f.add_argument("--end", default=None, help="YYYY-MM-DD, exclusive (dukascopy)")
    f.add_argument("--out", default=None)

    for name in ("backtest", "review"):
        s = sub.add_parser(name)
        s.add_argument("csv")
        s.add_argument("--fractional", action="store_true",
                       help="research: fractional contracts so every signal is measured in R")
        if name == "backtest":
            s.add_argument("--json", action="store_true", help="also write data/backtest-*.json")
        else:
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

    if a.fractional:
        cfg.risk.fractional = True
    candles = _load_ltf(a.csv, cfg)
    res = backtest.run(candles, cfg)
    if a.cmd == "backtest":
        s = report.summarize(res)
        g = report.gate(s)
        print(report.format_text(s, g))
        if a.json:
            base = os.path.splitext(os.path.basename(a.csv))[0]
            path = os.path.join(cfg.data_dir, f"backtest-{base}{'-frac' if a.fractional else ''}.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"config": cfg.to_dict(), "summary": s, "gate": g,
                           "trades": [t.to_dict() for t in res.trades]}, fh, ensure_ascii=False, indent=1)
            print(f"-> {path}")
        return 0

    base = os.path.splitext(os.path.basename(a.csv))[0]
    out = a.out or os.path.join(cfg.data_dir, f"review-{base}.html")
    page = review.build(candles, res, f"{base} · 3가지 질문 검수", a.signals, a.skips)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
