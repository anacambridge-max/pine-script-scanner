import random
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backtest_pine as b  # noqa: E402


def _fake_rows():
    random.seed(2)
    rows = []
    for d in range(1, 5):
        for sym in ("AAA", "BBB", "CCC"):
            for script, kind in (("BRAHMOS", "BRAHMOS BUY"), ("PXS1", "PRIME BUY"), ("MORNING", "PRIME BUY"), ("RT", "RT MOVE BUY")):
                if random.random() < .7:
                    rows.append(dict(trade_date=f"2026-12-0{d}", script=script, symbol=sym, kind=kind, bar_time=f"2026-12-0{d}T09:20:00+05:30",
                                     entry=100.0, stop_loss=99.2, target1=101.6, target2=102.4, note="3* W | x",
                                     first_hit=random.choice(["T1", "SL", "NONE"]), hit_t2=False, minutes_to_hit=10, ret_15=.1, ret_30=.2,
                                     ret_60=.3, ret_eod=random.uniform(-2, 2), mfe_pct=1.0, mae_pct=-.5, peak_price=101, peak_time="10:00",
                                     minutes_to_peak=30, outcome_status="FINAL"))
    return rows


def test_tiers_and_workbook(tmp_path):
    assert b.tier_of({"BRAHMOS", "MORNING", "PXS1"}) == "A"
    assert b.tier_of({"BRAHMOS", "MORNING", "PXS1", "RT"}) == "B"
    assert b.tier_of({"MORNING", "PXS1"}) == ""
    df = b.build_frame(_fake_rows())
    assert {"which", "tier", "confluence", "r_multiple", "day_top10"} <= set(df.columns)
    out = tmp_path / "bt.xlsx"
    b.write_excel(df, str(out), [date(2026, 12, 1), date(2026, 12, 4)], 3)
    sheets = pd.ExcelFile(out).sheet_names
    assert "Signals" in sheets and "Stock-level combos" in sheets and "By tier" in sheets
