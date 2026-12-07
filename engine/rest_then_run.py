"""Port of the "Daily Watch (Rest Then Run)" part of the Pine script
"Prime Scanner + Rest Then Run Watch".

Daily stage (``rt_daily_state``): after every completed daily candle a stock is
either on the watch (``w == 1``) or not. A watch starts on a REST day (small
body after a strong run in an uptrend) or a TURN day (pullback recovery), keeps
the day's high as the watch level, and ends when the close is above the level,
below EMA20, or after ``rt_days`` sessions. The returned state is what an
intraday chart sees on the next day (``w[1]``, ``lv[1]``, ``code[1]``).

Intraday stage (``run_rt``): the first 5m close above the watch level (MOVE).

Stars (``code`` bits): 1 = NR4 yesterday, 2 = W (closed within 0.75% of the high),
4 = within 10% of the 52-week high.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from engine.pine_common import NAN, atr as _atr, is_nan, prepare_intraday

RT_DAYS = 3
POWER_ATR = 3.0
BODY_ATR = 0.35
USE_TURN = True
WATCH_PCT = 0.75
LAST_MOVE_HHMM = 1430      # "5m MOVE: no signal after (HHMM)", bar OPEN time


@dataclass(frozen=True)
class RTWatch:
    active: bool
    level: float
    code: int            # star bits of yesterday's candle
    fresh_kind: str      # "REST" / "TURN" when this watch started on the last daily candle, else ""


def n_stars(code: int) -> int:
    return (code % 2) + ((code // 2) % 2) + ((code // 4) % 2)


def star_text(code: int) -> str:
    parts = ["★" * n_stars(code)] if n_stars(code) else []
    if code % 2 == 1:
        parts.append("NR")
    if (code // 2) % 2 == 1:
        parts.append("W")
    if (code // 4) % 2 == 1:
        parts.append("52H")
    return " ".join(parts)


def _ema(values: np.ndarray, n: int) -> np.ndarray:
    """ta.ema: first value is the first close, then the usual recursion."""
    return pd.Series(values).ewm(span=n, adjust=False).mean().to_numpy()


def _wmax(a: np.ndarray, i: int, n: int) -> float:
    return float(a[i - n + 1:i + 1].max()) if i - n + 1 >= 0 else NAN


def _wmin(a: np.ndarray, i: int, n: int) -> float:
    return float(a[i - n + 1:i + 1].min()) if i - n + 1 >= 0 else NAN


def rt_daily_state(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray,
                   rt_days: int = RT_DAYS, power_atr: float = POWER_ATR, body_atr: float = BODY_ATR,
                   use_turn: bool = USE_TURN, watch_pct: float = WATCH_PCT) -> RTWatch | None:
    n = len(c)
    if n < 30:
        return None
    e = _ema(c, 20)
    a = _atr(h, l, c, 14)
    dr = h - l

    w = 0
    lv = NAN
    age = 0
    fresh = ""
    code = 0
    for i in range(n):
        fresh = ""
        ai, a1 = a[i], (a[i - 1] if i >= 1 else NAN)
        hi15, lo15 = _wmax(h, i, 15), _wmin(l, i, 15)
        hi8, lo3 = _wmax(h, i, 8), _wmin(l, i, 3)
        trend = i >= 3 and c[i] > e[i] and e[i] >= e[i - 3]
        power = (not is_nan(ai) and not is_nan(hi15) and not is_nan(lo15)
                 and hi15 - lo15 >= power_atr * ai)
        rest = not is_nan(a1) and abs(c[i] - o[i]) <= body_atr * a1
        turn = (use_turn and i >= 1 and not is_nan(a1) and not is_nan(hi8) and not is_nan(lo3)
                and hi8 - lo3 >= a1 and c[i] > o[i] and c[i] > h[i - 1] and h[i] < hi8)
        setup = bool(trend and power and (rest or turn))

        low4 = _wmin(dr, i, 4)
        h252 = _wmax(h, i, 252)
        s_nr = not is_nan(low4) and dr[i] <= low4
        s_w = c[i] > 0 and 100.0 * (h[i] - c[i]) / c[i] <= watch_pct
        s_52 = not is_nan(h252) and c[i] >= h252 * 0.90
        code = (1 if s_nr else 0) + (2 if s_w else 0) + (4 if s_52 else 0)

        if w == 1:
            age += 1
            if c[i] > lv or c[i] < e[i] or age >= rt_days:
                w = 0
            elif setup and h[i] < lv:
                lv = float(h[i])
        elif setup:
            w = 1
            fresh = "REST" if rest else "TURN"
            lv = float(h[i])
            age = 0

    return RTWatch(active=bool(w == 1), level=lv if w == 1 else NAN, code=int(code), fresh_kind=fresh)


def run_rt(stock: pd.DataFrame, watch: RTWatch | None, last_hhmm: int = LAST_MOVE_HHMM) -> list[dict[str, Any]]:
    """MOVE event for the last trading day in `stock`: first 5m close above the watch level."""
    if watch is None or not watch.active or is_nan(watch.level):
        return []
    x = prepare_intraday(stock)
    if x.empty:
        return []
    today = x["date"].iloc[-1]
    close = x["close"].to_numpy()
    low = x["low"].to_numpy()
    dates = list(x["date"])
    open_min = x["open_min"].to_numpy()
    day_low = NAN
    prev_date = None
    for i in range(len(x)):
        if dates[i] != prev_date:
            day_low = NAN
            prev_date = dates[i]
        day_low = low[i] if is_nan(day_low) else min(day_low, low[i])
        if dates[i] != today or i == 0:
            continue
        if not (555 <= open_min[i] < 930):
            continue
        hhmm = (int(open_min[i]) // 60) * 100 + int(open_min[i]) % 60
        if hhmm > last_hhmm:
            break
        if close[i] > watch.level and close[i - 1] <= watch.level:
            entry = float(close[i])
            stop = float(day_low)
            risk = entry - stop
            ev: dict[str, Any] = {
                "ts": x["ts"].iloc[i], "kind": "RT_MOVE", "side": "BUY",
                "entry": entry, "stop": round(stop, 2) if risk > 0 else None,
                "t1": round(entry + risk, 2) if risk > 0 else None,
                "t2": round(entry + 2 * risk, 2) if risk > 0 else None,
                "note": f"Watch level {watch.level:.2f} | {star_text(watch.code) or 'no stars'}",
            }
            return [ev]
    return []
