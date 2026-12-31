"""Late start: aaj scanner ke results kya hote? Poora din dobara chalata hai, scanner ke apne hi rules se.

    python scripts/today_result.py [--date 2026-12-31] [--check 2026-12-30]

PT signals sirf live candle par bante hain, isliye app late khule to subah ke PT signals (aur Top BUY / Top SELL) nahi
bante. Ye script unhe candles se nikalta hai. Supabase me kuch nahi likhta. File: ~/Downloads/today-result.txt
News aur OI ka asar isme nahi hota; sector ka +10 signal candle ke waqt ke sector rank se lagta hai.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import backtest_filters as bf  # noqa: E402
import backtest_pine as bp  # noqa: E402
from backtest_edge import change_at_bar, fill_sectors, rank_table  # noqa: E402
from backtest_sis import load_5m  # noqa: E402
from engine.pine_common import DailyContext  # noqa: E402
from engine.sis_swing import FIRST_HM  # noqa: E402
from worker.pine_runner import LOOKBACK_CALENDAR_DAYS, PineSignalRunner, _daily_frame  # noqa: E402
from worker.sis_book import SisBook, paper_tag  # noqa: E402
from worker.top_paper import choose, top_rows  # noqa: E402
from worker.tv_data import drop_tv_tail  # noqa: E402


def with_today(key: str, past: pd.DataFrame, today: date, now: pd.Timestamp, token: str) -> pd.DataFrame:
    """History + today's completed 5m candles (Upstox gives the running day only on the intraday endpoint)."""
    enc = bp.requests.utils.quote(key, safe="")
    live = bp._frame(bp._get(f"https://api.upstox.com/v3/historical-candle/intraday/{enc}/minutes/5", token), "ts")
    if live.empty:
        return past
    mins = live["ts"].dt.hour * 60 + live["ts"].dt.minute
    live = live[(live["ts"].dt.date == today) & (live["ts"] + pd.Timedelta(minutes=5) <= now) & (mins >= 555) & (mins <= 925)]
    return pd.concat([past, live]).drop_duplicates("ts", keep="last").sort_values("ts").reset_index(drop=True)


def pt_job(args: tuple) -> list[dict]:
    symbol, s5, daily, day = args
    s5 = drop_tv_tail(s5, "ts").reset_index(drop=True)
    today = s5[s5["ts"].dt.date == day].reset_index(drop=True)
    if today.empty or (daily["timestamp"].dt.date < day).sum() < 40:
        return []
    return bf.pt_rows(bf._engine(), symbol, s5, daily, day, today)


def as_signal(row: dict, bonus: int) -> dict:
    """A replayed PT row in the shape the dashboard's ranking reads."""
    return {"symbol": row["symbol"], "signal_type": row["kind"].split()[-1], "entry": row["entry"], "stop_loss": row["stop_loss"],
            "target1": row["target1"], "outcome": row,
            "metadata": {"full_result": {"timestamp": row["bar_time"], "prime_score": min(100, float(row["score"] or 0) + bonus)}}}


def pine_rows(stocks: list[tuple], nifty: pd.DataFrame, day: date) -> tuple[list[dict], dict[str, pd.DataFrame]]:
    """PX / Morning / SIS / HARA rows of the day through the worker's own code, ranks first."""
    def v915(s5: pd.DataFrame) -> dict[date, float]:
        x = s5[(s5["ts"].dt.date < day) & (s5["ts"].dt.date >= day - timedelta(days=20))]
        x = x[x["ts"].dt.hour * 60 + x["ts"].dt.minute == FIRST_HM]
        return dict(zip(x["ts"].dt.date, x["volume"].astype(float)))

    history = {key: v915(s5) for _, key, s5, _ in stocks}
    runner = PineSignalRunner(None, None, None, None, "x")
    runner.sis = SisBook(fetch=lambda key, _token, _day: history[key])
    runner.sis.load_history(list(history), "", day)
    lo = day - timedelta(days=LOOKBACK_CALENDAR_DAYS)
    cut = lambda s5: s5[(s5["ts"].dt.date >= lo) & (s5["ts"].dt.date <= day)].reset_index(drop=True)  # noqa: E731
    n5 = cut(nifty)
    frames5 = {key: cut(s5) for _, key, s5, _ in stocks}
    for key, frame in frames5.items():
        runner.sis.update_today(key, frame, day)
    rows, frames = [], {}
    for symbol, key, _, daily in stocks:
        prior = daily[daily["timestamp"].dt.date < day]
        if len(prior) < 40 or not (frames5[key]["ts"].dt.date == day).any():
            continue
        try:
            got, tv = runner._collect_rows(symbol, key, frames5[key], DailyContext(_daily_frame(prior)), n5, day)
        except Exception as exc:
            print(f"  {symbol}: {exc!r}")
            continue
        frames[symbol] = tv[tv["ts"].dt.date == day].reset_index(drop=True)
        rows.extend(got)
    return rows, frames


