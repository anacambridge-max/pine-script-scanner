import datetime as dt

import pandas as pd

from engine.sis_swing import live_events
from worker.pine_runner import build_rows
from worker.sis_book import SisBook
from tests.test_sis_swing import BUY_DAY, build, day_frame

TODAY = dt.date(2026, 12, 29)


def today_frame(candles):
    return pd.DataFrame(day_frame("2026-12-29", candles))


def test_live_events_buy_day():
    ev = live_events(today_frame(BUY_DAY), 101.0, 99.0, 101.0, 99.0)
    kinds = {(e["kind"], e["side"]) for e in ev}
    assert kinds == {("SIS", "BUY"), ("SWING", "BUY")}
    sw = next(e for e in ev if e["kind"] == "SWING")
    r = sw["entry"] - sw["stop"]
    assert abs(sw["t1"] - (sw["entry"] + r)) < 1e-9 and abs(sw["t2"] - (sw["entry"] + 2 * r)) < 1e-9
    assert sw["sis"] is True and sw["ts"].strftime("%H:%M") == "09:25"


def test_live_events_partial_day_has_no_swing_yet():
    two = {0: BUY_DAY[0], 1: BUY_DAY[1]}
    f = today_frame(two).iloc[:2]  # sirf 9:15 aur 9:20 aayi hain
    ev = live_events(f, 101.0, 99.0, 101.0, 99.0)
    assert [e["kind"] for e in ev] == ["SIS"]


def _book(n=100, with_today=True):
    book = SisBook(fetch=lambda k, t, d: {})
    book.day = TODAY
    book.loaded_day = TODAY
    for i in range(n):
        key = f"K{i}"
        book.v915[key] = {TODAY - dt.timedelta(days=j): 1000.0 for j in range(1, 11)}
    return book


def stock_with_vol(vol915):
    rows = day_frame("2026-12-29", BUY_DAY)
    rows[0]["volume"] = vol915
    return pd.DataFrame(rows)


def test_rank_and_pick_rows():
    book = _book()
    for i in range(100):  # K0 sabse zyada volume, baaki barabar
        book.update_today(f"K{i}", stock_with_vol(9000 if i == 0 else 1000 + i), TODAY)
    assert book.rank("K0") == 1 and book.rank("K1") == 100
    ev = book.events_for("K0", stock_with_vol(9000), TODAY, (101.0, 99.0, 101.0, 99.0))
    assert {e["kind"] for e in ev} == {"SIS", "SWING", "SIS_PICK"}
    rows = build_rows("SIS", "K0", ev, TODAY)
    assert {r["kind"] for r in rows} == {"SIS BUY", "SWING BUY", "SIS PICK BUY"}
    pick = next(r for r in rows if r["kind"] == "SIS PICK BUY")
    assert pick["stop_loss"] < pick["entry"] < pick["target1"] < pick["target2"] and "rank 1" in pick["note"]
    # rank 21 se neeche wale ko PICK nahi milta
    ev99 = book.events_for("K1", stock_with_vol(1001), TODAY, (101.0, 99.0, 101.0, 99.0))
    assert {e["kind"] for e in ev99} == {"SIS", "SWING"}


def test_no_rows_until_rank_is_trustworthy():
    book = _book()
    for i in range(50):  # sirf aadhe stocks ka ratio mila
        book.update_today(f"K{i}", stock_with_vol(1000 + i), TODAY)
    assert book.rank("K0") is None
    assert book.events_for("K0", stock_with_vol(1000), TODAY, (101.0, 99.0, 101.0, 99.0)) == []


def test_paper_tag_matches_backtest_exit():
    from worker.sis_book import paper_tag
    ts = pd.date_range("2026-12-31 09:25", periods=4, freq="5min", tz="Asia/Kolkata")
    d = pd.DataFrame(dict(ts=ts, open=[100, 100, 102, 105], high=[100, 102.5, 106, 105], low=[100, 99.5, 101, 103.5], close=[100, 102, 105, 104]))
    assert paper_tag("SIS PICK BUY", ts[0].isoformat(), 100, 98, d) == "paper +1.97R trail"
    m = d.assign(open=200 - d.open, close=200 - d.close, high=200 - d.low, low=200 - d.high)
    assert paper_tag("SIS PICK SELL", ts[0].isoformat(), 100, 102, m) == "paper +1.97R trail"
    assert paper_tag("SIS PICK BUY", ts[0].isoformat(), 100, 98, d.iloc[:2]) == "paper +0.97R open"
    assert paper_tag("SIS PICK BUY", ts[0].isoformat(), 100, 99.6, d).endswith("stop")
    assert paper_tag("SWING BUY", ts[0].isoformat(), 100, 98, d) == ""
    assert paper_tag("SIS PICK BUY", ts[0].isoformat(), 100, 98, d.iloc[:1]) == ""


