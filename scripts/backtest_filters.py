"""Which Pine script is the best FILTER for the dashboard's PT signals?

Replays the last N sessions on Upstox 5m candles:
  * PT signals  = the dashboard engine (PrimeEngine, 5m, QUALITY PRIME, first break, scan window 09:15-10:00)
  * Pine ports  = PX, Morning Movers, Brahmos V9, Rest Then Run (already in the repo)
  * New scripts = Sectorial Intraday Setup (SIS), Combined Buy Signals (opening-range + NR4/NR7, volume star),
                  Brahmos FINAL filters (time, risk, gap, NIFTY) on the Brahmos port
Then, for every PT signal, asks: did script X also fire for the same stock and side? and compares what the PT signal
did with / without it (T1 before SL, R, close %, best move) and how many of the day's real top gainers/losers it caught.

    python scripts/backtest_filters.py --days 30 --out ~/Downloads/pine-filter-backtest.xlsx

Needs UPSTOX_ACCESS_TOKEN (BACKTEST_FILTERS.command loads it from .env).
Sector bonus is not in the PT score here (no sector feed in a replay), so scores can be a few points lower than live.
"""
from __future__ import annotations

import argparse
import itertools
import os
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, timedelta

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import backtest_pine as bp  # noqa: E402
from engine.config import PrimeConfig  # noqa: E402
from engine.daily_context import daily_context  # noqa: E402
from engine.prime_engine import PrimeEngine  # noqa: E402
from worker.pine_outcomes import compute_outcome  # noqa: E402
from worker.pine_runner import LOOKBACK_CALENDAR_DAYS  # noqa: E402

IST = bp.IST
FILTER_SCRIPTS = ["PXS1", "MORNING", "BRAHMOS", "RT", "BFIN", "SIS", "CMB_OR", "CMB_NR"]
LABEL = {
    "PXS1": "PX Prime / S1", "MORNING": "Morning Movers", "BRAHMOS": "Brahmos V9 (all)", "RT": "Rest Then Run",
    "BFIN": "Brahmos FINAL filters", "SIS": "Sectorial Intraday Setup", "CMB_OR": "Combined: opening range + vol star",
    "CMB_NR": "Combined: NR4/NR7 breakout + vol star",
}


def _engine() -> PrimeEngine:
    return PrimeEngine(PrimeConfig(allow_3m=False, allow_5m=True, signal_mode="QUALITY PRIME", use_ema_filter=True,
                                   require_follow_through=True, opening_impulse_range_exception=True))


def _mins(ts: pd.Timestamp) -> int:
    return ts.hour * 60 + ts.minute - 555


def _outcome_row(script: str, kind: str, symbol: str, day: date, ts: pd.Timestamp, entry, sl, t1, t2, today: pd.DataFrame, **extra):
    if not entry or not sl or entry == sl:
        return None
    out = compute_outcome(kind, ts, entry, sl, t1, t2, today)
    if not out:
        return None
    return {"trade_date": str(day), "script": script, "kind": kind, "symbol": symbol, "bar_time": ts.isoformat(),
            "entry": entry, "stop_loss": sl, "target1": t1, "target2": t2, **extra, **out}


def _levels(entry: float, sl: float, side: int, r1: float = 1.0, r2: float = 2.0):
    risk = abs(entry - sl)
    return entry + side * risk * r1, entry + side * risk * r2


# --------------------------------------------------------------------------- PT replay
def pt_rows(engine: PrimeEngine, symbol: str, s5: pd.DataFrame, daily: pd.DataFrame, day: date, today: pd.DataFrame) -> list[dict]:
    lo = day - timedelta(days=LOOKBACK_CALENDAR_DAYS)
    frame = s5[(s5["ts"].dt.date >= lo) & (s5["ts"].dt.date <= day)].rename(columns={"ts": "timestamp"}).reset_index(drop=True)
    ctx = daily_context(daily[["timestamp", "open", "high", "low", "close", "volume"]], day)
    seen: set[str] = set()
    rows = []
    day_idx = frame.index[frame["timestamp"].dt.date == day]
    for i in day_idx:
        ts = frame.at[i, "timestamp"]
        if _mins(ts) > 40:   # scan window ends 10:00 -> last bar starts 09:55
            break
        res = engine.evaluate(frame.iloc[: i + 1], 5, context={"daily_context": ctx})
        if res.get("state") != "CONFIRMED" or res.get("direction") not in ("BUY", "SELL"):
            continue
        d = res["direction"]
        if d in seen:
            continue
        seen.add(d)
        risk = res.get("risk") or {}
        row = _outcome_row("PT", f"PT {d}", symbol, day, ts, risk.get("entry"), risk.get("stop_loss"),
                           risk.get("target1"), risk.get("target2"), today, score=res.get("prime_score"),
                           trigger=res.get("trigger"), break_level=res.get("buy_break") if d == "BUY" else res.get("sell_break"))
        if row:
            rows.append(row)
    return rows


