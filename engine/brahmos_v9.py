"""Port of the Pine script "Brahmos Pro V9" (5m entries on daily watchlists).

Only the default "Auto" setup mode is ported (Local base + Pullback pause), the
only mode the dashboard uses. Brahmos V4 and Compression modes are not ported.

Two stages, like the Pine script:

1. Daily watch (``daily_watch_state``): a state machine run bar by bar over the
   stock's completed daily candles. After yesterday's candle it says whether the
   stock is on the watchlist, at which level (``setupHigh``) and which kind of
   setup (local base / pullback pause). This is what ``request.security(...,
   f_scan(1))`` returns on an intraday chart.

2. Intraday trigger (``run_brahmos``): on a closed 5m candle, a close above the
   watch level or above yesterday's high, plus: yesterday's close above its
   daily SMA20, close above session VWAP, stop = day low - 1 tick, one signal per
   day. Per the project rule only candles closing up to 09:45 IST are used.

Conventions are those of ``engine/pine_common.py``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from engine.pine_common import IST, NAN, atr as _atr, is_nan, prepare_intraday

LOCAL_BASE = 1
PULLBACK = 2
KIND_NAMES = {LOCAL_BASE: "Local base", PULLBACK: "Pullback pause"}

TICK = 0.05             # NSE tick size (syminfo.mintick)
WATCH_SESSIONS = 4      # "Watch for trading sessions"
LAST_ENTRY_HHMM = 945   # project rule: Brahmos signals only until 09:45 (candle close time)
RR = 2.0                # "Book half at x risk"
RISK_MONEY = 2000.0     # "Risk per trade (Rs), for quantity"


@dataclass(frozen=True)
class DailyWatch:
    """Brahmos daily state as of yesterday's close."""

    waiting: bool
    level: float           # setupHigh (the watch level)
    low: float             # setupLow
    kind: int              # LOCAL_BASE / PULLBACK / 0
    pdh: float             # yesterday's high
    prev_close: float      # yesterday's close
    prev_sma20: float      # daily SMA20 as of yesterday
    prev_atr: float        # daily ATR14 as of yesterday
    stock_roc20: float     # ta.roc(close, 20) as of yesterday (percent)


