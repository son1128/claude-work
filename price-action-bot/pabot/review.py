"""P1 visual review page: one self-contained HTML file with an SVG chart per
setup, so a person can check that the code sees the same BOS / FVG / CHoCH /
reaction that they would see. Tick "일치" or "불일치" on each card; the tally
shows whether the 90% agreement bar from the plan is met.

No external requests: the page is plain HTML + inline SVG + a little JS.
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone

from .backtest import Result, Trade
from .models import Candle
from .signal import Event

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 880, 340, 8, 104, 12, 22

REASONS_KO = {
    "htf_not_aligned": "상위 시간봉 방향 불일치 (질문 1)",
    "fvg_too_small": "빈칸이 너무 작음",
    "no_reaction": "닿았지만 반응 캔들 없음 (질문 2)",
    "fvg_broken": "빈칸 아래(위)로 마감 — 빈칸 무효",
    "fvg_expired": "빈칸에 끝내 오지 않음",
    "scenario_invalidated": "무효화 가격 이탈 (질문 3)",
    "direction_lost": "상위 시간봉 방향 사라짐",
    "position_open": "이미 포지션 보유 중",
    "risk_too_small_vs_cost": "손절 폭이 비용 대비 너무 좁음",
    "session_blackout": "진입 금지 시간대",
    "news_blackout": "지표 발표 시간대",
    "daily_loss_limit": "일일 손실 한도",
    "streak_halt": "연패 정지",
    "size_below_one": "계약 1개도 안 됨",
    "stop_beyond_entry": "시가가 이미 손절가 너머",
    "warmup": "지표 계산 준비 중",
    "short_disabled": "매도 비활성",
}


RISK_REASONS = {"position_open", "risk_too_small_vs_cost", "session_blackout", "news_blackout",
                "daily_loss_limit", "streak_halt", "size_below_one", "stop_beyond_entry", "end_of_data"}


def _spread(items: list, k: int) -> list:
    """k samples evenly spread over the whole period, in time order."""
    if len(items) <= k:
        return items
    step = len(items) / k
    return [items[int(j * step)] for j in range(k)]


def _t(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _svg(candles: list[Candle], lo_i: int, hi_i: int, ev: Event, trade: Trade | None,
         swings: list[Event], bos: list[Event], chochs: list[Event]) -> str:
    bars = candles[lo_i:hi_i + 1]
    g = ev.fvg
    prices = [b.high for b in bars] + [b.low for b in bars]
    extra = [p for p in (ev.stop, ev.key_price, trade.target if trade else None,
                         trade.entry if trade else None) if p is not None]
    lo = min(prices + extra)
    hi = max(prices + extra)
    pad = (hi - lo) * 0.04 or 1.0
    lo, hi = lo - pad, hi + pad
    pw = W - PAD_L - PAD_R
    ph = H - PAD_T - PAD_B
    step = pw / len(bars)
    x = lambda i: PAD_L + (i - lo_i + 0.5) * step  # noqa: E731
    y = lambda p: PAD_T + (hi - p) / (hi - lo) * ph  # noqa: E731
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="setup chart">']

    def hline(p: float, cls: str, label: str, x0: float = PAD_L, x1: float = W - PAD_R) -> None:
        out.append(f'<line class="{cls}" x1="{x0:.1f}" x2="{x1:.1f}" y1="{y(p):.1f}" y2="{y(p):.1f}"/>')
        out.append(f'<text class="lbl {cls}-t" x="{W - PAD_R + 4}" y="{y(p) + 3:.1f}">{label} {p:.2f}</text>')

    if g:
        end = trade.exit_idx if trade and trade.exit_idx is not None else ev.idx
        x0, x1 = x(g.idx) - step / 2, x(min(end, hi_i)) + step / 2
        out.append(f'<rect class="fvg" x="{x0:.1f}" y="{y(g.top):.1f}" width="{max(x1 - x0, 2):.1f}" '
                   f'height="{max(y(g.bottom) - y(g.top), 1):.1f}"/>')
    if ev.key_price is not None:
        hline(ev.key_price, "key", "무효화")
    if trade:
        x0 = x(trade.entry_idx) - step / 2
        x1 = x(min(trade.exit_idx if trade.exit_idx is not None else hi_i, hi_i)) + step / 2
        hline(trade.stop, "stop", "손절", x0, x1)
        hline(trade.target, "tgt", "목표", x0, x1)
        hline(trade.entry, "ent", "진입", x0, x1)
    elif ev.stop is not None:
        hline(ev.stop, "stop", "손절")

    for i, b in enumerate(bars, start=lo_i):
        cls = "up" if b.close >= b.open else "dn"
        top, bot = y(max(b.open, b.close)), y(min(b.open, b.close))
        out.append(f'<line class="wick {cls}" x1="{x(i):.1f}" x2="{x(i):.1f}" y1="{y(b.high):.1f}" y2="{y(b.low):.1f}"/>')
        out.append(f'<rect class="body {cls}" x="{x(i) - step * 0.35:.1f}" y="{top:.1f}" '
                   f'width="{step * 0.7:.1f}" height="{max(bot - top, 0.8):.1f}"/>')

    for s in swings:
        if lo_i <= s.idx <= hi_i and s.price is not None:
            up = s.reason == "H"
            yy = y(s.price) + (-7 if up else 9)
            out.append(f'<text class="sw" x="{x(s.idx):.1f}" y="{yy:.1f}" text-anchor="middle">{"▼" if up else "▲"}</text>')
    for b in bos:
        if lo_i <= b.idx <= hi_i and b.price is not None:
            out.append(f'<line class="bos" x1="{x(b.idx) - step * 6:.1f}" x2="{x(b.idx):.1f}" '
                       f'y1="{y(b.price):.1f}" y2="{y(b.price):.1f}"/>')
            out.append(f'<text class="lbl bos-t" x="{x(b.idx) - step * 6:.1f}" y="{y(b.price) - 3:.1f}">BOS</text>')
    for c in chochs:
        if lo_i <= c.idx <= hi_i:
            out.append(f'<text class="lbl key-t" x="{x(c.idx):.1f}" y="{H - 6}" text-anchor="middle">CHoCH</text>')
    sx = x(ev.idx)
    out.append(f'<line class="sig" x1="{sx:.1f}" x2="{sx:.1f}" y1="{PAD_T}" y2="{H - PAD_B}"/>')
    out.append("</svg>")
    return "".join(out)


def build(candles: list[Candle], res: Result, title: str, max_signals: int = 30,
          max_skips: int = 20) -> str:
    swings = [e for e in res.events if e.kind == "swing"]
    bos = [e for e in res.events if e.kind == "bos"]
    chochs = [e for e in res.events if e.kind == "choch"]
    by_signal = {t.signal_idx: t for t in res.trades}
    # why a signal did not become a trade (risk rules), keyed by the gap
    refused = {(e.fvg.idx, e.side): e.reason for e in res.events
               if e.kind == "skip" and e.fvg and e.reason in RISK_REASONS}
    interesting = {"no_reaction", "fvg_broken", "scenario_invalidated", "htf_not_aligned", "fvg_too_small"}
    sigs = _spread([e for e in res.events if e.kind == "signal"], max_signals)
    skips = _spread([e for e in res.events if e.kind == "skip" and e.fvg and e.reason in interesting], max_skips)

    cards = []
    for n, ev in enumerate(sigs + skips, start=1):
        trade = by_signal.get(ev.idx) if ev.kind == "signal" else None
        g = ev.fvg
        lo_i = max(0, (g.idx if g else ev.idx) - 70)
        end = trade.exit_idx if trade and trade.exit_idx is not None else ev.idx
        hi_i = min(len(candles) - 1, max(end, ev.idx) + 12)
        if hi_i - lo_i > 220:
            lo_i = hi_i - 220
        side = "매수" if ev.side == "long" else "매도"
        if ev.kind == "signal":
            if trade:
                head = f"신호 · {side} · {trade.exit_reason} · {trade.r:+.2f}R"
            else:
                why = refused.get((g.idx, ev.side)) if g else None
                head = f"신호 · {side} · 진입 안 함: {REASONS_KO.get(why or '', why or '미체결')}"
            kind = "sig"
        else:
            head = f"거절 · {side} · {REASONS_KO.get(ev.reason or '', ev.reason)}"
            kind = "skip"
        gtxt = f"빈칸 {g.bottom:.2f}–{g.top:.2f}" if g else ""
        cards.append(
            f'<article class="card {kind}" data-id="{n}"><header><b>#{n}</b> {html.escape(head)}'
            f'<span class="meta">{_t(ev.ts)} · {gtxt}</span></header>'
            + _svg(candles, lo_i, hi_i, ev, trade, swings, bos, chochs)
            + '<footer><label><input type="radio" name="v' + str(n) + '" value="ok"> 일치</label>'
              '<label><input type="radio" name="v' + str(n) + '" value="bad"> 불일치</label>'
              '<input class="note" placeholder="메모 (예: BOS 위치가 다름)" aria-label="메모"></footer></article>'
        )

    meta = json.dumps({"title": title, "signals": len(sigs), "skips": len(skips)}, ensure_ascii=False)
    return PAGE.replace("%TITLE%", html.escape(title)).replace("%CARDS%", "\n".join(cards)).replace("%META%", meta)


PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Setup Review</title>
<style>
:root{--bg:#f7f6f2;--card:#fff;--ink:#1d1d1b;--mut:#6b6a66;--line:#e3e1da;--up:#1f8a5b;--dn:#c8463d;
--fvg:rgba(58,110,210,.16);--fvgs:#3a6ed2;--key:#c77d12;--tgt:#1f8a5b;--stop:#c8463d;--ent:#1d1d1b;--sig:rgba(29,29,27,.18)}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#141412;--card:#1d1d1b;--ink:#ecebe6;--mut:#9b9a94;
--line:#2f2e2b;--up:#3fbf86;--dn:#ef6a5f;--fvg:rgba(110,155,245,.2);--fvgs:#6e9bf5;--key:#e5a23c;--tgt:#3fbf86;--stop:#ef6a5f;--ent:#ecebe6;--sig:rgba(236,235,230,.18)}}
:root[data-theme="dark"]{--bg:#141412;--card:#1d1d1b;--ink:#ecebe6;--mut:#9b9a94;--line:#2f2e2b;--up:#3fbf86;--dn:#ef6a5f;
--fvg:rgba(110,155,245,.2);--fvgs:#6e9bf5;--key:#e5a23c;--tgt:#3fbf86;--stop:#ef6a5f;--ent:#ecebe6;--sig:rgba(236,235,230,.18)}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:940px;margin:0 auto;padding:20px 16px 60px}
h1{font-size:20px;margin:0 0 4px}.sub{color:var(--mut);margin:0 0 14px}
.bar{position:sticky;top:0;background:var(--bg);padding:8px 0;border-bottom:1px solid var(--line);z-index:2;
display:flex;gap:16px;flex-wrap:wrap;align-items:center;font-variant-numeric:tabular-nums}
.legend span{margin-right:10px;color:var(--mut)}.legend i{display:inline-block;width:14px;height:3px;vertical-align:middle;margin-right:4px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:14px 0;padding:10px 12px}
.card header{display:flex;gap:8px;flex-wrap:wrap;align-items:baseline}.meta{color:var(--mut);font-size:12px;margin-left:auto}
.card.skip header b{color:var(--mut)}
svg{width:100%;height:auto;display:block;margin:6px 0}
.wick{stroke-width:1}.wick.up,.body.up{stroke:var(--up);fill:var(--up)}.wick.dn,.body.dn{stroke:var(--dn);fill:var(--dn)}
.fvg{fill:var(--fvg);stroke:var(--fvgs);stroke-width:.6}
.key{stroke:var(--key);stroke-dasharray:6 4;stroke-width:1.3}.stop{stroke:var(--stop);stroke-dasharray:4 3;stroke-width:1.2}
.tgt{stroke:var(--tgt);stroke-dasharray:4 3;stroke-width:1.2}.ent{stroke:var(--ent);stroke-width:1}
.bos{stroke:var(--fvgs);stroke-width:1.4}.sig{stroke:var(--sig);stroke-width:1}
.lbl{font-size:10px;fill:var(--mut)}.key-t{fill:var(--key)}.stop-t{fill:var(--stop)}.tgt-t{fill:var(--tgt)}.ent-t{fill:var(--ink)}.bos-t{fill:var(--fvgs)}
.sw{font-size:8px;fill:var(--mut)}
footer{display:flex;gap:14px;align-items:center;flex-wrap:wrap}.note{flex:1;min-width:160px;background:transparent;color:var(--ink);
border:1px solid var(--line);border-radius:6px;padding:4px 8px}
button{background:var(--ink);color:var(--bg);border:0;border-radius:6px;padding:5px 10px;cursor:pointer}
</style></head><body><main>
<h1>%TITLE%</h1>
<p class="sub">P1 검수: 각 차트에서 코드가 찍은 BOS·빈칸(FVG)·반응·무효화가 직접 보는 판단과 같은지 표시하세요. 목표 일치율 90% 이상.</p>
<div class="bar"><span id="tally">일치 0 / 불일치 0 · 일치율 -</span><button id="dl" type="button">결과 JSON 저장</button>
<span class="legend"><span><i style="background:var(--fvgs)"></i>빈칸</span><span><i style="background:var(--key)"></i>무효화(상위 시간봉 마지막 저점/고점)</span>
<span><i style="background:var(--stop)"></i>손절</span><span><i style="background:var(--tgt)"></i>목표</span><span>▲▼ 스윙</span></span></div>
%CARDS%
</main>
<script>
(function(){ "use strict";
var META = %META%, KEY = "pabot-review:" + META.title;
function load(){ try{ return JSON.parse(localStorage.getItem(KEY)) || {}; }catch(e){ return {}; } }
function save(s){ try{ localStorage.setItem(KEY, JSON.stringify(s)); }catch(e){} }
var state = load();
function tally(){
  var ok = 0, bad = 0;
  Object.keys(state).forEach(function(k){ if(state[k].v === "ok") ok++; if(state[k].v === "bad") bad++; });
  var t = ok + bad;
  document.getElementById("tally").textContent = "일치 " + ok + " / 불일치 " + bad + " · 일치율 " + (t ? Math.round(ok / t * 100) + "%" : "-");
}
Array.prototype.forEach.call(document.querySelectorAll(".card"), function(card){
  var id = card.getAttribute("data-id"), s = state[id] || {};
  Array.prototype.forEach.call(card.querySelectorAll("input[type=radio]"), function(r){
    if(s.v === r.value){ r.checked = true; }
    r.addEventListener("change", function(){ state[id] = state[id] || {}; state[id].v = r.value; save(state); tally(); });
  });
  var note = card.querySelector(".note");
  if(s.note){ note.value = s.note; }
  note.addEventListener("input", function(){ state[id] = state[id] || {}; state[id].note = note.value; save(state); });
});
document.getElementById("dl").addEventListener("click", function(){
  var blob = new Blob([JSON.stringify({meta: META, verdicts: state}, null, 1)], {type: "application/json"});
  var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "review-verdicts.json"; a.click();
});
tally();
})();
</script></body></html>
"""
