"""Backtest of AK PULLBACK + ORDER FLOW on the F&O stocks, last N sessions (Upstox 5m + 1m candles).

    python scripts/backtest_ak.py --days 25            -> ~/Downloads/ak-backtest.csv + summary printed
    python scripts/backtest_ak.py --date 2026-12-09 --symbols ETERNAL,SWIGGY   -> signals of that day only
"""
from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import requests  # noqa: E402
from backtest_pine import _frame, _get, fetch_5m  # noqa: E402
from engine.ak_pullback import AkConfig, run_ak  # noqa: E402
from worker.instruments import load_fno_stock_instruments  # noqa: E402


def fetch_1m(key: str, start: date, end: date, token: str) -> pd.DataFrame:
    enc = requests.utils.quote(key, safe="")
    out: list[list] = []
    chunk_end = end
    while chunk_end >= start:
        chunk_start = max(start, chunk_end - timedelta(days=27))
        out.extend(_get(f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/1/{chunk_end}/{chunk_start}", token))
        chunk_end = chunk_start - timedelta(days=1)
    return _frame(out, "ts")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=25, help="calendar days of signals to report")
    ap.add_argument("--date", default="")
    ap.add_argument("--symbols", default="")
    ap.add_argument("--out", default=os.path.expanduser("~/Downloads/ak-backtest.csv"))
    args = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    end = date.fromisoformat(args.date) if args.date else (now.date() if now.hour >= 16 else now.date() - timedelta(days=1))
    report_from = end if args.date else end - timedelta(days=args.days)
    start = report_from - timedelta(days=8)  # warm-up for the 20-candle averages and the 150-candle high
    insts = load_fno_stock_instruments()
    if args.symbols:
        want = {s.strip().upper() for s in args.symbols.split(",")}
        insts = [i for i in insts if (i.get("trading_symbol") or i["instrument_key"].split("|", 1)[-1]).upper() in want]
    print(f"{len(insts)} stocks, {start}..{end}")

    def work(inst: dict) -> list[dict]:
        key = inst["instrument_key"]
        sym = inst.get("trading_symbol") or key.split("|", 1)[-1]
        d5 = fetch_5m(key, start, end, token)
        if d5.empty:
            return []
        rows = run_ak(d5, fetch_1m(key, start, end, token))
        for r in rows:
            r["symbol"] = sym
        return [r for r in rows if r["signal_ts"].date() >= report_from]

    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for k, part in enumerate(pool.map(work, insts), 1):
            rows.extend(part)
            if k % 25 == 0:
                print(f"  {k}/{len(insts)} stocks, {len(rows)} signals")
    if not rows:
        print("No signals.")
        return
    df = pd.DataFrame(rows).sort_values("signal_ts")
    df["day"] = df["signal_ts"].dt.date
    df.to_csv(args.out, index=False)
    cols = ["day", "symbol", "candle_close", "entry", "sl", "t1", "risk_pct", "rvol", "t1_hit", "exit_reason", "pnl_pct"]
    print(df[cols].tail(60).to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    print(f"\nSIGNALS {len(df)} on {df['day'].nunique()} days (avg {len(df) / df['day'].nunique():.1f}/day)")
    print(f"T1 (2R) hit {df['t1_hit'].mean() * 100:.0f}% | SL exits {(df['exit_reason'] == 'SL').mean() * 100:.0f}% | "
          f"win (pnl>0) {(df['pnl_pct'] > 0).mean() * 100:.0f}% | avg pnl {df['pnl_pct'].mean():.2f}% | avg R {df['r_mult'].mean():.2f}")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
