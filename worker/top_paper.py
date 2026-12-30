"""Paper trades of the dashboard's TOP BUY / TOP SELL cards, one of each per day.

Same ranking as the cards, but only with what was known at the decision time:
  TOP BUY   09:35 (09:30 candle closed): A+ = PT + PX + Morning, A = PT + PX; then the PT score at signal time.
            No combo by then: best score among PT signals of the 09:15 / 09:20 candles.
  TOP SELL  09:25 (09:20 candle closed): best score among PT signals of the 09:15 / 09:20 candles.
Entry is the price at that moment (close of the decision candle), not the older price printed on the card. SL and T1 are
the card's. If SL or T1 was already touched before that, there is no trade ("skip").
Exit is the SIS one: at 1R the stop moves to cost, then trails 1R behind the best price, 15:15 at the latest. Closing
everything at T1 cut the rare big days short (CUPID, 30 Dec 2026); over Apr-Dec 2026 both exits averaged about the same.
Rows go to `pine_signals` as script SIS, kind "TOP BUY" / "TOP SELL", result in the note ("paper +0.90R trail").
"""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from engine.sis_swing import SisConfig, simulate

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
        item = {"symbol": s["symbol"], "at": at, "score": float(score if score is not None else s.get("score") or 0),
                "stop": float(s["stop_loss"]), "t1": float(s["target1"]), "grade": ""}
        if s["symbol"] not in pt or at < pt[s["symbol"]]["at"]:
            pt[s["symbol"]] = item
    if side == "BUY":
        seen: dict[str, set[str]] = {}
        for r in pine_rows:
            kind = str(r["kind"]).upper()
            wanted = PX_KINDS if r["script"] == "PXS1" else MM_KINDS if r["script"] == "MORNING" else ()
            if wanted and kind.endswith("BUY") and kind.startswith(wanted) and _minutes(_ist(r["bar_time"])) <= limit:
                seen.setdefault(r["symbol"], set()).add(r["script"])
        for symbol, item in pt.items():
            scripts = seen.get(symbol, set())
            if "PXS1" in scripts:
                item["grade"] = "A+" if "MORNING" in scripts else "A"
        combos = [x for x in pt.values() if x["grade"]]
        if combos:
            return min(combos, key=lambda x: (x["grade"] != "A+", -x["score"], x["symbol"]))
    early = [x for x in pt.values() if x["at"] <= EARLY]
    return min(early, key=lambda x: (-x["score"], x["symbol"])) if early else None


def result(side: str, pick: dict[str, Any], day: pd.DataFrame) -> dict[str, Any] | None:
    """Entry at the decision candle's close, then SL / trail / 15:15. None while that candle is not there yet."""
    mins = [_minutes(_ist(t)) for t in day["ts"]]
    if DECISION[side] not in mins:
        return None
    i = mins.index(DECISION[side])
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
    r, why, _ = simulate({"o": o, "h": h, "l": l, "c": c}, i, entry, stop, SisConfig(cost=COST))
    return {**out, "note": f"paper {r:+.2f}R {'open' if why == 'eod' else why}"}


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
        rows.append({"trade_date": today.isoformat(), "script": "SIS", "symbol": pick["symbol"], "kind": f"TOP {side}",
                     "bar_time": _ist(res["ts"]).isoformat(), "price": res["entry"], "entry": res["entry"],
                     "stop_loss": pick["stop"], "target1": pick["t1"], "target2": None, "note": f"{head} · {res['note']}"})
    return rows
