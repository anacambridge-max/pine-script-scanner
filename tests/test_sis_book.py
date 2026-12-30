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