def _sma(values: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(values), np.nan)
    if len(values) >= n:
        c = np.cumsum(np.insert(values, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def _roc(values: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(values), np.nan)
    if len(values) > n:
        out[n:] = 100.0 * (values[n:] - values[:-n]) / values[:-n]
    return out


def _at(arr: np.ndarray, i: int) -> float:
    return float(arr[i]) if 0 <= i < len(arr) else NAN


def _window_max(arr: np.ndarray, end: int, n: int) -> float:
    """Highest of arr[end-n+1 .. end]; NaN when the window is incomplete or has NaN."""
    start = end - n + 1
    if start < 0 or end >= len(arr):
        return NAN
    w = arr[start:end + 1]
    return NAN if np.isnan(w).any() else float(w.max())


def _window_min(arr: np.ndarray, end: int, n: int) -> float:
    start = end - n + 1
    if start < 0 or end >= len(arr):
        return NAN
    w = arr[start:end + 1]
    return NAN if np.isnan(w).any() else float(w.min())


def daily_watch_state(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray,
                      watch_sessions: int = WATCH_SESSIONS) -> DailyWatch | None:
    """Run the f_scan state machine (Auto mode) over completed daily candles."""
    n = len(c)
    if n < 30:
        return None
    basis = _sma(c, 20)
    atr = _atr(h, l, c, 14)
    day_range = h - l

    waiting = False
    setup_bar = -1
    setup_kind = 0
    setup_high = NAN
    setup_low = NAN
    prev_pullback_ready = False

    for i in range(n):
        box_high = _window_max(h, i, 3)
        box_low = _window_min(l, i, 3)
        a = _at(atr, i)
        a1 = _at(atr, i - 1)
        a3 = _at(atr, i - 3)
        b = _at(basis, i)

        three_day = (not is_nan(_at(l, i - 2)) and i >= 2 and a3 > 0 and not is_nan(box_high)
                     and box_high - box_low <= 2.0 * a3) if not is_nan(a3) else False
        local_ready = (not is_nan(a) and a > 0 and three_day and not is_nan(b)
                       and c[i] >= b - 0.5 * a and box_high - c[i] <= a)

        # Pullback pause: prior swing high is the highest of high[3..7].
        prior_swing_high = NAN
        if i >= 7:
            prior_swing_high = float(np.max(h[i - 7:i - 2]))
        pulled_back = (i >= 7 and not is_nan(prior_swing_high) and not is_nan(a1)
                       and prior_swing_high - box_low >= a1)
        compact_recovery = (day_range[i] > 0 and not is_nan(a1) and day_range[i] <= 1.15 * a1
                            and i >= 1 and c[i] > o[i] and c[i] > c[i - 1]
                            and c[i] - l[i] >= 0.65 * day_range[i])
        near_trend = (not is_nan(b) and not is_nan(a1)
                      and c[i] >= b - 0.5 * a1 and c[i] <= b + 2.5 * a1)
        pullback_ready = bool((not is_nan(a1)) and a1 > 0 and pulled_back and compact_recovery and near_trend)

        # State update, in the same order as the Pine script.
        broke_today = waiting and c[i] > setup_high
        if waiting and (broke_today or c[i] < setup_low or i - setup_bar >= watch_sessions):
            waiting = False

        new_pullback = pullback_ready and (not waiting or setup_kind != PULLBACK or not prev_pullback_ready)
        new_local = local_ready and not waiting
        new_setup = new_pullback or new_local
        refined = (not new_setup and waiting and setup_kind == LOCAL_BASE and local_ready
                   and box_high < setup_high and box_low >= setup_low)
        if new_setup:
            setup_bar = i
            setup_kind = PULLBACK if new_pullback else LOCAL_BASE
            setup_high = float(h[i]) if new_pullback else float(box_high)
            setup_low = float(box_low)
            waiting = True
        elif refined:
            setup_high = float(box_high)
            setup_low = float(box_low)
        prev_pullback_ready = pullback_ready

    last = n - 1
    return DailyWatch(
        waiting=bool(waiting),
        level=setup_high if waiting else NAN,
        low=setup_low if waiting else NAN,
        kind=setup_kind if waiting else 0,
        pdh=float(h[last]),
        prev_close=float(c[last]),
        prev_sma20=_at(basis, last),
        prev_atr=_at(atr, last),
        stock_roc20=_at(_roc(c, 20), last),
    )


def index_roc20(close: np.ndarray) -> float:
    """ta.roc(close, 20) of the index as of its last completed daily candle."""
    return _at(_roc(np.asarray(close, dtype=float), 20), len(close) - 1)


def _stars(text_flags: tuple[bool, bool, bool]) -> int:
    return sum(1 for f in text_flags if f)


def run_brahmos(stock: pd.DataFrame, watch: DailyWatch | None, nifty_roc20: float = NAN,
                last_entry_hhmm: int = LAST_ENTRY_HHMM) -> list[dict[str, Any]]:
    """Brahmos BUY events for the last trading day present in `stock`.

    `stock`: 5m candles (ts, open, high, low, close, volume) that include the
    previous session (the 09:15 candle compares with the previous close).
    Returns at most one event (the day's first valid trigger).
    """
    if watch is None or not watch.waiting or is_nan(watch.level):
        return []
    x = prepare_intraday(stock)
    if x.empty:
        return []
    today = x["date"].iloc[-1]
    close = x["close"].to_numpy()
    open_ = x["open"].to_numpy()
    high = x["high"].to_numpy()
    low = x["low"].to_numpy()
    vol = x["volume"].to_numpy()
    hlc3 = (high + low + close) / 3.0
    sma_vol = _sma(vol, 20)
    dates = list(x["date"])
    close_min = x["close_min"].to_numpy()

    day_low = NAN
    cum_pv = 0.0
    cum_v = 0.0
    prev_date = None
    for i in range(len(x)):
        d = dates[i]
        if d != prev_date:           # new session
            day_low = NAN
            cum_pv = 0.0
            cum_v = 0.0
            prev_date = d
        day_low = low[i] if is_nan(day_low) else min(day_low, low[i])
        cum_pv += hlc3[i] * vol[i]
        cum_v += vol[i]
        if d != today:
            continue
        hhmm = (int(close_min[i]) // 60) * 100 + int(close_min[i]) % 60
        if hhmm > last_entry_hhmm:
            break
        if i == 0:
            continue
        prev_c = close[i - 1]
        crossed = ((prev_c <= watch.level and close[i] > watch.level)
                   or (prev_c <= watch.pdh and close[i] > watch.pdh))
        trend_ok = not is_nan(watch.prev_sma20) and watch.prev_close > watch.prev_sma20
        vwap = cum_pv / cum_v if cum_v > 0 else NAN
        vwap_ok = not is_nan(vwap) and close[i] > vwap
        entry_stop = day_low - TICK
        risk = close[i] - entry_stop
        if not (crossed and trend_ok and vwap_ok and risk > 0):
            continue

        rng = high[i] - low[i]
        prior_vol = _at(sma_vol, i - 1)
        star_rs = (not is_nan(watch.stock_roc20) and not is_nan(nifty_roc20)
                   and watch.stock_roc20 > nifty_roc20)
        star_vol = not is_nan(prior_vol) and vol[i] >= 2 * prior_vol
        star_close = rng > 0 and (close[i] - low[i]) / rng >= 0.65
        stars = _stars((star_rs, star_vol, star_close))
        entry = float(close[i])
        stop = round(float(entry_stop), 2)
        t1 = round(entry + RR * risk, 2)
        setup_name = KIND_NAMES.get(watch.kind, "Watch")
        return [{
            "ts": x["ts"].iloc[i], "kind": "BRAHMOS", "side": "BUY",
            "entry": entry, "stop": stop, "t1": t1, "t2": None,
            "stars": stars, "setup": setup_name, "level": watch.level,
            "qty": int(math.floor(RISK_MONEY / risk)) if risk > 0 else 0,
            "note": f"{setup_name} | {'★' * stars if stars else 'no stars'} | level {watch.level:.2f}",
        }]
    return []
