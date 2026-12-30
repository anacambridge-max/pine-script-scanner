"""Tests for worker/pine_runner.py: row mapping and the gates that decide when to run.

Full signal logic is covered in tests/test_pine_ports.py. These tests check the
plumbing: what gets stored, and when the runner stays silent.
"""
from datetime import date

import pandas as pd

from worker.pine_runner import PineSignalRunner, build_rows

TODAY = date(2026, 9, 22)


def _ts(hhmm: str) -> pd.Timestamp:
    return pd.Timestamp(f"2026-09-22 {hhmm}").tz_localize("Asia/Kolkata")


class _FakeStore:
    def __init__(self):
        self.calls = []

    def upsert_pine_signals(self, rows):
        self.calls.append(rows)


def test_build_rows_maps_kinds_and_keeps_only_today():
    events = [
        {"kind": "PRIME", "side": "BUY", "ts": _ts("09:25"), "entry": 101.5, "stop": 100.9, "t1": 102.1, "t2": 102.7},
        {"kind": "S1_BLOCKED", "side": "BUY", "ts": _ts("09:30"), "reasons": "gap"},
        {"kind": "TOP_PICK", "side": "SELL", "ts": _ts("09:35"), "entry": 99.0, "stop": 99.5},
        {"kind": "PRIME", "side": "BUY", "ts": pd.Timestamp("2026-09-21 09:25").tz_localize("Asia/Kolkata"), "entry": 1.0},
    ]
    rows = build_rows("PXS1", "TEST", events, TODAY)
    kinds = [r["kind"] for r in rows]
    assert kinds == ["PRIME BUY", "TOP PICK SELL"]
    assert rows[0]["entry"] == 101.5 and rows[0]["target2"] == 102.7
    assert rows[1]["price"] == 99.0
    assert all(r["trade_date"] == "2026-09-22" and r["script"] == "PXS1" for r in rows)


def test_build_rows_morning_buy_labels():
    events = [
        {"kind": "S1_BUY", "ts": _ts("09:40"), "entry": 50.0, "stop": 49.5},
        {"kind": "BOTH", "side": "BUY", "ts": _ts("09:50"), "entry": 50.5, "stop": 49.8, "t1": 51.2, "t2": 51.9},
    ]
    rows = build_rows("MORNING", "TEST", events, TODAY)
    assert [r["kind"] for r in rows] == ["S1 BUY", "BOTH BUY"]
    assert rows[1]["target1"] == 51.2


def test_runner_is_silent_outside_session_or_without_daily_context():
    store = _FakeStore()
    runner = PineSignalRunner(store, feed_getter=lambda: None, aggregate=lambda df, m: df,
                              timeframe_closed=lambda ts, m: True, access_token="x")
    runner._daily_day = pd.Timestamp.now(tz="Asia/Kolkata").date()  # skip the daily fetch thread
    late = _ts("15:45")
    runner.on_minute("TEST", "NSE_FO|TEST", pd.DataFrame(), late)
    early = _ts("09:10")
    runner.on_minute("TEST", "NSE_FO|TEST", pd.DataFrame(), early)
    assert store.calls == []  # outside 09:15-15:30 nothing is written
    runner.on_minute("TEST", "NSE_FO|TEST", pd.DataFrame(), _ts("10:00"))
    assert store.calls == []  # no daily context for this instrument yet


def test_feed_watchdog_only_fires_when_silent_in_market_hours(monkeypatch):
    import time as _time
    from worker.scanner_worker import ScannerWorker

    class _Feed:
        last_message_at = 0.0
        connected_at = 0.0

    worker = ScannerWorker.__new__(ScannerWorker)
    worker.feed = _Feed()

    def at(hhmm: str):
        ts = pd.Timestamp(f"2026-12-04 {hhmm}").tz_localize("Asia/Kolkata")  # a Friday
        monkeypatch.setattr(pd.Timestamp, "now", classmethod(lambda cls, tz=None: ts))
        monkeypatch.setattr(_time, "time", lambda: ts.timestamp())
        return ts.timestamp()

    at("09:00")
    assert worker._feed_is_silent() is False          # before the open
    now = at("10:00")
    worker.feed.last_message_at = now - 10
    assert worker._feed_is_silent() is False          # fresh data
    worker.feed.last_message_at = now - 120
    worker.feed.connected_at = now - 300
    assert worker._feed_is_silent() is True           # silent for 2 minutes
    at("16:00")
    assert worker._feed_is_silent() is False          # after the close


