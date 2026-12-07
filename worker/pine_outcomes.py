"""What happened after each Pine-port signal, measured on the same 5m candles the scanner used.

The numbers feed the daily Excel export so Akash can find which signals work and why. Rules:

* Entry is the signal's own entry when it has one, otherwise the close of the signal candle.
* Only candles that START after the signal candle has closed count (no look-ahead into the signal bar).
* Stop and target are checked on candle highs/lows. A candle that touches both is AMBIGUOUS, because
  OHLC cannot tell which came first.
* Returns are side-adjusted: positive = in the signal's favour (SELL profits when price falls).
"""
from __future__ import annotations

from datetime import time
from typing import Any

import pandas as pd

BAR_MINUTES = 5
HORIZONS = (15, 30, 60)
DAY_COMPLETE_AT = time(15, 10)   # last candle of the TradingView session


def side_of(kind: str) -> int | None:
    """+1 for BUY kinds, -1 for SELL kinds, None for kinds that have no direction (EVENING_W)."""
    text = (kind or "").upper()
    if text.endswith("SELL"):
        return -1
    if text.endswith("BUY"):
        return 1
    return None


def _pct(side: int, ref: float, price: float) -> float:
    return round(side * (price - ref) / ref * 100.0, 3)


def compute_outcome(
    kind: str,
    signal_ts: pd.Timestamp,
    entry: float | None,
    stop: float | None,
    t1: float | None,
    t2: float | None,
    frame: pd.DataFrame,
) -> dict[str, Any] | None:
    """Outcome of one signal. `frame` has columns ts, open, high, low, close for the signal's day."""
    side = side_of(kind)
    if side is None or frame is None or frame.empty:
        return None
    ts = pd.to_datetime(frame["ts"])
    signal_ts = pd.Timestamp(signal_ts)
    at_signal = frame[ts == signal_ts]
    ref = entry
    if ref is None and not at_signal.empty:
        ref = float(at_signal["close"].iloc[0])
    if ref is None or ref <= 0:
        return None
    after = frame[ts >= signal_ts + pd.Timedelta(minutes=BAR_MINUTES)]
    after = after[pd.to_datetime(after["ts"]).dt.date == signal_ts.date()]
    out: dict[str, Any] = {
        "ref_price": round(float(ref), 2),
        "outcome_status": "OPEN",
        "first_hit": None, "hit_t2": None, "minutes_to_hit": None,
        "ret_15": None, "ret_30": None, "ret_60": None, "ret_eod": None,
        "mfe_pct": None, "mae_pct": None,
        "peak_price": None, "peak_time": None, "minutes_to_peak": None,
    }
    if after.empty:
        return out

    highs = after["high"].astype(float).to_list()
    lows = after["low"].astype(float).to_list()
    closes = after["close"].astype(float).to_list()
    starts = pd.to_datetime(after["ts"]).to_list()
    close_time = signal_ts + pd.Timedelta(minutes=BAR_MINUTES)

    for horizon in HORIZONS:
        target_time = close_time + pd.Timedelta(minutes=horizon)
        # candle whose END is the horizon; skip it until that candle exists
        idx = [i for i, s in enumerate(starts) if s + pd.Timedelta(minutes=BAR_MINUTES) <= target_time]
        if idx and starts[idx[-1]] + pd.Timedelta(minutes=BAR_MINUTES) == target_time:
            out[f"ret_{horizon}"] = _pct(side, ref, closes[idx[-1]])
    out["ret_eod"] = _pct(side, ref, closes[-1])
    best = max(highs) if side == 1 else min(lows)
    peak_i = highs.index(best) if side == 1 else lows.index(best)
    if _pct(side, ref, best) > 0:   # the "top" only exists if price ever moved in the signal's favour
        out["peak_price"] = round(best, 2)
        out["peak_time"] = pd.Timestamp(starts[peak_i]).strftime("%H:%M")
        out["minutes_to_peak"] = int((starts[peak_i] + pd.Timedelta(minutes=BAR_MINUTES) - close_time).total_seconds() // 60)
    worst = min(lows) if side == 1 else max(highs)
    out["mfe_pct"] = max(_pct(side, ref, best), 0.0)
    out["mae_pct"] = min(_pct(side, ref, worst), 0.0)

    if stop is not None and t1 is not None:
        for i, (high, low) in enumerate(zip(highs, lows)):
            t1_hit = high >= t1 if side == 1 else low <= t1
            sl_hit = low <= stop if side == 1 else high >= stop
            if t1_hit or sl_hit:
                out["first_hit"] = "AMBIGUOUS" if (t1_hit and sl_hit) else ("T1" if t1_hit else "SL")
                out["minutes_to_hit"] = int((starts[i] + pd.Timedelta(minutes=BAR_MINUTES) - close_time).total_seconds() // 60)
                if out["first_hit"] == "T1" and t2 is not None:
                    out["hit_t2"] = any((h >= t2) if side == 1 else (l <= t2) for h, l in zip(highs[i:], lows[i:]))
                break
        else:
            out["first_hit"] = "NONE"

    if pd.Timestamp(starts[-1]).time() >= DAY_COMPLETE_AT:
        out["outcome_status"] = "FINAL"
    return out
