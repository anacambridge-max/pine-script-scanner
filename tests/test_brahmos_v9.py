import numpy as np
import pandas as pd

from engine import brahmos_v9 as bv


def uptrend_then_base(n=60, base_days=3):
    c = np.linspace(100, 130, n)
    h = c + 1.0
    l = c - 1.0
    o = c - 0.3
    # last days: very tight range (a local base) close to the highs of the run
    for k in range(1, base_days + 1):
        i = n - k
        c[i] = 130.0
        h[i] = 130.4
        l[i] = 129.9
        o[i] = 130.0
    return o, h, l, c


def test_daily_watch_local_base():
    o, h, l, c = uptrend_then_base()
    state = bv.daily_watch_state(o, h, l, c)
    assert state.waiting and state.kind == bv.LOCAL_BASE
    assert state.level == 130.4          # highest high of the 3-day base
    assert state.pdh == 130.4 and state.prev_close == 130.0


def test_daily_watch_none_without_base_and_expires():
    c = np.linspace(130, 100, 60)        # steady downtrend: close sits far below its SMA20
    h, l, o = c + 1.0, c - 1.0, c + 0.3
    state = bv.daily_watch_state(o, h, l, c)
    assert not state.waiting             # no setup below the trend


def test_watch_ends_after_a_daily_break_and_after_a_failure():
    o, h, l, c = uptrend_then_base()
    assert bv.daily_watch_state(o, h, l, c).waiting
    # a wide up day closing above the base level ends the watch
    o2, h2, l2, c2 = (np.append(a, v) for a, v in zip((o, h, l, c), (130.0, 136.0, 130.0, 135.0)))
    assert not bv.daily_watch_state(o2, h2, l2, c2).waiting
    # a wide down day closing below the base low also ends it
    o3, h3, l3, c3 = (np.append(a, v) for a, v in zip((o, h, l, c), (130.0, 130.1, 122.0, 123.0)))
    assert not bv.daily_watch_state(o3, h3, l3, c3).waiting


def day_bars(date, closes, start="09:15", volume=1000.0, spread=0.2):
    ts = pd.date_range(f"{date} {start}", periods=len(closes), freq="5min", tz="Asia/Kolkata")
    c = np.array(closes, dtype=float)
    return pd.DataFrame({"ts": ts, "open": c - 0.05, "high": c + spread, "low": c - spread,
                         "close": c, "volume": volume})


def watch(level=130.4):
    return bv.DailyWatch(waiting=True, level=level, low=129.9, kind=bv.LOCAL_BASE, pdh=130.4,
                         prev_close=130.0, prev_sma20=125.0, prev_atr=1.5, stock_roc20=5.0)


def test_signal_on_close_above_level_with_day_low_stop():
    prev = day_bars("2026-12-04", [130.0] * 75)
    today = day_bars("2026-12-07", [130.1, 130.2, 130.3, 130.2, 130.6, 130.7, 130.8])
    events = bv.run_brahmos(pd.concat([prev, today]), watch(), nifty_roc20=2.0)
    assert len(events) == 1
    e = events[0]
    assert e["side"] == "BUY" and e["entry"] == 130.6   # first close above 130.4
    assert e["ts"].strftime("%H:%M") == "09:35"
    assert e["stop"] == round(129.9 - bv.TICK, 2)       # day low (130.1-0.2) - 1 tick
    assert e["t1"] == round(130.6 + 2 * (130.6 - e["stop"]), 2)
    assert e["stars"] >= 1 and "Local base" in e["note"]


def test_no_signal_after_0945_or_without_trend_or_watch():
    prev = day_bars("2026-12-04", [130.0] * 75)
    late = day_bars("2026-12-07", [130.1] * 8 + [130.8, 130.9])   # break at 09:55 candle
    assert bv.run_brahmos(pd.concat([prev, late]), watch()) == []
    early = day_bars("2026-12-07", [130.1, 130.6])
    frame = pd.concat([prev, early])
    assert len(bv.run_brahmos(frame, watch())) == 1
    below_sma = bv.DailyWatch(True, 130.4, 129.9, bv.LOCAL_BASE, 130.4, 130.0, 135.0, 1.5, 5.0)
    assert bv.run_brahmos(frame, below_sma) == []
    off = bv.DailyWatch(False, float("nan"), float("nan"), 0, 130.4, 130.0, 125.0, 1.5, 5.0)
    assert bv.run_brahmos(frame, off) == []
    assert bv.run_brahmos(frame, None) == []


def test_boundary_candle_closing_at_0945_is_allowed():
    prev = day_bars("2026-12-04", [130.0] * 75)
    bars = day_bars("2026-12-07", [130.1] * 6 + [130.8])          # 09:45 candle opens, closes 09:50
    assert bv.run_brahmos(pd.concat([prev, bars]), watch()) == []
    bars2 = day_bars("2026-12-07", [130.1] * 5 + [130.8])         # 09:40 candle, closes 09:45
    assert len(bv.run_brahmos(pd.concat([prev, bars2]), watch())) == 1


def test_only_first_signal_of_the_day():
    prev = day_bars("2026-12-04", [130.0] * 75)
    today = day_bars("2026-12-07", [130.1, 130.6, 130.2, 130.9])
    assert len(bv.run_brahmos(pd.concat([prev, today]), watch())) == 1
