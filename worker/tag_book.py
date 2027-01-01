"""Live side of engine.tags: builds today's board from the 5m frames and turns tags into `pine_signals` rows (script SIS).

Kinds: "PAKKA BUY/SELL" and "TOP3 SELL" (with entry, stop, 1R and a paper result), "CALM BUY" and "PT9 BUY/SELL" (labels only).
A tag never changes a signal, its score or its levels. The first version of a tag stays for the day.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from engine.tags import SLOTS, Board, board_tags, calm_note, points

IST = "Asia/Kolkata"
CALM_LAST = 14   # candle closing at 10:30


def slot_of(value: Any) -> int:
    ts = pd.Timestamp(value)
    ts = ts.tz_localize(IST) if ts.tzinfo is None else ts.tz_convert(IST)
    return (ts.hour * 60 + ts.minute - 555) // 5


def _row(today: date, symbol: str, kind: str, slot: int, note: str, entry=None, stop=None, t1=None) -> dict[str, Any]:
    ts = pd.Timestamp(today, tz=IST) + pd.Timedelta(minutes=555 + 5 * slot)
    return {"trade_date": today.isoformat(), "script": "SIS", "symbol": symbol, "kind": kind, "bar_time": ts.isoformat(),
            "price": entry, "entry": entry, "stop_loss": stop, "target1": t1, "target2": None, "note": note}


def calm_row(rows: list[dict[str, Any]], daily: Any) -> dict[str, Any] | None:
    """CALM BUY on the first PX BUY of the day, up to 10:30."""
    px = [r for r in rows if r["script"] == "PXS1" and r["kind"].endswith("BUY") and r["entry"]]
    if not px:
        return None
    first = min(px, key=lambda r: pd.Timestamp(r["bar_time"]))
    if slot_of(first["bar_time"]) > CALM_LAST:
        return None
    note = calm_note(daily.close, daily.high, first["entry"])
    return {**first, "script": "SIS", "kind": "CALM BUY", "price": None, "entry": None, "stop_loss": None, "target1": None,
            "target2": None, "note": note} if note else None


class TagBook:
    def __init__(self) -> None:
        self.day: date | None = None
        self.board: Board | None = None
        self.px: dict[tuple[str, int], int] = {}            # (symbol, side) -> first PX / Morning candle
        self.kept: dict[tuple[str, str], dict[str, Any]] = {}

    def _roll(self, today: date) -> None:
        if self.day != today:
            self.day, self.board, self.px, self.kept = today, None, {}, {}

    def note_px(self, today: date, rows: list[dict[str, Any]]) -> None:
        self._roll(today)
        for r in rows:
            sd = 1 if r["kind"].endswith("BUY") else -1 if r["kind"].endswith("SELL") else 0
            if sd and r["script"] in ("PXS1", "MORNING"):
                key = (r["symbol"], sd)
                self.px[key] = min(self.px.get(key, SLOTS), slot_of(r["bar_time"]))

    def build(self, today: date, frames: dict[str, pd.DataFrame], daily: dict[str, Any], vol_avg: dict[str, Any],
              ranks: dict[str, int | None], nifty: pd.DataFrame | None) -> None:
        self._roll(today)
        symbols = sorted(s for s in frames if s in daily and len(daily[s].close) and daily[s].dates[-1] < today)
        arrays = {k: np.full((len(symbols), SLOTS), np.nan) for k in ("open", "high", "low", "close", "volume")}
        for i, s in enumerate(symbols):
            f = frames[s]
            ts = pd.to_datetime(f["ts"])
            slots = ((ts.dt.hour * 60 + ts.dt.minute - 555) // 5).to_numpy()
            ok = (slots >= 0) & (slots < SLOTS)
            for k, a in arrays.items():
                a[i, slots[ok]] = f[k].to_numpy(float)[ok]
        empty = np.full(SLOTS, np.nan)
        self.board = Board(
            symbols, arrays["open"], arrays["high"], arrays["low"], arrays["close"], arrays["volume"],
            np.array([daily[s].close[-1] for s in symbols], float), np.array([daily[s].high[-1] for s in symbols], float),
            np.array([daily[s].low[-1] for s in symbols], float),
            np.array([empty if vol_avg.get(s) is None else vol_avg[s] for s in symbols], float).reshape(len(symbols), SLOTS),
            np.array([np.nan if ranks.get(s) is None else ranks[s] for s in symbols], float), self._nifty(nifty, today))

    @staticmethod
    def _nifty(frame: pd.DataFrame | None, today: date) -> np.ndarray:
        """NIFTY % per slot; the candle that is still running is left out."""
        out = np.full(SLOTS, np.nan)
        if frame is None or frame.empty:
            return out
        ts = pd.to_datetime(frame["ts"])
        before = frame[ts.dt.date < today]
        if before.empty:
            return out
        prev = float(before["close"].iloc[-1])
        closed = frame[(ts.dt.date == today) & (ts + pd.Timedelta(minutes=5) <= pd.Timestamp.now(tz=IST))]
        for t, c in zip(closed["ts"], closed["close"]):
            slot = slot_of(t)
            if 0 <= slot < SLOTS:
                out[slot] = (float(c) / prev - 1) * 100
        return out

    def rows(self, signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """All tag rows of today so far. `signals` = today's confirmed PT signals."""
        b, today = self.board, self.day
        if b is None or today is None or not b.symbols:
            return []
        for t in board_tags(b):
            self.kept.setdefault((t["symbol"], t["kind"]), _row(today, t["symbol"], t["kind"], t["slot"], t["note"], t["entry"], t["stop"], t["t1"]))
        index = {s: i for i, s in enumerate(b.symbols)}
        for s in signals:
            symbol, side = s.get("symbol"), s.get("signal_type")
            stamp = ((s.get("metadata") or {}).get("full_result") or {}).get("timestamp")
            kind = f"PT9 {side}"
            if side not in ("BUY", "SELL") or not stamp or symbol not in index or (symbol, kind) in self.kept:
                continue
            slot, sd = slot_of(stamp), 1 if side == "BUY" else -1
            n = points(b, index[symbol], sd, slot, self.px.get((symbol, sd), SLOTS) <= slot)
            if n is not None:
                self.kept[(symbol, kind)] = _row(today, symbol, kind, slot, f"{n}/9")
        return list(self.kept.values())
