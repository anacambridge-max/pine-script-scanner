import pandas as pd

from worker.pine_outcomes import compute_outcome, side_of

IST = "Asia/Kolkata"


def _frame(closes, start="2026-09-22 09:20", highs=None, lows=None):
    ts = [pd.Timestamp(start).tz_localize(IST) + pd.Timedelta(minutes=5 * i) for i in range(len(closes))]
    return pd.DataFrame({"ts": ts, "open": closes, "high": highs or [c + 0.2 for c in closes],
                         "low": lows or [c - 0.2 for c in closes], "close": closes})


SIGNAL = pd.Timestamp("2026-09-22 09:25").tz_localize(IST)


def test_side_of_kinds():
    assert side_of("PRIME BUY") == 1 and side_of("TOP PICK SELL") == -1 and side_of("EVENING_W") is None


def test_buy_target_before_stop_and_returns_are_in_favour():
    f = _frame([100, 100.0, 100.4, 100.8, 101.2, 101.6, 102.0])
    out = compute_outcome("S1 BUY", SIGNAL, 100.0, 99.5, 100.9, 101.5, f)
    assert out["first_hit"] == "T1" and out["hit_t2"] is True
    assert out["ret_15"] == 1.2 and out["ret_eod"] == 2.0
    assert out["mae_pct"] == 0.0 and out["mfe_pct"] > 2


def test_sell_profits_when_price_falls():
    f = _frame([100, 100.0, 99.6, 99.2, 98.8])
    out = compute_outcome("PRIME SELL", SIGNAL, 100.0, 100.5, 99.0, None, f)
    assert out["first_hit"] == "T1" and out["ret_eod"] == 1.2


def test_candle_touching_both_is_ambiguous_and_signal_candle_is_ignored():
    f = _frame([100, 100.0, 100.0], highs=[103, 100.3, 101.5], lows=[97, 99.9, 99.0])
    out = compute_outcome("PRIME BUY", SIGNAL, 100.0, 99.2, 101.0, 102.0, f)
    assert out["first_hit"] == "AMBIGUOUS"   # the 09:25 candle (high 100.3 / low 99.9) does not count; 09:30 touches both


def test_no_entry_uses_signal_close_and_status_turns_final_at_1510():
    ts = pd.Timestamp("2026-09-22 15:05").tz_localize(IST)
    f = _frame([100, 100.5, 101.0], start="2026-09-22 15:05")
    out = compute_outcome("RT MOVE BUY", ts, None, None, None, None, f)
    assert out["ref_price"] == 100 and out["first_hit"] is None and out["outcome_status"] == "FINAL"


def test_peak_price_time_and_minutes_to_peak():
    f = _frame([100, 100.0, 100.4, 101.0, 100.6, 100.2], highs=[100.2, 100.2, 100.6, 101.5, 100.8, 100.4])
    out = compute_outcome("S1 BUY", SIGNAL, 100.0, 99.0, 102.0, None, f)
    assert out["peak_price"] == 101.5 and out["peak_time"] == "09:35"
    assert out["minutes_to_peak"] == 10          # candle 09:35-09:40 ends 10 min after the 09:25 candle closed (09:30)


def test_no_peak_when_price_never_moves_in_favour():
    f = _frame([100, 99.5, 99.0], highs=[100.2, 99.8, 99.3])
    out = compute_outcome("S1 BUY", SIGNAL, 100.0, 98.0, 102.0, None, f)
    assert out["peak_price"] is None and out["mfe_pct"] == 0.0
