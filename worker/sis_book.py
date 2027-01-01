"""SIS book: 9:15 candle volume ratio + rank across the F&O universe, and the SIS / SWING rows for one stock.

Volume rank = today's 9:15 candle volume / average 9:15 candle volume of the previous 14 calendar days, ranked
over every F&O stock (1 = highest). The history comes from Upstox 5m candles, fetched once per day in a thread.
Rows are written to `pine_signals` with script "SIS":
  SIS BUY/SELL        every SIS mark (9:25), note has the volume rank
  SWING BUY/SELL      every Swing entry (3-candle pattern), note says whether SIS was also true
  SIS PICK BUY/SELL   PEHLI PASAND = SIS + Swing entry + volume rank 1-20 (the only one with a tested edge)
Nothing is written until the rank is trustworthy (>= 97% of the stocks have a volume ratio).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Callable

import numpy as np
import pandas as pd
import requests

from engine.tags import SLIP_ENTRY, SLIP_STOP
from engine.sis_swing import FIRST_HM, SisConfig, hara_at_entry, live_events, simulate

IST = "Asia/Kolkata"
RANK_PICK = 20
COVERAGE = 0.97
MIN_OBS = 8


SLOTS = 75


def _fetch_volumes(key: str, token: str, today: date) -> dict[date, list[float]]:
    """Volume of every 5m candle per day (index 0 = 09:15). The 9:15 value feeds the rank, the rest the tags."""
    enc = requests.utils.quote(key, safe="")
    url = (f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/5/"
           f"{(today - timedelta(days=1)).isoformat()}/{(today - timedelta(days=20)).isoformat()}")
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    for attempt in range(4):
        try:
            r = requests.get(url, headers=headers, timeout=30)
            if r.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            r.raise_for_status()
            out: dict[date, list[float]] = {}
            for c in r.json().get("data", {}).get("candles", []):
                ts = pd.to_datetime(c[0], utc=True).tz_convert(IST)
                slot = (ts.hour * 60 + ts.minute - FIRST_HM) // 5
                if 0 <= slot < SLOTS and len(c) >= 6:
                    out.setdefault(ts.date(), [0.0] * SLOTS)[slot] = float(c[5])
            return {d: v for d, v in out.items() if v[0] > 0}
        except Exception:
            time.sleep(0.8 * (attempt + 1))
    return {}


PAPER_KINDS = ("PAKKA", "TOP3")   # new paper sets: same exit as SIS PICK, slippage deducted as well


def paper_tag(kind: str, bar_time: Any, entry: float | None, stop: float | None, day: pd.DataFrame, cfg: SisConfig | None = None) -> str:
    """Result of one SIS PICK with the backtest's own exit (1R -> stop at cost, then trail 1R, close 15:15), as note text.

    "paper +0.85R trail" / "paper -1.06R stop" are closed; "paper +0.40R open" still runs (day end decides). R is after 0.06% cost;
    PAKKA and TOP3 also pay slippage (0.02% at the entry, 0.05% at a stop).
    """
    if not kind.startswith(("SIS PICK", *PAPER_KINDS)) or not entry or not stop or entry == stop or day.empty:
        return ""
    at = [i for i, t in enumerate(pd.to_datetime(day["ts"])) if t == pd.Timestamp(bar_time)]
    if not at or at[0] >= len(day) - 1:
        return ""
    o, h, l, c = (day[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    if kind.endswith("SELL"):
        o, h, l, c, entry, stop = -o, -l, -h, -c, -entry, -stop
    if entry <= stop:
        return ""
    r, why, _ = simulate({"o": o, "h": h, "l": l, "c": c}, at[0], entry, stop, cfg or SisConfig())
    if kind.startswith(PAPER_KINDS):
        r -= (SLIP_ENTRY + (0 if why == "eod" else SLIP_STOP)) * abs(entry) / (entry - stop)
    return f"paper {r:+.2f}R {'open' if why == 'eod' else why}"


class SisBook:
    def __init__(self, fetch: Callable[[str, str, date], dict[date, Any]] = _fetch_volumes) -> None:
        self._fetch = fetch
        self.v915: dict[str, dict[date, float]] = {}
        self.vol_avg: dict[str, np.ndarray] = {}   # mean cumulative volume up to each 5m candle, last 10 days
        self.vr: dict[str, float] = {}
        self.day: date | None = None
        self.loaded_day: date | None = None
        self.requested_day: date | None = None
        self._busy = False
        self.cfg = SisConfig()

    # ---------------------------------------------------------------- history
    def load_history(self, keys: list[str], token: str, today: date) -> None:
        """Download the 9:15 volumes once per day (call from a background thread)."""
        if self.loaded_day == today or self._busy:
            return
        self._busy = True
        try:
            with ThreadPoolExecutor(max_workers=6) as pool:
                result = list(pool.map(lambda k: (k, self._fetch(k, token, today)), keys))
            self.v915 = {k: {d: float(x[0] if isinstance(x, list) else x) for d, x in v.items()} for k, v in result if v}
            self.vol_avg = {k: np.cumsum([v[d] for d in sorted(v)[-10:]], axis=1).mean(axis=0)
                            for k, v in result if len(v) >= MIN_OBS and all(isinstance(x, list) for x in v.values())}
            self.vr = {}
            self.day = today
            self.loaded_day = today
            print(f"[SIS] 9:15 volume history ready for {len(self.v915)}/{len(keys)} instruments")
        except Exception as exc:
            print(f"[SIS] volume history failed: {exc!r}")
        finally:
            self._busy = False

    # ---------------------------------------------------------------- ratio / rank
    def update_today(self, key: str, stock: pd.DataFrame, today: date) -> None:
        if self.loaded_day != today or key in self.vr:
            return
        ts = pd.to_datetime(stock["ts"])
        first = stock[(ts.dt.date == today) & (ts.dt.hour * 60 + ts.dt.minute == FIRST_HM)]
        hist = self.v915.get(key)
        if first.empty or not hist:
            return
        prior = [v for d, v in hist.items() if 0 < (today - d).days <= 14]
        if len(prior) < MIN_OBS or sum(prior) <= 0:
            return
        self.vr[key] = float(first["volume"].iloc[0]) / (sum(prior) / len(prior))

    def ready(self) -> bool:
        eligible = sum(1 for k, h in self.v915.items() if sum(1 for d in h if 0 < (self.day - d).days <= 14) >= MIN_OBS) if self.day else 0
        return eligible > 0 and len(self.vr) >= COVERAGE * eligible

    def rank(self, key: str) -> int | None:
        mine = self.vr.get(key)
        if mine is None or not self.ready():
            return None
        return 1 + sum(1 for v in self.vr.values() if v > mine)

    # ---------------------------------------------------------------- events -> engine events
    def events_for(self, key: str, stock: pd.DataFrame, today: date, levels: tuple[float, float, float, float]) -> list[dict[str, Any]]:
        self.update_today(key, stock, today)
        rank = self.rank(key)
        if rank is None:
            return []
        ts = pd.to_datetime(stock["ts"])
        frame = stock[ts.dt.date == today]
        pdh, pdl, h2, l2 = levels
        out: list[dict[str, Any]] = []
        vr = self.vr[key]
        for ev in live_events(frame, pdh, pdl, h2, l2, self.cfg):
            tag = f"rank {rank} · vol {vr:.1f}x"
            if ev["kind"] == "SIS":
                out.append({**ev, "kind": "SIS", "note": tag})
            else:
                hara = hara_at_entry(stock, ev["ts"], ev["side"], pdh, pdl, self.cfg)
                hara_text = "" if hara is None else f" · HARA {'✓' if hara else '✗'}"
                note = f"{tag} · {'SIS ✓' if ev['sis'] else 'SIS ✗'}{hara_text} · risk {ev['risk_pct']:.2f}%"
                out.append({**ev, "kind": "SWING", "note": note})
                if ev["sis"] and rank <= RANK_PICK:
                    out.append({**ev, "kind": "SIS_PICK", "note": note})
        return out
