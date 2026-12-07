import numpy as np
import pandas as pd

from engine import rest_then_run as rt


def run_up_then_rest(n=60):
    c = np.linspace(100, 160, n)          # strong run: 15-day range far above 3 ATR
    h, l, o = c + 1.0, c - 1.0, c - 1.5
    # last day: a REST candle (tiny body), still above its EMA20
    o[-1], c[-1] = c[-1] - 0.05, c[-1]
    return o, h, l, c


def test_rest_day_starts_watch_at_the_days_high():
    o, h, l, c = run_up_then_rest()
    s = rt.rt_daily_state(o, h, l, c)
    assert s.active and s.fresh_kind == "REST"
    assert s.level == h[-1]


def test_watch_ends_on_close_above_level_and_when_trend_breaks():
    o, h, l, c = run_up_then_rest()
    up = [np.append(a, v) for a, v in zip((o, h, l, c), (c[-1], c[-1] + 4, c[-1], c[-1] + 3))]
    assert not rt.rt_daily_state(*up).active                       # closed above the level
    down = [np.append(a, v) for a, v in zip((o, h, l, c), (c[-1], c[-1] + 0.2, c[-1] - 30, c[-1] - 29))]
    assert not rt.rt_daily_state(*down).active                     # closed below EMA20


def test_no_watch_without_power():
    c = np.full(60, 100.0) + np.sin(np.arange(60)) * 0.2
    h, l, o = c + 0.3, c - 0.3, c
    assert not rt.rt_daily_state(o, h, l, c).active


def bars(date, closes, start="09:15"):
    ts = pd.date_range(f"{date} {start}", periods=len(closes), freq="5min", tz="Asia/Kolkata")
    c = np.array(closes, dtype=float)
    return pd.DataFrame({"ts": ts, "open": c - 0.05, "high": c + 0.2, "low": c - 0.2, "close": c, "volume": 1000.0})


def test_move_is_first_close_above_level_with_day_low_stop():
    w = rt.RTWatch(True, 130.4, 3, "REST")
    prev = bars("2026-12-04", [130.0] * 75)
    today = bars("2026-12-07", [130.1, 130.2, 130.6, 130.9])
    ev = rt.run_rt(pd.concat([prev, today]), w)
    assert len(ev) == 1 and ev[0]["entry"] == 130.6 and ev[0]["ts"].strftime("%H:%M") == "09:25"
    assert ev[0]["stop"] == 129.9 and "NR" in ev[0]["note"] and "W" in ev[0]["note"]
    assert rt.run_rt(pd.concat([prev, today]), rt.RTWatch(False, float("nan"), 0, "")) == []


def test_star_text():
    assert rt.n_stars(7) == 3 and rt.star_text(7) == "★★★ NR W 52H"
    assert rt.star_text(0) == ""
