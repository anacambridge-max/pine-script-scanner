import datetime as dt
from types import SimpleNamespace

import numpy as np
import pandas as pd

import worker.tag_book as tb
from engine.tags import SLOTS, Board, calm_note, pakka, points, top3_sell
from worker.pine_runner import PineSignalRunner
from worker.sis_book import SisBook, paper_tag
from worker.tag_book import TagBook, calm_row

D = dt.date(2026, 12, 31)


def board(candles, n=40, nifty=0.1, vol_avg=100.0, rank=1, pdh=99.0, pdl=101.0):
    """Stock 0 has `candles` (o, h, l, c, v); the others stand still."""
    a = {k: np.full((n, SLOTS), np.nan) for k in "ohlcv"}
    m = len(candles)
    for k in "ohlc":
        a[k][:, :m] = 100.0
    a["v"][:, :m] = 10.0
    for i, row in enumerate(candles):
        for k, x in zip("ohlcv", row):
            a[k][0, i] = x
    ni = np.full(SLOTS, np.nan)
    ni[:m] = nifty
    return Board([f"S{i}" for i in range(n)], a["o"], a["h"], a["l"], a["c"], a["v"], np.full(n, 100.0), np.full(n, pdh), np.full(n, pdl),
                 np.cumsum(np.full((n, SLOTS), vol_avg), 1), np.array([rank] + [50.0] * (n - 1)), ni)


UP = [(101, 104, 100.8, 103.5, 900), (103.5, 105, 103, 104.8, 500), (104.8, 106, 104.5, 105.5, 300)]
DOWN = [(99, 99.2, 96, 96.5, 900), (96.5, 97, 95, 95.2, 500), (95.2, 95.5, 94, 94.5, 300)]


def test_pakka_buy_needs_both_and_enters_when_both_are_there():
    t = pakka(board(UP), 0, 1)
    assert (t["kind"], t["slot"], t["entry"]) == ("PAKKA BUY", 1, 104.8)          # 09:25, close above the first high
    assert abs(t["stop"] - 104.8 * 0.975) < 1e-9 and abs(t["t1"] - 104.8 * 1.025) < 1e-9   # day low is 3.9% away: capped at 2.5%
    assert pakka(board(UP[:1]), 0, 1) is None                                      # second yes not there yet
    assert pakka(board(UP, vol_avg=200), 0, 1) is None                             # 4.5x volume
    assert pakka(board(UP, nifty=1.5), 0, 1) is None or pakka(board(UP, nifty=1.5), 0, 1)["slot"] > 1
    assert pakka(board(UP, nifty=-0.1), 0, 1) is None                              # NIFTY must agree for a BUY
    far = [(108, 112, 107.5, 111, 900), (111, 113, 110.5, 112.5, 500)]
    assert pakka(board(far), 0, 1) is None                                         # price band close


def test_pakka_sell_uses_two_red_candles_below_yesterdays_low():
    t = pakka(board(DOWN), 0, -1)
    assert (t["kind"], t["slot"], t["entry"]) == ("PAKKA SELL", 1, 95.2) and t["t1"] < 95.2 < t["stop"]
    green = [DOWN[0], (96.5, 97.5, 95, 97, 500), DOWN[2]]
    assert pakka(board(green), 0, -1) is None
    assert pakka(board(DOWN, pdl=94.0), 0, -1) is None


def test_missing_nifty_waits_instead_of_deciding():
    b = board(UP)
    b.nifty[1] = np.nan
    b.__post_init__()
    assert pakka(b, 0, 1) is None


def test_top3_sell():
    out = top3_sell(board(DOWN))
    assert [(t["symbol"], t["slot"], t["kind"]) for t in out] == [("S0", 1, "TOP3 SELL")]
    assert out[0]["stop"] > out[0]["entry"] > out[0]["t1"]
    assert top3_sell(board(DOWN, rank=21)) == [] and top3_sell(board(DOWN[:1])) == []
    gap = board(DOWN)
    gap.c[5:, 1] = np.nan
    gap.__post_init__()
    assert top3_sell(gap) == []                                                    # too few stocks to call it a top 3


def test_points():
    b = board(UP)
    assert points(b, 0, 1, 1, True) == 8                                           # everything but the breadth
    assert points(b, 0, 1, 1, False) == 7
    assert points(b, 0, -1, 1, False) == 2                                         # only the two volume points
    assert points(b, 0, 1, 5, True) is None


