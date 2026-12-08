"""Python port of: "PRIME x S1 Confluence + W | NSE 5m" (PxS1 script).

Three parts, evaluated bar by bar on confirmed 5-minute candles:
  1. PRIME PRO V4 (QUALITY defaults, window 09:15-10:30)   -> PRIME events
  2. S1 (master candle -> setup candle -> trigger close)   -> S1 / S1_BLOCKED
     filters: master >= 2 stars, gap chase < 1.5%, before 13:00,
              NIFTY aligned (close > EMA20, change >= -0.2%) or RS >= 2%
  3. TOP PICK = S1 (filters OK) at or before 09:30 AND a PRIME on the same
     side earlier the same day (or on the same candle).
  Plus W (yesterday closed within 0.75% of its high) and a 09:20 movement score.

Status: a faithful transcription of the Pine logic. It is NOT yet verified
against TradingView output. Compare with a TradingView signal export before
trusting it.
"""
from __future__ import annotations

import collections
import math
import types
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .pine_common import (
    NAN, DailyContext, DayFeatures, body_ratio_and_locations, ema, is_nan,
    prepare_intraday, sma, atr,
)


@dataclass(frozen=True)
class PxS1Config:
    conf_minute: int = 9 * 60 + 30      # TOP PICK: S1 candle start must be <= 09:30
    prime_window_end: int = 10 * 60 + 30  # PRIME window closes at 10:30
    risk_rs: float = 1000.0
    watch_pct: float = 0.75
    prime_cool_bars: int = 3
    s1_max_gap_pct: float = 1.5
    s1_max_time_minute: int = 13 * 60     # no S1 after 13:00
    s1_min_stars: int = 2
    nifty_rs_min: float = 2.0
    nifty_flat_min: float = -0.2          # BUY: NIFTY change must be >= -0.2%


def _frame(stock: pd.DataFrame, nifty: pd.DataFrame | None) -> pd.DataFrame:
    x = prepare_intraday(stock)
    h, l, c = x["high"].to_numpy(), x["low"].to_numpy(), x["close"].to_numpy()
    rng = pd.Series(h - l)
    x["rng"] = rng.to_numpy()
    x["ema20"] = ema(x["close"], 20).to_numpy()
    x["prior_atr"] = pd.Series(atr(h, l, c, 14)).shift(1).to_numpy()
    x["prior_r10"] = sma(rng, 10).shift(1).to_numpy()
    x["prior_r5"] = sma(rng, 5).shift(1).to_numpy()
    x["vol_prev20"] = sma(x["volume"], 20).shift(1).to_numpy()
    x["vol_incl20"] = sma(x["volume"], 20).to_numpy()

    if nifty is not None and len(nifty):
        n = prepare_intraday(nifty)
        n["nE"] = ema(n["close"], 20).to_numpy()
        n["nOpenDay"] = n.groupby("date")["open"].transform("first")
        n = n.rename(columns={"close": "nC"})[["ts", "nC", "nE", "nOpenDay"]]
        x = x.merge(n, on="ts", how="left")
    else:
        x["nC"] = np.nan
        x["nE"] = np.nan
        x["nOpenDay"] = np.nan
    return x


def _cross_up(level, close, prev_close) -> bool:
    return (not is_nan(level)) and close > level and prev_close <= level


def _cross_down(level, close, prev_close) -> bool:
    return (not is_nan(level)) and close < level and prev_close >= level


def _ext_ok(level, direction, close, prior_atr) -> bool:
    return (not is_nan(level)) and (not is_nan(prior_atr)) and prior_atr > 0 and \
        direction * (close - level) <= prior_atr * 1.5


def _fresh_level(direction, close, prev_close, candidates):
    """Nearest qualifying level (highest for BUY, lowest for SELL), Pine order."""
    sel, name = NAN, ""
    for nm, val in candidates:
        if _cross_up(val, close, prev_close) if direction == 1 else _cross_down(val, close, prev_close):
            if is_nan(sel) or (val > sel if direction == 1 else val < sel):
                sel, name = val, nm
    return sel, name


