"""Python port of: "NSE Morning Movers | PRIME + S1 (fixed)" (MORNING script).

Scope: BUY side only. The Pine script's SELL signal is off by default
(allowSell = false) and the BOTH label only uses BUY, so SELL is not ported.

Parts (5-minute candles, Pine defaults):
  * PRIME PRO V4 BUY, QUALITY mode, scan window 09:15-09:45 (candle open 09:15-09:40).
  * S1 BUY: bull master candle with >= 2x volume that crosses PDH / 52W high /
    all-time high, setup candle with low >= master low, then a 5m close above
    max(setup high, master high) before the setup low is hit. Filters: master
    >= 2 stars, gap < 1.5%, inside the 09:15-09:45 window, NIFTY aligned or RS >= 2%.
  * BOTH BUY: S1 BUY (filters OK) completes while a PRIME BUY has already
    fired today (or on the same candle). Entry = S1 close, SL = S1 stop, T2 = 2R.
  * W: yesterday closed within 0.75% of its high (information only, default filter off).

Status: faithful transcription of the Pine logic, NOT yet verified against
TradingView output.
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

TICK = 0.05  # NSE tick size; TradingView uses syminfo.mintick


@dataclass(frozen=True)
class MorningConfig:
    scan_start: int = 9 * 60 + 15
    scan_end_close: int = 9 * 60 + 45   # candle must close by 09:45
    min_opening_days: int = 5
    max_opening_gap_pct: float = 2.0
    extreme_rvol: float = 2.5
    max_risk_pct: float = 2.0
    max_extension_atr: float = 1.5
    cooldown_bars: int = 3
    s1_min_stars: int = 2
    s1_max_gap_pct: float = 1.5
    nifty_rs_min: float = 2.0
    risk_rs: float = 1000.0
    watch_pct: float = 0.75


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


def _ext_ok(level, close, prior_atr, max_ext) -> bool:
    if is_nan(level):
        return False
    if max_ext == 0:
        return True
    return (not is_nan(prior_atr)) and prior_atr > 0 and (close - level) <= prior_atr * max_ext


def _floor_tick(price: float) -> float:
    return round(math.floor(price / TICK + 1e-8) * TICK, 2)


def _ceil_tick(price: float) -> float:
    return round(math.ceil(price / TICK - 1e-8) * TICK, 2)


_EMPTY = DayFeatures(
    pdc=NAN, pdh=NAN, pdl=NAN, pdc2=NAN, h52=NAN, l52=NAN, ath=NAN, atl=NAN,
    d_atr=NAN, d_rsi=NAN, c21=NAN, p_vol=NAN, vol20=NAN, nr4=False, nr7=False,
    narrow_pd=False, pwh=NAN, pwl=NAN, pmh=NAN, pml=NAN,
)


def run_morning_buy(stock: pd.DataFrame, daily: DailyContext, nifty: pd.DataFrame | None = None,
                    cfg: MorningConfig | None = None) -> list[dict]:
    """Return MORNING BUY events for one stock.

    Event kinds: PRIME (BUY), S1_BUY (filters OK, no PRIME yet), S1_BLOCKED,
    BOTH (PRIME + S1 agreement), EVENING_W (next-session watch).
    """
    cfg = cfg or MorningConfig()
    x = _frame(stock, nifty)
    closes = x["close"].to_numpy()
    highs = x["high"].to_numpy()
    lows = x["low"].to_numpy()
    events: list[dict] = []

    opening_volumes: collections.deque = collections.deque(maxlen=20)  # persists across days

    S = types.SimpleNamespace(
        day=None, day_open=NAN, opening_bar=None, opening_high=NAN, opening_low=NAN,
        opening_buy_valid=False, buy_done=False, last_signal_bar=None,
        session_high=NAN, sawopen=False, s1_trigger=NAN, s1_stop=NAN, s1_setup_bar=-1,
        s1_pend_stars=0, s1_prev_master=False, s1_prev_stars=0, s1_seen=False,
        prime_seen=False, both_seen=False,
    )

    for i, r in enumerate(x.itertuples(index=False)):
        day = r.date
        new_day = day != S.day
        if new_day:
            S.day = day
            S.day_open = NAN
            S.opening_bar = None
            S.opening_high = NAN
            S.opening_low = NAN
            S.opening_buy_valid = False
            S.buy_done = False
            S.last_signal_bar = None
            S.session_high = NAN
            S.sawopen = False
            S.s1_trigger = NAN
            S.s1_stop = NAN
            S.s1_setup_bar = -1
            S.s1_pend_stars = 0
            S.s1_prev_master = False
            S.s1_prev_stars = 0
            S.s1_seen = False
            S.prime_seen = False
            S.both_seen = False

        f = daily.features(day) or _EMPTY
        o, h, l, c, v = r.open, r.high, r.low, r.close, r.volume
        pc = closes[i - 1] if i > 0 else NAN
        ph = highs[i - 1] if i > 0 else NAN
        pl = lows[i - 1] if i > 0 else NAN
        body, bull_loc, _bear_loc = body_ratio_and_locations(o, h, l, c)
        rng = h - l
        bull = c > o
        regular = 555 <= r.open_min < 930
        is_opening = r.open_min == 555
        pdh, pdl, pdc = f.pdh, f.pdl, f.pdc

        if is_opening:
            S.day_open = o
        gap_pct = 100 * (S.day_open / pdc - 1) if (not is_nan(S.day_open) and pdc > 0) else NAN

        # ---- volume (effective baseline: prior 09:15 candles when history is enough)
        opening_avg = float(np.mean(opening_volumes)) if len(opening_volumes) >= cfg.min_opening_days else NAN
        use_opening = is_opening and (not is_nan(opening_avg)) and opening_avg > 0
        baseline = opening_avg if use_opening else r.vol_prev20
        rvol = v / baseline if (v > 0 and not is_nan(baseline) and baseline > 0) else NAN
        volume_ok = (not is_nan(rvol)) and rvol >= 2.0
        extreme_ok = (not is_nan(rvol)) and rvol >= max(2.0, cfg.extreme_rvol)
        expanded = (not is_nan(r.prior_r10)) and r.prior_r10 > 0 and rng >= r.prior_r10 * 1.3
        master = (not is_nan(r.prior_r5)) and r.prior_r5 > 0 and rng >= r.prior_r5 * 1.5
        if is_opening and v > 0:
            opening_volumes.append(v)

        # ---- breakout levels (PD / W / M), nearest qualifying level
        fresh_buy = NAN
        fresh_buy_name = ""
        for nm, val in (("PDH", pdh), ("PWH", f.pwh), ("PMH", f.pmh)):
            if _cross_up(val, c, pc) and (is_nan(fresh_buy) or val > fresh_buy):
                fresh_buy, fresh_buy_name = val, nm

        if regular and is_opening:
            S.opening_high = h
            S.opening_low = l
            S.opening_bar = i
            S.opening_buy_valid = (bull and (not is_nan(pdh)) and pdh > 0 and c > pdh
                                   and (c - pdh) / pdh * 100 <= cfg.max_opening_gap_pct)

        follow_buy = (S.opening_bar is not None and i > S.opening_bar and S.opening_buy_valid
                      and _cross_up(S.opening_high, c, pc))
        nr_buy = (f.nr4 or f.nr7) and _cross_up(pdh, c, pc)
        opening_buy = is_opening and (not is_nan(fresh_buy)) and extreme_ok
        master_buy = master and (not is_nan(fresh_buy)) and extreme_ok
        standard_buy = (not is_nan(fresh_buy)) and expanded          # QUALITY mode
        raw_buy = bull and volume_ok and (opening_buy or follow_buy or nr_buy or master_buy or standard_buy)

        atr_prior = r.prior_atr
        valid_opening = opening_buy and _ext_ok(fresh_buy, c, atr_prior, cfg.max_extension_atr)
        valid_follow = follow_buy and _ext_ok(S.opening_high, c, atr_prior, cfg.max_extension_atr)
        valid_nr = nr_buy and _ext_ok(pdh, c, atr_prior, cfg.max_extension_atr)
        valid_master = master_buy and _ext_ok(fresh_buy, c, atr_prior, cfg.max_extension_atr)
        valid_standard = standard_buy and _ext_ok(fresh_buy, c, atr_prior, cfg.max_extension_atr)
        extension_ok = valid_opening or valid_follow or valid_nr or valid_master or valid_standard

        # ---- stop / targets (SIGNAL CANDLE stop, tick-rounded)
        entry = round(math.floor(c / TICK + 0.5) * TICK, 2)  # round_to_mintick (half up)
        buy_stop = _floor_tick(l)
        buy_risk = entry - buy_stop
        t1 = _ceil_tick(entry + buy_risk * 1.0)
        t2 = _ceil_tick(entry + buy_risk * 2.0)
        t3 = _ceil_tick(entry + buy_risk * 3.0)
        risk_ok = (entry > 0 and buy_stop > 0 and buy_risk >= TICK * 0.999
                   and entry < t1 < t2 < t3
                   and (cfg.max_risk_pct == 0 or buy_risk / entry * 100 <= cfg.max_risk_pct))

        cooldown_ok = S.last_signal_bar is None or i - S.last_signal_bar > cfg.cooldown_bars
        ready = (not is_nan(pdh)) and (not is_nan(pdl)) and (not is_nan(atr_prior)) \
            and (not is_nan(r.ema20)) and (not is_nan(rvol))
        in_scan = regular and r.open_min >= cfg.scan_start and r.close_min <= cfg.scan_end_close
        quality_buy = bull and body >= 0.50 and bull_loc >= 0.65
        trend_buy = c > r.ema20
        buy_signal = (in_scan and ready and raw_buy and cooldown_ok and (not S.buy_done)
                      and quality_buy and trend_buy and risk_ok and extension_ok)

        # ---- evening watch
        if new_day:
            S.session_high = NAN
            S.sawopen = False
        if regular:
            S.sawopen = S.sawopen or r.open_min == 555
            S.session_high = h if is_nan(S.session_high) else max(S.session_high, h)
        if regular and S.sawopen and r.close_min == 930 and c > 0 \
                and 100 * (S.session_high - c) / c <= cfg.watch_pct:
            events.append({"kind": "EVENING_W", "ts": r.ts, "day": day})

        if buy_signal:
            S.buy_done = True
            S.last_signal_bar = i
            events.append({"kind": "PRIME", "side": "BUY", "ts": r.ts, "route": fresh_buy_name or "BREAK",
                           "rvol": rvol, "entry": entry, "stop": buy_stop, "t1": t1, "t2": t2,
                           "t3": t3, "risk_pct": 100 * buy_risk / entry})

        # ---- S1 BUY
        s1_buy = False
        s1_blocked = False
        s1_reasons = ""
        s1_entry = NAN
        s1_stop_used = NAN
        stars = 0
        s1_master = False
        if regular:
            rv1 = v / r.vol_incl20 if (not is_nan(r.vol_incl20) and r.vol_incl20 > 0) else NAN
            stars = 0 if is_nan(rv1) else 3 if rv1 >= 6.5 else 2 if rv1 >= 4 else 1 if rv1 >= 2 else 0
            cross_level = (
                (not is_nan(pdh) and c > pdh and pc <= pdh)
                or (not is_nan(f.h52) and c > f.h52 and pc <= f.h52)
                or (not is_nan(f.ath) and c > f.ath and pc <= f.ath)
            )
            s1_master = bull and stars >= 1 and cross_level

            if (not is_nan(S.s1_trigger)) and i > S.s1_setup_bar:
                if l <= S.s1_stop:
                    S.s1_trigger = NAN
                elif c > S.s1_trigger:
                    gap_s1 = 100 * (S.day_open / pdc - 1) if (not is_nan(S.day_open) and pdc > 0) else NAN
                    gap_ok = is_nan(gap_s1) or gap_s1 < cfg.s1_max_gap_pct
                    stars_ok = S.s1_pend_stars >= cfg.s1_min_stars
                    n_c, n_e, n_open = r.nC, r.nE, r.nOpenDay
                    nifty_chg = 100 * (n_c / n_open - 1) if (not is_nan(n_open) and n_open > 0 and not is_nan(n_c)) else NAN
                    stock_chg = 100 * (c / pdc - 1) if pdc > 0 else NAN
                    aligned = (not is_nan(n_c) and not is_nan(n_e)) and n_c > n_e \
                        and (not is_nan(nifty_chg)) and nifty_chg >= -0.2
                    rs_ok = (not is_nan(stock_chg)) and (not is_nan(nifty_chg)) and stock_chg - nifty_chg >= cfg.nifty_rs_min
                    s1_reasons = (("" if in_scan else "Outside window | ") + ("" if gap_ok else "Gap chase | ")
                                  + ("" if stars_ok else f"Master below {cfg.s1_min_stars} stars | ")
                                  + ("" if (aligned or rs_ok) else "NIFTY against, RS < 2% | "))
                    s1_blocked = s1_reasons != ""
                    s1_buy = (not s1_blocked) and (not S.s1_seen)
                    S.s1_trigger = NAN
                    if s1_buy:
                        s1_entry = c
                        s1_stop_used = S.s1_stop
                        events.append({"kind": "S1_BUY", "ts": r.ts, "entry": s1_entry,
                                       "stop": s1_stop_used, "stars": S.s1_pend_stars})
                    elif s1_blocked:
                        events.append({"kind": "S1_BLOCKED", "ts": r.ts, "reasons": s1_reasons})

            if S.s1_prev_master and not new_day and l >= pl and (not S.s1_seen) and (not s1_buy):
                S.s1_trigger = max(h, ph)
                S.s1_stop = l
                S.s1_setup_bar = i
                S.s1_pend_stars = S.s1_prev_stars
            S.s1_prev_master = bool(s1_master)
            S.s1_prev_stars = stars

        # S1 can fire once per day; PRIME can fire once per day (buy_done).
        S.s1_seen = S.s1_seen or s1_buy
        S.prime_seen = S.prime_seen or buy_signal
        # BOTH: S1 completes while PRIME has already fired today (or on this candle).
        agreement = s1_buy and S.prime_seen and not S.both_seen
        S.both_seen = S.both_seen or agreement

        if agreement:
            risk = s1_entry - s1_stop_used
            events.append({
                "kind": "BOTH", "ts": r.ts, "side": "BUY", "stars": S.s1_pend_stars,
                "entry": s1_entry, "stop": s1_stop_used,
                "t1": s1_entry + risk, "t2": s1_entry + 2 * risk,
                "qty": int(math.floor(cfg.risk_rs / risk)) if risk > 0 else 0,
                "w": bool(pdc > 0 and not is_nan(pdh) and 100 * (pdh - pdc) / pdc <= cfg.watch_pct),
            })

    return events