# --------------------------------------------------------------------------- new scripts
def sis_cmb_rows(symbol: str, today: pd.DataFrame, pdh: float, pdl: float, nr: bool, day: date, daily_ok: bool) -> list[dict]:
    """Sectorial Intraday Setup and the Combined script (opening range + NR4/NR7), volume star = volume >= 2x SMA20."""
    rows: list[dict] = []
    if today.empty or not daily_ok:
        return rows
    t = today.reset_index(drop=True)
    first = t[t["ts"].map(_mins) == 0]
    second = t[t["ts"].map(_mins) == 5]
    vol_ma = t["volume"].rolling(20, min_periods=1).mean()
    star = t["volume"] >= vol_ma * 2.0
    if not first.empty and not second.empty:
        f, s = first.iloc[0], second.iloc[0]
        s_i = second.index[0]
        buy_ok = f.close > f.open and f.close > pdh and (f.close - pdh) / pdh * 100 <= 2 and s.close > s.open and s.high > f.high
        sell_ok = f.close < f.open and f.close < pdl and (pdl - f.close) / pdl * 100 <= 2 and s.close < s.open and s.low < f.low
        for ok, side, kind in ((buy_ok, 1, "BUY"), (sell_ok, -1, "SELL")):
            if not ok:
                continue
            entry = float(s.close)
            sl = float(min(f.low, s.low)) if side == 1 else float(max(f.high, s.high))
            t1, t2 = _levels(entry, sl, side)
            for script, with_vol in (("SIS", False), ("CMB_OR", True)):
                if with_vol and not bool(star.iloc[s_i]):
                    continue
                r = _outcome_row(script, f"{script} {kind}", symbol, day, s.ts, entry, sl, t1, t2, today)
                if r:
                    rows.append(r)
    if nr:  # NR4/NR7 on the previous day: first close through the previous day's high/low, volume star
        mid = (pdh + pdl) / 2
        up_ok = down_ok = True
        fired: set[int] = set()
        closes = t["close"].to_numpy()
        for i in range(1, len(t)):
            c, pc = closes[i], closes[i - 1]
            if c > mid:
                down_ok = True
            if c < mid:
                up_ok = True
            for side, cond in ((1, c > pdh and pc <= pdh and up_ok), (-1, c < pdl and pc >= pdl and down_ok)):
                if cond and side not in fired and bool(star.iloc[i]):
                    fired.add(side)
                    row = t.iloc[i]
                    entry = float(row.close)
                    sl = float(row.low) if side == 1 else float(row.high)
                    t1, t2 = _levels(entry, sl, side)
                    r = _outcome_row("CMB_NR", f"CMB_NR {'BUY' if side == 1 else 'SELL'}", symbol, day, row.ts, entry, sl, t1, t2, today)
                    if r:
                        rows.append(r)
                    if side == 1:
                        up_ok = False
                    else:
                        down_ok = False
    return rows


def brahmos_final(rows: list[dict], gap_pct: float, nifty_chg_at) -> list[dict]:
    """Brahmos FINAL filters on the Brahmos port: first signal per side per day, candle 09:20-09:55, risk <= 0.8%,
    no gap-chase (>= 1.5% in the signal direction), NIFTY within +/-0.4% of its open."""
    out = []
    for side in ("BUY", "SELL"):
        mine = sorted((r for r in rows if r["script"] == "BRAHMOS" and r["kind"].upper().endswith(side)), key=lambda r: r["bar_time"])
        if not mine:
            continue
        r = mine[0]
        ts = pd.Timestamp(r["bar_time"])
        risk = abs(r["entry"] - r["stop_loss"]) / r["entry"] * 100 if r["entry"] else 99
        gap_ok = gap_pct < 1.5 if side == "BUY" else gap_pct > -1.5
        nifty = nifty_chg_at(ts)
        if 5 <= _mins(ts) <= 40 and 0 < risk <= 0.8 and gap_ok and nifty is not None and abs(nifty) <= 0.4:
            out.append({**r, "script": "BFIN", "kind": f"BFIN {side}"})
    return out


