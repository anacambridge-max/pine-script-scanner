import datetime as dt

import numpy as np
import pandas as pd

from engine.sis_swing import SisConfig, _arrays, hara_buy, prepare, run_symbol, simulate, sis_buy, swing_buy

IST = "Asia/Kolkata"
CFG = SisConfig()


def day_frame(day, candles):
    """candles: dict idx -> (o,h,l,c,v); baaki flat 100 ke aas-paas."""
    rows = []
    t = pd.Timestamp(f"{day} 09:15", tz=IST)
    for i in range(72):  # 09:15 .. 15:10
        o, h, l, c, v = candles.get(i, (100, 100.5, 99.5, 100, 1000))
        rows.append(dict(ts=t + pd.Timedelta(minutes=5 * i), open=o, high=h, low=l, close=c, volume=v))
    return rows


def build(day4):
    rows = []
    for d in ("2026-12-24", "2026-12-25", "2026-12-28"):
        rows += day_frame(d, {0: (100, 101, 99, 100, 1000)})  # PDH 101 / PDL 99
    rows += day_frame("2026-12-29", day4)
    return pd.DataFrame(rows)


BUY_DAY = {0: (100.8, 102.2, 100.7, 102.0, 1000), 1: (101.9, 102.5, 101.8, 102.3, 1000),
           2: (102.3, 102.8, 102.2, 102.7, 1000)}


def arrs(df, mirror=False):
    p = prepare(df)
    g = p[p["day"] == dt.date(2026, 12, 29)].reset_index(drop=True)
    return _arrays(g, mirror)


def test_sis_and_swing_buy():
    a = arrs(build(BUY_DAY))
    assert sis_buy(a, 101.0, CFG)
    sw = swing_buy(a, 101.0, 101.0, CFG)
    assert sw and sw["entry_idx"] == 2 and abs(sw["entry"] - 102.7) < 1e-9
    assert abs(sw["stop"] - 101.8 * 0.997) < 1e-9
    assert sw["small_broke_first"] is True


def test_sis_fails_when_too_far_or_red_second():
    far = dict(BUY_DAY); far[0] = (102.5, 104.0, 102.4, 103.5, 1000)  # close PDH se >2%
    assert not sis_buy(arrs(build(far)), 101.0, CFG)
    red = dict(BUY_DAY); red[1] = (102.3, 102.5, 101.8, 101.9, 1000)
    assert not sis_buy(arrs(build(red)), 101.0, CFG)


def test_swing_small_candle_too_big_or_cancelled():
    big = dict(BUY_DAY); big[1] = (101.0, 102.4, 100.9, 102.3, 1000)  # body 1.3 > 1.2/2.5
    assert swing_buy(arrs(build(big)), 101.0, 101.0, CFG) is None
    cancel = dict(BUY_DAY); cancel[2] = (102.3, 102.8, 101.4, 102.4, 1000)  # stop chhua aur high ke upar band nahi
    assert swing_buy(arrs(build(cancel)), 101.0, 101.0, CFG) is None


def test_sell_is_mirror():
    sell_day = {0: (99.2, 99.3, 97.8, 98.0, 1000), 1: (98.1, 98.2, 97.5, 97.7, 1000), 2: (97.7, 97.8, 97.2, 97.3, 1000)}
    rows = run_symbol(build(sell_day), CFG)
    kinds = {(r["kind"], r["side"]) for r in rows}
    assert ("sis", "SELL") in kinds and ("swing", "SELL") in kinds and ("swing", "BUY") not in kinds
    sw = [r for r in rows if r["kind"] == "swing"][0]
    assert abs(sw["entry"] - 97.3) < 1e-9 and sw["stop"] > sw["entry"]


def test_simulate_trail_and_stop():
    day = dict(BUY_DAY)
    day[3] = (102.7, 104.5, 102.6, 104.4, 1000)  # best 104.5 -> R=1.21 -> >= +1R, trail 103.29
    day[4] = (104.4, 104.5, 103.0, 103.1, 1000)  # trail stop hit
    a = arrs(build(day))
    sw = swing_buy(a, 101.0, 101.0, CFG)
    r, why, k = simulate(a, 2, sw["entry"], sw["stop"], CFG)
    assert why == "trail" and k == 4 and r > 0.3


def test_hara_pehle_ban_chuka_signal_candle_ka_maana_jata_hai():
    day = dict(BUY_DAY)
    day[3] = (102.7, 102.8, 102.5, 102.6, 1000)
    day[4] = (102.6, 103.0, 102.5, 102.9, 2500)  # HARA: naya high, hari, volume 2.5x
    for k in (5, 6):
        day[k] = (102.9, 103.0, 102.8, 102.9, 1000)  # HARA ke baad bhaav tika rahe (THANDA nahi)
    a = arrs(build(day))
    assert hara_buy(a, 101.0, 2, CFG) == 4      # signal pehle (idx 2) -> HARA idx 4
    assert hara_buy(a, 101.0, 6, CFG) == 6      # HARA signal se pehle ban gaya -> signal candle


def test_hara_fake_when_signal_low_breaks():
    day = dict(BUY_DAY)
    day[3] = (102.7, 102.7, 101.0, 101.2, 1000)  # signal candle (2) ke low 102.2 ke neeche close = FAKE
    day[4] = (101.2, 104.0, 101.1, 103.9, 3000)
    assert hara_buy(arrs(build(day)), 101.0, 2, CFG) is None


def test_hara_thanda_after_two_closes_below_vwap():
    day = dict(BUY_DAY)
    day[3] = (102.7, 102.8, 102.5, 102.6, 1000)
    day[4] = (102.6, 103.0, 102.5, 102.9, 2500)
    for k in (5, 6):
        day[k] = (102.9, 102.9, 101.2, 101.3, 1000)  # 2 candle VWAP ke neeche (dekho low 100.7 ke upar)
    assert hara_buy(arrs(build(day)), 101.0, 7, CFG) is None
