"""Match the candle series the user's TradingView chart shows.

On that chart every session ends with the 15:10 candle; the 15:15, 15:20 and 15:25 candles are absent.
EMA20, ATR14 and the 20-bar volume / range averages run across sessions, so the first hour of the next
morning (the whole signal window) sees different baselines if those three candles are kept. Dropping
them from the 5m frame makes the scanner use the same series as the Pine indicator.
"""
from __future__ import annotations

from datetime import time

import pandas as pd

TV_LAST_CANDLE = time(15, 10)


def drop_tv_tail(frame: pd.DataFrame, column: str = "timestamp") -> pd.DataFrame:
    """Keep 5m candles that start at or before 15:10 (IST wall-clock), on every day."""
    if frame is None or frame.empty:
        return frame
    ts = pd.to_datetime(frame[column])
    return frame[ts.dt.time <= TV_LAST_CANDLE]