def _warnings(direction: int, f: DayFeatures) -> str:
    out = ""
    pdc = f.pdc
    rsi_dir = f.d_rsi if direction == 1 else 100 - f.d_rsi
    if not is_nan(rsi_dir) and rsi_dir < 40:
        out += "RSI against | "
    if not is_nan(f.c21) and f.c21 > 0:
        ret20 = direction * 100 * (pdc / f.c21 - 1)
        if ret20 < -8:
            out += "20D move against >8% | "
    if direction == 1:
        dist52 = 100 * (pdc / f.h52 - 1) if (not is_nan(f.h52) and f.h52 > 0) else NAN
        label = "high"
    else:
        dist52 = -100 * (pdc / f.l52 - 1) if (not is_nan(f.l52) and f.l52 > 0) else NAN
        label = "low"
    if not is_nan(dist52) and dist52 < -20:
        out += f"Far from 52W {label} | "
    return "OK" if out == "" else out


def _move_score(f: DayFeatures, gap_pct: float, opening_high: float, opening_low: float) -> int:
    pdc = f.pdc
    atr_pct = 100 * f.d_atr / pdc if pdc > 0 and not is_nan(f.d_atr) else NAN
    first_ratio = NAN
    if not is_nan(opening_high) and pdc > 0 and not is_nan(atr_pct) and atr_pct > 0:
        first_ratio = (100 * (opening_high - opening_low) / pdc) / atr_pct
    pvr = f.p_vol / f.vol20 if (not is_nan(f.vol20) and f.vol20 > 0) else NAN
    prev_ret = 100 * (pdc / f.pdc2 - 1) if (not is_nan(f.pdc2) and f.pdc2 > 0) else NAN
    score = 0
    score += 1 if (not is_nan(gap_pct) and abs(gap_pct) >= 1) else 0
    score += 1 if (not is_nan(atr_pct) and atr_pct >= 3) else 0
    score += 1 if (not is_nan(pvr) and pvr >= 1.5) else 0
    score += 1 if (not is_nan(prev_ret) and abs(prev_ret) >= 3) else 0
    score += 1 if (not is_nan(first_ratio) and first_ratio >= 0.45) else 0
    return score


_EMPTY = DayFeatures(
    pdc=NAN, pdh=NAN, pdl=NAN, pdc2=NAN, h52=NAN, l52=NAN, ath=NAN, atl=NAN,
    d_atr=NAN, d_rsi=NAN, c21=NAN, p_vol=NAN, vol20=NAN, nr4=False, nr7=False,
    narrow_pd=False, pwh=NAN, pwl=NAN, pmh=NAN, pml=NAN,
)


