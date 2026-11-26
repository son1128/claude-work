"""Download ZILUSDT USDⓈ-M perpetual 5m klines from Binance's public archive.

Uses data.binance.vision daily zip files (fapi.binance.com is geo-blocked in
some regions). Output: data/ZILUSDT_5m.csv (gitignored).

    python fetch_data.py --days 90 [--end 2026-11-25] [--symbol ZILUSDT]
"""
import argparse
import csv
import datetime as dt
import io
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile

BASE = "https://data.binance.vision/data/futures/um/daily/klines/{s}/5m/{s}-5m-{d}.zip"
HERE = os.path.dirname(os.path.abspath(__file__))


def fetch_day(symbol, day, retries=4):
    url = BASE.format(s=symbol, d=day.isoformat())
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                raw = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if attempt == retries - 1:
                raise
        except urllib.error.URLError:
            if attempt == retries - 1:
                raise
        time.sleep(2 ** attempt)
    z = zipfile.ZipFile(io.BytesIO(raw))
    rows = list(csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]), "utf-8")))
    if rows and not rows[0][0].isdigit():
        rows = rows[1:]  # header present in newer files
    return [r[:6] for r in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="ZILUSDT")
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--end", default=None, help="last UTC day (default: yesterday)")
    a = ap.parse_args()
    end = dt.date.fromisoformat(a.end) if a.end else dt.datetime.utcnow().date() - dt.timedelta(days=1)
    rows, missing = [], []
    for i in range(a.days - 1, -1, -1):
        day = end - dt.timedelta(days=i)
        got = fetch_day(a.symbol, day)
        if got is None:
            missing.append(day.isoformat())
            continue
        rows.extend(got)
    rows.sort(key=lambda r: int(r[0]))
    os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
    out = os.path.join(HERE, "data", f"{a.symbol}_5m.csv")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_time", "open", "high", "low", "close", "volume"])
        w.writerows(rows)
    print(f"{len(rows)} bars -> {out}")
    if missing:
        print("missing days:", ", ".join(missing), file=sys.stderr)


if __name__ == "__main__":
    main()
