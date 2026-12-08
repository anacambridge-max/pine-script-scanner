"""Parity check: what do the Python ports say for one session, candle by candle?

Prints, for each requested stock, every PX / Morning Movers / Brahmos / RT event of that day and a trace of the
PX PRIME + S1 decision inputs for the 09:15-10:30 candles, so the numbers can be compared with the TradingView chart.

    python scripts/parity_check.py --date 2026-11-30 --symbols BOSCHLTD,GODFRYPHLP,ATHERENERG

Needs UPSTOX_ACCESS_TOKEN (the PARITY_CHECK.command file loads it from .env). Nothing is written to Supabase.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import requests  # noqa: E402
from backtest_pine import NIFTY_KEY, _frame, _get, fetch_5m, fetch_daily  # noqa: E402
from engine.brahmos_v9 import daily_watch_state, index_roc20, run_brahmos  # noqa: E402
from engine.morning_prime_s1 import run_morning_buy  # noqa: E402
from engine.pine_common import IST, DailyContext  # noqa: E402
from engine.pxs1_confluence import run_pxs1  # noqa: E402
from engine.rest_then_run import rt_daily_state, run_rt  # noqa: E402
from worker.instruments import load_fno_stock_instruments  # noqa: E402
from worker.pine_runner import LOOKBACK_CALENDAR_DAYS, _daily_frame  # noqa: E402
from worker.tv_data import drop_tv_tail  # noqa: E402

# What the TradingView chart showed (read from screenshots, times are approximate candle starts).
TV_SEEN = {
    "BOSCHLTD": "PX PRIME + MM PRIME, PX TOP PICK 2* W + MM BOTH 2* W around 09:15-09:25. No PT BUY label.",
    "GODFRYPHLP": "Brahmos star 09:15, PT BUY 84 PRIME A 09:15, PX PRIME + MM PRIME ~09:20-09:25, A+ BUY ~09:25-09:30.",
    "ATHERENERG": "PT BUY 81 PRIME A + star ~09:20. No PX / MM label.",
}


def fmt(x) -> str:
    if x is None or (isinstance(x, float) and x != x):
        return "-"
    return f"{x:.2f}" if isinstance(x, float) else str(x)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--symbols", required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")
    day = date.fromisoformat(args.date)
    out_path = args.out or os.path.expanduser(f"~/Downloads/parity-{args.date}.txt")
    wanted = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    start = day - timedelta(days=LOOKBACK_CALENDAR_DAYS + 3)
    end = day

    nifty5 = fetch_5m(NIFTY_KEY, start, end, token)
    nifty_daily = fetch_daily(NIFTY_KEY, end, token)
    closes = nifty_daily[nifty_daily["timestamp"].dt.date < day]["close"].tolist()
    nifty_roc = index_roc20(closes) if len(closes) > 20 else float("nan")
    lo = day - timedelta(days=LOOKBACK_CALENDAR_DAYS)
    n5 = nifty5[(nifty5["ts"].dt.date >= lo) & (nifty5["ts"].dt.date <= day)]
    n5 = drop_tv_tail(n5, "ts")

    lines: list[str] = [f"PARITY CHECK {args.date}  (Python ports on Upstox candles)", ""]
    insts = {(i.get("trading_symbol") or i["instrument_key"].split("|", 1)[-1]).upper(): i for i in load_fno_stock_instruments()}
    for sym in wanted:
        inst = insts.get(sym)
        lines += ["=" * 100, f"{sym}", f"TradingView showed: {TV_SEEN.get(sym, '(not recorded)')}"]
        if inst is None:
            lines += [f"  symbol not found in the F&O list", ""]
            continue
        key = inst["instrument_key"]
        s5 = fetch_5m(key, start, end, token)
        daily = fetch_daily(key, end, token)
        prior = daily[daily["timestamp"].dt.date < day]
        lines.append(f"  5m candles: {len(s5)} (last day {s5['ts'].dt.date.max() if len(s5) else '-'}), daily rows before the day: {len(prior)}")
        if s5.empty or len(prior) < 40:
            lines += ["  not enough data", ""]
            continue
        ctx = DailyContext(_daily_frame(prior))
        f = ctx.features(day)
        if f is not None:
            lines.append(f"  daily context: PDH {fmt(f.pdh)} PDL {fmt(f.pdl)} PDC {fmt(f.pdc)} ATR {fmt(f.d_atr)} NR4 {f.nr4} NR7 {f.nr7} 52W high {fmt(f.h52)}")
        d5 = drop_tv_tail(s5[(s5["ts"].dt.date >= lo) & (s5["ts"].dt.date <= day)], "ts")
        prev_day = prior["timestamp"].dt.date.max()
        pd5 = d5[d5["ts"].dt.date == prev_day]
        if len(pd5):
            lines.append(f"  PREVIOUS DAY {prev_day}: Upstox daily H {fmt(float(prior.iloc[-1]['high']))} L {fmt(float(prior.iloc[-1]['low']))} C {fmt(float(prior.iloc[-1]['close']))}"
                         f"  |  from 5m candles up to 15:10 (like the TradingView chart) H {fmt(float(pd5['high'].max()))} L {fmt(float(pd5['low'].min()))} C {fmt(float(pd5['close'].iloc[-1]))}")
        day_row = daily[daily["timestamp"].dt.date == day]
        if len(day_row):
            r0 = day_row.iloc[0]
            lines.append(f"  UPSTOX DAILY candle of {day}: O {fmt(float(r0['open']))} H {fmt(float(r0['high']))} L {fmt(float(r0['low']))} C {fmt(float(r0['close']))}")
        enc = requests.utils.quote(key, safe="")
        m1 = _frame(_get(f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/1/{day}/{day}", token), "ts")
        if len(m1):
            lines.append("  UPSTOX 1-MINUTE candles 09:15-09:24: " + " | ".join(
                f"{t.ts:%H:%M} O{t.open:.2f} H{t.high:.2f} L{t.low:.2f} C{t.close:.2f} V{t.volume:.0f}"
                for t in m1[(m1['ts'].dt.hour * 60 + m1['ts'].dt.minute >= 555) & (m1['ts'].dt.hour * 60 + m1['ts'].dt.minute <= 564)].itertuples()))
        else:
            lines.append("  UPSTOX 1-minute candles: none returned")
        today = d5[d5["ts"].dt.date == day]
        lines.append("  day candles: " + ", ".join(f"{t:%H:%M}" for t in today["ts"].head(4)) + " ...")

        trace: list = []
        events = []
        px = run_pxs1(d5, ctx, n5, trace=trace)
        events += [("PXS1", e) for e in px]
        events += [("MORNING", e) for e in run_morning_buy(d5, ctx, n5)]
        events += [("RT", e) for e in run_rt(d5, rt_daily_state(ctx.open, ctx.high, ctx.low, ctx.close))]
        events += [("BRAHMOS", e) for e in run_brahmos(d5, daily_watch_state(ctx.open, ctx.high, ctx.low, ctx.close), nifty_roc)]
        lines.append("  PYTHON EVENTS (this day):")
        got = 0
        for script, e in sorted(events, key=lambda z: pd.Timestamp(z[1]["ts"])):
            ts = pd.Timestamp(e["ts"])
            if ts.tzinfo is None:
                ts = ts.tz_localize(IST)
            if ts.date() != day:
                continue
            got += 1
            extra = e.get("route") or e.get("reasons") or e.get("note") or ""
            lines.append(f"    {ts:%H:%M}  {script:8s} {e.get('kind','')} {e.get('side','')}  stars={e.get('stars','')} entry={fmt(e.get('entry'))} stop={fmt(e.get('stop'))}  {extra}")
        if not got:
            lines.append("    (none)")
        lines.append("  PX TRACE 09:15-10:30 (inputs behind PRIME / S1):")
        for t in trace:
            ts = pd.Timestamp(t["ts"])
            if ts.date() != day or not (555 <= ts.hour * 60 + ts.minute <= 630):
                continue
            lines.append(
                f"    {ts:%H:%M} O{fmt(t['o'])} H{fmt(t['h'])} L{fmt(t['l'])} C{fmt(t['c'])} V{t['v']:.0f} body{t['body']} loc{t['bull_loc']} "
                f"rvP={fmt(t['rv_p'])} (open_avg {fmt(t['open_avg'])} / prev20 {fmt(t['vol_prev20'])}) atr={fmt(t['prior_atr'])} ema20={fmt(t['ema20'])} "
                f"ready={t['p_ready']} win={t['window']} fresh={t['fresh_buy'] or '-'} exp={t['expanded']} master={t['master_range']} any={t['any_buy']} "
                f"riskOK={t['risk_ok']} cool={t['cool']} PRIME={t['prime_buy']} | rv1={fmt(t['rv1'])} stars={t['stars1']} mBuy={t['m_buy']} pend={t['pend_dir']} "
                f"s1={t['s1_sig']} {t['s1_reasons']} | nifty C{fmt(t['nC'])} E{fmt(t['nE'])} chg{fmt(t['nifty_chg'])} gap{fmt(t['gap_pct'])}")
        lines.append("")
    text = "\n".join(lines)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text)
    print(f"\nSaved: {out_path}")


if __name__ == "__main__":
    main()
