"""Paper trades of the dashboard's TOP BUY / TOP SELL cards, one of each per day.

Same ranking as the cards, final at the decision time:
  TOP BUY   09:35 (09:30 candle closed): A+ = PT + PX + Morning, A = PT + PX; then the PT score at signal time.
            No combo by then: best score among PT signals of the 09:15 / 09:20 candles.
  TOP SELL  09:25 (09:20 candle closed): best score among PT signals of the 09:15 / 09:20 candles.
Entry (Akash's rule, 1 Jan 2027) is the signal itself: the close of the candle that completes it. Without a combo that is the
PT candle; for A+ / A it is the candle on which the last of PT, PX and Morning arrived. The plain PT price would be too good
on days the combo came later (+0.09R instead of -0.06R over 182 days). SL and T1 are the card's. If SL or T1 was already
touched between the PT candle and the entry, there is no trade ("skip"). Notes carry "signal entry"; rows without it are from
the older rule, which entered at the decision time.
Exit (Akash's rule): half the quantity is sold at T1, the stop of the other half moves to cost, and that half is closed at
15:15. Before T1 the full quantity has the card's SL.
Rows go to `pine_signals` as script SIS, kind "TOP BUY" / "TOP SELL", result in the note ("T1 half · paper +0.90R open").
"""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

IST = "Asia/Kolkata"
COST = 0.0006
DECISION = {"BUY": 9 * 60 + 30, "SELL": 9 * 60 + 20}   # start of the last candle that may be used
EARLY = 9 * 60 + 20
PX_KINDS = ("TOP PICK", "PRIME", "S1")
MM_KINDS = ("BOTH", "PRIME", "S1")


def _ist(value: Any) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize(IST) if ts.tzinfo is None else ts.tz_convert(IST)


def _minutes(ts: pd.Timestamp) -> int:
    return ts.hour * 60 + ts.minute