def test_calm():
    closes = np.linspace(50, 100, 80)
    assert calm_note(closes, closes + 0.5, 101) is None                            # yesterday +0.6%
    closes[-1] = closes[-2]
    assert "20 din" in calm_note(closes, closes + 0.5, 101)
    assert calm_note(closes, closes + 0.5, 100) is not None and calm_note(closes, closes + 3, 100) is None
    assert calm_note(closes[:40], closes[:40], 200) is None
    row = lambda hm: {"script": "PXS1", "kind": "PRIME BUY", "entry": 101.0, "bar_time": f"{D}T{hm}:00+05:30", "symbol": "A", "trade_date": str(D)}
    daily = SimpleNamespace(close=closes, high=closes + 0.5)
    assert calm_row([row("09:20")], daily)["kind"] == "CALM BUY" and calm_row([row("09:20")], daily)["entry"] is None
    assert calm_row([row("10:30")], daily) is None and calm_row([], daily) is None


def test_paper_result_of_the_new_sets_pays_slippage():
    ts = pd.date_range(f"{D} 09:20", periods=3, freq="5min", tz="Asia/Kolkata")
    day = pd.DataFrame({"ts": ts, "open": 100.0, "high": 100.2, "low": [99.5, 99.5, 98.5], "close": 100.0})
    at = ts[0].isoformat()
    assert paper_tag("SIS PICK BUY", at, 100.0, 99.0, day) == "paper -1.06R stop"
    assert paper_tag("PAKKA BUY", at, 100.0, 99.0, day) == "paper -1.13R stop"
    assert paper_tag("PAKKA BUY", at, 100.0, 98.0, day) == "paper -0.04R open"
    assert paper_tag("CALM BUY", at, 100.0, 99.0, day) == "" and paper_tag("SWING BUY", at, 100.0, 99.0, day) == ""


def frames_for(candles, n=40):
    out = {}
    for i in range(n):
        rows = candles if i == 0 else [(100, 100, 100, 100, 10)] * len(candles)
        out[f"S{i}"] = pd.DataFrame([dict(ts=pd.Timestamp(f"{D} 09:15", tz="Asia/Kolkata") + pd.Timedelta(minutes=5 * k),
                                          open=r[0], high=r[1], low=r[2], close=r[3], volume=r[4]) for k, r in enumerate(rows)])
    return out


NIFTY = pd.DataFrame({"ts": [pd.Timestamp("2026-12-30 15:25", tz="Asia/Kolkata")] + [pd.Timestamp(f"{D} 09:{m}", tz="Asia/Kolkata") for m in (15, 20, 25)],
                      "close": [100.0, 100.1, 100.1, 100.1]})


def test_runner_writes_tags_once_and_keeps_the_first(monkeypatch):
    clock = {"now": pd.Timestamp(f"{D} 09:25:20", tz="Asia/Kolkata")}
    real = pd.Timestamp

    class Clock(real):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]

    monkeypatch.setattr(tb.pd, "Timestamp", Clock)
    runner = PineSignalRunner(SimpleNamespace(upsert_pine_signals=lambda rows: None), None, None, None, "x")
    daily = SimpleNamespace(dates=[D - dt.timedelta(days=1)], close=np.array([100.0]), high=np.array([99.0]), low=np.array([101.0]))
    frames = frames_for(UP[:2])
    runner.symbol_map = {s: s for s in frames}
    runner.daily = {s: daily for s in frames}
    runner._daily_day = D
    runner._nifty = NIFTY
    history = {D - dt.timedelta(days=j): [100.0] * SLOTS for j in range(1, 11)}
    runner.sis = SisBook(fetch=lambda k, t, d: history)
    runner.sis.load_history(list(frames), "", D)
    for s, f in frames.items():
        runner.sis.update_today(s, f, D)
    signals = [{"symbol": "S0", "signal_type": "BUY", "metadata": {"full_result": {"timestamp": f"{D}T09:15:00+05:30"}}}]
    got = {r["kind"]: r for r in runner._tag_rows(frames, signals, D)}
    assert set(got) == {"PAKKA BUY", "PT9 BUY"} and got["PT9 BUY"]["entry"] is None and got["PT9 BUY"]["note"].endswith("/9")
    assert real(got["PAKKA BUY"]["bar_time"]).strftime("%H:%M") == "09:20" and got["PAKKA BUY"]["entry"] == 104.8
    clock["now"] = real(f"{D} 09:30:20", tz="Asia/Kolkata")
    again = {r["kind"]: r for r in runner._tag_rows(frames_for(UP), signals, D)}
    assert again["PAKKA BUY"] == got["PAKKA BUY"]
    assert runner._queue_rows(list(again.values()), "tags", "t") == 2 and runner._queue_rows(list(again.values()), "tags", "t") == 0


def test_running_nifty_candle_is_not_used(monkeypatch):
    real = pd.Timestamp

    class Clock(real):
        @classmethod
        def now(cls, tz=None):
            return real(f"{D} 09:23:00", tz="Asia/Kolkata")

    monkeypatch.setattr(tb.pd, "Timestamp", Clock)
    line = TagBook._nifty(NIFTY, D)
    assert np.isfinite(line[0]) and np.isnan(line[1])