def close_time(value) -> str:
    return (pd.Timestamp(value) + pd.Timedelta(minutes=5)).strftime("%H:%M")


def report(day: date, now: pd.Timestamp, signals: list[dict], pine: list[dict], frames: dict[str, pd.DataFrame], covered: str) -> str:
    last = max((f["ts"].iloc[-1] for f in frames.values() if len(f)), default=None)
    upto = close_time(last) if last is not None else "-"
    out = [f"=== {day} · {upto} tak ke candles · {covered} ==="]
    tops = {r["kind"]: r for r in top_rows(day, now, signals, pine, frames)}
    for side in ("BUY", "SELL"):
        r = tops.get(f"TOP {side}")
        if r:
            ltp = frames[r["symbol"]]["close"].iloc[-1]
            out.append(f"TOP {side:<4} {r['symbol']:<12} entry {r['entry']:.2f} ({close_time(r['bar_time'])})  SL {r['stop_loss']:.2f}  T1 {r['target1']:.2f}  abhi {ltp:.2f}  | {r['note']}")
        else:
            pick = choose(side, signals, pine)
            out.append(f"TOP {side:<4} {'koi signal nahi' if pick is None else pick['symbol'] + ' (entry candle abhi nahi)'}")
    out.append("")
    picks = sorted((r for r in pine if r["script"] == "SIS" and r["kind"].startswith("SIS PICK")), key=lambda r: r["bar_time"])
    out.append(f"SIS PEHLI PASAND: {len(picks)}")
    for r in picks:
        tag = paper_tag(r["kind"], r["bar_time"], r["entry"], r["stop_loss"], frames[r["symbol"]])
        when = close_time(r["bar_time"])
        out.append(f"  {r['symbol']:<12} {r['kind'][9:]:<4} {when} {'(09:30 wala)' if when == '09:30' else '(late, record me nahi)'} entry {r['entry']:.2f}  SL {r['stop_loss']:.2f}  | {r['note']} · {tag or 'abhi shuru'}")
    out.append("")
    hara = {(r["symbol"], r["kind"].split()[-1]) for r in pine if r["script"] == "SIS" and r["kind"].startswith("HARA")}
    agree = {}
    for r in pine:
        if r["script"] in ("PXS1", "MORNING"):
            agree.setdefault((r["symbol"], r["kind"].split()[-1]), set()).add({"PXS1": "PX", "MORNING": "MM"}[r["script"]])
    for side in ("BUY", "SELL"):
        rows = sorted((s for s in signals if s["signal_type"] == side), key=lambda s: -s["metadata"]["full_result"]["prime_score"])
        hits = [s["outcome"]["first_hit"] for s in rows]
        out.append(f"PT {side}: {len(rows)} signal · T1 pehle {hits.count('T1')} · SL pehle {hits.count('SL') + hits.count('AMBIGUOUS')} · dono nahi {len(hits) - hits.count('T1') - hits.count('SL') - hits.count('AMBIGUOUS')}")
        for s in rows[:15]:
            o, sg = s["outcome"], 1 if side == "BUY" else -1
            ltp = frames[s["symbol"]]["close"].iloc[-1] if s["symbol"] in frames else float("nan")
            tags = "+".join(sorted(agree.get((s["symbol"], side), ()))) + (" HARA" if (s["symbol"], side) in hara else "")
            out.append(f"  {s['symbol']:<12} {s['metadata']['full_result']['prime_score']:5.1f}  {close_time(o['bar_time'])}  entry {s['entry']:.2f}  SL {s['stop_loss']:.2f}  T1 {s['target1']:.2f}  abhi {ltp:.2f} ({sg * (ltp / s['entry'] - 1) * 100:+.2f}%)  {o['first_hit'] or '-':<5} {tags}")
        out.append("")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--check", default="", help="ek purana din bhi chalao, jiska live result pata hai")
    ap.add_argument("--out", default=os.path.expanduser("~/Downloads/today-result.txt"))
    a = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")
    now = pd.Timestamp.now(tz=bp.IST)
    today = now.date()
    day = date.fromisoformat(a.date) if a.date else today
    days = ([date.fromisoformat(a.check)] if a.check else []) + [day]
    end, start = today - timedelta(days=1), min(days) - timedelta(days=30)

    def candles(key: str, past: pd.DataFrame) -> pd.DataFrame:
        past = past[past["ts"].dt.date >= start] if not past.empty else past
        return with_today(key, past, today, now, token) if day == today else past

    nifty = candles(bp.NIFTY_KEY, bp.fetch_5m(bp.NIFTY_KEY, start, end, token))
    if nifty.empty or not (nifty["ts"].dt.date == day).any():
        sys.exit("Upstox se is din ka data nahi aaya. Token expire ho to app me login karke dobara chalao.")
    from worker.instruments import load_fno_stock_instruments
    from worker.sector_ranker import SectorRanker
    ranker = SectorRanker()
    sector_of, sector_keys = dict(ranker._symbol_sector), dict(ranker._sector_keys)
    changes = {}
    for name, key in sector_keys.items():
        s = change_at_bar(candles(key, bp.fetch_5m(key, start, end, token)))
        if not s.empty:
            changes[name] = s
    instruments = load_fno_stock_instruments()
    print(f"{len(instruments)} stocks, {len(changes)} sector. Download 2-3 minute...", flush=True)

    def load(inst: dict) -> tuple:
        key = inst["instrument_key"]
        sym = inst.get("trading_symbol") or key.split("|", 1)[-1]
        out = sym, key, candles(key, load_5m(sym, key, start, end, token)), bp.fetch_daily(key, end, token)
        time.sleep(0.4)   # live scanner bhi isi token se data leta hai
        return out

    stocks = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, item in enumerate(pool.map(load, instruments), 1):
            if not item[2].empty and not item[3].empty:
                stocks.append(item)
            if i % 25 == 0:
                print(f"  download {i}/{len(instruments)}", flush=True)
    table = pd.DataFrame({s[0]: change_at_bar(s[2]) for s in stocks})
    fill_sectors(changes, table, sector_of)
    chg, gain, lose = rank_table(changes)

    def bonus(row: dict) -> int:
        sec, ts, buy = sector_of.get(row["symbol"]), pd.Timestamp(row["bar_time"]), row["kind"].endswith("BUY")
        if sec not in chg.columns or ts not in chg.index:
            return 0
        move = chg.at[ts, sec] * (1 if buy else -1)
        return 10 if (gain if buy else lose).at[ts, sec] <= 3 and move > 0 else 0

    texts = []
    for d in days:
        print(f"{d} chal raha hai...", flush=True)
        have = [s for s in stocks if (s[2]["ts"].dt.date == d).any()]
        jobs = [(sym, s5[s5["ts"].dt.date <= d], daily, d) for sym, _, s5, daily in have]
        with ProcessPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) // 2)) as pool:
            pt = [r for part in pool.map(pt_job, jobs, chunksize=4) for r in part]
        signals = [as_signal(r, bonus(r)) for r in pt]
        pine, frames = pine_rows(have, nifty, d)
        texts.append(report(d, now, signals, pine, frames, f"{len(have)}/{len(instruments)} stocks"))
    text = "\n\n".join(reversed(texts))
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print("\n" + text + f"\n\nFile: {a.out}")


if __name__ == "__main__":
    main()
