"""Kaunsa filter sach me accuracy badhata hai? (Oct 2026 se aaj tak, NSE F&O, 5m)

Har stock-din ko dobara chalata hai (PT engine + PX + Morning + Brahmos). Har signal par sirf wahi jaankari
judti hai jo SIGNAL CANDLE BAND HOTE WAQT thi: sector index ka change/rank, market breadth, NIFTY, SL ki doori,
score, us waqt tak kitne scripts agree. Phir har filter mahine-wise naapa jaata hai.

    python scripts/backtest_edge.py [--from 2026-10-01] [--limit 10]

R: T1 pehle = +reward/risk, SL pehle = -1, dono ek candle me = -1 (kharab wala maana), warna 15:10 close / risk.
Kharcha 0.06% har trade. Files: ~/Downloads/edge-backtest-summary.txt aur edge-backtest-signals.csv
Beech me ruk jaye to dobara chalane par bache hue stocks se aage badhta hai.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import date, timedelta

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import backtest_filters as bf  # noqa: E402
import backtest_pine as bp  # noqa: E402
from backtest_sis import load_5m  # noqa: E402
from worker.pine_outcomes import compute_outcome  # noqa: E402

COST = 0.06          # % round trip
BIG_SL = 2.5         # % : isse door SL "bada" hai
SECTOR_TOP = 5
SCRIPTS = ("PT", "PXS1", "MORNING", "BRAHMOS")
RESUME_DIR = os.path.expanduser("~/.prime_edge_cache")


# ------------------------------------------------------------------ point-in-time context
def change_at_bar(s5: pd.DataFrame) -> pd.Series:
    """% change from the previous session's last close, indexed by candle start (value = that candle's close)."""
    if s5.empty:
        return pd.Series(dtype=float)
    x = s5.sort_values("ts")
    day = x["ts"].dt.date
    prev = x.groupby(day)["close"].last().shift(1)
    base = day.map(prev)
    return pd.Series(((x["close"] / base - 1) * 100).to_numpy(float), index=pd.DatetimeIndex(x["ts"])).dropna()


def rank_table(changes: dict[str, pd.Series]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """change, gainer rank and loser rank of every sector at every candle."""
    chg = pd.DataFrame(changes).sort_index()
    return chg, chg.rank(axis=1, ascending=False, method="first"), chg.rank(axis=1, ascending=True, method="first")


def fill_sectors(changes: dict[str, pd.Series], table: pd.DataFrame, sector_of: dict[str, str], least: int = 3) -> list[str]:
    """Add sectors without index candles, using the plain average of their F&O members at the same candle."""
    added = []
    for name in sorted(set(sector_of.values()) - set(changes)):
        members = [s for s in table.columns if sector_of.get(s) == name]
        if len(members) >= least:
            changes[name] = table[members].mean(axis=1).dropna()
            added.append(name)
    return added


def pullback_trade(day: pd.DataFrame, ts: pd.Timestamp, side: int, stop: float, last_hm: int = 11 * 60) -> dict | None:
    """Bade SL wale signal ke liye: ulti candle (pullback) ka wait, uska dusra kinara close se toote to entry.

    BUY: laal candle aaye, phir koi candle us laal candle ke high ke upar band ho. SL = pullback ka low. SELL = mirror.
    Purana SL pehle toot jaye ya 11:00 tak entry na bane to trade nahi.
    """
    after = day[day["ts"] > ts]
    trigger = extreme = None
    for c in after.itertuples():
        if c.ts.hour * 60 + c.ts.minute > last_hm:
            return None
        if (c.low <= stop) if side == 1 else (c.high >= stop):
            return None
        if trigger is not None:
            extreme = min(extreme, c.low) if side == 1 else max(extreme, c.high)
            if (c.close > trigger) if side == 1 else (c.close < trigger):
                risk = (c.close - extreme) * side
                if risk <= 0:
                    return None
                return {"ts": c.ts, "entry": float(c.close), "stop": float(extreme), "t1": float(c.close + side * risk)}
        against = c.close < c.open if side == 1 else c.close > c.open
        if against:
            trigger = c.high if side == 1 else c.low
            low_high = c.low if side == 1 else c.high
            extreme = low_high if extreme is None else (min(extreme, low_high) if side == 1 else max(extreme, low_high))
    return None


def r_multiple(first_hit, entry, stop, t1, ret_eod) -> float:
    risk = abs(entry - stop) / entry * 100 if entry and stop else 0
    if not risk:
        return np.nan
    if first_hit == "T1":
        gross = abs(t1 - entry) / abs(entry - stop)
    elif first_hit in ("SL", "AMBIGUOUS"):
        gross = -1.0
    else:
        gross = ret_eod / risk if ret_eod is not None else np.nan
    return gross - COST / risk


# ------------------------------------------------------------------ one stock
def job(args: tuple) -> list[dict]:
    symbol, key, s5, daily, nifty5, days, nifty_roc = args
    rows = [r for r in bp.replay_symbol(args) if r["script"] in SCRIPTS]
    engine = bf._engine()
    for day in days:
        try:
            today = s5[s5["ts"].dt.date == day]
            if today.empty or (daily["timestamp"].dt.date < day).sum() < 40:
                continue
            rows.extend(bf.pt_rows(engine, symbol, s5, daily, day, today))
        except Exception as exc:
            print(f"  {symbol} {day}: {exc!r}")
    out = []
    by_day = {d: g for d, g in s5.groupby(s5["ts"].dt.date)}
    for r in rows:
        side = bf._side(r["kind"])
        if not side or not r["entry"] or not r["stop_loss"] or not r["target1"] or r["ret_eod"] is None or r["first_hit"] is None:
            continue
        ts = pd.Timestamp(r["bar_time"])
        risk = abs(r["entry"] - r["stop_loss"]) / r["entry"] * 100
        if risk <= 0:
            continue
        row = {"day": r["trade_date"], "symbol": symbol, "script": r["script"], "kind": r["kind"], "side": side, "ts": ts,
               "entry": r["entry"], "stop": r["stop_loss"], "t1": r["target1"], "risk_pct": risk, "score": r.get("score"),
               "first_hit": r["first_hit"], "ret_60": r["ret_60"], "ret_eod": r["ret_eod"], "mfe_pct": r["mfe_pct"],
               "r": r_multiple(r["first_hit"], r["entry"], r["stop_loss"], r["target1"], r["ret_eod"]), "pb_r": np.nan}
        if risk > BIG_SL:
            sg = 1 if side == "BUY" else -1
            frame = by_day.get(ts.date())
            pb = pullback_trade(frame, ts, sg, r["stop_loss"]) if frame is not None else None
            if pb:
                o = compute_outcome(f"X {side}", pb["ts"], pb["entry"], pb["stop"], pb["t1"], None, frame)
                if o and o["first_hit"]:
                    row["pb_r"] = r_multiple(o["first_hit"], pb["entry"], pb["stop"], pb["t1"], o["ret_eod"])
        out.append(row)
    return out


# ------------------------------------------------------------------ context + analysis
def add_context(df: pd.DataFrame, sector_of: dict[str, str], sec: tuple, breadth: pd.Series, nifty: pd.Series) -> pd.DataFrame:
    chg, gain, lose = sec
    df = df.copy()
    df["sector"] = df["symbol"].map(sector_of)
    idx = pd.DatetimeIndex(df["ts"])
    buy = (df["side"] == "BUY").to_numpy()

    def pick(table: pd.DataFrame) -> np.ndarray:
        stacked = table.stack()
        lookup = stacked.to_dict()
        return np.array([lookup.get((t, s), np.nan) for t, s in zip(idx, df["sector"])], dtype=float)

    df["sector_chg"] = pick(chg) if not chg.empty else np.nan
    df["sector_rank"] = np.where(buy, pick(gain), pick(lose)) if not chg.empty else np.nan
    df["breadth_up"] = breadth.reindex(idx).to_numpy(float)
    df["nifty_chg"] = nifty.reindex(idx).to_numpy(float)
    sg = np.where(buy, 1, -1)
    df["sector_known"] = df["sector_rank"].notna()
    df["sector_ok"] = (df["sector_rank"] <= SECTOR_TOP) & (df["sector_chg"] * sg > 0)
    df["sector_top3"] = (df["sector_rank"] <= 3) & (df["sector_chg"] * sg > 0)
    df["breadth_ok"] = np.where(buy, df["breadth_up"] >= 55, df["breadth_up"] <= 45)
    df["nifty_ok"] = df["nifty_chg"] * sg > 0
    # live score me top-3 sector par +10 judta hai; replay engine me nahi, isliye yahan jodte hain
    df["score_live"] = np.minimum(100, df["score"].astype(float) + np.where(df["sector_top3"], 10, 0))
    first = df.sort_values("ts").groupby(["day", "symbol", "side", "script"])["ts"].min().to_dict()
    df["agree"] = [frozenset(s for s in SCRIPTS if (t := first.get((d, y, z, s))) is not None and t <= ts)
                   for d, y, z, ts in zip(df["day"], df["symbol"], df["side"], df["ts"])]
    df["n_agree"] = df["agree"].map(len)
    df["hm"] = df["ts"].dt.strftime("%H:%M")
    df["month"] = df["day"].str[:7]
    return df


def ci_low_high(x: pd.DataFrame, col: str = "r", n: int = 2000) -> tuple[float, float]:
    """90% range by re-sampling whole DAYS (signals of one day move together)."""
    g = x.groupby("day")[col].agg(["sum", "count"]).to_numpy(float)
    if len(g) < 5:
        return np.nan, np.nan
    rng = np.random.default_rng(7)
    pick = rng.integers(0, len(g), (n, len(g)))
    means = g[pick, 0].sum(1) / g[pick, 1].sum(1)
    return float(np.percentile(means, 5)), float(np.percentile(means, 95))


def verdict(x: pd.DataFrame, months: list[str]) -> str:
    if len(x) < 60 or x["day"].nunique() < 15:
        return "sample kam"
    by = x.groupby("month")["r"].mean().reindex(months)
    lo, _ = ci_low_high(x)
    if x["r"].mean() > 0 and (by > 0).all() and lo > 0:
        return "PAKKA"
    if x["r"].mean() > 0 and (by > 0).sum() >= len(months) - 1:
        return "ummeed"
    return "nahi"


def line(name: str, x: pd.DataFrame, months: list[str]) -> str:
    if x.empty:
        return f"{name:<44} 0"
    lo, hi = ci_low_high(x)
    by = x.groupby("month")["r"].mean().reindex(months)
    return (f"{name:<44} {len(x):5d}  {x['r'].mean():+.2f}R [{lo:+.2f},{hi:+.2f}]  win {100 * (x['r'] > 0).mean():3.0f}%  close {x['ret_eod'].mean():+.2f}%  "
            + " ".join("  n/a" if pd.isna(v) else f"{v:+.2f}" for v in by) + f"  {verdict(x, months)}")


def report(df: pd.DataFrame, header: str) -> str:
    months = sorted(df["month"].unique())
    firsts = df.sort_values(["ts", "script"]).drop_duplicates(["day", "symbol", "side"])          # stock-din ka pehla signal
    pt = df[df["script"] == "PT"].drop_duplicates(["day", "symbol", "side"])
    out = [header, f"Columns: trades, avg R [90% range], win, avg close, mahine {' '.join(months)}, faisla", ""]
    filters = [
        ("sector top-5 (signal ke waqt)", lambda d: d["sector_ok"]),
        ("sector top-3", lambda d: d["sector_top3"]),
        ("sector top-5 me NAHI", lambda d: d["sector_known"] & ~d["sector_ok"]),
        ("market breadth saath", lambda d: d["breadth_ok"]),
        ("breadth saath NAHI", lambda d: ~d["breadth_ok"]),
        ("NIFTY saath", lambda d: d["nifty_ok"]),
        ("sector + breadth", lambda d: d["sector_ok"] & d["breadth_ok"]),
        ("signal candle 09:15-09:20", lambda d: d["hm"] <= "09:20"),
        ("signal candle 09:25-09:30", lambda d: (d["hm"] >= "09:25") & (d["hm"] <= "09:30")),
        ("signal candle 09:35 ke baad", lambda d: d["hm"] >= "09:35"),
        ("SL < 0.5%", lambda d: d["risk_pct"] < .5), ("SL 0.5-1%", lambda d: d["risk_pct"].between(.5, 1, inclusive="left")),
        ("SL 1-2.5%", lambda d: d["risk_pct"].between(1, 2.5)), ("SL > 2.5%", lambda d: d["risk_pct"] > 2.5),
    ]
    for title, base in (("SAB SCRIPTS, stock-din ka pehla signal", firsts), ("SIRF PT SIGNALS", pt)):
        for side in ("BUY", "SELL"):
            b = base[base["side"] == side]
            out += [f"== {title} · {side}", line("sab", b, months)] + [line("  " + n, b[f(b)], months) for n, f in filters]
            if base is pt:
                for n, m in (("score < 80", b["score_live"] < 80), ("score 80-89", b["score_live"].between(80, 90, inclusive="left")),
                             ("score 90+", b["score_live"] >= 90), ("score 90+ aur sector top-5", (b["score_live"] >= 90) & b["sector_ok"]),
                             ("PX us waqt tak saath", b["agree"].map(lambda s: "PXS1" in s)),
                             ("PX + Morning saath", b["agree"].map(lambda s: {"PXS1", "MORNING"} <= s)),
                             ("Brahmos saath", b["agree"].map(lambda s: "BRAHMOS" in s))):
                    out.append(line("  " + n, b[m], months))
            out.append("")
    out.append("== HAR SCRIPT ALAG (stock-din ka pehla signal)")
    for s in SCRIPTS:
        for side in ("BUY", "SELL"):
            b = df[(df["script"] == s) & (df["side"] == side)].sort_values("ts").drop_duplicates(["day", "symbol"])
            out += [line(f"{s} {side}", b, months), line(f"  {s} {side} + sector top-5", b[b["sector_ok"]], months)]
    alone = firsts[(firsts["script"] == "BRAHMOS") & (firsts["n_agree"] == 1)]
    out += [line("Brahmos akela (signal ke waqt)", alone, months), "", f"== BADA SL (> {BIG_SL}%), PT signals: teen tareeke"]
    for side in ("BUY", "SELL"):
        b = pt[(pt["side"] == side) & (pt["risk_pct"] > BIG_SL)]
        pb = b[b["pb_r"].notna()]
        out += [line(f"{side} SL wahi, quantity kam", b, months), line(f"{side} jinme pullback entry bani: SL wahi", pb, months),
                line(f"{side} jinme pullback entry bani: chhota SL", pb.assign(r=pb["pb_r"]), months)]
    out += ["   (reject = 0R. Pullback row me 'close' purane entry ka hai.)", "",
            "PAKKA = 60+ trades, har mahina plus, aur 90% range poori zero ke upar. ummeed = plus par range/ek mahina kamzor.",
            f"Dhyan: {sum(1 for x in out if 'R [' in x)} group ek saath dekhe hain, isliye kuch sirf kismat se bhi achhe dikhenge.",
            "Sector ki member list aaj ki hai (purane din ke liye bhi). News aur OI ka purana data nahi, isliye test nahi hue."]
    return "\n".join(out)


# ------------------------------------------------------------------ PT + PX combo, asli entry ke saath
SEEN_FROM = "2026-10-01"     # rule isi data ko dekhkar chuna gaya tha; isse pehle ka data naya hai


def combo_frame(df: pd.DataFrame) -> pd.DataFrame:
    """PT aur PX dono ek hi stock-side par. Trade us candle par jab DUSRA signal aaya, usi signal ke entry/SL ke saath.

    PT ka purana entry lena galat hai jab PX baad me aaya: tab tak bhaav nikal chuka hota hai aur result jhootha achha dikhta hai.
    """
    k = ["day", "symbol", "side"]
    x = df[df["script"].isin(["PT", "PXS1"])].sort_values("ts").drop_duplicates(k + ["script"])
    both = x.groupby(k)["script"].transform("nunique") == 2
    x = x[both].assign(_o=lambda d: (d["script"] == "PT").astype(int))
    return x.sort_values(["ts", "_o"]).drop_duplicates(k, keep="last").drop(columns="_o")   # ek hi candle: PT ka level


def combo_report(df: pd.DataFrame) -> str:
    c = combo_frame(df)
    out = ["== FAISLA TEST: PT + PX dono, entry jab dono poore hue"]
    for title, part in ((f"NAYA DATA ({SEEN_FROM} se pehle): asli imtihaan", c[c["day"] < SEEN_FROM]),
                        (f"PURANA DATA ({SEEN_FROM} se): rule yahin se nikla", c[c["day"] >= SEEN_FROM])):
        months = sorted(part["month"].unique())
        out += ["", f"-- {title} · mahine {' '.join(months)}"]
        for side in ("BUY", "SELL"):
            b = part[part["side"] == side]
            e = b[b["hm"] <= "09:25"]
            f = e[e["risk_pct"] <= BIG_SL]
            g = f[(f["breadth_up"] >= 40) if side == "BUY" else (f["breadth_up"] <= 60)]
            out += [line(f"{side} sab combo", b, months), line(f"{side} 09:25 tak", e, months), line(f"{side} + SL<=2.5 + market ok", g, months),
                    line(f"{side} CHECKLIST + SECTOR TOP-5  <<<", g[g["sector_ok"]], months),
                    line(f"{side} checklist, sector top-5 me NAHI", g[g["sector_known"] & ~g["sector_ok"]], months)]
    return "\n".join(out)


# ------------------------------------------------------------------ main
def code_tag() -> str:
    h = hashlib.sha1()
    for folder in ("engine", "worker", "scripts"):
        for f in sorted(os.listdir(os.path.join(ROOT, folder))):
            if f.endswith(".py"):
                h.update(open(os.path.join(ROOT, folder, f), "rb").read())
    return h.hexdigest()[:10]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="from_", default="2026-10-01")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--outdir", default=os.path.expanduser("~/Downloads"))
    ap.add_argument("--name", default="edge-backtest", help="output file ka naam")
    a = ap.parse_args()
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
    if not token:
        sys.exit("UPSTOX_ACCESS_TOKEN is missing (.env)")
    now = pd.Timestamp.now(tz=bp.IST)
    market_open = now.weekday() < 5 and 9 * 60 <= now.hour * 60 + now.minute < 15 * 60 + 35
    cpus = os.cpu_count() or 2
    workers = a.workers or max(1, cpus // 2 if market_open else cpus - 1)   # market hours: live scanner ko jagah do
    end = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    first_day = date.fromisoformat(a.from_)
    start = first_day - timedelta(days=30)

    nifty5 = bp.fetch_5m(bp.NIFTY_KEY, start, end, token)
    if nifty5.empty:
        sys.exit("Upstox se data nahi aaya. Token expire ho gaya hoga: app me login karke dobara chalao.")
    days = sorted({d for d in nifty5["ts"].dt.date if first_day <= d <= end})
    from engine.brahmos_v9 import index_roc20
    lookback = max(420, (end - first_day).days + 420)
    nd = bp.fetch_daily(bp.NIFTY_KEY, end, token, lookback)
    nifty_roc = {}
    for d in days:
        closes = nd[nd["timestamp"].dt.date < d]["close"].tolist()
        nifty_roc[d] = index_roc20(closes) if len(closes) > 20 else float("nan")

    from worker.instruments import load_fno_stock_instruments
    from worker.sector_ranker import SectorRanker
    ranker = SectorRanker()
    sector_of, sector_keys = dict(ranker._symbol_sector), dict(ranker._sector_keys)
    instruments = load_fno_stock_instruments()
    if a.limit:
        instruments = instruments[: a.limit]
    print(f"{len(days)} din ({days[0]} .. {days[-1]}), {len(instruments)} stocks, {len(sector_keys)} sector index, {workers} CPU")

    changes = {}
    for name, key in sector_keys.items():
        s = change_at_bar(bp.fetch_5m(key, start, end, token))
        if not s.empty:
            changes[name] = s
    print(f"Sector index 5m data mila: {len(changes)}/{len(sector_keys)}")

    def load(inst: dict):
        key = inst["instrument_key"]
        sym = inst.get("trading_symbol") or key.split("|", 1)[-1]
        return sym, key, load_5m(sym, key, start, end, token), bp.fetch_daily(key, end, token, lookback)

    jobs, stock_chg = [], {}
    with ThreadPoolExecutor(max_workers=3 if market_open else 6) as pool:
        for i, (sym, key, s5, daily) in enumerate(pool.map(load, instruments), 1):
            if not s5.empty and not daily.empty:
                s5 = s5[(s5["ts"].dt.date >= start) & (s5["ts"].dt.date <= end)].reset_index(drop=True)
                jobs.append((sym, key, s5, daily, nifty5, days, nifty_roc))
                stock_chg[sym] = change_at_bar(s5)
            if i % 25 == 0:
                print(f"  download {i}/{len(instruments)}", flush=True)
    if not jobs:
        sys.exit("Kisi stock ka data nahi mila.")
    table = pd.DataFrame(stock_chg)
    breadth = (table > 0).sum(axis=1) / table.notna().sum(axis=1) * 100
    filled = fill_sectors(changes, table, sector_of)   # jis sector ka index data nahi: uske F&O stocks ka average
    print(f"Member stocks ke average se bhare sectors: {', '.join(filled) or 'koi nahi'}")

    resume = os.path.join(RESUME_DIR, f"{first_day}_{end}_{code_tag()}")
    os.makedirs(resume, exist_ok=True)
    rows, todo = [], []
    for j in jobs:
        path = os.path.join(resume, f"{j[0]}.pkl")
        try:
            rows.extend(pickle.load(open(path, "rb")))
        except Exception:
            todo.append(j)
    print(f"Replay: {len(todo)} stocks baaki ({len(jobs) - len(todo)} pehle se tayyar)", flush=True)
    failed = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(job, j): j[0] for j in todo}
        for i, f in enumerate(as_completed(futures), 1):
            sym = futures[f]
            try:
                part = f.result()
                with open(os.path.join(resume, f"{sym}.pkl"), "wb") as fh:
                    pickle.dump(part, fh)
                rows.extend(part)
            except Exception as exc:
                failed.append(sym)
                print(f"  {sym} chhoot gaya: {exc!r}")
            if i % 10 == 0:
                print(f"  replay {i}/{len(todo)}, signals {len(rows)}", flush=True)
    if not rows:
        sys.exit("Koi signal nahi mila.")
    df = add_context(pd.DataFrame(rows), sector_of, rank_table(changes), breadth, change_at_bar(nifty5))
    header = (f"FILTER BACKTEST {days[0]} .. {days[-1]} · {len(days)} din · {len(jobs)} stocks · {len(df)} signals · kharcha {COST}%\n"
              f"Sector data {100 * df['sector_known'].mean():.0f}% signals par mila ({len(changes)} sectors)"
              + (f" · chhoote stocks: {', '.join(failed)}" if failed else ""))
    text = header + "\n\n" + combo_report(df) + "\n\n" + report(df, "")
    os.makedirs(a.outdir, exist_ok=True)
    df.assign(agree=df["agree"].map(lambda s: "+".join(sorted(s))), ts=df["ts"].astype(str)).to_csv(os.path.join(a.outdir, f"{a.name}-signals.csv"), index=False)
    with open(os.path.join(a.outdir, f"{a.name}-summary.txt"), "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print("\n" + text + "\n\nDONE")


if __name__ == "__main__":
    main()
