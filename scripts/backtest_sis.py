"""SIS + SWING + HARA backtest on the NSE F&O stocks (Upstox 5m candles, cached on disk).

    python scripts/backtest_sis.py                       -> 1 Oct 2026 se aaj tak, summary + CSV (~/Downloads)
    python scripts/backtest_sis.py --date 2026-12-30     -> us din ke SIS / SWING signals + volume rank
"""
from __future__ import annotations

import argparse
import os
import pickle
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from backtest_pine import fetch_5m  # noqa: E402
from engine.sis_swing import SisConfig, run_symbol  # noqa: E402
from worker.instruments import load_fno_stock_instruments  # noqa: E402

CACHE = os.path.expanduser("~/.prime_sis_cache")


def load_5m(sym: str, key: str, start: date, end: date, token: str) -> pd.DataFrame:
    """Disk cache: purana data dobara download nahi hota, sirf naye din jodte hain."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{sym}.pkl")
    old = pd.DataFrame()
    if os.path.exists(path):
        try:
            old = pickle.load(open(path, "rb"))
        except Exception:
            old = pd.DataFrame()
    fetch_from = start
    if not old.empty and old["ts"].min().date() <= start + timedelta(days=3):
        fetch_from = max(start, old["ts"].max().date() - timedelta(days=2))
    new = fetch_5m(key, fetch_from, end, token)
    df = pd.concat([old, new]).drop_duplicates("ts").sort_values("ts").reset_index(drop=True) if not old.empty else new
    if not df.empty:
        pickle.dump(df, open(path, "wb"))
    return df


def stats(x: pd.DataFrame) -> str:
    if x.empty:
        return "0 trades"
    r = x["r"]
    return f"{len(x):5d} trades | avg {r.mean():+.2f}R | win {100 * (r > 0).mean():4.1f}% | total {r.sum():+7.1f}R"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="from_", default="2026-10-01")
    ap.add_argument("--date", default="")
    ap.add_argument("--symbols", default="")
    ap.add_argument("--out", default=os.path.expanduser("~/Downloads/sis-backtest-trades.csv"))
    ap.add_argument("--summary", default=os.path.expanduser("~/Downloads/sis-backtest-summary.txt"))
    args = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    end = date.fromisoformat(args.date) if args.date else (now.date() if now.hour >= 16 else now.date() - timedelta(days=1))
    report_from = end if args.date else date.fromisoformat(args.from_)
    start = (end if args.date else report_from) - timedelta(days=30)  # warm-up: 2-din levels, 14 din ka 9:15 volume
    insts = load_fno_stock_instruments()
    if args.symbols:
        want = {s.strip().upper() for s in args.symbols.split(",")}
        keep = [i for i in insts if (i.get("trading_symbol") or i["instrument_key"].split("|", 1)[-1]).upper() in want]
    else:
        keep = insts
    print(f"{len(keep)} stocks, {start}..{end} (report from {report_from})")
    cfg = SisConfig()

    def work(inst: dict) -> list[dict]:
        key = inst["instrument_key"]
        sym = inst.get("trading_symbol") or key.split("|", 1)[-1]
        d5 = load_5m(sym, key, start, end, token)
        if d5.empty:
            return []
        rows = run_symbol(d5, cfg, report_from)
        for r in rows:
            r["symbol"] = sym
        return rows

    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for k, part in enumerate(pool.map(work, keep), 1):
            rows.extend(part)
            if k % 25 == 0:
                print(f"  {k}/{len(keep)} stocks")
    df = pd.DataFrame(rows)
    if df.empty:
        print("Koi data/signal nahi mila.")
        return
    vr = df[df["kind"] == "vr"][["day", "symbol", "vr"]].dropna().copy()
    vr["rank"] = vr.groupby("day")["vr"].rank(ascending=False, method="first")
    ev = df[df["kind"] != "vr"].drop(columns=["vr"], errors="ignore").merge(vr, on=["day", "symbol"], how="left")
    ev = ev.sort_values(["day", "entry_time", "symbol"])

    if args.date:
        print(f"\n=== {args.date} ===")
        cols = ["symbol", "kind", "side", "entry_time", "entry", "stop", "risk_pct", "sis", "hara", "rank", "vr"]
        print(ev[[c for c in cols if c in ev.columns]].to_string(index=False, float_format=lambda v: f"{v:.2f}"))
        return

    sw = ev[ev["kind"] == "swing"].copy()
    sis = ev[ev["kind"] == "sis"].copy()
    for col in ("sis", "hara", "small_broke_first"):
        sw[col] = sw[col].fillna(False).astype(bool)
    sw["rank"] = sw["rank"].fillna(999)
    sis["rank"] = sis["rank"].fillna(999)
    first = sw[(sw["sis"]) & (sw["rank"] <= 20)]
    second = sw[(~sw["sis"]) & (sw["first"] == 0) & (~sw["small_broke_first"]) & (sw["hara"]) & (sw["rank"] <= 50)]
    rest = sw[~sw["sis"]]
    sis_day = set(zip(sw["day"], sw["symbol"], sw["side"]))
    watch = sis[(sis["rank"] <= 20) & ~sis.apply(lambda r: (r["day"], r["symbol"], r["side"]) in sis_day, axis=1)]
    lines = [f"SIS + SWING + HARA backtest  {report_from} .. {end}  ({len(keep)} stocks, cost 0.06%)", ""]
    lines += ["PEHLI PASAND  (SIS + Swing entry + vol rank 1-20): " + stats(first),
              "DOOSRI PASAND (Swing 9:15 first, chhoti ne high na toda, HARA, rank<=50, SIS nahi): " + stats(second),
              "BAAKI SWING (bina SIS): " + stats(rest),
              "SABHI SWING: " + stats(sw), ""]
    for name, part in (("PEHLI", first), ("DOOSRI", second)):
        for side in ("BUY", "SELL"):
            lines.append(f"  {name} {side}: " + stats(part[part["side"] == side]))
    lines += ["", "SIRF NAZAR (SIS + rank<=20, Swing entry nahi): "
              f"{len(watch)} signals | 9:25 se 15:10 tak avg move {watch['eod_pct'].mean():+.2f}% | "
              f"seedhi disha me {100 * (watch['eod_pct'] > 0).mean():.0f}%", ""]
    lines.append("Mahine-wise avg R (PEHLI + DOOSRI milakar):")
    both = pd.concat([first, second]).drop_duplicates(["day", "symbol", "side"])
    if not both.empty:
        both["month"] = pd.to_datetime(both["day"]).dt.strftime("%Y-%m")
        for m, part in both.groupby("month"):
            lines.append(f"  {m}: {stats(part)}")
        mid = sorted(both["day"])[len(both) // 2]
        lines += ["", f"Pehla aadha (<{mid}): " + stats(both[both["day"] < mid]),
                  f"Doosra aadha (>={mid}): " + stats(both[both["day"] >= mid])]
    text = "\n".join(lines)
    print("\n" + text)
    ev.to_csv(args.out, index=False)
    open(args.summary, "w", encoding="utf-8").write(text + "\n")
    print(f"\nFiles: {args.out}\n       {args.summary}")


if __name__ == "__main__":
    main()