def test_live_price_rows_send_only_changes_for_today():
    import pandas as pd
    from unittest.mock import Mock
    from worker.scanner_worker import ScannerWorker

    now = pd.Timestamp.now(tz="Asia/Kolkata")
    worker = ScannerWorker.__new__(ScannerWorker)
    worker.instrument_map = {"K1": "INFY", "K2": "TCS"}
    worker.feed = Mock()
    worker.feed.latest_price = {
        "K1": (1200.5, now),
        "K2": (3000.0, now - pd.Timedelta(days=1)),  # yesterday's tick is ignored
    }
    sent: dict = {}
    rows = worker.live_price_rows(sent)
    assert [r["symbol"] for r in rows] == ["INFY"] and rows[0]["ltp"] == 1200.5
    assert worker.live_price_rows(sent) == []  # unchanged -> nothing to send
    worker.feed.latest_price["K1"] = (1201.0, now + pd.Timedelta(seconds=1))
    assert worker.live_price_rows(sent)[0]["ltp"] == 1201.0


def test_build_rows_maps_brahmos_event():
    import pandas as pd
    from datetime import date
    from worker.pine_runner import build_rows

    event = {"ts": pd.Timestamp("2026-12-07 09:35", tz="Asia/Kolkata"), "kind": "BRAHMOS", "side": "BUY",
             "entry": 130.6, "stop": 129.85, "t1": 132.1, "t2": None, "note": "Local base | ★★ | level 130.40"}
    rows = build_rows("BRAHMOS", "INFY", [event], date(2026, 12, 7))
    assert len(rows) == 1
    r = rows[0]
    assert r["script"] == "BRAHMOS" and r["kind"] == "BRAHMOS BUY"
    assert (r["entry"], r["stop_loss"], r["target1"], r["target2"]) == (130.6, 129.85, 132.1, None)
    assert "Local base" in r["note"]


def test_backfill_replays_today_and_skips_rows_already_written(monkeypatch):
    import time
    import worker.pine_runner as pr
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    today = now.date()
    ts = pd.Timestamp(f"{today} 09:25").tz_localize("Asia/Kolkata")
    frame = pd.DataFrame({
        "timestamp": [ts - pd.Timedelta(minutes=5), ts], "open": [100.0, 101.0], "high": [101.0, 103.0],
        "low": [99.5, 100.5], "close": [100.8, 102.5], "volume": [1000.0, 5000.0], "source_count": [5, 5],
    })
    ev = lambda *a, **k: [{"kind": "TOP_PICK", "side": "BUY", "ts": ts, "entry": 102.5, "stop": 100.5, "t1": 104.5,
                           "t2": 106.5, "stars": 3, "w": True}]
    monkeypatch.setattr(pr, "run_pxs1", ev)
    monkeypatch.setattr(pr, "run_morning_buy", lambda *a, **k: [])
    monkeypatch.setattr(pr, "run_rt", lambda *a, **k: [])
    monkeypatch.setattr(pr, "run_brahmos", lambda *a, **k: [])
    store = _FakeStore()
    runner = PineSignalRunner(store, feed_getter=lambda: None, aggregate=lambda df, m: df,
                              timeframe_closed=lambda t, m: True, access_token="x")
    runner.symbol_map = {"K1": "INFY"}
    runner.daily = {"K1": object()}
    runner._daily_day = today            # pretend the daily context is ready
    runner._fetch_nifty = lambda d: None  # no network in tests
    assert runner.backfill_today({"K1": frame}, wait_seconds=1) == 1
    assert runner.backfill_today({"K1": frame}, wait_seconds=1) == 0   # already written, not duplicated
    time.sleep(0.3)
    rows = [r for c in store.calls for r in c]
    assert len(rows) == 1 and rows[0]["kind"] == "TOP PICK BUY" and rows[0]["note"].startswith("3* W")


def test_tv_tail_is_dropped_from_every_day():
    from worker.tv_data import drop_tv_tail
    times = ["2026-09-21 15:05", "2026-09-21 15:10", "2026-09-21 15:15", "2026-09-21 15:25", "2026-09-22 09:15", "2026-09-22 15:10"]
    frame = pd.DataFrame({"timestamp": [pd.Timestamp(t).tz_localize("Asia/Kolkata") for t in times], "v": range(6)})
    out = drop_tv_tail(frame)
    assert list(out["v"]) == [0, 1, 4, 5]          # 15:15 and 15:25 gone, 15:10 kept, other days untouched


