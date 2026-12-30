"""SIS + SWING + HARA (Akash ke rules): 5m candles, intraday, NSE F&O.

SIS   = sahi stock ka nishaan (9:25 par pakka): 9:15 aur 9:20 candle hari, 9:15 close PDH ke upar (2% ke andar),
        9:20 ka high 9:15 ke high se upar.  SELL = mirror.
SWING = teen candle: setup (hari, body >= 0.3%, close 2-din high ke upar), chhoti (body <= setup/2.5, close PDH ke upar),
        breakout (high dono ke high se upar).  Entry = breakout close, stop = chhoti low - 0.3%, risk <= 3%.
HARA  = DEKHO (10:30 tak PDH ke upar close) ke baad naye day-high par hari candle, volume >= 2x median(20), VWAP aur
        20 EMA ke upar; FAKE/THANDA rules ke saath.
Exit  = 1R par stop cost par, phir best se 1R peeche trail, 15:15 par band.

Sab kuch BUY ke liye likha hai; SELL ke liye prices ko mirror (negate) karke wahi logic chalta hai.
run_symbol(df5) 5m frame (ts, open, high, low, close, volume; IST) leta hai aur SIS / SWING rows lautata hai.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

FIRST_HM = 9 * 60 + 15
LAST_START_HM = 15 * 60 + 10  # 15:15, 15:20, 15:25 wali candle nahi leni


@dataclass
class SisConfig:
    sis_max_dist: float = 0.02
    first_body_min: float = 0.003
    small_ratio: float = 2.5
    stop_buf: float = 0.003
    max_risk: float = 0.03
    cost: float = 0.0006          # round trip, price ka hissa
    dekho_start_max: int = 10 * 60 + 25   # candle close 10:30 tak
    hara_start_max: int = 12 * 60 + 55    # candle close 13:05 tak
    vol_x: float = 2.0
    vol_len: int = 20


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["hm"] = d["ts"].dt.hour * 60 + d["ts"].dt.minute
    d["day"] = d["ts"].dt.date
    d = d[(d["hm"] >= FIRST_HM) & (d["hm"] <= LAST_START_HM)].sort_values("ts").reset_index(drop=True)
    d["ema"] = d["close"].ewm(span=20, adjust=False).mean()
    d["vmed"] = d["volume"].shift(1).rolling(20).median()
    tp = (d["high"] + d["low"] + d["close"]) / 3
    pv = (tp * d["volume"]).groupby(d["day"]).cumsum()
    vv = d["volume"].groupby(d["day"]).cumsum()
    d["vwap"] = pv / vv.replace(0, np.nan)
    return d


def _arrays(g: pd.DataFrame, mirror: bool) -> dict:
    a = dict(o=g["open"].to_numpy(float), h=g["high"].to_numpy(float), l=g["low"].to_numpy(float),
             c=g["close"].to_numpy(float), v=g["volume"].to_numpy(float), vwap=g["vwap"].to_numpy(float),
             ema=g["ema"].to_numpy(float), vmed=g["vmed"].to_numpy(float), hm=g["hm"].to_numpy(int))
    if mirror:
        a.update(o=-a["o"], h=-g["low"].to_numpy(float), l=-g["high"].to_numpy(float), c=-a["c"],
                 vwap=-a["vwap"], ema=-a["ema"])
    return a


def sis_buy(d: dict, pdh: float, cfg: SisConfig) -> bool:
    if len(d["c"]) < 2 or d["hm"][0] != FIRST_HM or d["hm"][1] != FIRST_HM + 5:
        return False
    if not (d["c"][0] > d["o"][0] and d["c"][0] > pdh):
        return False
    if (d["c"][0] - pdh) / abs(pdh) > cfg.sis_max_dist:
        return False
    return bool(d["c"][1] > d["o"][1] and d["h"][1] > d["h"][0])


def swing_buy(d: dict, pdh: float, h2: float, cfg: SisConfig) -> dict | None:
    n = len(d["c"])
    for i in (0, 1, 2):
        if i + 2 >= n or d["hm"][i] != FIRST_HM + 5 * i or d["hm"][i + 2] != FIRST_HM + 5 * (i + 2):
            continue
        o, h, l, c = d["o"], d["h"], d["l"], d["c"]
        body_f = c[i] - o[i]
        if not (body_f > 0 and body_f / abs(c[i]) >= cfg.first_body_min and c[i] > h2):
            continue
        body_s = abs(c[i + 1] - o[i + 1])
        if not (body_s <= body_f / cfg.small_ratio and c[i + 1] > pdh):
            continue
        top = max(h[i], h[i + 1])
        b = i + 2
        if not h[b] > top:
            continue
        entry = c[b]
        stop = l[i + 1] - cfg.stop_buf * abs(l[i + 1])
        if entry <= stop:
            continue
        if l[b] <= stop and c[b] <= top:
            continue  # setup cancel
        risk = (entry - stop) / abs(entry)
        if risk > cfg.max_risk:
            continue
        return dict(first=i, entry_idx=b, entry=entry, stop=stop, risk=risk, small_broke_first=bool(h[i + 1] > h[i]))
    return None


def hara_buy(d: dict, pdh: float, sig_idx: int, cfg: SisConfig) -> int | None:
    """Candle index jahan HARA lagu hota hai (signal se pehle ban chuka ho to signal candle), warna None."""
    n = len(d["c"])
    hm, o, h, l, c = d["hm"], d["o"], d["h"], d["l"], d["c"]
    dk = next((k for k in range(n) if hm[k] <= cfg.dekho_start_max and c[k] > pdh), None)
    if dk is None:
        return None
    dlow, slow = l[dk], l[sig_idx]
    dayhigh = h[: dk + 1].max()
    cand, below = None, 0
    for j in range(dk + 1, n):
        prev_high = dayhigh
        dayhigh = max(dayhigh, h[j])
        if cand is not None:
            below = below + 1 if c[j] < d["vwap"][j] else 0
            if below >= 2 or c[j] < dlow:  # THANDA
                cand, below = None, 0
                continue
            if j >= sig_idx:
                return max(cand, sig_idx)
            continue
        if hm[j] > cfg.hara_start_max:
            break
        vm = d["vmed"][j]
        ok = (c[j] > prev_high and c[j] > o[j] and not np.isnan(vm) and d["v"][j] >= cfg.vol_x * vm
              and c[j] > d["vwap"][j] and c[j] > d["ema"][j])
        if ok:
            cand, below = j, 0
            if j >= sig_idx:
                return j
            continue
        if c[j] < dlow or (j > sig_idx and c[j] < slow):  # FAKE / DEKHO toota
            return None
    return None


def simulate(d: dict, entry_idx: int, entry: float, stop: float, cfg: SisConfig) -> tuple[float, str, int]:
    """(R net of cost, reason, exit idx). Stop pehle, phir best update; 1R ke baad best-1R trail."""
    r = entry - stop
    best, cur = entry, stop
    n = len(d["c"])
    for k in range(entry_idx + 1, n):
        if d["l"][k] <= cur:
            px = min(cur, d["o"][k])
            return (px - entry) / r - cfg.cost * abs(entry) / r, "stop" if cur <= stop else "trail", k
        best = max(best, d["h"][k])
        if best >= entry + r:
            cur = max(cur, best - r)
    px = d["c"][n - 1]
    return (px - entry) / r - cfg.cost * abs(entry) / r, "eod", n - 1


def run_symbol(df5: pd.DataFrame, cfg: SisConfig | None = None, report_from=None) -> list[dict]:
    cfg = cfg or SisConfig()
    d = prepare(df5)
    if d.empty:
        return []
    groups = {day: g.reset_index(drop=True) for day, g in d.groupby("day")}
    days = sorted(groups)
    rows: list[dict] = []
    v915 = {day: g["volume"].iloc[0] for day, g in groups.items() if g["hm"].iloc[0] == FIRST_HM}
    for di in range(2, len(days)):
        day = days[di]
        if report_from is not None and day < report_from:
            continue
        g = groups[day]
        p1, p2 = groups[days[di - 1]], groups[days[di - 2]]
        pdh, pdl = p1["high"].max(), p1["low"].min()
        h2, l2 = max(p1["high"].max(), p2["high"].max()), min(p1["low"].min(), p2["low"].min())
        prior = [v for dd, v in v915.items() if 0 < (day - dd).days <= 14]
        vr = v915.get(day, np.nan) / np.mean(prior) if len(prior) >= 8 and np.mean(prior) > 0 else np.nan
        rows.append(dict(day=day, kind="vr", side="", vr=vr))
        for side, mirror in (("BUY", False), ("SELL", True)):
            a = _arrays(g, mirror)
            sgn = -1.0 if mirror else 1.0
            lvl_p, lvl_2 = (-pdl, -l2) if mirror else (pdh, h2)
            is_sis = sis_buy(a, lvl_p, cfg)
            if is_sis:
                e = a["c"][1]
                x = (a["c"][-1] - e) / abs(e) * 100
                rows.append(dict(day=day, kind="sis", side=side, sis=True, entry=sgn * e, eod_pct=x,
                                 entry_time="09:25"))
            sw = swing_buy(a, lvl_p, lvl_2, cfg)
            if not sw:
                continue
            eff = hara_buy(a, lvl_p, sw["entry_idx"], cfg)
            r_net, why, xk = simulate(a, sw["entry_idx"], sw["entry"], sw["stop"], cfg)
            bi = sw["entry_idx"]
            hm_close = a["hm"][bi] + 5
            rows.append(dict(day=day, kind="swing", side=side, sis=is_sis, first=sw["first"],
                             entry_time=f"{hm_close // 60:02d}:{hm_close % 60:02d}", entry=sgn * sw["entry"],
                             stop=sgn * sw["stop"], risk_pct=sw["risk"] * 100,
                             small_broke_first=sw["small_broke_first"], hara=bool(eff is not None and eff <= bi),
                             r=r_net, exit=why))
    return rows


def live_events(today: pd.DataFrame, pdh: float, pdl: float, h2: float, l2: float,
                cfg: SisConfig | None = None) -> list[dict]:
    """Aaj tak ki candles se SIS (nishaan) aur SWING (entry) events, BUY + SELL.

    `today` = aaj ki 5m candles (ts, open, high, low, close, volume). Levels pichhle din ke hain
    (pdh/pdl = kal ka high/low, h2/l2 = pichhle 2 din ka). Har event ka ts = signal candle ka START time.
    Swing event me stop, t1 (1R), t2 (2R), risk_pct, first (0/1/2) aur sis (bool) hote hain.
    """
    cfg = cfg or SisConfig()
    g = today.copy()
    g["hm"] = g["ts"].dt.hour * 60 + g["ts"].dt.minute
    g = g[(g["hm"] >= FIRST_HM) & (g["hm"] <= LAST_START_HM)].sort_values("ts").reset_index(drop=True)
    if len(g) < 2:
        return []
    events: list[dict] = []
    for side, mirror in (("BUY", False), ("SELL", True)):
        sgn = -1.0 if mirror else 1.0
        a = dict(o=g["open"].to_numpy(float), h=g["high"].to_numpy(float), l=g["low"].to_numpy(float),
                 c=g["close"].to_numpy(float), hm=g["hm"].to_numpy(int))
        if mirror:
            a.update(o=-a["o"], h=-g["low"].to_numpy(float), l=-g["high"].to_numpy(float), c=-a["c"])
        lvl_p, lvl_2 = (-pdl, -l2) if mirror else (pdh, h2)
        is_sis = sis_buy(a, lvl_p, cfg)
        if is_sis:
            events.append(dict(kind="SIS", side=side, ts=g["ts"].iloc[1], entry=sgn * a["c"][1]))
        sw = swing_buy(a, lvl_p, lvl_2, cfg)
        if sw:
            r = sw["entry"] - sw["stop"]
            events.append(dict(kind="SWING", side=side, ts=g["ts"].iloc[sw["entry_idx"]], entry=sgn * sw["entry"],
                               stop=sgn * sw["stop"], t1=sgn * (sw["entry"] + r), t2=sgn * (sw["entry"] + 2 * r),
                               risk_pct=sw["risk"] * 100, first=sw["first"], sis=is_sis,
                               small_broke_first=sw["small_broke_first"]))
    return events


def hara_at_entry(stock: pd.DataFrame, entry_ts, side: str, pdh: float, pdl: float, cfg: SisConfig | None = None) -> bool | None:
    """Entry candle band hote waqt HARA ban chuka tha? Backtest ke `hara` column jaisa hi.

    `stock` = pichhle kuch din + aaj ki 5m candles (20-candle volume median aur EMA ke liye). None = data kam hai.
    """
    d = prepare(stock)
    ts = pd.Timestamp(entry_ts)
    g = d[d["day"] == ts.date()].reset_index(drop=True)
    at = g.index[g["ts"] == ts]
    if not len(at) or np.isnan(g["vmed"].iloc[int(at[0])]):
        return None
    i = int(at[0])
    mirror = side == "SELL"
    hit = hara_buy(_arrays(g.iloc[: i + 1], mirror), -pdl if mirror else pdh, i, cfg or SisConfig())
    return hit is not None and hit <= i


def hara_events(stock: pd.DataFrame, today, pdh: float, pdl: float, cfg: SisConfig | None = None) -> list[dict]:
    """HARA akela (SIS/Swing ke bina), har stock par: DEKHO ke baad pehli HARA candle. ts = us candle ka START.
    Baad me THANDA hua to note me "toota HH:MM" (candle close time)."""
    cfg = cfg or SisConfig()
    d = prepare(stock)
    g = d[d["day"] == today].reset_index(drop=True)
    out: list[dict] = []
    if g.empty:
        return out
    for side, mirror in (("BUY", False), ("SELL", True)):
        a, level = _arrays(g, mirror), -pdl if mirror else pdh
        dk = next((k for k in range(len(a["c"])) if a["hm"][k] <= cfg.dekho_start_max and a["c"][k] > level), None)
        j = hara_buy(a, level, dk, cfg) if dk is not None else None
        if j is None:
            continue
        note, below = "HARA", 0
        for k in range(j + 1, len(a["c"])):       # THANDA: do candle VWAP ke paar band, ya DEKHO candle tooti
            below = below + 1 if a["c"][k] < a["vwap"][k] else 0
            if below >= 2 or a["c"][k] < a["l"][dk]:
                end = int(a["hm"][k]) + 5
                note = f"HARA · toota {end // 60:02d}:{end % 60:02d}"
                break
        out.append(dict(kind="HARA", side=side, ts=g["ts"].iloc[j], entry=float(g["close"].iloc[j]), note=note))
    return out
