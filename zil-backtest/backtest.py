"""Backtest of the L1/S1/L2/S2 rule set on ZILUSDT perpetual 5m bars.

Execution model (deliberately conservative):
  * Signals are evaluated on a closed 5m bar; entries fill at the NEXT bar's open
    (+ MKT_SLIP ticks, default 0).
  * Every fill pays the taker fee (0.05%), including take-profits.
  * Stop / break-even / trailing stops fill at stop price - STOP_SLIP ticks
    (default 2) against us, or at the open minus slip when the bar gaps through.
  * intrabar="pessimistic" (default): within one bar the stop is assumed to hit
    BEFORE any take-profit, and after a take-profit moves the stop inside the
    same bar the new stop is re-checked against that bar's low/high.
    intrabar="optimistic" is reported alongside as the upper bound.

Run:  python backtest.py            (needs data/ZILUSDT_5m.csv from fetch_data.py)
Writes RESULTS.md next to this file and data/trades_base.csv.
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
TICK = 1e-6  # ZILUSDT perp price tick (confirmed from the kline data)

BASE = dict(
    stop_ticks=9,        # minimum stop distance in ticks (sensitivity: 6/9/12)
    srsi_thr=25,         # Stoch RSI cross threshold: long K_prev<thr, short K_prev>100-thr
    fee=0.0005,          # taker fee per fill
    stop_slip=2,         # ticks of adverse slippage on every stop fill
    mkt_slip=0,          # ticks of adverse slippage on next-open market fills
    equity0=1000.0,
    risk=0.005,          # risk per trade (S1 uses half)
    lev_cap=3.0,
    tp1_r=1.0, tp1_frac=0.4,
    tp2_r=1.8, tp2_frac=0.3,
    trail_atr=2.0,
    time_stop_bars=12, time_stop_r=0.5,
    retest_bars=6,
    range_len=144,
    intrabar="pessimistic",  # or "optimistic" (TP before stop inside a bar)
)
SETUPS = ("L1", "S1", "L2", "S2")


# ---------------------------------------------------------------- indicators
def rma(s, n):
    return s.ewm(alpha=1.0 / n, adjust=False).mean()


def indicators(df):
    o, h, l, c, v = (df[k] for k in ("open", "high", "low", "close", "volume"))
    x = pd.DataFrame(index=df.index)
    x["ema_l"] = c.ewm(span=200, adjust=False).mean()
    x["ema_slope"] = x["ema_l"] - x["ema_l"].shift(12)

    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    x["atr"] = rma(tr, 14)

    # Stoch RSI (3,3,14,14)
    d = c.diff()
    rsi = 100 - 100 / (1 + rma(d.clip(lower=0), 14) / rma((-d).clip(lower=0), 14))
    lo, hi = rsi.rolling(14).min(), rsi.rolling(14).max()
    st = 100 * (rsi - lo) / (hi - lo).replace(0, np.nan)
    x["k"] = st.rolling(3).mean()
    x["d"] = x["k"].rolling(3).mean()

    # "Stoch_MTM 10 3 10 5" approximated as Stochastic Momentum Index:
    # length 10, double-EMA smoothing 3, signal EMA 10, levels +/-40.
    hh, ll = h.rolling(10).max(), l.rolling(10).min()
    e2 = lambda s: s.ewm(span=3, adjust=False).mean().ewm(span=3, adjust=False).mean()
    x["smi"] = 200 * e2(c - (hh + ll) / 2) / e2(hh - ll).replace(0, np.nan)
    x["smi_sig"] = x["smi"].ewm(span=10, adjust=False).mean()

    # DMI / ADX (14,14), Wilder
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    x["pdi"] = 100 * rma(pdm, 14) / x["atr"]
    x["mdi"] = 100 * rma(mdm, 14) / x["atr"]
    dx = 100 * (x["pdi"] - x["mdi"]).abs() / (x["pdi"] + x["mdi"]).replace(0, np.nan)
    x["adx"] = rma(dx, 14)

    # Ichimoku (3,13,26) lines without forward displacement (no lookahead)
    mid = lambda n: (h.rolling(n).max() + l.rolling(n).min()) / 2
    ten, kij = mid(3), mid(13)
    x["ichi_max"] = pd.concat([ten, kij, (ten + kij) / 2, mid(26)], axis=1).max(axis=1)

    x["vol_sma"] = v.rolling(20).mean()
    return x


def signals(df, x, p):
    """Boolean setup triggers on each closed bar (no lookahead)."""
    o, h, l, c, v = (df[k] for k in ("open", "high", "low", "close", "volume"))
    n = p["range_len"]
    HI = h.rolling(n).max().shift(1)
    LO = l.rolling(n).min().shift(1)
    RNG = HI - LO
    thr = p["srsi_thr"]
    k, d, kp, dp = x["k"], x["d"], x["k"].shift(), x["d"].shift()
    srsi_up = (k > d) & (kp <= dp) & (kp < thr)
    srsi_dn = (k < d) & (kp >= dp) & (kp > 100 - thr)
    s, g, sp, gp = x["smi"], x["smi_sig"], x["smi"].shift(), x["smi_sig"].shift()
    smi_up = (s > g) & (sp <= gp) & (s < -40)
    smi_dn = (s < g) & (sp >= gp) & (s > 40)
    smi_up2 = smi_up | smi_up.shift(1, fill_value=False)
    smi_dn2 = smi_dn | smi_dn.shift(1, fill_value=False)
    adx, adx_up = x["adx"], x["adx"] > x["adx"].shift()
    volr = v / x["vol_sma"]

    zone = LO + 0.2 * RNG
    L1 = ((c > x["ema_l"]) & (x["ema_slope"] > 0)
          & (l.rolling(3).min() <= zone) & (c >= zone)
          & srsi_up & smi_up2 & (adx < 22) & (volr >= 1.2) & (c > o))
    wick = h - np.maximum(o, c)
    S1 = ((h >= HI - 0.2 * RNG) & (c < HI) & (wick >= 0.5 * (h - l)) & (h > l)
          & srsi_dn & smi_dn2 & (adx < 22) & (volr >= 1.2))
    L2 = ((c > HI) & (adx >= 25) & adx_up & (x["pdi"] > x["mdi"])
          & (volr >= 2.0) & (c > x["ichi_max"]))
    S2 = ((c < LO) & (c < x["ema_l"]) & (adx >= 22) & adx_up
          & (x["mdi"] > x["pdi"]) & (volr >= 1.5))
    out = pd.DataFrame({"L1": L1, "S1": S1, "L2": L2, "S2": S2}).fillna(False)
    out["HI"], out["LO"] = HI, LO
    return out


# ---------------------------------------------------------------- simulator
class Sim:
    def __init__(self, df, x, sig, p, enabled):
        self.df, self.x, self.sig, self.p, self.enabled = df, x, sig, p, enabled
        self.O, self.H, self.L, self.C = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
        self.atr = x["atr"].to_numpy()
        self.t = pd.to_datetime(df["open_time"], unit="ms")
        self.day = self.t.dt.floor("D").to_numpy()
        self.week = self.t.dt.to_period("W-SUN").astype(str).to_numpy()

    # --- helpers
    def fill(self, pos, qty, px, why):
        fee = qty * px * self.p["fee"]
        pos["pnl"] += pos["dir"] * qty * (px - pos["entry"]) - fee
        pos["qty_left"] -= qty
        pos["exits"].append(why)

    def stop_px(self, pos, i):
        slip = self.p["stop_slip"] * TICK
        if pos["dir"] > 0:
            return min(self.O[i], pos["sl"]) - slip if self.O[i] <= pos["sl"] else pos["sl"] - slip
        return max(self.O[i], pos["sl"]) + slip if self.O[i] >= pos["sl"] else pos["sl"] + slip

    def stop_hit(self, pos, i):
        return self.L[i] <= pos["sl"] if pos["dir"] > 0 else self.H[i] >= pos["sl"]

    def manage_bar(self, pos, i):
        """Intrabar stop/TP handling. Returns True if the position is closed."""
        p, D = self.p, pos["dir"]
        pess = p["intrabar"] == "pessimistic"
        if pess and self.stop_hit(pos, i):
            self.fill(pos, pos["qty_left"], self.stop_px(pos, i), "SL" if not pos["tp1"] else "TRAIL")
            return True
        took = False
        for lvl, frac, key in (("tp1_px", p["tp1_frac"], "tp1"), ("tp2_px", p["tp2_frac"], "tp2")):
            if pos[key]:
                continue
            reached = self.H[i] >= pos[lvl] if D > 0 else self.L[i] <= pos[lvl]
            if not reached:
                break
            self.fill(pos, pos["qty0"] * frac, pos[lvl], key.upper())
            pos[key] = True
            took = True
            if key == "tp1":  # break-even + 2 ticks
                be = pos["entry"] + D * 2 * TICK
                pos["sl"] = max(pos["sl"], be) if D > 0 else min(pos["sl"], be)
            else:             # lock TP1
                pos["sl"] = max(pos["sl"], pos["tp1_px"]) if D > 0 else min(pos["sl"], pos["tp1_px"])
            if pess and self.stop_hit(pos, i):  # conservative same-bar re-check
                self.fill(pos, pos["qty_left"], pos["sl"] - D * p["stop_slip"] * TICK, "BE/LOCK")
                return True
        if not pess and not took and self.stop_hit(pos, i):
            # optimistic: a bar that paid a TP is assumed not to have hit the stop
            self.fill(pos, pos["qty_left"], self.stop_px(pos, i), "SL" if not pos["tp1"] else "TRAIL")
            return True
        return False

    def run(self):
        p, x = self.p, self.x
        sigs = {k: self.sig[k].to_numpy() for k in SETUPS}
        HIa, LOa = self.sig["HI"].to_numpy(), self.sig["LO"].to_numpy()
        equity, peak, mdd = p["equity0"], p["equity0"], 0.0
        pos, sched, pending, trades = None, None, [], []
        day_start = week_start = equity
        cur_day = cur_week = None
        consec, cooldown_until, day_block, week_block, lock_until = 0, -1, False, False, -1
        start = 300
        N = len(self.C)
        for i in range(start, N):
            # ---- new day / week bookkeeping (mark equity at bar open)
            mark_open = equity + (pos["dir"] * pos["qty_left"] * (self.O[i] - pos["entry"]) if pos else 0.0)
            if self.day[i] != cur_day:
                cur_day, day_start, day_block, consec = self.day[i], mark_open, False, 0
            if self.week[i] != cur_week:
                cur_week, week_start, week_block = self.week[i], mark_open, False

            # ---- scheduled action at this bar's open
            if sched is not None:
                kind, payload = sched
                sched = None
                if kind == "exit" and pos:
                    px = self.O[i] - pos["dir"] * p["mkt_slip"] * TICK
                    self.fill(pos, pos["qty_left"], px, payload)
                    equity, consec = self._close(pos, equity, trades, consec)
                    if pos["pnl"] < 0 and consec >= 3:
                        cooldown_until = i + 12
                    if consec >= 5:
                        day_block = True
                    pos = None
                elif kind == "enter" and pos is None:
                    pos = self._open(payload, i, equity)

            if pos is not None:
                if pos.get("bar0") is None:
                    pos["bar0"] = i
                if self.manage_bar(pos, i):
                    equity, consec = self._close(pos, equity, trades, consec)
                    if trades[-1]["pnl"] < 0 and consec >= 3:
                        cooldown_until = i + 12
                    if consec >= 5:
                        day_block = True
                    pos = None

            # ---- close-of-bar updates
            mark = equity + (pos["dir"] * pos["qty_left"] * (self.C[i] - pos["entry"]) if pos else 0.0)
            peak = max(peak, mark)
            mdd = max(mdd, 1 - mark / peak)
            dd_day = mark / day_start - 1
            if pos is not None:
                D = pos["dir"]
                pos["mfe"] = max(pos["mfe"], D * ((self.H[i] if D > 0 else self.L[i]) - pos["entry"]))
                if pos["tp1"]:
                    if D > 0:
                        pos["hc"] = max(pos["hc"], self.C[i])
                        pos["sl"] = max(pos["sl"], pos["hc"] - p["trail_atr"] * self.atr[i])
                    else:
                        pos["hc"] = min(pos["hc"], self.C[i])
                        pos["sl"] = min(pos["sl"], pos["hc"] + p["trail_atr"] * self.atr[i])
                held = i - pos["bar0"] + 1
                if dd_day <= -0.05:
                    sched = ("exit", "DAY-5%")
                    lock_until = i + 288
                elif (not pos["tp1"] and held >= p["time_stop_bars"]
                      and pos["mfe"] < p["time_stop_r"] * pos["rdist"]):
                    sched = ("exit", "TIME")
            if dd_day <= -0.03:
                day_block = True
            if mark / week_start - 1 <= -0.08:
                week_block = True

            if i + 1 >= N:
                break
            # ---- signal generation (flat only)
            if pos is not None or sched is not None:
                pending = []
                continue
            blocked = day_block or week_block or i < cooldown_until or i < lock_until
            risk_mult = 0.5 if dd_day <= -0.02 else 1.0
            # retest confirmations for pending breakout setups
            still = []
            for pend in pending:
                if i > pend["expire"]:
                    continue
                lvl = pend["level"]
                if pend["setup"] == "L2":
                    ok = self.L[i] <= lvl and self.C[i] >= lvl
                    struct = self.L[i]
                else:
                    ok = self.H[i] >= lvl and self.C[i] <= lvl
                    struct = self.H[i]
                if ok and not blocked and sched is None:
                    sched = ("enter", self._plan(pend["setup"], i, struct, risk_mult))
                    if sched[1] is None:
                        sched = None
                elif not ok:
                    still.append(pend)
            pending = still
            if sched is not None:
                pending = []
                continue
            for name in SETUPS:
                if name not in self.enabled or not sigs[name][i]:
                    continue
                if name in ("L2", "S2"):
                    lvl = HIa[i] if name == "L2" else LOa[i]
                    pending.append(dict(setup=name, level=lvl, expire=i + p["retest_bars"]))
                    continue
                if blocked:
                    continue
                if name == "L1":
                    struct = min(LOa[i], self.L[max(0, i - 11): i + 1].min())
                else:
                    struct = max(HIa[i], self.H[max(0, i - 11): i + 1].max())
                plan = self._plan(name, i, struct, risk_mult)
                if plan is not None:
                    sched = ("enter", plan)
                    break

        if pos is not None:  # mark out at the last close
            self.fill(pos, pos["qty_left"], self.C[-1], "EOD")
            equity, consec = self._close(pos, equity, trades, consec)
        return trades, equity, mdd

    def _plan(self, name, i, struct, risk_mult):
        """Stop distance is decided at signal time from structure; final prices at entry."""
        D = 1 if name[0] == "L" else -1
        buf = max(3 * TICK, 0.5 * self.atr[i])
        sl = struct - buf if D > 0 else struct + buf
        r = self.p["risk"] * risk_mult * (0.5 if name == "S1" else 1.0)
        return dict(setup=name, dir=D, sl_struct=sl, risk=r, sig_bar=i)

    def _open(self, plan, i, equity):
        p, D = self.p, plan["dir"]
        entry = self.O[i] + D * p["mkt_slip"] * TICK
        dist = D * (entry - plan["sl_struct"])
        dist = max(dist, p["stop_ticks"] * TICK)
        cost = entry * 2 * p["fee"] + (p["mkt_slip"] + p["stop_slip"]) * TICK
        if dist < 3 * cost:          # TP1 (=1R) would not cover 3x round-trip cost
            return None
        sl = entry - D * dist
        risk_usd = equity * plan["risk"]
        qty = np.floor(min(risk_usd / (dist + cost), equity * p["lev_cap"] / entry))
        if qty <= 0:
            return None
        pos = dict(setup=plan["setup"], dir=D, entry=entry, sl=sl, rdist=dist, qty0=qty,
                   qty_left=qty, risk_usd=risk_usd, pnl=-qty * entry * p["fee"], exits=[],
                   tp1=False, tp2=False, mfe=0.0, hc=entry, bar0=None, t=self.t.iloc[i],
                   tp1_px=entry + D * p["tp1_r"] * dist, tp2_px=entry + D * p["tp2_r"] * dist)
        # round targets conservatively to the tick grid
        if D > 0:
            pos["tp1_px"] = np.ceil(pos["tp1_px"] / TICK - 1e-9) * TICK
            pos["tp2_px"] = np.ceil(pos["tp2_px"] / TICK - 1e-9) * TICK
            pos["sl"] = np.floor(sl / TICK + 1e-9) * TICK
        else:
            pos["tp1_px"] = np.floor(pos["tp1_px"] / TICK + 1e-9) * TICK
            pos["tp2_px"] = np.floor(pos["tp2_px"] / TICK + 1e-9) * TICK
            pos["sl"] = np.ceil(sl / TICK - 1e-9) * TICK
        return pos

    def _close(self, pos, equity, trades, consec):
        equity += pos["pnl"]
        trades.append(dict(setup=pos["setup"], time=pos["t"], dir=pos["dir"], entry=pos["entry"],
                           stop_ticks=round(pos["rdist"] / TICK), pnl=pos["pnl"],
                           R=pos["pnl"] / pos["risk_usd"], exits="+".join(pos["exits"]),
                           equity=equity))
        consec = consec + 1 if pos["pnl"] < 0 else 0
        return equity, consec


# ---------------------------------------------------------------- reporting
def stats(trades, mdd=None):
    if not len(trades):
        return dict(n=0, win=np.nan, pf=np.nan, avgR=np.nan, totR=0.0, mdd=mdd)
    t = pd.DataFrame(trades)
    gw, gl = t.pnl[t.pnl > 0].sum(), -t.pnl[t.pnl < 0].sum()
    return dict(n=len(t), win=(t.pnl > 0).mean() * 100, pf=(gw / gl) if gl > 0 else np.inf,
                avgR=t.R.mean(), totR=t.R.sum(), mdd=mdd)


def funnel(df, p):
    """Cumulative AND pass counts for the L1 / S1 condition chains."""
    x = indicators(df)
    o, h, l, c, v = (df[k] for k in ("open", "high", "low", "close", "volume"))
    n = p["range_len"]
    HI, LO = h.rolling(n).max().shift(1), l.rolling(n).min().shift(1)
    RNG, thr = HI - LO, p["srsi_thr"]
    k, d, kp, dp = x["k"], x["d"], x["k"].shift(), x["d"].shift()
    s, g, sp, gp = x["smi"], x["smi_sig"], x["smi"].shift(), x["smi_sig"].shift()
    su = (s > g) & (sp <= gp) & (s < -40)
    sd = (s < g) & (sp >= gp) & (s > 40)
    volr, zone, wick = v / x["vol_sma"], LO + 0.2 * RNG, h - np.maximum(o, c)
    L = [("방향/위치 (L1: EMA200 위·기울기+ / S1: 박스 상단 20% 터치 후 HI 아래 종가)",
          (c > x["ema_l"]) & (x["ema_slope"] > 0), (h >= HI - 0.2 * RNG) & (c < HI)),
         ("L1: 하단 20% 터치 후 회복 / S1: 윗꼬리 ≥ 50%",
          (l.rolling(3).min() <= zone) & (c >= zone), (wick >= 0.5 * (h - l)) & (h > l)),
         (f"Stoch RSI 교차 (임계 {thr})", (k > d) & (kp <= dp) & (kp < thr),
          (k < d) & (kp >= dp) & (kp > 100 - thr)),
         ("SMI ±40 바깥 교차 (2봉 이내)", su | su.shift(1, fill_value=False),
          sd | sd.shift(1, fill_value=False)),
         ("ADX < 22", x["adx"] < 22, x["adx"] < 22),
         ("거래량 ≥ 1.2×SMA20 (L1은 양봉도)", (volr >= 1.2) & (c > o), volr >= 1.2)]
    a = b = pd.Series(True, index=df.index)
    out = []
    for lab, ca, cb in L:
        a, b = a & ca.fillna(False), b & cb.fillna(False)
        out.append((lab, int(a.sum()), int(b.sum())))
    return out


def run(df, p, enabled):
    x = indicators(df)
    sig = signals(df, x, p)
    trades, eq, mdd = Sim(df, x, sig, p, enabled).run()
    return trades, eq, mdd


def fmt(v, nd=2, pct=False):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "–"
    if v == np.inf:
        return "∞"
    return f"{v:.{nd}f}{'%' if pct else ''}"


def row(name, s, eq0=None, eq=None):
    ret = "" if eq is None else f" {fmt((eq / eq0 - 1) * 100, 2, True)} |"
    return (f"| {name} | {s['n']} | {fmt(s['win'], 1, True)} | {fmt(s['pf'])} | "
            f"{fmt(s['avgR'], 3)} | {fmt(s['totR'])} | {fmt(s['mdd'] * 100 if s['mdd'] is not None else None, 2, True)} |{ret}")


def main():
    path = os.path.join(HERE, "data", "ZILUSDT_5m.csv")
    if not os.path.exists(path):
        sys.exit("data/ZILUSDT_5m.csv missing - run fetch_data.py first")
    df = pd.read_csv(path)
    t0 = pd.to_datetime(df.open_time.iloc[0], unit="ms")
    t1 = pd.to_datetime(df.open_time.iloc[-1], unit="ms")
    out = []
    w = out.append
    w("# ZILUSDT.P 5m 백테스트 결과 (L1/S1/L2/S2)\n")
    w(f"- 데이터: Binance USDⓈ-M 무기한 5분봉 {len(df):,}개, {t0:%Y-%m-%d} ~ {t1:%Y-%m-%d %H:%M} UTC")
    w(f"- 기간 가격: 시가 {df.open.iloc[0]:.6f} → 종가 {df.close.iloc[-1]:.6f} "
      f"({(df.close.iloc[-1] / df.open.iloc[0] - 1) * 100:.1f}%), 최고 {df.high.max():.6f} / 최저 {df.low.min():.6f}")
    w("- 체결: 신호봉 종가 확정 → 다음 봉 시가 진입, 모든 체결 테이커 0.05%, 스탑 체결 2틱 불리, "
      "한 봉 안에서 손절이 익절보다 먼저 맞았다고 가정")
    w("- 자산 1,000 USDT, 1회 위험 0.5%(S1 0.25%), 레버리지 상한 3배, 일일/주간/연속손실 가드 적용, 펀딩비 미반영\n")

    # base, per setup isolated
    w("## 1. 셋업별 성과 (기준 파라미터: 최소 손절 9틱, Stoch RSI 임계 25)\n")
    w("| 셋업 | 거래 수 | 승률 | PF | 평균 R | 누적 R | MDD | 수익률 |")
    w("|---|---|---|---|---|---|---|---|")
    p = dict(BASE)
    base_trades = []
    for name in SETUPS:
        tr, eq, mdd = run(df, p, {name})
        base_trades += tr
        w(row(name, stats(tr, mdd), p["equity0"], eq))
    tr, eq, mdd = run(df, p, set(SETUPS))
    w(row("**전체(동시 운용)**", stats(tr, mdd), p["equity0"], eq))
    pd.DataFrame(base_trades).to_csv(os.path.join(HERE, "data", "trades_base.csv"), index=False)

    # exit reasons
    w("\n### 청산 사유 분포 (셋업별 단독 실행)\n")
    t = pd.DataFrame(base_trades)
    if len(t):
        t["last"] = t.exits.str.split("+").str[-1]
        tab = pd.crosstab(t.setup, t["last"])
        w("| 셋업 | " + " | ".join(tab.columns) + " |")
        w("|---" * (len(tab.columns) + 1) + "|")
        for s_, r_ in tab.iterrows():
            w(f"| {s_} | " + " | ".join(str(v) for v in r_.values) + " |")

    # robustness: 1 tick entry slippage
    w("\n### 참고: 진입에도 1틱 불리한 슬리피지를 줄 때 (전체 동시 운용)\n")
    w("| 조건 | 거래 수 | 승률 | PF | 평균 R | 누적 R | MDD | 수익률 |")
    w("|---|---|---|---|---|---|---|---|")
    p2 = dict(BASE, mkt_slip=1)
    tr, eq, mdd = run(df, p2, set(SETUPS))
    w(row("진입 슬리피지 1틱", stats(tr, mdd), p2["equity0"], eq))

    w("\n### 참고: 봉 안 체결 순서를 낙관적으로 둘 때 (상한선, 셋업별 단독 + 전체)\n")
    w("한 봉에서 익절이 먼저 맞았다고 보고, 익절한 그 봉에서는 손절을 다시 검사하지 않습니다. "
      "기준 결과와 이 결과 사이가 1분봉 이하 데이터 없이 낼 수 있는 성과 범위입니다.\n")
    w("| 셋업 | 거래 수 | 승률 | PF | 평균 R | 누적 R | MDD | 수익률 |")
    w("|---|---|---|---|---|---|---|---|")
    p3 = dict(BASE, intrabar="optimistic")
    for name in SETUPS:
        tr, eq, mdd = run(df, p3, {name})
        w(row(name, stats(tr, mdd), p3["equity0"], eq))
    tr, eq, mdd = run(df, p3, set(SETUPS))
    w(row("**전체**", stats(tr, mdd), p3["equity0"], eq))

    w("\n### L1 / S1 조건 통과 깔때기 (신호봉 수, AND 누적)\n")
    w("| 단계 | L1 누적 | S1 누적 |")
    w("|---|---|---|")
    for lab, a_, b_ in funnel(df, BASE):
        w(f"| {lab} | {a_} | {b_} |")

    # sensitivity
    w("\n## 2. 민감도: 최소 손절 틱 수 × Stoch RSI 임계값\n")
    w("임계값 X는 롱이면 직전 K < X에서 상향 교차, 숏이면 직전 K > 100−X에서 하향 교차입니다.\n")
    grid = {}
    for st in (6, 9, 12):
        for th in (20, 25, 30):
            pp = dict(BASE, stop_ticks=st, srsi_thr=th)
            per = {}
            for name in SETUPS:
                tr_, eq_, mdd_ = run(df, pp, {name})
                per[name] = (stats(tr_, mdd_), eq_)
            tr_, eq_, mdd_ = run(df, pp, set(SETUPS))
            per["ALL"] = (stats(tr_, mdd_), eq_)
            grid[(st, th)] = per

    w("### 2-1. 전체 동시 운용\n")
    w("| 손절 틱 | SRSI 임계 | 거래 수 | 승률 | PF | 평균 R | 누적 R | MDD | 수익률 |")
    w("|---|---|---|---|---|---|---|---|---|")
    for (st, th), per in grid.items():
        s_, eq_ = per["ALL"]
        w(row(f"{st} | {th}", s_, BASE["equity0"], eq_))

    for name in SETUPS:
        w(f"\n### 2-{SETUPS.index(name) + 2}. {name} 단독 (거래 수 / 승률 / PF / 평균 R / MDD)\n")
        w("| 손절 틱 \\ SRSI 임계 | 20 | 25 | 30 |")
        w("|---|---|---|---|")
        for st in (6, 9, 12):
            cells = []
            for th in (20, 25, 30):
                s_ = grid[(st, th)][name][0]
                cells.append(f"{s_['n']} / {fmt(s_['win'], 0, True)} / {fmt(s_['pf'])} / "
                             f"{fmt(s_['avgR'], 2)} / {fmt(s_['mdd'] * 100, 1, True)}")
            w(f"| {st} | " + " | ".join(cells) + " |")

    text = "\n".join(out) + "\n"
    with open(os.path.join(HERE, "RESULTS.md"), "w", encoding="utf-8") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main()
