from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd

import worker.scanner_worker as sw
from worker.scanner_worker import ScannerWorker
from worker.top_paper import choose
from worker.upstox_feed import UpstoxV3Feed

IST = "Asia/Kolkata"
DAY = "2026-12-31"


def at(hm, day=DAY):
    return pd.Timestamp(f"{day} {hm}", tz=IST)


def bar(ts, price=100.0):
    return {"timestamp": ts, "open": price, "high": price + .1, "low": price - .1, "close": price, "volume": 10.0}


def make_feed(keys=("A", "B", "C")):
    feed = UpstoxV3Feed.__new__(UpstoxV3Feed)
    feed.access_token, feed.instrument_keys = "t", list(keys)
    feed._bars, feed._filled, feed._last_emitted_ts = defaultdict(dict), {}, {}
    return feed


def minutes(start, end, day=DAY):
    return {ts: bar(ts) for ts in pd.date_range(at(start, day), at(end, day), freq="min")}


def test_gap_is_the_minutes_most_instruments_miss():
    feed = make_feed()
    for key in feed.instrument_keys:
        feed._bars[key].update(minutes("10:51", "10:58"))
    feed._bars["A"].update(minutes("09:15", "10:50"))          # one stock alone does not make it complete
    gap = feed.session_gap(at("10:59"))
    assert (gap[0], gap[-1], len(gap)) == (at("09:15"), at("10:50"), 96)
    for key in "BC":
        feed._bars[key].update(minutes("09:15", "10:50"))
    del feed._bars["B"][at("10:00")]                            # a minute without trades in one stock is no gap
    assert feed.session_gap(at("10:59")) == []
    assert feed.session_gap(at("09:10")) == []


def test_fill_waits_for_the_feed_thread_and_does_not_emit_old_minutes(monkeypatch):
    feed = make_feed(["A"])
    now = pd.Timestamp.now(tz=IST)
    live = now.floor("min")
    feed._bars["A"][live] = bar(live, 200.0)
    feed._last_emitted_ts["A"] = live - pd.Timedelta(hours=2)
    fetched = {ts: bar(ts) for ts in pd.date_range(live - pd.Timedelta(minutes=90), live, freq="min")}
    monkeypatch.setattr(feed, "_fetch_minutes", lambda *a: fetched)
    assert feed.fill_gap(now) == 1
    assert len(feed._bars["A"]) == 1                             # nothing changes outside the websocket thread
    feed._merge_filled()
    assert len(feed._bars["A"]) == 91 and not feed._filled
    assert feed._bars["A"][live]["close"] == 200.0               # the live minute wins
    assert (now - feed._last_emitted_ts["A"]).total_seconds() < 200


def test_failed_download_is_retried_and_a_filled_gap_is_not_fetched_twice():
    worker = ScannerWorker.__new__(ScannerWorker)
    worker.running, worker.instrument_map = True, {k: k for k in "ABCDEFGHIJ"}
    worker._pine_backfill, worker._rebuild_today = Mock(), Mock()
    gap = [at("09:15"), at("09:16")]
    worker.feed = SimpleNamespace(session_gap=lambda: gap, fill_gap=Mock(side_effect=[3, 10]), _filled={})
    tried = set()
    assert worker._repair_gap(tried) is False and not tried
    worker._rebuild_today.assert_not_called()
    assert worker._repair_gap(tried) is True
    worker._rebuild_today.assert_called_once()
    assert worker._repair_gap(tried) is False and worker.feed.fill_gap.call_count == 2


def replay_worker(monkeypatch, confirm_at, drop=None):
    worker = ScannerWorker.__new__(ScannerWorker)
    worker.running, worker.captured_count = True, 0
    worker.instrument_map = worker.company_map = {"A": "AAA"}
    worker.market_context = SimpleNamespace(daily={"A": {"pdh": 1}})
    worker.sector_ranker = SimpleNamespace(get=lambda s, d: {"sector": "AUTO", "sector_bonus": 10, "sector_change": 1.0})
    seen = []

    def evaluate(frame, timeframe, context=None):
        ts = frame["timestamp"].iloc[-1]
        seen.append((ts, (context or {}).get("sector_bonus", 0)))
        hit = ts >= confirm_at
        return {"state": "CONFIRMED" if hit else "NONE", "direction": "BUY" if hit else None, "timestamp": ts, "timeframe": 5}

    worker.engine = SimpleNamespace(evaluate=evaluate)
    worker.supabase = SimpleNamespace(write_signal=Mock(return_value=True))
    worker.outcomes = SimpleNamespace(register_new=Mock())
    send = Mock()
    monkeypatch.setattr(sw, "send_confirmed", send)
    book = {**minutes("09:15", "15:29", "2026-12-30"), **minutes("09:15", "10:58")}
    if drop:
        del book[drop]
    return worker, {"A": pd.DataFrame(book.values()).sort_values("timestamp").reset_index(drop=True)}, seen, send


def test_replay_writes_the_first_signal_once_without_alert_or_bonus(monkeypatch):
    worker, histories, seen, send = replay_worker(monkeypatch, at("09:20"))
    assert worker._replay_pt(histories, at("10:59")) == 1
    call = worker.supabase.write_signal.call_args
    assert call.args[0]["timestamp"] == at("09:20") and call.args[0]["backfilled"] is True
    assert pd.Timestamp(call.kwargs["confirmed_at"]) == at("09:25")
    assert {b for _, b in seen} == {0} and seen[-1][0] == at("09:55")
    send.assert_not_called()


def test_replay_of_a_just_closed_candle_is_a_normal_live_signal(monkeypatch):
    worker, histories, seen, send = replay_worker(monkeypatch, at("09:25"))
    book = histories["A"]
    assert worker._replay_pt({"A": book[book["timestamp"] < at("09:31")]}, at("09:31")) == 1
    call = worker.supabase.write_signal.call_args
    assert "backfilled" not in call.args[0] and call.kwargs["confirmed_at"] is None and seen[-1][1] == 10
    send.assert_called_once()


def test_replay_stops_at_a_missing_minute_like_the_live_path(monkeypatch):
    worker, histories, seen, _ = replay_worker(monkeypatch, at("09:25"), drop=at("09:22"))
    assert worker._replay_pt(histories, at("10:59")) == 0
    assert max(ts for ts, _ in seen) == at("09:15")


def test_already_stored_signal_is_not_registered_again(monkeypatch):
    worker, histories, _, _ = replay_worker(monkeypatch, at("09:20"))
    worker.supabase.write_signal.return_value = False
    assert worker._replay_pt(histories, at("10:59")) == 0
    worker.outcomes.register_new.assert_not_called()


def test_top_choice_knows_a_backfilled_signal():
    row = {"symbol": "AAA", "signal_type": "SELL", "entry": 100, "stop_loss": 101, "target1": 98, "score": 90,
           "metadata": {"full_result": {"timestamp": f"{DAY}T09:20:00+05:30", "prime_score": 90, "backfilled": True}}}
    assert choose("SELL", [row], [])["late"] is True
