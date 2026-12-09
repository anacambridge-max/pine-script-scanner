"""AK PULLBACK + ORDER FLOW: port of the TradingView strategy (5m chart, order flow estimated from 1m candles).

Power candle (big volume + big body + closes in the top 30% + breaks the last 150 candles + above VWAP + buyers
dominate and CVD at a day high) -> WATCH. Then buy the first turn-up candle after a pullback of >= 35% of the power
candle (before the power candle's low breaks, within 12 candles). Stop = lowest low of the dip, half book at 2R.

run_ak(df5, df1) takes 5m and 1m candles (columns ts, open, high, low, close, volume; IST) and returns the signals
(each with entry/sl/target and the simulated result), oldest first.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class AkConfig:
    use_flow: bool = True
    delta_min: float = 30.0
    use_cvd: bool = True
    vol_x: float = 2.5
    rng_x: float = 2.5
    close_top: float = 0.7
    brk_len: int = 150
    max_risk: float = 3.5
    rr: float = 2.0
    last_time: int = 1400
    use_pull: bool = True
    pull_pct: float = 0.35
    wait_bars: int = 12
    exit_min: int = 905  # Pine: openMin >= 905 -> exit


def _order_flow(df5: pd.DataFrame, df1: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    buy = np.zeros(len(df5))
    sell = np.zeros(len(df5))
    if df1 is None or df1.empty:
        return buy, sell
    one = df1.copy()
    one["bucket"] = one["ts"].dt.floor("5min")
    up = one["close"] > one["open"]
    dn = one["close"] < one["open"]
    one["b"] = np.where(up, one["volume"], np.where(dn, 0.0, one["volume"] / 2))
    one["s"] = np.where(dn, one["volume"], np.where(up, 0.0, one["volume"] / 2))
    agg = one.groupby("bucket")[["b", "s"]].sum()
    idx = df5["ts"].dt.floor("5min")
    buy = agg["b"].reindex(idx).fillna(0.0).to_numpy()
    sell = agg["s"].reindex(idx).fillna(0.0).to_numpy()
    return buy, sell


def run_ak(df5: pd.DataFrame, df1: pd.DataFrame, cfg: AkConfig | None = None) -> list[dict]:
    cfg = cfg or AkConfig()
    d = df5.reset_index(drop=True)
    n = len(d)
    if n < 30:
        return []
    o, h, l, c, v = (d[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    ts = d["ts"]
    mins = (ts.dt.hour * 60 + ts.dt.minute).to_numpy()
    hhmm = (ts.dt.hour * 100 + ts.dt.minute).to_numpy()
    day = ts.dt.date.to_numpy()
    rng = h - l
    avg_v = pd.Series(v).rolling(20).mean().shift(1).to_numpy()
    avg_r = pd.Series(rng).rolling(20).mean().shift(1).to_numpy()
    hh = pd.Series(h).rolling(cfg.brk_len, min_periods=1).max().shift(1).to_numpy()
    buy_v, sell_v = _order_flow(d, df1)
    tot = buy_v + sell_v
    delta = np.where(tot > 0, (buy_v - sell_v) / np.where(tot > 0, tot, 1) * 100, 0.0)

    open_vols: list[float] = []
    open_rngs: list[float] = []
    cvd = cvd_high = 0.0
    pv = pvt = 0.0  # VWAP (hlc3) accumulators
    done = armed = False
    p_high = p_low = dip_low = float("nan")
    p_bar = 0
    out: list[dict] = []

    for i in range(n):
        new_day = i == 0 or day[i] != day[i - 1]
        if new_day:
            cvd = cvd_high = 0.0
            pv = pvt = 0.0
            done = armed = False
        is_open = mins[i] == 555
        vol_base = np.mean(open_vols) if is_open and len(open_vols) >= 5 else avg_v[i]
        rng_base = np.mean(open_rngs) if is_open and len(open_rngs) >= 5 else avg_r[i]
        if is_open and v[i] > 0:
            open_vols.append(v[i])
            open_rngs.append(rng[i])
            if len(open_vols) > 20:
                open_vols.pop(0)
                open_rngs.pop(0)
        cvd += buy_v[i] - sell_v[i]
        cvd_break = cvd > cvd_high
        cvd_high = max(cvd_high, cvd)
        flow_ok = (not cfg.use_flow) or (delta[i] >= cfg.delta_min and ((not cfg.use_cvd) or cvd_break))
        pv += v[i]
        pvt += (h[i] + l[i] + c[i]) / 3 * v[i]
        vw = pvt / pv if pv > 0 else (h[i] + l[i] + c[i]) / 3
        rvol = v[i] / vol_base if vol_base and vol_base > 0 else 0.0
        power = (c[i] > o[i] and rvol >= cfg.vol_x and rng_base and rng[i] >= cfg.rng_x * rng_base
                 and c[i] - l[i] >= cfg.close_top * rng[i] and c[i] > hh[i] and c[i] > vw and flow_ok)

        pull_buy = False
        if armed and not done:
            dip_low = min(dip_low, l[i])
            if l[i] <= p_low or i - p_bar > cfg.wait_bars:
                armed = False
            else:
                dipped = dip_low <= p_high - cfg.pull_pct * (p_high - p_low)
                turn = c[i] > o[i] and c[i] > h[i - 1] and c[i] > vw and ((not cfg.use_flow) or delta[i] > 0)
                pull_buy = dipped and turn and hhmm[i] <= cfg.last_time
        if power and not armed and not done and hhmm[i] <= cfg.last_time:
            armed = True
            p_high, p_low, dip_low, p_bar = h[i], l[i], h[i], i
        stop_at = dip_low if cfg.use_pull else l[i]
        risk = (c[i] - stop_at) / c[i] * 100 if c[i] else 0.0
        trigger = pull_buy if cfg.use_pull else (power and hhmm[i] <= cfg.last_time)
        if trigger and not done and 0 < risk <= cfg.max_risk:
            armed = False
            done = True
            entry, sl = c[i], stop_at
            tgt = entry + cfg.rr * (entry - sl)
            res = _simulate(d, i, entry, sl, tgt, cfg, mins, day)
            out.append({"signal_ts": ts.iloc[i], "candle_close": ts.iloc[i] + pd.Timedelta(minutes=5), "entry": entry, "sl": sl,
                        "t1": tgt, "risk_pct": risk, "rvol": rvol, "delta": float(delta[i]),
                        "power_ts": ts.iloc[p_bar], **res})
    return out


def _simulate(d: pd.DataFrame, i: int, entry: float, sl: float, tgt: float, cfg: AkConfig, mins, day) -> dict:
    half = False
    half_px = None
    exit_px = None
    exit_reason = "EOD"
    last = i
    for j in range(i + 1, len(d)):
        if day[j] != day[i]:
            break
        last = j
        lo, hi = float(d["low"].iloc[j]), float(d["high"].iloc[j])
        if lo <= sl:  # stop first when both are inside one candle (conservative)
            exit_px, exit_reason = sl, "SL"
            break
        if hi >= tgt and not half:
            half, half_px = True, tgt
        if mins[j] >= cfg.exit_min:
            exit_px, exit_reason = float(d["close"].iloc[j]), "EOD"
            break
    if exit_px is None:
        exit_px = float(d["close"].iloc[last])
    a = ((half_px if half else exit_px) - entry) / entry * 100
    b = (exit_px - entry) / entry * 100
    pnl = 0.5 * a + 0.5 * b
    return {"t1_hit": half, "exit_px": exit_px, "exit_reason": exit_reason, "pnl_pct": pnl,
            "r_mult": pnl / ((entry - sl) / entry * 100) if entry != sl else 0.0}