# --------------------------------------------------------------------------- per-stock job
def job(args: tuple) -> dict:
    symbol, key, s5, daily, nifty5, days, nifty_roc = args
    engine = _engine()
    ports = bp.replay_symbol(args)
    by_day: dict[str, list[dict]] = {}
    for r in ports:
        by_day.setdefault(r["trade_date"], []).append(r)
    pts: list[dict] = []
    extra: list[dict] = []
    moves: list[dict] = []
    nifty_day_open = {d: float(g["open"].iloc[0]) for d, g in nifty5.groupby(nifty5["ts"].dt.date)} if nifty5 is not None else {}
    nifty_close = nifty5.set_index("ts")["close"] if nifty5 is not None else pd.Series(dtype=float)
    for day in days:
        try:
            today = s5[s5["ts"].dt.date == day]
            prior = daily[daily["timestamp"].dt.date < day]
            if today.empty or len(prior) < 40:
                continue
            p = prior.iloc[-1]
            pdh, pdl, pclose = float(p.high), float(p.low), float(p.close)
            rngs = (prior["high"] - prior["low"]).tail(7)
            width = float(rngs.iloc[-1])
            nr = width > 0 and (width <= float(rngs.tail(4).min()) or (len(rngs) >= 7 and width <= float(rngs.min())))
            moves.append({"trade_date": str(day), "symbol": symbol,
                          "day_ret": (float(today["close"].iloc[-1]) / pclose - 1) * 100 if pclose else np.nan})
            pts.extend(pt_rows(engine, symbol, s5, daily, day, today))
            extra.extend(sis_cmb_rows(symbol, today, pdh, pdl, nr, day, True))
            gap_pct = (float(today["open"].iloc[0]) / pclose - 1) * 100 if pclose else 0.0
            dopen = nifty_day_open.get(day)

            def nifty_chg_at(ts, dopen=dopen):
                if not dopen or ts not in nifty_close.index:
                    return None
                return (float(nifty_close.loc[ts]) / dopen - 1) * 100

            extra.extend(brahmos_final(by_day.get(str(day), []), gap_pct, nifty_chg_at))
        except Exception as exc:
            print(f"  {symbol} {day}: {exc!r}")
    return {"ports": ports, "pt": pts, "extra": extra, "moves": moves}


# --------------------------------------------------------------------------- analysis
def _side(kind: str) -> str:
    k = kind.upper()
    return "SELL" if k.endswith("SELL") else "BUY" if k.endswith("BUY") else ""


def _r_multiple(r) -> float:
    risk = abs(r["entry"] - r["stop_loss"]) / r["entry"] * 100 if r["entry"] else np.nan
    if r["first_hit"] == "T1":
        return abs(r["target1"] - r["entry"]) / abs(r["entry"] - r["stop_loss"]) if r["target1"] else np.nan
    if r["first_hit"] in ("SL", "AMBIGUOUS"):
        return -1.0
    return r["ret_eod"] / risk if risk else np.nan


def prepare(pt: pd.DataFrame, others: pd.DataFrame) -> pd.DataFrame:
    pt = pt.copy()
    pt["side"] = pt["kind"].map(_side)
    pt["ts"] = pd.to_datetime(pt["bar_time"], utc=True).dt.tz_convert(IST)
    pt["time"] = pt["ts"].dt.strftime("%H:%M")
    pt["r_multiple"] = pt.apply(_r_multiple, axis=1).round(2)
    pt["risk_pct"] = ((pt["entry"] - pt["stop_loss"]).abs() / pt["entry"] * 100).round(2)
    pt["giveback"] = (pt["mfe_pct"] - pt["ret_eod"]).round(3)
    o = others.copy()
    o["side"] = o["kind"].map(_side)
    o["ts"] = pd.to_datetime(o["bar_time"], utc=True).dt.tz_convert(IST)
    o = o[o["side"] != ""]
    first = o.groupby(["trade_date", "symbol", "side", "script"])["ts"].min()
    last_cut = {}  # tag columns
    for script in FILTER_SCRIPTS:
        sub = first.xs(script, level="script", drop_level=True) if script in first.index.get_level_values("script") else pd.Series(dtype="datetime64[ns, Asia/Kolkata]")
        lookup = sub.to_dict()
        keys = list(zip(pt["trade_date"], pt["symbol"], pt["side"]))
        t_first = [lookup.get(k) for k in keys]
        pt[f"by_{script}"] = [(t is not None and t <= ts) for t, ts in zip(t_first, pt["ts"])]
        pt[f"day_{script}"] = [(t is not None and (t.hour * 60 + t.minute) <= 10 * 60 + 30) for t in t_first]
        last_cut[script] = lookup
    return pt