def run_pxs1(stock: pd.DataFrame, daily: DailyContext, nifty: pd.DataFrame | None = None,
             cfg: PxS1Config | None = None, trace: list | None = None) -> list[dict]:
    """Return PxS1 events for one stock.

    stock / nifty: DataFrames with ts, open, high, low, close, volume (5m bars).
    daily: DailyContext built from that stock's daily history.
    Event kinds: PRIME, S1_SIGNAL, S1_BLOCKED, TOP_PICK, EVENING_W.
    trace: optional list; when given, one dict per regular-session bar is appended with the inputs and
    flags behind the decision (used by scripts/parity_check.py). It never changes the result.
    """
    cfg = cfg or PxS1Config()
    x = _frame(stock, nifty)
    closes = x["close"].to_numpy()
    highs = x["high"].to_numpy()
    lows = x["low"].to_numpy()
    events: list[dict] = []

    S = types.SimpleNamespace()
    S.open_vols = collections.deque(maxlen=20)  # 09:15 volume history (persists across days)
    S.prev_master_dir = 0
    S.prev_master_stars = 0
    S.prime_last_bar = None
    S.prime_buy_bar = None
    S.prime_sell_bar = None
    S.prime_buy_txt = "-"
    S.prime_sell_txt = "-"
    S.pend_dir = 0
    S.pend_trig = NAN
    S.pend_stop = NAN
    S.pend_stars = 0
    S.pend_bar = -1
    S.day = None
    S.day_open = NAN
    S.open_high = NAN
    S.open_low = NAN
    S.open_bar = None
    S.open_buy_valid = False
    S.open_sell_valid = False
    S.retested = False
    S.session_high = NAN

    for i, r in enumerate(x.itertuples(index=False)):
        day = r.date
        new_day = day != S.day
        if new_day:
            S.day = day
            S.day_open = NAN
            S.open_high = NAN
            S.open_low = NAN
            S.open_bar = None
            S.open_buy_valid = False
            S.open_sell_valid = False
            S.retested = False
            S.prev_master_dir = 0
            S.prev_master_stars = 0
            S.pend_dir = 0
            S.pend_trig = NAN
            S.pend_stop = NAN
            S.pend_stars = 0
            S.prime_buy_bar = None
            S.prime_sell_bar = None
            S.prime_last_bar = None
            S.prime_buy_txt = "-"
            S.prime_sell_txt = "-"
            S.session_high = NAN

        f = daily.features(day) or _EMPTY
        o, h, l, c, v = r.open, r.high, r.low, r.close, r.volume
        pc = closes[i - 1] if i > 0 else NAN
        ph = highs[i - 1] if i > 0 else NAN
        pl = lows[i - 1] if i > 0 else NAN
        body, bull_loc, bear_loc = body_ratio_and_locations(o, h, l, c)
        rng = h - l
        bull = c > o
        bear = c < o
        regular = 555 <= r.open_min < 930
        is_opening = r.open_min == 555
        pdh, pdl, pdc = f.pdh, f.pdl, f.pdc

        if is_opening:
            S.day_open = o
        gap_pct = 100 * (S.day_open / pdc - 1) if (not is_nan(S.day_open) and pdc > 0) else NAN
        gap_down = (not is_nan(S.day_open)) and S.day_open < pdc

        # ---------------- PRIME PRO V4 ----------------
        open_avg = float(np.mean(S.open_vols)) if len(S.open_vols) >= 5 else NAN
        prime_base = open_avg if (is_opening and not is_nan(open_avg) and open_avg > 0) else r.vol_prev20
        rv_p = v / prime_base if (v > 0 and not is_nan(prime_base) and prime_base > 0) else NAN
        p_vol_ok = (not is_nan(rv_p)) and rv_p >= 2
        p_extreme_ok = (not is_nan(rv_p)) and rv_p >= 2.5
        expanded = (not is_nan(r.prior_r10)) and r.prior_r10 > 0 and rng >= r.prior_r10 * 1.3
        master_range = (not is_nan(r.prior_r5)) and r.prior_r5 > 0 and rng >= r.prior_r5 * 1.5
        if is_opening and v > 0:
            S.open_vols.append(v)

        fresh_buy, fresh_buy_name = _fresh_level(
            1, c, pc, [("PDH", pdh), ("PWH", f.pwh), ("PMH", f.pmh)])
        fresh_sell, fresh_sell_name = _fresh_level(
            -1, c, pc, [("PDL", pdl), ("PWL", f.pwl), ("PML", f.pml)])

        if regular and is_opening:
            S.open_high = h
            S.open_low = l
            S.open_bar = i
            S.open_buy_valid = bull and (not is_nan(pdh)) and c > pdh and (c - pdh) / pdh * 100 <= 2
            S.open_sell_valid = bear and (not is_nan(pdl)) and c < pdl and (pdl - c) / pdl * 100 <= 2

        follow_buy = S.open_bar is not None and i > S.open_bar and S.open_buy_valid and _cross_up(S.open_high, c, pc)
        follow_sell = S.open_bar is not None and i > S.open_bar and S.open_sell_valid and _cross_down(S.open_low, c, pc)
        nr_buy = (f.nr4 or f.nr7) and _cross_up(pdh, c, pc)
        nr_sell = (f.nr4 or f.nr7) and _cross_down(pdl, c, pc)

        v_open_buy = is_opening and not is_nan(fresh_buy) and p_extreme_ok and _ext_ok(fresh_buy, 1, c, r.prior_atr)
        v_open_sell = is_opening and not is_nan(fresh_sell) and p_extreme_ok and _ext_ok(fresh_sell, -1, c, r.prior_atr)
        v_follow_buy = follow_buy and _ext_ok(S.open_high, 1, c, r.prior_atr)
        v_follow_sell = follow_sell and _ext_ok(S.open_low, -1, c, r.prior_atr)
        v_nr_buy = nr_buy and _ext_ok(pdh, 1, c, r.prior_atr)
        v_nr_sell = nr_sell and _ext_ok(pdl, -1, c, r.prior_atr)
        v_master_buy = master_range and not is_nan(fresh_buy) and p_extreme_ok and _ext_ok(fresh_buy, 1, c, r.prior_atr)
        v_master_sell = master_range and not is_nan(fresh_sell) and p_extreme_ok and _ext_ok(fresh_sell, -1, c, r.prior_atr)
        v_std_buy = expanded and not is_nan(fresh_buy) and _ext_ok(fresh_buy, 1, c, r.prior_atr)
        v_std_sell = expanded and not is_nan(fresh_sell) and _ext_ok(fresh_sell, -1, c, r.prior_atr)
        any_buy = v_open_buy or v_follow_buy or v_nr_buy or v_master_buy or v_std_buy
        any_sell = v_open_sell or v_follow_sell or v_nr_sell or v_master_sell or v_std_sell

        buy_route = ("OPENING " + fresh_buy_name if v_open_buy else "FOLLOW OPEN HIGH" if v_follow_buy
                     else "NR BREAK PDH" if v_nr_buy else "MASTER " + fresh_buy_name if v_master_buy
                     else "BREAK " + fresh_buy_name)
        sell_route = ("OPENING " + fresh_sell_name if v_open_sell else "FOLLOW OPEN LOW" if v_follow_sell
                      else "NR BREAK PDL" if v_nr_sell else "MASTER " + fresh_sell_name if v_master_sell
                      else "BREAK " + fresh_sell_name)

        p_buy_risk = c - l
        p_sell_risk = h - c
        p_risk_buy_ok = p_buy_risk > 0 and c > 0 and p_buy_risk / c * 100 <= 2
        p_risk_sell_ok = p_sell_risk > 0 and c > 0 and p_sell_risk / c * 100 <= 2
        p_cool = S.prime_last_bar is None or i - S.prime_last_bar > cfg.prime_cool_bars
        p_ready = (not is_nan(pdh)) and (not is_nan(pdl)) and (not is_nan(r.prior_atr)) and (not is_nan(rv_p))
        prime_window = regular and r.close_min <= cfg.prime_window_end

        prime_buy = (p_ready and prime_window and bull and p_vol_ok and any_buy and p_cool
                     and S.prime_buy_bar is None and body >= 0.5 and bull_loc >= 0.65
                     and c > r.ema20 and p_risk_buy_ok)
        prime_sell = (p_ready and prime_window and bear and p_vol_ok and any_sell and p_cool
                      and S.prime_sell_bar is None and body >= 0.5 and bear_loc >= 0.65
                      and c < r.ema20 and p_risk_sell_ok)
        if prime_buy:
            S.prime_buy_bar = i
            S.prime_last_bar = i
            S.prime_buy_txt = f"{r.ts:%H:%M} {buy_route} {rv_p:.1f}x"
            events.append({"kind": "PRIME", "side": "BUY", "ts": r.ts, "route": buy_route,
                           "rvol": rv_p, "risk_pct": 100 * p_buy_risk / c,
                           "entry": c, "stop": l, "t1": c + p_buy_risk, "t2": c + 2 * p_buy_risk})
        if prime_sell:
            S.prime_sell_bar = i
            S.prime_last_bar = i
            S.prime_sell_txt = f"{r.ts:%H:%M} {sell_route} {rv_p:.1f}x"
            events.append({"kind": "PRIME", "side": "SELL", "ts": r.ts, "route": sell_route,
                           "rvol": rv_p, "risk_pct": 100 * p_sell_risk / c,
                           "entry": c, "stop": h, "t1": c - p_sell_risk, "t2": c - 2 * p_sell_risk})

        tr = None
        if trace is not None and regular:
            tr = {"ts": r.ts, "o": o, "h": h, "l": l, "c": c, "v": v, "body": round(body, 2), "bull_loc": round(bull_loc, 2),
                  "bear_loc": round(bear_loc, 2), "rv_p": None if is_nan(rv_p) else round(rv_p, 2), "open_avg": None if is_nan(open_avg) else round(open_avg, 0),
                  "vol_prev20": None if is_nan(r.vol_prev20) else round(r.vol_prev20, 0), "pdh": pdh, "pdl": pdl, "pdc": pdc,
                  "prior_atr": None if is_nan(r.prior_atr) else round(r.prior_atr, 2), "prior_r10": None if is_nan(r.prior_r10) else round(r.prior_r10, 2),
                  "ema20": round(r.ema20, 2), "p_ready": bool(p_ready), "window": bool(prime_window), "fresh_buy": fresh_buy_name,
                  "expanded": bool(expanded), "master_range": bool(master_range), "any_buy": bool(any_buy), "route": buy_route if any_buy else "",
                  "risk_ok": bool(p_risk_buy_ok), "cool": bool(p_cool), "prime_buy": bool(prime_buy), "prime_sell": bool(prime_sell)}

        # ---------------- S1 (master -> setup -> trigger) ----------------
        rv1 = v / r.vol_incl20 if (not is_nan(r.vol_incl20) and r.vol_incl20 > 0) else NAN
        stars1 = 0 if is_nan(rv1) else 3 if rv1 >= 6.5 else 2 if rv1 >= 4 else 1 if rv1 >= 2 else 0
        up_break = _cross_up(pdh, c, pc) or _cross_up(f.h52, c, pc) or _cross_up(f.ath, c, pc)
        down_break = _cross_down(pdl, c, pc) or _cross_down(f.l52, c, pc) or _cross_down(f.atl, c, pc)
        if regular and gap_down and h >= pdl:
            S.retested = True
        retest_reject = gap_down and S.retested and h >= pdl and c < pdl
        s1_ready = (not is_nan(f.h52)) and (not is_nan(pdc))
        m_buy = regular and s1_ready and bull and stars1 >= 1 and up_break
        m_sell = (regular and s1_ready and bear and stars1 >= 1
                  and (not gap_down or S.retested) and (down_break or retest_reject))

        nC, nE, nOpen = r.nC, r.nE, r.nOpenDay
        nifty_chg = 100 * (nC / nOpen - 1) if (not is_nan(nOpen) and nOpen > 0 and not is_nan(nC)) else NAN
        stock_chg = 100 * (c / pdc - 1) if pdc > 0 else NAN

        prior_w = pdc > 0 and (not is_nan(pdh)) and 100 * (pdh - pdc) / pdc <= cfg.watch_pct
        if new_day:
            S.session_high = NAN
        if regular:
            S.session_high = h if is_nan(S.session_high) else max(S.session_high, h)
        eve_w = (regular and r.close_min == 930 and c > 0
                 and 100 * (S.session_high - c) / c <= cfg.watch_pct)
        if eve_w:
            events.append({"kind": "EVENING_W", "ts": r.ts, "day": day})

        # Pending setup: stop or trigger
        s1_sig = 0
        s1_blocked = False
        s1_reasons = ""
        s1_entry = NAN
        s1_stop = NAN
        s1_stars = 0
        if regular and S.pend_dir != 0 and i > S.pend_bar:
            stopped = (l <= S.pend_stop) if S.pend_dir == 1 else (h >= S.pend_stop)
            if stopped:
                S.pend_dir = 0
            elif (S.pend_dir == 1 and c > S.pend_trig) or (S.pend_dir == -1 and c < S.pend_trig):
                d = S.pend_dir
                rs = d * (stock_chg - nifty_chg)
                gap_ok = is_nan(gap_pct) or d * gap_pct < cfg.s1_max_gap_pct
                time_ok = (r.open_min - 555) < (cfg.s1_max_time_minute - 555)
                stars_ok = S.pend_stars >= cfg.s1_min_stars
                if d == 1:
                    aligned = (not is_nan(nC) and not is_nan(nE)) and nC > nE and nifty_chg >= cfg.nifty_flat_min
                else:
                    aligned = (not is_nan(nC) and not is_nan(nE)) and nC < nE and nifty_chg <= -cfg.nifty_flat_min
                nifty_ok = aligned or (not is_nan(rs) and rs >= cfg.nifty_rs_min)
                s1_reasons = (("" if gap_ok else "Gap chase | ") + ("" if time_ok else "After 13:00 | ")
                              + ("" if stars_ok else "Master < 2 stars | ")
                              + ("" if nifty_ok else "NIFTY against, RS < 2% | "))
                s1_blocked = s1_reasons != ""
                s1_sig = d
                s1_entry = c
                s1_stop = S.pend_stop
                s1_stars = S.pend_stars
                S.pend_dir = 0

        # Arm a setup from the previous bar's master candle
        if regular and S.prev_master_dir != 0 and not new_day:
            inside = h <= ph and l >= pl
            hh = h > ph and l >= pl
            ll = l < pl and h <= ph
            if S.prev_master_dir == 1 and (inside or hh):
                S.pend_dir = 1
                S.pend_stars = S.prev_master_stars
                S.pend_bar = i
                S.pend_trig = ph if inside else h
                S.pend_stop = l
            elif S.prev_master_dir == -1 and ((inside and c < o) or ll):
                S.pend_dir = -1
                S.pend_stars = S.prev_master_stars
                S.pend_bar = i
                S.pend_trig = pl if inside else l
                S.pend_stop = h
        if regular:
            S.prev_master_dir = 1 if m_buy else (-1 if m_sell else 0)
            S.prev_master_stars = stars1

        if tr is not None:
            tr.update({"rv1": None if is_nan(rv1) else round(rv1, 2), "stars1": stars1, "m_buy": bool(m_buy), "m_sell": bool(m_sell),
                       "up_break": bool(up_break), "pend_dir": S.pend_dir, "s1_sig": s1_sig, "s1_reasons": s1_reasons,
                       "nC": None if is_nan(nC) else round(nC, 1), "nE": None if is_nan(nE) else round(nE, 1),
                       "nifty_chg": None if is_nan(nifty_chg) else round(nifty_chg, 2), "gap_pct": None if is_nan(gap_pct) else round(gap_pct, 2)})
            trace.append(tr)
        if s1_sig != 0:
            side = "BUY" if s1_sig == 1 else "SELL"
            risk = abs(s1_entry - s1_stop)
            prime_same = S.prime_buy_bar is not None if s1_sig == 1 else S.prime_sell_bar is not None
            in_conf = r.open_min <= cfg.conf_minute
            base = {
                "ts": r.ts, "day": day, "side": side, "entry": s1_entry, "stop": s1_stop,
                "t1": s1_entry + s1_sig * risk, "t2": s1_entry + s1_sig * 2 * risk,
                "qty": int(math.floor(cfg.risk_rs / risk)) if risk > 0 else 0,
                "risk_pct": 100 * risk / s1_entry if s1_entry else NAN,
                "stars": s1_stars,
                "prime_route": S.prime_buy_txt if s1_sig == 1 else S.prime_sell_txt,
                "w": bool(prior_w) if s1_sig == 1 else False,
                "warnings": _warnings(s1_sig, f),
                "move_score": _move_score(f, gap_pct, S.open_high, S.open_low),
            }
            if s1_blocked:
                events.append({**base, "kind": "S1_BLOCKED", "reasons": s1_reasons})
            elif prime_same and in_conf:
                events.append({**base, "kind": "TOP_PICK"})
            else:
                events.append({**base, "kind": "S1_SIGNAL",
                               "note": "after TOP PICK time" if prime_same else "no PRIME"})

    return events
