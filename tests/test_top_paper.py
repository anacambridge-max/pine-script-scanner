import datetime as dt

import pandas as pd

from worker.top_paper import choose, result, top_rows

D = dt.date(2026, 12, 31)


def sig(symbol, side, score, at="09:15", stop=98.0, t1=102.0):
    return {"symbol": symbol, "signal_type": side, "score": 1, "entry": 100.0, "stop_loss": stop, "target1": t1,
            "metadata": {"full_result": {"timestamp": f"{D}T{at}:00+05:30", "prime_score": score}}}


def pine(symbol, script, kind, at="09:15"):
    return {"symbol": symbol, "script": script, "kind": kind, "bar_time": f"{D}T{at}:00+05:30"}


def frame(rows):
    ts = pd.date_range(f"{D} 09:15", periods=len(rows), freq="5min", tz="Asia/Kolkata")
    return pd.DataFrame([dict(ts=t, open=o, high=h, low=l, close=c) for t, (o, h, l, c) in zip(ts, rows)])


def test_choice_uses_only_what_was_known():
    signals = [sig("PLAIN", "BUY", 99), sig("A", "BUY", 95), sig("DMART", "BUY", 88.96), sig("ABC", "BUY", 88.4), sig("LATE", "BUY", 97, at="09:35"),
               sig("CUPID", "SELL", 88.2), sig("KAYNES", "SELL", 85), sig("LATES", "SELL", 99, at="09:25")]
    rows = [pine("A", "PXS1", "PRIME BUY"), pine("DMART", "PXS1", "TOP PICK BUY"), pine("DMART", "MORNING", "BOTH BUY", "09:30"),
            pine("ABC", "PXS1", "S1 BUY"), pine("ABC", "MORNING", "S1 BUY"), pine("PLAIN", "PXS1", "PRIME BUY", "09:35"),
            pine("LATE", "PXS1", "PRIME BUY"), pine("LATE", "MORNING", "PRIME BUY"), pine("PLAIN", "BRAHMOS", "BRAHMOS BUY")]
    assert choose("BUY", signals, rows)["symbol"] == "DMART"       # A+ first, then score
    assert choose("BUY", signals, rows)["enter"] == 570            # Morning came last, on the 09:30 candle
    assert choose("SELL", signals, rows)["enter"] == 555
    assert choose("SELL", signals, rows)["symbol"] == "CUPID"      # 09:25 candle is after the decision
    assert choose("BUY", signals, [])["symbol"] == "PLAIN"         # no combo: best early score
    assert choose("BUY", [], rows) is None


FLAT = (100, 100.5, 99.5, 100)


def test_entry_is_the_close_of_the_completing_candle():
    pick = {"stop": 98.0, "t1": 102.0, "at": 555, "enter": 570}
    up = frame([FLAT, FLAT, FLAT, (100, 101, 100, 101), (101, 102.5, 100.8, 102)])
    r = result("BUY", pick, up)
    assert r["entry"] == 101 and r["ts"].strftime("%H:%M") == "09:30"
    assert r["note"] == "T1 half · paper +0.31R open"                        # 3 points of risk, day ends 1 point up
    run = frame([FLAT, FLAT, FLAT, FLAT, (100, 102.5, 99.5, 102), (102, 110, 101, 109), (109, 109, 107, 108)])
    assert result("BUY", pick, run)["note"] == "T1 half · paper +2.47R open"   # half at 102 (1R), half at 108 (4R)
    back = frame([FLAT, FLAT, FLAT, FLAT, (100, 102.5, 99.5, 102), (102, 103, 99, 99), (99, 110, 99, 110)])
    assert result("BUY", pick, back)["note"] == "T1 half · paper +0.47R cost"  # second half out at cost, the later rally does not count
    both = frame([FLAT, FLAT, FLAT, FLAT, (100, 103, 97, 100)])
    assert result("BUY", pick, both)["note"] == "paper -1.03R stop"
    assert result("BUY", pick, frame([FLAT] * 3)) is None
    assert result("BUY", pick, frame([FLAT] * 6))["note"].endswith("R open")
    assert result("BUY", pick, frame([FLAT, FLAT, (100, 102.2, 99, 100), FLAT, FLAT]))["note"] == "paper +0.00R skip"
    # the signal candle itself may lie beyond the stop: that is before the signal existed
    assert result("BUY", pick, frame([(97, 100, 96, 100), FLAT, FLAT, FLAT, FLAT]))["note"].endswith("open")


def test_sell_mirror_and_rows():
    pick = {"stop": 102.0, "t1": 98.0, "at": 555, "enter": 560}
    assert result("SELL", pick, frame([FLAT, FLAT, (100, 100, 97, 98), (98, 98.5, 98, 98)]))["note"] == "T1 half · paper +0.97R open"
    assert result("SELL", pick, frame([FLAT, FLAT])) is None
    signals = [sig("CUPID", "SELL", 88.2, stop=102.0, t1=98.0)]
    frames = {"CUPID": frame([FLAT] * 5)}
    early = pd.Timestamp(f"{D} 09:27", tz="Asia/Kolkata")
    assert top_rows(D, early, signals, [], frames) == []
    rows = top_rows(D, pd.Timestamp(f"{D} 09:45", tz="Asia/Kolkata"), signals, [], frames)
    assert [(r["kind"], r["symbol"], r["script"], r["entry"]) for r in rows] == [("TOP SELL", "CUPID", "SIS", 100.0)]
    assert "HARA ✗" in rows[0]["note"]
    later = pd.Timestamp(f"{D} 09:45", tz="Asia/Kolkata")
    assert "HARA ✓" in top_rows(D, later, signals, [pine("CUPID", "SIS", "HARA SELL", "09:20")], frames)[0]["note"]
    assert "HARA ✗" in top_rows(D, later, signals, [pine("CUPID", "SIS", "HARA SELL", "09:25")], frames)[0]["note"]


def test_combo_complete_on_the_signal_candle_enters_there():
    """MCX, 1 Jan 2027: all three came at 09:20 and T1 was hit before 09:35. That is a trade, not a skip."""
    rows = [pine("MCX", "PXS1", "PRIME BUY"), pine("MCX", "PXS1", "TOP PICK BUY", "09:25"), pine("MCX", "MORNING", "PRIME BUY")]
    frames = {"MCX": frame([(99, 100, 98.5, 100), (100, 101, 99.5, 101), (101, 103, 101, 103), (103, 104, 102, 104), (104, 104, 103, 104)])}
    row = top_rows(D, pd.Timestamp(f"{D} 09:45", tz="Asia/Kolkata"), [sig("MCX", "BUY", 87)], rows, frames)[0]
    assert row["entry"] == 100.0 and pd.Timestamp(row["bar_time"]).strftime("%H:%M") == "09:15"
    assert row["note"].endswith("signal entry · T1 half · paper +1.47R open")