def stats(g: pd.DataFrame) -> dict:
    dec = g[g.first_hit.isin(["T1", "SL"])]
    return {"signals": len(g), "T1 before SL %": round((dec.first_hit == "T1").mean() * 100, 1) if len(dec) else np.nan,
            "avg R": round(g.r_multiple.mean(), 2), "avg close %": round(g.ret_eod.mean(), 2),
            "closed up %": round((g.ret_eod > 0).mean() * 100, 1) if len(g) else np.nan,
            "avg best move %": round(g.mfe_pct.mean(), 2), "avg given back %": round(g.giveback.mean(), 2),
            "days": g.trade_date.nunique()}


def ranking(pt: pd.DataFrame, moves: pd.DataFrame, mode: str, label: str) -> pd.DataFrame:
    rows = []
    base = stats(pt)
    mv = moves.copy()
    mv["rank_up"] = mv.groupby("trade_date")["day_ret"].rank(ascending=False, method="first")
    mv["rank_dn"] = mv.groupby("trade_date")["day_ret"].rank(ascending=True, method="first")
    top = {(r.trade_date, r.symbol): ("BUY" if r.rank_up <= 10 else "") + ("SELL" if r.rank_dn <= 10 else "") for r in mv.itertuples()}
    pt = pt.assign(top10=[top.get((d, s), "") for d, s in zip(pt.trade_date, pt.symbol)])
    for script in FILTER_SCRIPTS:
        col = f"{mode}_{script}"
        w, wo = pt[pt[col]], pt[~pt[col]]
        if len(w) == 0:
            rows.append({"filter": LABEL[script], "PT signals with it": 0})
            continue
        sw, so = stats(w), stats(wo)
        hit = ((w.side == "BUY") & w.top10.str.contains("BUY") | (w.side == "SELL") & w.top10.str.contains("SELL")).mean() * 100
        rows.append({"filter": LABEL[script], "PT signals with it": sw["signals"], "T1 before SL % (with)": sw["T1 before SL %"],
                     "T1 before SL % (without)": so["T1 before SL %"], "avg R (with)": sw["avg R"], "avg R (without)": so["avg R"],
                     "avg close % (with)": sw["avg close %"], "avg close % (without)": so["avg close %"],
                     "closed up % (with)": sw["closed up %"], "closed up % (without)": so["closed up %"],
                     "avg best move % (with)": sw["avg best move %"], "in day top-10 mover %": round(hit, 1),
                     "close % gain from filter": round(sw["avg close %"] - so["avg close %"], 2)})
    out = pd.DataFrame(rows)
    out.insert(0, "when script must fire", label)
    return out.sort_values(["avg close % (with)"], ascending=False, na_position="last").reset_index(drop=True)


def pairs(pt: pd.DataFrame, mode: str, min_n: int = 25) -> pd.DataFrame:
    rows = []
    for a, b in itertools.combinations(FILTER_SCRIPTS, 2):
        g = pt[pt[f"{mode}_{a}"] & pt[f"{mode}_{b}"]]
        if len(g) >= min_n:
            rows.append({"filter pair": f"{LABEL[a]} + {LABEL[b]}", **stats(g)})
    return pd.DataFrame(rows).sort_values("avg close %", ascending=False) if rows else pd.DataFrame()