def test_emit_feeds_the_engines_the_tradingview_series(monkeypatch):
    import worker.pine_runner as pr
    seen = {}
    def grab(stock, daily, nifty):
        seen["last"] = stock["ts"].iloc[-1]
        return []
    monkeypatch.setattr(pr, "run_pxs1", grab)
    monkeypatch.setattr(pr, "run_morning_buy", lambda *a, **k: [])
    monkeypatch.setattr(pr, "run_rt", lambda *a, **k: [])
    monkeypatch.setattr(pr, "run_brahmos", lambda *a, **k: [])
    runner = PineSignalRunner(_FakeStore(), feed_getter=lambda: None, aggregate=lambda df, m: df,
                              timeframe_closed=lambda t, m: True, access_token="x")
    stock = pd.DataFrame({"ts": [pd.Timestamp(f"2026-09-21 {t}").tz_localize("Asia/Kolkata") for t in ("15:05", "15:10", "15:15", "15:25")],
                          "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0})
    runner._emit("X", "K", stock, object(), None, date(2026, 9, 22), "t")
    assert seen["last"].strftime("%H:%M") == "15:10"


def test_write_outcomes_stores_what_happened_after_each_signal(monkeypatch):
    import worker.pine_runner as pr
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    t0 = pd.Timestamp(f"{today} 09:25").tz_localize("Asia/Kolkata")
    times = [t0 + pd.Timedelta(minutes=5 * i) for i in range(-1, 6)]
    frame = pd.DataFrame({
        "timestamp": times, "open": [100, 102.5, 103, 104, 105, 104, 103], "high": [101, 103, 104, 105.5, 106, 105, 104],
        "low": [99.5, 102, 102.8, 103.5, 104.5, 103.5, 102.5], "close": [100.8, 102.5, 103.5, 105, 105.5, 104.5, 103.2],
        "volume": [1000.0] * 7, "source_count": [5] * 7,
    })
    ev = lambda *a, **k: [{"kind": "TOP_PICK", "side": "BUY", "ts": t0, "entry": 102.5, "stop": 100.5, "t1": 104.5,
                           "t2": 106.5, "stars": 3, "w": True}]
    monkeypatch.setattr(pr, "run_pxs1", ev)
    monkeypatch.setattr(pr, "run_morning_buy", lambda *a, **k: [])
    monkeypatch.setattr(pr, "run_rt", lambda *a, **k: [])
    monkeypatch.setattr(pr, "run_brahmos", lambda *a, **k: [])

    class Store(_FakeStore):
        def update_pine_outcomes(self, rows):
            self.calls.append(rows)

    store = Store()
    runner = PineSignalRunner(store, feed_getter=lambda: None, aggregate=lambda df, m: df,
                              timeframe_closed=lambda t, m: True, access_token="x")
    runner.symbol_map = {"K1": "INFY"}
    runner.daily = {"K1": object()}
    runner._daily_day = today
    assert runner.write_outcomes({"K1": frame}) == 1
    row = store.calls[-1][0]
    assert row["kind"] == "TOP PICK BUY" and row["first_hit"] == "T1" and row["hit_t2"] is False
    assert row["ret_eod"] == round((103.2 - 102.5) / 102.5 * 100, 3)
    assert row["mfe_pct"] > 3 and row["outcome_status"] == "OPEN"


def test_outcomes_ready_only_when_sis_ranks_are_loaded():
    runner = PineSignalRunner(_FakeStore(), feed_getter=lambda: None, aggregate=lambda df, m: df,
                              timeframe_closed=lambda t, m: True, access_token="x")
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    assert not runner.outcomes_ready(today)
    runner._daily_day = today
    assert not runner.outcomes_ready(today)                 # volume history still loading
    runner.sis.day = runner.sis.loaded_day = today
    runner.sis.v915 = {"K1": {today - pd.Timedelta(days=i): 1000.0 for i in range(1, 11)}}
    assert not runner.outcomes_ready(today)                 # no 9:15 ratio yet
    runner.sis.vr = {"K1": 2.0}
    assert runner.outcomes_ready(today)


def test_final_outcome_loop_repeats_until_sis_is_included(monkeypatch):
    import types
    import worker.scanner_worker as sw

    class Stop(BaseException):
        pass

    calls = []
    pine = types.SimpleNamespace(outcomes_ready=lambda d: len(calls) >= 2, write_outcomes=lambda h: calls.append(1) or 5)
    worker = types.SimpleNamespace(pine=pine, feed=types.SimpleNamespace(get_histories=lambda: {}))
    monkeypatch.setattr(sw.pd.Timestamp, "now", staticmethod(lambda tz=None: pd.Timestamp("2026-12-30 16:20", tz="Asia/Kolkata")), raising=False)
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) > 8:
            raise Stop
    monkeypatch.setattr(sw.time, "sleep", fake_sleep)
    try:
        sw.ScannerWorker._pine_outcome_loop(worker)
    except Stop:
        pass
    assert len(calls) == 3          # two early writes, one with SIS, then finished for the day
