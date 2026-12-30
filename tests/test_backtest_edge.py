import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import numpy as np
import pandas as pd
import backtest_edge as be

IST = "Asia/Kolkata"


def bars(day, rows, start="09:15"):
    ts = pd.date_range(f"{day} {start}", periods=len(rows), freq="5min", tz=IST)
    return pd.DataFrame([dict(ts=t, open=o, high=h, low=l, close=c, volume=1) for t, (o, h, l, c) in zip(ts, rows)])


def test_change_uses_previous_close_only():
    s = pd.concat([bars("2026-10-01", [(100, 100, 100, 100)] * 2), bars("2026-10-05", [(1, 1, 1, 101), (1, 1, 1, 110)])])
    c = be.change_at_bar(s)
    assert len(c) == 2 and abs(c.iloc[0] - 1) < 1e-9 and abs(c.iloc[1] - 10) < 1e-9


def test_context_is_point_in_time():
    ts = pd.date_range("2026-10-05 09:15", periods=2, freq="5min", tz=IST)
    sec = be.rank_table({"A": pd.Series([-1.0, 5.0], ts), "B": pd.Series([2.0, 1.0], ts)})
    base = dict(day="2026-10-05", symbol="X", kind="PT BUY", side="BUY", score=85, risk_pct=1.0, r=1.0, ret_eod=1.0)
    df = pd.DataFrame([{**base, "script": "PT", "ts": ts[0]}, {**base, "script": "PXS1", "ts": ts[1]}])
    out = be.add_context(df, {"X": "A"}, sec, pd.Series([40.0, 60.0], ts), pd.Series([0.1, 0.2], ts))
    assert list(out["sector_rank"]) == [2, 1]
    assert list(out["sector_ok"]) == [False, True]      # 09:15 par sector laal tha: baad ki tezi nahi dikhni chahiye
    assert list(out["breadth_ok"]) == [False, True]
    assert list(out["n_agree"]) == [1, 2]
    assert list(out["score_live"]) == [85, 95]


def test_pullback_sell_and_buy_mirror():
    day = bars("2026-10-05", [(100, 101, 95, 96), (96, 98, 95.5, 97.5), (97.5, 97.8, 94, 94.5), (94, 95, 90, 91)])
    pb = be.pullback_trade(day, day.ts[0], -1, 105)
    assert pb["entry"] == 94.5 and pb["stop"] == 98 and pb["t1"] == 91 and pb["ts"] == day.ts[2]
    m = day.assign(open=200 - day.open, close=200 - day.close, high=200 - day.low, low=200 - day.high)
    pb = be.pullback_trade(m, m.ts[0], 1, 95)
    assert pb["entry"] == 105.5 and pb["stop"] == 102
    assert be.pullback_trade(day, day.ts[0], -1, 97) is None      # purana SL pehle toota


def test_r_costs_and_report():
    assert abs(be.r_multiple("T1", 100, 98, 102, 0) - (1 - .03)) < 1e-9
    assert be.r_multiple("AMBIGUOUS", 100, 98, 102, 5) < -1
    rng = np.random.default_rng(1)
    rows = []
    for d in pd.bdate_range("2026-10-01", "2026-12-29"):
        for k in range(8):
            ts = pd.Timestamp(f"{d.date()} 09:{20 + 5 * (k % 4)}", tz=IST)
            good = k < 4
            rows.append(dict(day=str(d.date()), symbol=f"S{k}", script=be.SCRIPTS[k % 4], kind="", side="BUY" if k % 3 else "SELL", ts=ts, score=85.0,
                             risk_pct=3.0 if k == 3 else 1.0, r=(0.5 if good else -0.4) + rng.normal(0, .3), ret_eod=.1, pb_r=.2 if k == 3 else np.nan))
    df = pd.DataFrame(rows)
    ix = pd.DatetimeIndex(sorted(df.ts.unique()))
    sec = be.rank_table({"A": pd.Series(1.0, ix), "B": pd.Series(-1.0, ix)})
    out = be.add_context(df, {f"S{k}": "A" if k < 4 else "B" for k in range(8)}, sec, pd.Series(60.0, ix), pd.Series(.2, ix))
    text = be.report(out, "T")
    assert "PAKKA" in text and "nahi" in text and "2026-10 2026-11 2026-12" in text


def test_combo_uses_the_later_signal():
    a, b = pd.Timestamp("2026-10-05 09:15", tz=IST), pd.Timestamp("2026-10-05 09:25", tz=IST)
    k = dict(day="2026-10-05", side="BUY")
    df = pd.DataFrame([
        dict(k, symbol="LATEPX", script="PT", ts=a, r=1.0), dict(k, symbol="LATEPX", script="PXS1", ts=b, r=-1.0),
        dict(k, symbol="LATEPT", script="PXS1", ts=a, r=1.0), dict(k, symbol="LATEPT", script="PT", ts=b, r=-0.5),
        dict(k, symbol="SAME", script="PXS1", ts=a, r=9.0), dict(k, symbol="SAME", script="PT", ts=a, r=0.3),
        dict(k, symbol="ONLYPT", script="PT", ts=a, r=5.0)])
    got = be.combo_frame(df).set_index("symbol")["r"].to_dict()
    assert got == {"LATEPX": -1.0, "LATEPT": -0.5, "SAME": 0.3}


def test_missing_sector_filled_from_members():
    ix = pd.date_range("2026-10-05 09:15", periods=1, freq="5min", tz=IST)
    ch = {"A": pd.Series([1.0], ix)}
    t = pd.DataFrame({"X": [1.0], "Y": [2.0], "Z": [3.0], "Q": [9.0]}, ix)
    assert be.fill_sectors(ch, t, {"X": "B", "Y": "B", "Z": "B", "Q": "C"}) == ["B"]
    assert ch["B"].iloc[0] == 2.0
