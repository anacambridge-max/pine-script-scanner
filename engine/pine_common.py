"""Shared helpers for ports of the two Pine scripts.

Ports:
  - engine/pxs1_confluence.py   <- "PRIME x S1 Confluence + W | NSE 5m"
  - engine/morning_prime_s1.py  <- "NSE Morning Movers | PRIME + S1 (fixed)"

Conventions (match Pine):
  * Bars are 5-minute candles stamped with their OPEN time, Asia/Kolkata.
  * "[1]" means the previous bar. Daily values used on day D come from the
    last completed daily bar before D (request.security + lookahead_on).
  * NaN marks "not available" and every comparison with NaN is False, the
    same way Pine's na behaves in conditions.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

IST = "Asia/Kolkata"
NAN = float("nan")


def is_nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x)) or (
        isinstance(x, (np.floating,)) and np.isnan(x)
    )


def sma(values: pd.Series, n: int) -> pd.Series:
    return values.rolling(n, min_periods=n).mean()


def ema(values: pd.Series, n: int) -> pd.Series:
    """EMA seeded with the SMA of the first n values (common implementation).

    TradingView seeds ta.ema slightly differently, so the first few bars can
    differ slightly. The difference fades out after warm-up.
    """
    arr = values.to_numpy(dtype=float)
    out = np.full(len(arr), np.nan)
    if len(arr) < n:
        return pd.Series(out, index=values.index)
    alpha = 2.0 / (n + 1)
    out[n - 1] = np.mean(arr[:n])
    for i in range(n, len(arr)):
        out[i] = alpha * arr[i] + (1 - alpha) * out[i - 1]
    return pd.Series(out, index=values.index)


def rma(values: np.ndarray, n: int) -> np.ndarray:
    """Wilder's RMA (ta.rma). Seeded with the SMA of the first n values."""
    out = np.full(len(values), np.nan)
    if len(values) < n:
        return out
    out[n - 1] = np.mean(values[:n])
    alpha = 1.0 / n
    for i in range(n, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    prev_close = np.concatenate(([np.nan], close[:-1]))
    tr = np.vstack([high - low, np.abs(high - prev_close), np.abs(low - prev_close)])
    return np.nanmax(tr, axis=0)


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int = 14) -> np.ndarray:
    return rma(true_range(high, low, close), n)


def rsi(close: np.ndarray, n: int = 14) -> np.ndarray:
    """ta.rsi: RMA of gains vs RMA of losses. Zero losses give RSI 100."""
    out = np.full(len(close), np.nan)
    if len(close) <= n:
        return out
    change = np.diff(close, prepend=np.nan)
    gain = np.where(np.isnan(change), np.nan, np.maximum(change, 0.0))
    loss = np.where(np.isnan(change), np.nan, np.maximum(-change, 0.0))
    avg_gain = rma(gain[1:], n)
    avg_loss = rma(loss[1:], n)
    res = np.full(len(close), np.nan)
    res[1:] = np.where(
        avg_loss == 0,
        100.0,
        100.0 - 100.0 / (1.0 + avg_gain / np.where(avg_loss == 0, 1, avg_loss)),
    )
    res[: n] = np.nan
    return res


def body_ratio_and_locations(o: float, h: float, l: float, c: float):
    rng = h - l
    if rng <= 0:
        return 0.0, 0.0, 0.0
    body = abs(c - o) / rng
    return body, (c - l) / rng, (h - c) / rng


@dataclass(frozen=True)
class DayFeatures:
    """Daily values visible on trading day D (all from bars before D)."""

    pdc: float        # previous close
    pdh: float        # previous high
    pdl: float        # previous low
    pdc2: float       # close two sessions back
    h52: float        # highest high, previous 252 sessions (NaN if < 252 history)
    l52: float
    ath: float        # highest high of all history up to previous session
    atl: float
    d_atr: float      # ATR14 on previous session
    d_rsi: float      # RSI14 on previous session
    c21: float        # close 21 sessions back (close[21] on day D)
    p_vol: float      # previous session volume
    vol20: float      # SMA20 of volume ending two sessions back
    nr4: bool
    nr7: bool
    narrow_pd: bool   # FIX script: prior range < narrowFactor x mean(range, 20)
    pwh: float        # previous completed week high / low
    pwl: float
    pmh: float        # previous completed month high / low
    pml: float


