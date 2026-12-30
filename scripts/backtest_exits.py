"""Wahi signals, alag exit: kya nuksaan exit ki wajah se hai? edge-confirm-signals.csv + saved 5m candles (download nahi).

A) 1R par poora becho   B) SL wahi, 15:10 tak hold   C) 1R par SL cost par, phir best se 1R peeche trail
D) 1R (T1) par aadha becho, baaki aadhe ka SL cost par, 15:15 par exit
Rows: ~/Downloads/exit-test-trades.csv
"""
from __future__ import annotations

import os
import pickle
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import backtest_edge as be  # noqa: E402
from backtest_sis import CACHE  # noqa: E402
from engine.sis_swing import SisConfig, simulate  # noqa: E402
from worker.top_paper import half_exit  # noqa: E402

COST = be.COST / 100


def exits(day: pd.DataFrame, ts: pd.Timestamp, side: str, entry: float, stop: float) -> dict | None:
    """R (kharcha kaat kar) for the three exits. day: that session's 5m candles, 09:15-15:10."""
    at = np.flatnonzero((day["ts"] == ts).to_numpy())
    if not len(at) or at[0] >= len(day) - 1 or entry == stop:
        return None
    i, o, h, l, c = int(at[0]), *(day[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    if side == "SELL":
        o, h, l, c, entry, stop = -o, -l, -h, -c, -entry, -stop
    risk = entry - stop
    if risk <= 0:
        return None
    fee = COST * abs(entry) / risk
    t1, res = entry + risk, {}
    res["target"] = res["hold"] = (c[-1] - entry) / risk - fee
    for k in range(i + 1, len(c)):
        if l[k] <= stop:                          # dono ek candle me: stop pehle maana
            res["target"] = res["hold"] = (min(stop, o[k]) - entry) / risk - fee
            break
    for k in range(i + 1, len(c)):
        if l[k] <= stop:
            break
        if h[k] >= t1:
            res["target"] = 1 - fee
            break
    res["trail"] = simulate({"o": o, "h": h, "l": l, "c": c}, i, entry, stop, SisConfig(cost=COST))[0]
    res["half"] = half_exit(o, h, l, c, i, entry, stop, t1, COST)[0]
    return res


def main() -> None:
    folder = os.path.expanduser("~/Downloads")
    path = os.path.join(folder, "edge-confirm-signals.csv")
    if not os.path.exists(path):
        sys.exit("edge-confirm-signals.csv nahi mili: pehle EDGE_CONFIRM.command chalao.")
    df = pd.read_csv(path, low_memory=False)
    df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.tz_convert("Asia/Kolkata")
    combo = be.combo_frame(df).assign(set="COMBO")
    pt = df[df["script"] == "PT"].drop_duplicates(["day", "symbol", "side"]).assign(set="PT")
    out = []
    for sym, g in pd.concat([pt, combo]).groupby("symbol"):
        try:
            s5 = pickle.load(open(os.path.join(CACHE, f"{sym}.pkl"), "rb"))
        except Exception:
            print(f"  {sym}: saved candles nahi mile")
            continue
        hm = s5["ts"].dt.hour * 60 + s5["ts"].dt.minute
        days = {str(k): v.reset_index(drop=True) for k, v in s5[hm <= 15 * 60 + 10].groupby(s5["ts"].dt.date)}
        for r in g.itertuples():
            frame = days.get(r.day)
            res = exits(frame, r.ts, r.side, r.entry, r.stop) if frame is not None else None
            if res:
                out.append({"set": r.set, "day": r.day, "month": r.month, "symbol": sym, "side": r.side, "hm": r.hm, "risk_pct": r.risk_pct,
                            "score_live": r.score_live, "breadth_up": r.breadth_up, "sector_ok": r.sector_ok, **res})
    res = pd.DataFrame(out)
    res.to_csv(os.path.join(folder, "exit-test-trades.csv"), index=False)
    print(res.groupby(["set", "side"])[["target", "hold", "trail", "half"]].mean().round(3))


if __name__ == "__main__":
    main()
