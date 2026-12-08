"""How many of each day's top gainers / top losers does the scanner catch?

Uses the PT signals from the filter backtest (-pt.csv, -others.csv) and the daily candles of the F&O stocks.
For every session it ranks all stocks by day change (close vs previous close; also open-to-close) and checks
how many of the top N gainers had a PT BUY signal (and the top N losers a PT SELL signal), how many of the
signals landed in the top N (precision), and how much of the move was still left after the signal.

    python scripts/backtest_catch.py --pt ~/Downloads/pine-filter-backtest-DATE-pt.csv --others ...-others.csv
"""
from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import backtest_pine as bp  # noqa: E402

TOPS = (5, 10, 20)
CONFIRM = {"Morning Movers": "MORNING", "PX Prime / S1": "PXS1", "Sectorial Intraday Setup": "SIS", "Rest Then Run": "RT", "Brahmos V9": "BRAHMOS"}


def day_table(daily_by_symbol: dict, days: list) -> pd.DataFrame:
    rows = []
    for sym, d in daily_by_symbol.items():
        d = d.sort_values("timestamp").reset_index(drop=True)
        dates = d["timestamp"].dt.date
        for i in range(1, len(d)):
            if dates[i] in days and d.at[i - 1, "close"] > 0 and d.at[i, "open"] > 0:
                rows.append({"trade_date": str(dates[i]), "symbol": sym,
                             "chg_prev": (d.at[i, "close"] / d.at[i - 1, "close"] - 1) * 100,
                             "chg_open": (d.at[i, "close"] / d.at[i, "open"] - 1) * 100})
    return pd.DataFrame(rows)


def catch_table(moves: pd.DataFrame, pt: pd.DataFrame, label: str, mask: pd.Series, metric: str) -> pd.DataFrame:
    """For each N: top-N gainers/losers per day, caught by a PT signal passing `mask`."""
    out = []
    sig = pt[mask]
    for side, asc in (("BUY", False), ("SELL", True)):
        m = moves.copy()
        m["rank"] = m.groupby("trade_date")[metric].rank(ascending=asc, method="first")
        s = sig[sig.side == side]
        keys = set(zip(s.trade_date, s.symbol))
        for n in TOPS:
            top = m[m["rank"] <= n]
            caught = [(d, sy) in keys for d, sy in zip(top.trade_date, top.symbol)]
            hit = s.merge(top[["trade_date", "symbol"]], on=["trade_date", "symbol"])
            out.append({"signal set": label, "side": side, "top N": n, "days": top.trade_date.nunique(),
                        "movers": len(top), "caught": int(sum(caught)), "catch %": round(np.mean(caught) * 100, 1),
                        "avg caught per day": round(sum(caught) / max(1, top.trade_date.nunique()), 2),
                        "signals": len(s), "signals in top N": len(hit), "precision %": round(len(hit) / len(s) * 100, 1) if len(s) else np.nan,
                        "avg close % after entry (caught)": round(hit.ret_eod.mean(), 2) if len(hit) else np.nan,
                        "avg best move % after entry (caught)": round(hit.mfe_pct.mean(), 2) if len(hit) else np.nan})
    return pd.DataFrame(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pt", required=True)
    ap.add_argument("--others", default="")
    ap.add_argument("--out", default=os.path.expanduser("~/Downloads/pine-catch-rate.xlsx"))
    args = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")
    pt = pd.read_csv(args.pt)
    days = sorted(pt.trade_date.unique())
    end = pd.Timestamp(days[-1]).date()
    dayset = {pd.Timestamp(d).date() for d in days}
    from worker.instruments import load_fno_stock_instruments
    insts = load_fno_stock_instruments()
    print(f"{len(insts)} stocks, {len(days)} sessions. Downloading daily candles...")

    def load(i):
        key = i["instrument_key"]
        return (i.get("trading_symbol") or key.split("|", 1)[-1]), bp.fetch_daily(key, end, token)

    with ThreadPoolExecutor(max_workers=6) as pool:
        daily = {s: d for s, d in pool.map(load, insts) if not d.empty}
    moves = day_table(daily, dayset)
    print(f"{len(moves)} stock-days")
    sheets = {}
    base = pd.Series(True, index=pt.index)
    for metric, tag in (("chg_prev", "vs prev close"), ("chg_open", "open to close")):
        parts = [catch_table(moves, pt, "All PT signals", base, metric),
                 catch_table(moves, pt, "PT score 85+", pt["score"].fillna(0) >= 85, metric),
                 catch_table(moves, pt, "PT before 9:35", pt["time"] < "09:35", metric)]
        for name, col in CONFIRM.items():
            if f"day_{col}" in pt:
                parts.append(catch_table(moves, pt, f"PT + {name} (same day 10:30)", pt[f"day_{col}"], metric))
        sheets[f"Catch {tag}"] = pd.concat(parts, ignore_index=True)
    best = []
    for metric in ("chg_prev",):
        m = moves.copy()
        for side, asc in (("Top gainers", False), ("Top losers", True)):
            m["rank"] = m.groupby("trade_date")[metric].rank(ascending=asc, method="first")
            t = m[m["rank"] <= 10]
            want = "BUY" if not asc else "SELL"
            got = pt[pt.side == want][["trade_date", "symbol", "time", "score", "ret_eod", "mfe_pct", "trigger"]]
            j = t.merge(got, on=["trade_date", "symbol"], how="left")
            j["caught"] = j["time"].notna()
            j.insert(0, "list", side)
            best.append(j.sort_values(["trade_date", "rank"]))
    sheets["Daily top-10 detail"] = pd.concat(best, ignore_index=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with pd.ExcelWriter(args.out, engine="openpyxl") as xl:
        pd.DataFrame({"": ["Catch rate of PT signals vs the day's top gainers (BUY) / losers (SELL), F&O stocks.",
                           "'vs prev close' = usual gainers list. 'open to close' = move you could actually trade.",
                           "catch % = top movers that had a PT signal that day. precision % = PT signals that ended in the top N.",
                           "'(same day 10:30)' rows use look-ahead for the confirm script, read them as 'wait for confirm' only."]}).to_excel(xl, "Read me", index=False)
        for name, df in sheets.items():
            df.to_excel(xl, name, index=False)
        for ws in xl.book.worksheets:
            ws.freeze_panes = "A2"
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(40, max(10, len(str(col[0].value or "")) + 3))
    print(f"DONE -> {args.out}")


if __name__ == "__main__":
    main()