class DailyContext:
    """Precomputes daily indicators once and answers per-day lookups.

    `daily` needs columns: date (python date), open, high, low, close, volume,
    sorted or unsorted. Include at least one year of history for 52-week
    levels; with less history `h52`/`l52` stay NaN (no breakout is possible).
    """

    def __init__(self, daily: pd.DataFrame, narrow_factor: float = 0.65):
        d = daily.sort_values("date").reset_index(drop=True)
        self.dates: list[date] = list(d["date"])
        self.open = d["open"].to_numpy(float)
        self.high = d["high"].to_numpy(float)
        self.low = d["low"].to_numpy(float)
        self.close = d["close"].to_numpy(float)
        self.volume = d["volume"].to_numpy(float)
        self.rng = self.high - self.low
        self.atr14 = atr(self.high, self.low, self.close, 14)
        self.rsi14 = rsi(self.close, 14)
        self.narrow_factor = narrow_factor
        self._cache: dict[date, DayFeatures | None] = {}

    def _prior_week_or_month(self, i: int, key) -> tuple[float, float]:
        """High/low of the last completed period before the period of row i+1.

        `key(dt)` maps a date to its period label (week or month).
        """
        current_key = key(self.dates[i + 1]) if i + 1 < len(self.dates) else None
        j = i
        while j >= 0 and key(self.dates[j]) == current_key:
            j -= 1
        if j < 0:
            return NAN, NAN
        target = key(self.dates[j])
        k = j
        hi, lo = -math.inf, math.inf
        while k >= 0 and key(self.dates[k]) == target:
            hi = max(hi, self.high[k])
            lo = min(lo, self.low[k])
            k -= 1
        return hi, lo

    def features(self, day: date) -> DayFeatures | None:
        if day in self._cache:
            return self._cache[day]
        i = bisect.bisect_left(self.dates, day) - 1  # last completed session
        if i < 1:
            self._cache[day] = None
            return None

        def safe(x):
            return float(x) if x is not None and not is_nan(x) else NAN

        h, l, c, v = self.high, self.low, self.close, self.volume
        rng = self.rng
        has52 = i >= 251
        h52 = float(np.max(h[i - 251 : i + 1])) if has52 else NAN
        l52 = float(np.min(l[i - 251 : i + 1])) if has52 else NAN
        nr4 = i >= 3 and rng[i] <= np.min(rng[i - 3 : i + 1])
        nr7 = i >= 6 and rng[i] <= np.min(rng[i - 6 : i + 1])
        narrow = False
        if i >= 20:
            narrow = bool(rng[i] <= np.mean(rng[i - 20 : i]) * self.narrow_factor)
        c21 = c[i - 20] if i >= 20 else NAN
        vol20 = float(np.mean(v[i - 20 : i])) if i >= 20 else NAN
        week = lambda dt: dt.isocalendar()[:2]  # (year, week)
        month = lambda dt: (dt.year, dt.month)
        pwh, pwl = self._prior_week_or_month(i, week)
        pmh, pml = self._prior_week_or_month(i, month)
        feats = DayFeatures(
            pdc=safe(c[i]), pdh=safe(h[i]), pdl=safe(l[i]),
            pdc2=safe(c[i - 1]),
            h52=h52, l52=l52,
            ath=float(np.max(h[: i + 1])), atl=float(np.min(l[: i + 1])),
            d_atr=safe(self.atr14[i]), d_rsi=safe(self.rsi14[i]),
            c21=safe(c21), p_vol=safe(v[i]), vol20=safe(vol20),
            nr4=bool(nr4), nr7=bool(nr7), narrow_pd=narrow,
            pwh=safe(pwh), pwl=safe(pwl), pmh=safe(pmh), pml=safe(pml),
        )
        self._cache[day] = feats
        return feats

    def open_on(self, day: date) -> float:
        i = bisect.bisect_left(self.dates, day)
        if i < len(self.dates) and self.dates[i] == day:
            return float(self.open[i])
        return NAN


def prepare_intraday(bars: pd.DataFrame) -> pd.DataFrame:
    """Sort, de-duplicate and add the calendar columns Pine uses."""
    x = bars.copy()
    x["ts"] = pd.to_datetime(x["ts"])
    if x["ts"].dt.tz is None:
        x["ts"] = x["ts"].dt.tz_localize(IST)
    else:
        x["ts"] = x["ts"].dt.tz_convert(IST)
    x = x.sort_values("ts").drop_duplicates("ts", keep="last").reset_index(drop=True)
    x["date"] = x["ts"].dt.date
    x["open_min"] = x["ts"].dt.hour * 60 + x["ts"].dt.minute
    x["close_min"] = x["open_min"] + 5  # 5m bar: close = open + 5 minutes
    for col in ("open", "high", "low", "close", "volume"):
        x[col] = pd.to_numeric(x[col], errors="coerce").astype(float)
    return x