def choose(side: str, signals: list[dict[str, Any]], pine_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The card's stock at the decision time, or None."""
    limit = DECISION[side]
    pt: dict[str, dict[str, Any]] = {}
    for s in signals:
        full = (s.get("metadata") or {}).get("full_result") or {}
        if s.get("signal_type") != side or not full.get("timestamp") or not all(s.get(k) for k in ("entry", "stop_loss", "target1")):
            continue
        at = _minutes(_ist(full["timestamp"]))
        if at > limit:
            continue
        score = full.get("prime_score")
        item = {"symbol": s["symbol"], "at": at, "enter": at, "score": float(score if score is not None else s.get("score") or 0),
                "stop": float(s["stop_loss"]), "t1": float(s["target1"]), "grade": "",
                "late": bool(full.get("backfilled"))}
        if s["symbol"] not in pt or at < pt[s["symbol"]]["at"]:
            pt[s["symbol"]] = item
    if side == "BUY":
        seen: dict[str, dict[str, int]] = {}   # symbol -> script -> its first candle
        for r in pine_rows:
            kind = str(r["kind"]).upper()
            wanted = PX_KINDS if r["script"] == "PXS1" else MM_KINDS if r["script"] == "MORNING" else ()
            if wanted and kind.endswith("BUY") and kind.startswith(wanted) and _minutes(_ist(r["bar_time"])) <= limit:
                first = seen.setdefault(r["symbol"], {})
                first[r["script"]] = min(first.get(r["script"], limit), _minutes(_ist(r["bar_time"])))
        for symbol, item in pt.items():
            scripts = seen.get(symbol, {})
            if "PXS1" in scripts:
                item["grade"] = "A+" if "MORNING" in scripts else "A"
                item["enter"] = max(item["at"], *scripts.values())
        combos = [x for x in pt.values() if x["grade"]]
        if combos:
            return min(combos, key=lambda x: (x["grade"] != "A+", -x["score"], x["symbol"]))
    early = [x for x in pt.values() if x["at"] <= EARLY]
    return min(early, key=lambda x: (-x["score"], x["symbol"])) if early else None


def half_exit(o, h, l, c, i: int, entry: float, stop: float, t1: float, cost: float = COST) -> tuple[float, str, bool]:
    """(R after cost, "stop" | "cost" | "open", T1 done). Prices as for a BUY (SELL: negated). "open" = held to the last candle.

    A candle that touches SL and T1 counts as SL. In the T1 candle itself only its close can take the second half out at cost.
    """
    risk = entry - stop
    fee = cost * abs(entry) / risk
    for k in range(i + 1, len(c)):
        if l[k] <= stop:
            return (min(stop, o[k]) - entry) / risk - fee, "stop", False
        if h[k] >= t1:
            first = 0.5 * (t1 - entry) / risk
            if c[k] <= entry:
                return first - fee, "cost", True
            for m in range(k + 1, len(c)):
                if l[m] <= entry:
                    return first + 0.5 * (min(entry, o[m]) - entry) / risk - fee, "cost", True
            return first + 0.5 * (c[-1] - entry) / risk - fee, "open", True
    return (c[-1] - entry) / risk - fee, "open", False


def result(side: str, pick: dict[str, Any], day: pd.DataFrame) -> dict[str, Any] | None:
    """Entry at the close of the candle that completed the signal, then half_exit. None while that candle is not there yet."""
    mins = [_minutes(_ist(t)) for t in day["ts"]]
    if pick["enter"] not in mins:
        return None
    i = mins.index(pick["enter"])
    sg = 1 if side == "BUY" else -1
    o, c = day["open"].to_numpy(float) * sg, day["close"].to_numpy(float) * sg
    h, l = (day["high"].to_numpy(float), day["low"].to_numpy(float)) if sg == 1 else (-day["low"].to_numpy(float), -day["high"].to_numpy(float))
    entry, stop, t1 = c[i], pick["stop"] * sg, pick["t1"] * sg
    out = {"ts": day["ts"].iloc[i], "entry": float(day["close"].iloc[i])}
    before = [k for k in range(i + 1) if mins[k] > pick["at"]]
    if entry <= stop or entry >= t1 or any(l[k] <= stop or h[k] >= t1 for k in before):
        return {**out, "note": "paper +0.00R skip"}
    if i == len(c) - 1:
        return None
    r, why, booked = half_exit(o, h, l, c, i, entry, stop, t1)
    return {**out, "note": f"{'T1 half · ' if booked else ''}paper {r:+.2f}R {why}"}


def hara_known(side: str, symbol: str, pine_rows: list[dict[str, Any]]) -> bool:
    return any(r["symbol"] == symbol and str(r["kind"]).upper() == f"HARA {side}" and _minutes(_ist(r["bar_time"])) <= DECISION[side]
               for r in pine_rows)


def top_rows(today: date, now: pd.Timestamp, signals: list[dict[str, Any]], pine_rows: list[dict[str, Any]],
             frames: dict[str, pd.DataFrame]) -> list[dict[str, Any]]:
    """Rows for today. Five minutes after the decision candle, so every signal of that candle is already stored."""
    rows = []
    for side in ("BUY", "SELL"):
        if now.date() == today and _minutes(now) < DECISION[side] + 10:
            continue
        pick = choose(side, signals, pine_rows)
        if pick is None or pick["symbol"] not in frames:
            continue
        res = result(side, pick, frames[pick["symbol"]])
        if res is None:
            continue
        head = f"score {pick['score']:.1f}" + (f" · {pick['grade']}" if pick["grade"] else "")
        head += f" · HARA {'✓' if hara_known(side, pick['symbol'], pine_rows) else '✗'}"
        head += (" · baad me bhara" if pick["late"] else "") + " · signal entry"
        rows.append({"trade_date": today.isoformat(), "script": "SIS", "symbol": pick["symbol"], "kind": f"TOP {side}",
                     "bar_time": _ist(res["ts"]).isoformat(), "price": res["entry"], "entry": res["entry"],
                     "stop_loss": pick["stop"], "target1": pick["t1"], "target2": None, "note": f"{head} · {res['note']}"})
    return rows
