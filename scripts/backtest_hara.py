"""Kya top gainers/losers me HARA hota hi hai? Aur HARA dikhne ke baad lene par kya milta hai?

Saved 5m candles (SIS_CONFIRM wale) par, April 2026 se. HARA yahan akela hai: SIS/Swing ki shart nahi.
    python scripts/backtest_hara.py      -> ~/Downloads/hara-summary.txt, hara-days.csv
"""
from __future__ import annotations

import os
import pickle
import sys
from datetime import date

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from backtest_sis import CACHE  # noqa: E402
from engine.sis_swing import SisConfig, _arrays, hara_buy, prepare, simulate  # noqa: E402

FROM = date(2026, 4, 1)
CFG = SisConfig()


def symbol_days(sym: str, df5: pd.DataFrame) -> list[dict]:
    d = prepare(df5)
    groups = {k: g.reset_index(drop=True) for k, g in d.groupby("day")}
    days, out = sorted(groups), []
    for i in range(3, len(days)):
        if days[i] < FROM:
            continue
        g, prev = groups[days[i]], groups[days[i - 1]]
        if len(g) < 60:
            continue
        base = float(prev["close"].iloc[-1])
        row = {"day": str(days[i]), "symbol": sym, "ret": (float(g["close"].iloc[-1]) / base - 1) * 100}
        for side, mirror in (("BUY", False), ("SELL", True)):
            a = _arrays(g, mirror)
            level = -prev["low"].min() if mirror else prev["high"].max()
            dk = next((k for k in range(len(a["c"])) if a["hm"][k] <= CFG.dekho_start_max and a["c"][k] > level), None)
            row[f"{side}_dekho"] = dk is not None
            j = hara_buy(a, level, dk, CFG) if dk is not None else None
            row[f"{side}_hara"] = j is not None
            if j is None or j >= len(a["c"]) - 1:
                continue
            entry, sgn = a["c"][j], -1 if mirror else 1
            row[f"{side}_hm"] = int(a["hm"][j]) + 5
            row[f"{side}_done"] = (abs(entry) / base - 1) * 100 * sgn            # HARA tak itna move ho chuka tha
            row[f"{side}_left"] = (a["c"][-1] - entry) / abs(entry) * 100         # uske baad 15:15 tak itna mila
            stop = a["l"][dk] - CFG.stop_buf * abs(a["l"][dk])                    # DEKHO candle toote to HARA khatam
            if entry > stop:
                row[f"{side}_risk"] = (entry - stop) / abs(entry) * 100
                row[f"{side}_r"] = simulate(a, j, entry, stop, CFG)[0]
        out.append(row)
    return out


def ci(x: pd.DataFrame, col: str) -> str:
    g = x.groupby("day")[col].agg(["sum", "count"]).to_numpy(float)
    if len(g) < 10:
        return "[kam data]"
    p = np.random.default_rng(7).integers(0, len(g), (2000, len(g)))
    m = g[p, 0].sum(1) / g[p, 1].sum(1)
    return f"[{np.percentile(m, 5):+.2f},{np.percentile(m, 95):+.2f}]"


def report(df: pd.DataFrame) -> str:
    n_day = df.groupby("day")["symbol"].transform("count")
    df = df[n_day >= 150].copy()
    df["up"] = df.groupby("day")["ret"].rank(ascending=False, method="first") <= 10
    df["down"] = df.groupby("day")["ret"].rank(ascending=True, method="first") <= 10
    out = [f"HARA aur top movers: {df['day'].min()} .. {df['day'].max()}, {df['day'].nunique()} din, {df['symbol'].nunique()} stocks", ""]
    for side, top, name in (("BUY", "up", "TOP 10 GAINERS"), ("SELL", "down", "TOP 10 LOSERS")):
        t, h = df[df[top]], df[df[f"{side}_hara"]]
        t_h = t[t[f"{side}_hara"]]
        out += [f"== {name} / {side}",
                f"{name} me HARA bana: {100 * t[f'{side}_hara'].mean():.0f}%   (baaki stocks me {100 * df.loc[~df[top], f'{side}_hara'].mean():.0f}%)",
                f"Ek din me HARA wale stocks: {len(h) / df['day'].nunique():.0f}   unme se top 10 me gaye: {100 * h[top].mean():.0f}%   (bina kisi filter ke {100 * df[top].mean():.0f}%)",
                f"Top 10 wale: HARA tak {t_h[f'{side}_done'].mean():+.2f}% ho chuka, uske baad {t_h[f'{side}_left'].mean():+.2f}% mila",
                "HARA par sab lene se (entry = HARA candle close, SL = DEKHO candle ke paar, exit = 1R cost phir trail):"]
        cuts = [("sab HARA", h), ("April-September", h[h["day"] < "2026-10-01"]), ("October-December", h[h["day"] >= "2026-10-01"]),
                ("HARA 09:25 tak", h[h[f"{side}_hm"] <= 565]), ("HARA 09:30-10:00", h[h[f"{side}_hm"].between(570, 600)]),
                ("HARA 10:00 ke baad", h[h[f"{side}_hm"] > 600])]
        for label, x in cuts:
            y = x[x[f"{side}_r"].notna()] if f"{side}_r" in x else x.iloc[:0]
            if len(y):
                out.append(f"  {label:<20} {len(y):5d} trades  {y[f'{side}_r'].mean():+.3f}R {ci(y, f'{side}_r')}  win {100 * (y[f'{side}_r'] > 0).mean():.0f}%  15:15 tak {y[f'{side}_left'].mean():+.2f}%")
        out.append("")
    out.append("Dhyan: 'top 10' din khatam hone par pata chalta hai. Trade ke liye 'HARA par sab lene se' wali line dekhni hai.")
    return "\n".join(out)


def main() -> None:
    files = sorted(f for f in os.listdir(CACHE) if f.endswith(".pkl")) if os.path.isdir(CACHE) else []
    if not files:
        sys.exit("Saved candles nahi mile: pehle SIS_CONFIRM.command chalao.")
    rows: list[dict] = []
    for i, f in enumerate(files, 1):
        try:
            rows += symbol_days(f[:-4], pickle.load(open(os.path.join(CACHE, f), "rb")))
        except Exception as exc:
            print(f"  {f}: {exc!r}")
        if i % 50 == 0:
            print(f"  {i}/{len(files)}", flush=True)
    df = pd.DataFrame(rows)
    text = report(df)
    folder = os.path.expanduser("~/Downloads")
    df.to_csv(os.path.join(folder, "hara-days.csv"), index=False)
    open(os.path.join(folder, "hara-summary.txt"), "w", encoding="utf-8").write(text + "\n")
    print("\n" + text)


if __name__ == "__main__":
    main()
