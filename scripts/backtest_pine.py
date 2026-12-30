"""Backtest of the Pine ports (PX, Morning Movers, Brahmos V9, Rest Then Run) over past sessions.

Pulls 5-minute and daily candles from Upstox for the NSE stock-F&O list, replays every session with only
the information the scanner had at that time (daily context = days before the session), measures what
happened after each signal (same rules as the live Excel: T1 / SL / close / best move) and writes one Excel.

    python scripts/backtest_pine.py --days 30 --out ~/Downloads/pine-backtest.xlsx

Needs UPSTOX_ACCESS_TOKEN in the environment (the BACKTEST.command file loads it from .env).
The PT engine is not part of this run. Past-day signals can differ slightly from what TradingView showed.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, timedelta

import numpy as np
import pandas as pd
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.brahmos_v9 import daily_watch_state, index_roc20  # noqa: E402
from engine.pine_common import IST, DailyContext  # noqa: E402
from engine.rest_then_run import rt_daily_state  # noqa: E402
from worker.instruments import load_fno_stock_instruments  # noqa: E402
from worker.pine_outcomes import compute_outcome  # noqa: E402
from worker.pine_runner import LOOKBACK_CALENDAR_DAYS, PineSignalRunner, _daily_frame  # noqa: E402

NIFTY_KEY = "NSE_INDEX|Nifty 50"
SCRIPT_NAMES = {"PXS1": "PX Prime / S1", "MORNING": "Morning Movers", "BRAHMOS": "Brahmos V9", "RT": "Rest Then Run"}


# --------------------------------------------------------------------------- data
def _get(url: str, token: str) -> list[list]:
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    for attempt in range(4):
        try:
            r = requests.get(url, headers=headers, timeout=30)
            if r.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json().get("data", {}).get("candles", [])
        except Exception:
            time.sleep(0.8 * (attempt + 1))
    return []


def _frame(candles: list[list], ts_col: str) -> pd.DataFrame:
    rows = [{ts_col: pd.to_datetime(c[0], utc=True).tz_convert(IST), "open": float(c[1]), "high": float(c[2]),
             "low": float(c[3]), "close": float(c[4]), "volume": float(c[5])} for c in candles if len(c) >= 6]
    if not rows:
        return pd.DataFrame(columns=[ts_col, "open", "high", "low", "close", "volume"])
    return pd.DataFrame(rows).drop_duplicates(ts_col).sort_values(ts_col).reset_index(drop=True)


def fetch_5m(key: str, start: date, end: date, token: str) -> pd.DataFrame:
    enc = requests.utils.quote(key, safe="")
    out: list[list] = []
    chunk_end = end
    while chunk_end >= start:
        chunk_start = max(start, chunk_end - timedelta(days=27))
        out.extend(_get(f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/5/{chunk_end}/{chunk_start}", token))
        chunk_end = chunk_start - timedelta(days=1)
    frame = _frame(out, "ts")
    if frame.empty:
        return frame
    t = frame["ts"].dt
    return frame[(t.hour * 60 + t.minute >= 9 * 60 + 15) & (t.hour * 60 + t.minute <= 15 * 60 + 25)].reset_index(drop=True)


def fetch_daily(key: str, end: date, token: str, lookback: int = 420) -> pd.DataFrame:
    enc = requests.utils.quote(key, safe="")
    return _frame(_get(f"https://api.upstox.com/v3/historical-candle/{enc}/days/1/{end}/{end - timedelta(days=lookback)}", token), "timestamp")


# --------------------------------------------------------------------------- replay (runs in worker processes)
def replay_symbol(args: tuple) -> list[dict]:
    symbol, key, s5, daily, nifty5, days, nifty_roc = args
    runner = PineSignalRunner(None, None, None, None, "x")
    rows: list[dict] = []
    for day in days:
        try:
            prior = daily[daily["timestamp"].dt.date < day]
            if len(prior) < 40:
                continue
            ctx = DailyContext(_daily_frame(prior))
            runner.rt = {key: rt_daily_state(ctx.open, ctx.high, ctx.low, ctx.close)}
            runner.brahmos = {key: daily_watch_state(ctx.open, ctx.high, ctx.low, ctx.close)}
            runner._nifty_roc = nifty_roc.get(day, float("nan"))
            lo = day - timedelta(days=LOOKBACK_CALENDAR_DAYS)
            d5 = s5[(s5["ts"].dt.date >= lo) & (s5["ts"].dt.date <= day)]
            if d5.empty or not (d5["ts"].dt.date == day).any():
                continue
            n5 = nifty5[(nifty5["ts"].dt.date >= lo) & (nifty5["ts"].dt.date <= day)] if nifty5 is not None else None
            found, tv = runner._collect_rows(symbol, key, d5, ctx, n5, day)
            today_frame = tv[pd.to_datetime(tv["ts"]).dt.date == day]
            for row in found:
                outcome = compute_outcome(row["kind"], pd.Timestamp(row["bar_time"]), row["entry"], row["stop_loss"],
                                          row["target1"], row["target2"], today_frame)
                if outcome:
                    rows.append({**row, **outcome})
        except Exception as exc:  # one bad stock-day must not stop the run
            print(f"  {symbol} {day}: {exc!r}")
    return rows


# --------------------------------------------------------------------------- analysis
def tier_of(scripts: set[str]) -> str:
    if scripts == {"BRAHMOS", "MORNING", "PXS1"}:
        return "A"
    if "BRAHMOS" in scripts and ("MORNING" in scripts or "PXS1" in scripts):
        return "B"
    return ""


def build_frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    ts = pd.to_datetime(df["bar_time"], utc=True).dt.tz_convert(IST)
    df["time"] = ts.dt.strftime("%H:%M")
    minutes = ts.dt.hour * 60 + ts.dt.minute
    df["bucket"] = pd.cut(minutes, [0, 9 * 60 + 29, 9 * 60 + 44, 10 * 60 + 14, 11 * 60 + 59, 24 * 60],
                          labels=["09:15-09:30", "09:30-09:45", "09:45-10:15", "10:15-12:00", "after 12:00"])
    df["side"] = np.where(df["kind"].str.endswith("BUY"), "BUY", np.where(df["kind"].str.endswith("SELL"), "SELL", ""))
    df = df[df["side"] != ""].copy()
    df["risk_pct"] = ((df["entry"] - df["stop_loss"]).abs() / df["entry"] * 100).round(2)
    head = df["note"].fillna("").str.extract(r"^(?:(\d)\*)?\s*(W)?\s*(?:\||$)")
    df["stars"] = pd.to_numeric(head[0], errors="coerce")
    df["w"] = head[1].fillna("")
    df["giveback_pct"] = (df["mfe_pct"] - df["ret_eod"]).round(3)
    sets = df.groupby(["trade_date", "symbol", "side"])["script"].agg(lambda s: frozenset(s)).to_dict()
    df["scripts_set"] = [sets[k] for k in zip(df.trade_date, df.symbol, df.side)]
    df["confluence"] = df["scripts_set"].map(len)
    df["which"] = df["scripts_set"].map(lambda s: " + ".join(sorted(SCRIPT_NAMES[x] for x in s)))
    df["tier"] = df["scripts_set"].map(lambda s: tier_of(set(s)))
    day_close = df[df.side == "BUY"].groupby(["trade_date", "symbol"])["ret_eod"].mean().reset_index()
    day_close["rank"] = day_close.groupby("trade_date")["ret_eod"].rank(ascending=False, method="first")
    top = set(map(tuple, day_close[day_close["rank"] <= 10][["trade_date", "symbol"]].values))
    df["day_top10"] = [("Yes" if (d, s) in top and sd == "BUY" else "") for d, s, sd in zip(df.trade_date, df.symbol, df.side)]
    risk = df["risk_pct"].replace(0, np.nan)

    def r_of(row) -> float:
        if row["first_hit"] == "T1":
            return abs(row["target1"] - row["entry"]) / abs(row["entry"] - row["stop_loss"]) if row["stop_loss"] and row["target1"] else np.nan
        if row["first_hit"] in ("SL", "AMBIGUOUS"):
            return -1.0
        return row["ret_eod"] / row["risk_pct"] if row["risk_pct"] else np.nan

    df["r_multiple"] = df.apply(r_of, axis=1).round(2)
    df["scripts_set"] = df["which"]
    return df.sort_values(["trade_date", "time", "symbol"]).reset_index(drop=True)


def summarize(df: pd.DataFrame, by) -> pd.DataFrame:
    m = df[df["ret_eod"].notna()].assign(_day=lambda x: x["trade_date"])
    out = m.groupby(by, observed=True).apply(lambda g: pd.Series({
        "signals": len(g),
        "T1 first": int((g.first_hit == "T1").sum()), "SL first": int((g.first_hit == "SL").sum()),
        "neither": int((g.first_hit == "NONE").sum()), "ambiguous": int((g.first_hit == "AMBIGUOUS").sum()),
        "win % (T1 vs SL)": round((g.first_hit == "T1").sum() / max(1, ((g.first_hit == "T1") | (g.first_hit == "SL")).sum()) * 100, 1),
        "avg R": round(g.r_multiple.mean(), 2),
        "avg close %": round(g.ret_eod.mean(), 2), "closed up %": round((g.ret_eod > 0).mean() * 100, 1),
        "avg best move %": round(g.mfe_pct.mean(), 2), "avg given back %": round(g.giveback_pct.mean(), 2),
        "days": g["_day"].nunique(),
    }), include_groups=False).reset_index()
    return out


def stock_level(df: pd.DataFrame, by) -> pd.DataFrame:
    """One line per stock per day (a stock firing in 3 scripts counts once)."""
    base = df[df.ret_eod.notna()].groupby(["trade_date", "symbol", "side"]).agg(
        which=("which", "first"), tier=("tier", "first"), confluence=("confluence", "first"), close=("ret_eod", "mean"),
        best=("mfe_pct", "mean"), back=("giveback_pct", "mean"), top10=("day_top10", "first"), first=("time", "min")).reset_index().assign(_day=lambda x: x["trade_date"])
    out = base.groupby(by, observed=True).apply(lambda g: pd.Series({
        "stock-days": len(g), "closed up %": round((g.close > 0).mean() * 100, 1), "avg close %": round(g.close.mean(), 2),
        "avg best move %": round(g.best.mean(), 2), "avg given back %": round(g.back.mean(), 2),
        "in day top-10 gainers": int((g.top10 == "Yes").sum()), "days": g["_day"].nunique(),
    }), include_groups=False).reset_index()
    return out.sort_values("stock-days", ascending=False)


def write_excel(df: pd.DataFrame, path: str, days: list[date], universe: int) -> None:
    labelled = df[df.ret_eod.notna()]
    with pd.ExcelWriter(path, engine="openpyxl") as xl:
        pd.DataFrame({"": [
            f"Backtest of PX / Morning Movers / Brahmos V9 / Rest Then Run, {days[0]} to {days[-1]} ({len(days)} sessions)",
            f"{universe} F&O stocks, {len(df)} signals, {len(labelled)} measured. PT engine not included.",
            "Win % = T1 touched before SL (candles that touch both are 'ambiguous'). avg R: T1 = +reward/risk, SL = -1, otherwise close return / risk.",
            "One signal row per script; 'Stock-level' sheet counts a stock once per day. Past-day signals can differ slightly from TradingView.",
        ]}).to_excel(xl, "Read me", index=False)
        cols = ["trade_date", "time", "symbol", "script", "kind", "side", "stars", "w", "bucket", "confluence", "which", "tier",
                "entry", "stop_loss", "target1", "target2", "risk_pct", "first_hit", "hit_t2", "minutes_to_hit",
                "ret_15", "ret_30", "ret_60", "ret_eod", "mfe_pct", "peak_price", "peak_time", "minutes_to_peak", "giveback_pct",
                "mae_pct", "r_multiple", "day_top10", "outcome_status", "note"]
        df[[c for c in cols if c in df.columns]].to_excel(xl, "Signals", index=False)
        sheets = {
            "By script": summarize(labelled, "script"), "By signal type": summarize(labelled, ["script", "kind"]),
            "By side": summarize(labelled, "side"), "By time of day": summarize(labelled, "bucket"),
            "By scripts agreeing": summarize(labelled, "confluence"), "By combination": summarize(labelled, "which"),
            "By tier": summarize(labelled.assign(tier=labelled.tier.replace("", "Other")), "tier"),
            "By SL size": summarize(labelled.assign(sl=pd.cut(labelled.risk_pct, [0, .5, .8, 1.2, 2, 100])), "sl"),
            "By stars": summarize(labelled[labelled.stars.notna()], "stars"),
            "By day": summarize(labelled, "trade_date"),
            "Stock-level combos": stock_level(df, "which"),
            "Stock-level confluence": stock_level(df, "confluence"),
            "Stock-level tier": stock_level(df.assign(tier=df.tier.replace("", "Other")), "tier"),
        }
        for name, frame in sheets.items():
            frame.to_excel(xl, name, index=False)
        for ws in xl.book.worksheets:
            ws.freeze_panes = "A2"
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(48, max(10, len(str(col[0].value or "")) + 3))


# --------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30, help="trading sessions to replay")
    ap.add_argument("--out", default=os.path.expanduser("~/Downloads/pine-backtest.xlsx"))
    ap.add_argument("--limit", type=int, default=0, help="only the first N stocks (quick test)")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")

    now = pd.Timestamp.now(tz=IST)
    end = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    start = end - timedelta(days=int(args.days * 1.6) + LOOKBACK_CALENDAR_DAYS + 3)
    print(f"Candles {start} .. {end}")

    nifty5 = fetch_5m(NIFTY_KEY, start, end, token)
    days = sorted({d for d in nifty5["ts"].dt.date if d <= end})[-args.days:]
    nifty_daily = fetch_daily(NIFTY_KEY, end, token)
    nifty_roc = {}
    for d in days:
        closes = nifty_daily[nifty_daily["timestamp"].dt.date < d]["close"].tolist()
        nifty_roc[d] = index_roc20(closes) if len(closes) > 20 else float("nan")
    print(f"Sessions: {days[0]} .. {days[-1]} ({len(days)})")

    instruments = load_fno_stock_instruments()
    if args.limit:
        instruments = instruments[: args.limit]
    print(f"F&O stocks: {len(instruments)}. Downloading candles (a few minutes)...")

    def load(inst: dict):
        key = inst["instrument_key"]
        return inst.get("trading_symbol") or key.split("|", 1)[-1], key, fetch_5m(key, start, end, token), fetch_daily(key, end, token)

    jobs = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i, (symbol, key, s5, daily) in enumerate(pool.map(load, instruments), 1):
            if not s5.empty and not daily.empty:
                jobs.append((symbol, key, s5, daily, nifty5, days, nifty_roc))
            if i % 25 == 0:
                print(f"  downloaded {i}/{len(instruments)}")

    print(f"Replaying {len(jobs)} stocks x {len(days)} sessions on {args.workers} CPU(s)...")
    rows: list[dict] = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, part in enumerate(pool.map(replay_symbol, jobs, chunksize=2), 1):
            rows.extend(part)
            if i % 25 == 0:
                print(f"  replayed {i}/{len(jobs)} stocks, {len(rows)} signals so far")
    if not rows:
        sys.exit("No signals found (check the Upstox token / dates).")

    df = build_frame(rows)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_excel(df, args.out, days, len(jobs))
    df.to_csv(os.path.splitext(args.out)[0] + ".csv", index=False)
    print(f"DONE: {len(df)} signals -> {args.out}")


if __name__ == "__main__":
    main()