def test_live_hara_equals_backtest_hara():
    """Live wala HARA sirf entry candle tak ka data dekhta hai aur backtest ke column se har din milna chahiye."""
    import numpy as np
    from engine.sis_swing import hara_at_entry, run_symbol
    rng = np.random.default_rng(3)
    rows, p = [], 100.0
    for d in pd.bdate_range("2026-06-01", "2026-12-29"):
        k, big = rng.choice([-1, 1]), rng.uniform(.003, .012)
        for i in range(72):
            o = p
            p *= 1 + (k * big if i in (0, 2) else rng.normal(0, .0006))
            rows.append(dict(ts=pd.Timestamp(f"{d.date()} 09:15", tz="Asia/Kolkata") + pd.Timedelta(minutes=5 * i), open=o, close=p,
                             high=max(o, p) * 1.0002, low=min(o, p) * .9998, volume=float(rng.integers(500, 1500) * (rng.choice([1, 4]) if i < 3 else 1))))
    df = pd.DataFrame(rows)
    days = sorted(df.ts.dt.date.unique())
    seen = []
    for r in run_symbol(df):
        if r["kind"] != "swing":
            continue
        prev = df[df.ts.dt.date == days[days.index(r["day"]) - 1]]
        ts = pd.Timestamp(f"{r['day']} {r['entry_time']}", tz="Asia/Kolkata") - pd.Timedelta(minutes=5)
        stock = df[(df.ts <= ts) & (df.ts >= ts - pd.Timedelta(days=12))]
        assert hara_at_entry(stock, ts, r["side"], prev.high.max(), prev.low.min()) == r["hara"], r
        seen.append(r["hara"])
    assert len(seen) > 15 and any(seen) and not all(seen)


def test_standalone_hara_rows_do_not_change_later():
    import numpy as np
    from engine.sis_swing import hara_events
    ts0 = pd.date_range("2026-12-28 09:15", periods=72, freq="5min", tz="Asia/Kolkata")
    prev = pd.DataFrame(dict(ts=ts0, open=100.0, high=100.5, low=99.5, close=100.0, volume=1000.0))
    ts1 = pd.date_range("2026-12-29 09:15", periods=8, freq="5min", tz="Asia/Kolkata")
    c = [101, 101.2, 102.5, 102.4, 102.6, 102.7, 102.8, 103]
    o = [100.2, 101, 101.2, 102.5, 102.4, 102.6, 102.7, 102.8]
    day = pd.DataFrame(dict(ts=ts1, open=o, close=c, high=np.maximum(o, c) + .05, low=np.minimum(o, c) - .05, volume=[5000, 900, 4000] + [900] * 5))
    day.loc[1, "close"] = 100.9                       # 09:20 laal: HARA nahi
    full = pd.concat([prev, day], ignore_index=True)
    got = [hara_events(full.iloc[: 72 + n], TODAY, 100.5, 99.5) for n in range(1, 9)]
    assert got[0] == [] and got[1] == []
    assert all([(e["side"], e["ts"].strftime("%H:%M"), e["entry"]) for e in x] == [("BUY", "09:25", 102.5)] for x in got[2:])
    mirror = full.assign(open=200 - full.open, close=200 - full.close, high=200 - full.low, low=200 - full.high)
    assert [e["side"] for e in hara_events(mirror, TODAY, 100.5, 99.5)] == ["SELL"]
    assert build_rows("SIS", "X", got[-1], TODAY)[0]["kind"] == "HARA BUY"


def test_opening_candle_after_a_late_start():
    from worker.opening_study import opening_candle_evidence
    prev = pd.date_range("2026-12-29 09:15", "2026-12-29 15:29", freq="1min", tz="Asia/Kolkata")
    now = pd.date_range("2026-12-30 09:15", "2026-12-30 15:29", freq="1min", tz="Asia/Kolkata")
    bars = {t: dict(open=100, high=101, low=99, close=100.5, volume=100) for t in [*prev, *now]}
    at = pd.Timestamp("2026-12-30 16:20", tz="Asia/Kolkata").to_pydatetime()
    assert opening_candle_evidence(bars, None, at, 100.0)["status"] == "READY"
    only_first = {t: b for t, b in bars.items() if t <= now[0]}
    assert opening_candle_evidence(only_first, None, at.replace(hour=9, minute=16), 100.0)["status"] == "PENDING"


def test_hara_that_breaks_down_is_marked():
    import numpy as np
    from engine.sis_swing import hara_events
    ts0 = pd.date_range("2026-12-28 09:15", periods=72, freq="5min", tz="Asia/Kolkata")
    prev = pd.DataFrame(dict(ts=ts0, open=100.0, high=100.5, low=99.5, close=100.0, volume=1000.0))
    c = [101, 102, 102.3, 100.8, 100.7, 103]
    o = [100.6, 101, 102, 102.3, 100.8, 100.7]
    ts1 = pd.date_range("2026-12-29 09:15", periods=6, freq="5min", tz="Asia/Kolkata")
    day = pd.DataFrame(dict(ts=ts1, open=o, close=c, high=np.maximum(o, c) + .02, low=np.minimum(o, c) - .02, volume=[5000, 5000, 900, 900, 900, 900]))
    full = pd.concat([prev, day], ignore_index=True)
    note = lambda n: hara_events(full.iloc[: 72 + n], TODAY, 100.5, 99.5)[0]["note"]
    assert note(3) == "HARA" and note(4) == "HARA"            # one close beyond VWAP is not enough
    assert note(5) == "HARA · toota 09:40" and note(6) == "HARA · toota 09:40"
