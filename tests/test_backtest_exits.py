import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import pandas as pd
import backtest_exits as bx


def day(rows):
    ts = pd.date_range("2026-10-05 09:15", periods=len(rows), freq="5min", tz="Asia/Kolkata")
    return pd.DataFrame([dict(ts=t, open=o, high=h, low=l, close=c) for t, (o, h, l, c) in zip(ts, rows)])


def test_three_exits_and_sell_mirror():
    d = day([(100, 100, 100, 100), (100, 102.5, 99.5, 102), (102, 106, 101, 105), (105, 105, 103.5, 104)])
    fee = .0006 * 100 / 2
    r = bx.exits(d, d.ts[0], "BUY", 100, 98)
    assert abs(r["target"] - (1 - fee)) < 1e-9
    assert abs(r["hold"] - (2 - fee)) < 1e-9
    assert abs(r["trail"] - (2 - fee)) < 1e-9          # best 106, trail 104, 103.5 low par nikla
    assert abs(r["half"] - (0.5 * 1 + 0.5 * 2 - fee)) < 1e-9     # aadha 102 par, aadha 104 par
    m = d.assign(open=200 - d.open, close=200 - d.close, high=200 - d.low, low=200 - d.high)
    s = bx.exits(m, m.ts[0], "SELL", 100, 102)
    assert all(abs(r[k] - s[k]) < 1e-9 for k in r)


def test_stop_wins_when_both_touch_and_signal_candle_ignored():
    d = day([(100, 110, 90, 100), (100, 103, 97, 101), (101, 110, 101, 110)])
    r = bx.exits(d, d.ts[0], "BUY", 100, 98)
    assert r["target"] < -1 and r["hold"] < -1 and r["trail"] < -1
    assert bx.exits(d, d.ts[2], "BUY", 100, 98) is None
