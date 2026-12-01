"""Sanity tests for the Python ports of the two Pine scripts.

These use synthetic bars built to hit (or miss) each rule. They check that the
state machines fire in the right order. They do NOT prove parity with
TradingView. That needs a signal export from TradingView on real data.
"""
from datetime import date

import pandas as pd

from engine.morning_prime_s1 import run_morning_buy
from engine.pine_common import DailyContext
from engine.pxs1_confluence import run_pxs1

TARGET = date(2026, 9, 22)  # Tuesday; previous session is Monday 2026-09-21
FILLER_DAYS = 4


def _daily() -> pd.DataFrame:
    days = pd.bdate_range(end=pd.Timestamp("2026-09-21"), periods=300)
    rows = []
    for d in days:
        rows.append({"date": d.date(), "open": 100.0, "high": 100.5, "low": 99.5,
                     "close": 100.0, "volume": 1_000_000.0})
    # Previous session: PDH 100.8, PDL 99.0
    rows[-1].update({"high": 100.8, "low": 99.0, "close": 100.0})
    return pd.DataFrame(rows)


def _grid(day) -> list[pd.Timestamp]:
    start = pd.Timestamp(day).tz_localize("Asia/Kolkata") + pd.Timedelta(hours=9, minutes=15)
    return [start + pd.Timedelta(minutes=5 * k) for k in range(75)]


def _filler_bars(day) -> list[dict]:
    return [{"ts": t, "open": 100.0, "high": 100.2, "low": 99.8, "close": 100.0,
             "volume": 1000.0} for t in _grid(day)]


def _scenario(negative_nifty: bool = False):
    filler = pd.bdate_range(end=pd.Timestamp("2026-09-21"), periods=FILLER_DAYS).date
    stock_rows, nifty_rows = [], []
    for day in filler:
        stock_rows += _filler_bars(day)
        for t in _grid(day):
            nifty_rows.append({"ts": t, "open": 20000.0, "high": 20000.0,
                               "low": 20000.0, "close": 20000.0, "volume": 1e6})

    # Target day: breakout over PDH 100.8 at the 09:15 candle
    target_rows = _filler_bars(TARGET)
    target_rows[0].update({"open": 99.5, "high": 101.2, "low": 99.4, "close": 101.1, "volume": 6000.0})
    # 09:20 setup candle: low above master low, high 101.3 sets the trigger
    target_rows[1].update({"open": 101.2, "high": 101.3, "low": 100.9, "close": 101.0})
    # 09:25 trigger close above 101.3
    target_rows[2].update({"open": 101.0, "high": 101.6, "low": 100.95, "close": 101.5})
    stock_rows += target_rows

    grid = _grid(TARGET)
    for k, t in enumerate(grid):
        if negative_nifty:
            # NIFTY drops 0.3% on the first candle and stays there
            open_ = 20000.0 if k == 0 else 19940.0
            close = 19940.0
        else:
            open_ = 20000.0 if k == 0 else 20000.0 + 2 * k
            close = 20000.0 + 2 * (k + 1)
        nifty_rows.append({"ts": t, "open": open_, "high": max(open_, close),
                           "low": min(open_, close), "close": close, "volume": 1e6})

    stock = pd.DataFrame(stock_rows)
    nifty = pd.DataFrame(nifty_rows)
    ctx = DailyContext(_daily())
    return stock, nifty, ctx


def _kinds(events):
    return [(e["kind"], e.get("side")) for e in events]


def test_daily_context_uses_previous_session():
    ctx = DailyContext(_daily())
    f = ctx.features(TARGET)
    assert f.pdh == 100.8
    assert f.pdl == 99.0
    assert f.pdc == 100.0
    assert f.h52 == 100.8  # 300 sessions of history, so the 252-session window is full


def test_pxs1_prime_then_top_pick_with_nifty_aligned():
    stock, nifty, ctx = _scenario(negative_nifty=False)
    events = run_pxs1(stock, ctx, nifty)
    primes = [e for e in events if e["kind"] == "PRIME" and e["side"] == "BUY"]
    assert primes, "PRIME BUY should fire on the 09:15 breakout candle"
    assert primes[0]["ts"].strftime("%H:%M") == "09:15"
    assert primes[0]["route"].startswith("OPENING")

    tops = [e for e in events if e["kind"] == "TOP_PICK"]
    assert len(tops) == 1, _kinds(events)
    top = tops[0]
    assert top["side"] == "BUY"
    assert top["ts"].strftime("%H:%M") == "09:25"
    assert top["entry"] == 101.5
    assert top["stop"] == 100.9
    assert top["t2"] == 101.5 + 2 * (101.5 - 100.9)


def test_pxs1_blocks_s1_when_nifty_against():
    stock, nifty, ctx = _scenario(negative_nifty=True)
    events = run_pxs1(stock, ctx, nifty)
    blocked = [e for e in events if e["kind"] == "S1_BLOCKED"]
    assert blocked, _kinds(events)
    assert "NIFTY against" in blocked[0]["reasons"]
    assert not [e for e in events if e["kind"] == "TOP_PICK"]


def test_morning_prime_plus_s1_gives_both():
    stock, nifty, ctx = _scenario(negative_nifty=False)
    events = run_morning_buy(stock, ctx, nifty)
    kinds = [e["kind"] for e in events]
    assert "PRIME" in kinds
    both = [e for e in events if e["kind"] == "BOTH"]
    assert len(both) == 1, kinds
    b = both[0]
    assert b["ts"].strftime("%H:%M") == "09:25"
    assert b["entry"] == 101.5
    assert b["stop"] == 100.9
    assert b["t2"] == 101.5 + 2 * (101.5 - 100.9)


def test_morning_blocks_both_when_nifty_against():
    stock, nifty, ctx = _scenario(negative_nifty=True)
    events = run_morning_buy(stock, ctx, nifty)
    assert not [e for e in events if e["kind"] == "BOTH"]
    blocked = [e for e in events if e["kind"] == "S1_BLOCKED"]
    assert blocked and "NIFTY against" in blocked[0]["reasons"]