def write_excel(path: str, pt: pd.DataFrame, others: pd.DataFrame, moves: pd.DataFrame, days: list[date], universe: int) -> None:
    hi = pt[pt["score"].fillna(0) >= 85]
    with pd.ExcelWriter(path, engine="openpyxl") as xl:
        pd.DataFrame({"": [
            f"Pine scripts as filters for PT signals, {days[0]} to {days[-1]} ({len(days)} sessions), {universe} F&O stocks",
            f"{len(pt)} PT signals ({len(hi)} with score 85+), {len(others)} signals from the other scripts. PT sector bonus is not in the replay score.",
            "'by PT time' = the script had already fired when the PT signal came (usable live). 'same day to 10:30' = script fired any time up to 10:30 (you would wait for it).",
            "Reading the ranking: higher 'avg close % (with)' and 'close % gain from filter' = better filter. Check 'PT signals with it' (sample size) before trusting a row.",
            "Brahmos FINAL = filters applied on the Brahmos V9 port. Sectorial / Combined are new ports of the scripts you sent.",
        ]}).to_excel(xl, "Read me", index=False)
        pd.DataFrame([{"set": n, **stats(f)} for n, f in (("PT all", pt), ("PT score 85+", hi)) if len(f)]).to_excel(xl, "PT baseline", index=False)
        for short, frame in (("all", pt), ("85+", hi)):
            if frame.empty:
                continue
            for mode, label, tag in (("by", "by PT time", "by PT time"), ("day", "same day to 10-30", "same day")):
                ranking(frame, moves, mode, label).to_excel(xl, f"Rank {short} {tag}", index=False)
            p = pairs(frame, "day", 15 if short != "all" else 25)
            if not p.empty:
                p.to_excel(xl, f"Pairs {short}", index=False)
        side_rows = [{"side": s, **stats(g)} for s, g in pt.groupby("side")]
        pd.DataFrame(side_rows).to_excel(xl, "PT by side", index=False)
        pt.assign(ts=pt["ts"].dt.tz_localize(None)).drop(columns=["ts"]).to_excel(xl, "PT signals", index=False)
        others.drop(columns=[c for c in ("ts",) if c in others.columns]).to_excel(xl, "Other script signals", index=False)
        for ws in xl.book.worksheets:
            ws.freeze_panes = "A2"
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(46, max(10, len(str(col[0].value or "")) + 3))


# --------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--out", default=os.path.expanduser("~/Downloads/pine-filter-backtest.xlsx"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")
    now = pd.Timestamp.now(tz=IST)
    end = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    start = end - timedelta(days=int(args.days * 1.6) + LOOKBACK_CALENDAR_DAYS + 3)
    nifty5 = bp.fetch_5m(bp.NIFTY_KEY, start, end, token)
    days = sorted({d for d in nifty5["ts"].dt.date if d <= end})[-args.days:]
    nd = bp.fetch_daily(bp.NIFTY_KEY, end, token)
    from engine.brahmos_v9 import index_roc20
    nifty_roc = {}
    for d in days:
        closes = nd[nd["timestamp"].dt.date < d]["close"].tolist()
        nifty_roc[d] = index_roc20(closes) if len(closes) > 20 else float("nan")
    print(f"Sessions {days[0]} .. {days[-1]} ({len(days)})")
    from worker.instruments import load_fno_stock_instruments
    instruments = load_fno_stock_instruments()
    if args.limit:
        instruments = instruments[: args.limit]
    print(f"{len(instruments)} F&O stocks. Downloading candles...")

    def load(inst):
        key = inst["instrument_key"]
        return inst.get("trading_symbol") or key.split("|", 1)[-1], key, bp.fetch_5m(key, start, end, token), bp.fetch_daily(key, end, token)

    jobs = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i, (symbol, key, s5, daily) in enumerate(pool.map(load, instruments), 1):
            if not s5.empty and not daily.empty:
                jobs.append((symbol, key, s5, daily, nifty5, days, nifty_roc))
            if i % 25 == 0:
                print(f"  downloaded {i}/{len(instruments)}")
    print(f"Replaying {len(jobs)} stocks on {args.workers} CPU(s) (PT engine is slower: 15-60 minutes)...")
    ports, pts, extra, moves = [], [], [], []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, part in enumerate(pool.map(job, jobs, chunksize=1), 1):
            ports += part["ports"]; pts += part["pt"]; extra += part["extra"]; moves += part["moves"]
            if i % 10 == 0:
                print(f"  replayed {i}/{len(jobs)} stocks, PT signals so far {len(pts)}")
    if not pts:
        sys.exit("No PT signals found (check token / dates).")
    others = pd.DataFrame(ports + extra)
    pt = prepare(pd.DataFrame(pts), others)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_excel(args.out, pt, others, pd.DataFrame(moves), days, len(jobs))
    pt.drop(columns=[c for c in pt.columns if c == "ts"]).to_csv(os.path.splitext(args.out)[0] + "-pt.csv", index=False)
    others.to_csv(os.path.splitext(args.out)[0] + "-others.csv", index=False)
    print(f"DONE: {len(pt)} PT signals -> {args.out}")


if __name__ == "__main__":
    main()
