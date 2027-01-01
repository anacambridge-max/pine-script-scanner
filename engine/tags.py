"""Nishan (tags) jo signal ko badalte nahi: PAKKA, TOP 3 + VOL (SELL), CALM aur 9 point score.

Backtest: 224 F&O stocks, April-December 2026, 0.06% kharcha + slippage (entry 0.02%, stop 0.05%).
  PAKKA        93 trade, 58% jeet, +0.23R   (1R par SL cost par, phir 1R trail, 15:15)
  TOP 3 + VOL  SELL 173 trade, 55%, +0.08R  (April-September me minus, October-December me plus)
  CALM         sirf tag; PX ke BUY par, Akash ke Combined V3 par nahi
  9 point      0-3 kamzor (-0.10R); upar ke score ka fayda pakka nahi
Sab kuch sirf band ho chuki candle se. `slot` = 5m candle ka number, 0 = 09:15 (09:20 par band).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

SLOTS = 75
PAKKA_LAST = 5            # 09:40 wali candle, 09:45 par band
TOP3_SLOT = 1             # 09:25 par
VOL_X = 5.0
LEAD = {1: (5.0, 4.0), -1: (4.5, 3.5)}     # NIFTY se aage %: (09:20 par, uske baad)
MOVER_VOL = 1.5
NEAR_BAND = 9.6
MIN_RISK, MAX_RISK = 0.006, 0.025
COVERAGE = 0.97
SLIP_ENTRY, SLIP_STOP = 0.0002, 0.0005


@dataclass
class Board:
    """Aaj ka poora universe. Arrays: stock x slot; jo candle abhi nahi aayi wo NaN."""
    symbols: list[str]
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    pc: np.ndarray           # kal ka close
    pdh: np.ndarray
    pdl: np.ndarray
    vol_avg: np.ndarray      # pichhle 10 din ka us slot tak ka ausat kul volume
    rank: np.ndarray         # 09:15 volume number (1 = sabse zyada), NaN = pata nahi
    nifty: np.ndarray        # NIFTY ka % kal ke close se, har slot par

    def __post_init__(self) -> None:
        with np.errstate(all="ignore"):
            self.chg = (self.c / self.pc[:, None] - 1) * 100
            self.vol_x = np.cumsum(self.v, 1) / self.vol_avg         # beech ki candle na ho to aage NaN
            tp = (self.h + self.l + self.c) / 3
            self.vwap = np.cumsum(tp * self.v, 1) / np.cumsum(self.v, 1)

    def covered(self, slot: int) -> bool:
        """Itne stocks ki candle aa gayi ki rank par bharosa ho."""
        return bool(np.isfinite(self.chg[:, slot]).sum() >= COVERAGE * max(1, len(self.symbols)))


def _side(b: Board, i: int, sd: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]:
    if sd > 0:
        return b.o[i], b.h[i], b.l[i], b.c[i], b.pdh[i]
    return -b.o[i], -b.l[i], -b.h[i], -b.c[i], -b.pdl[i]


def _levels(close: float, stop: float, sd: int) -> tuple[float, float, float, float]:
    """(entry, stop, 1R, risk) asli bhaav me; risk 0.6% se 2.5% ke beech."""
    risk = float(np.clip((close - stop) / abs(close), MIN_RISK, MAX_RISK))
    r = risk * abs(close)
    return close * sd, (close - r) * sd, (close + r) * sd, risk


def mover_slot(b: Board, i: int) -> int | None:
    """Morning Movers BUY, 09:25-09:45: pehli baar pehli candle ke high ke upar close."""
    for k in range(1, PAKKA_LAST + 1):
        if not np.isfinite(b.c[i, k]) or b.l[i, 1:k + 1].min() < b.l[i, 0]:
            return None
        if b.c[i, k] > b.h[i, 0]:
            return k if b.nifty[k] > 0 and b.vol_x[i, k] >= MOVER_VOL else None
    return None


def pakka(b: Board, i: int, sd: int) -> dict[str, Any] | None:
    o, h, l, c, level = _side(b, i, sd)
    if not (c[0] > o[0] and b.vol_x[i, 0] >= VOL_X):
        return None
    lead = (b.chg[i] - b.nifty) * sd
    first = None
    for k in range(PAKKA_LAST + 1):
        if not (np.isfinite(c[k]) and np.isfinite(lead[k])):
            return None                       # candle ya NIFTY abhi nahi: agli baar
        if lead[k] >= LEAD[sd][0 if k == 0 else 1] and (k == 0 or (c[k] > h[0] and l[:k + 1].min() >= l[0])):
            first = k
            break
    if first is None:
        return None
    if sd > 0:
        second = mover_slot(b, i)
    else:
        second = 1 if c[1] > o[1] and c[0] > level and c[1] > level else None
    if second is None:
        return None
    k = max(first, second)
    if not np.isfinite(lead[k]) or abs(b.chg[i, k]) >= NEAR_BAND:
        return None
    low = l[:k + 1].min()
    entry, stop, t1, risk = _levels(c[k], low - abs(low) * 0.001, sd)
    return {"kind": f"PAKKA {'BUY' if sd > 0 else 'SELL'}", "symbol": b.symbols[i], "slot": k, "entry": entry, "stop": stop, "t1": t1,
            "note": f"NIFTY se {abs(lead[k]):.1f}% {'aage' if sd > 0 else 'peeche'} · vol {b.vol_x[i, 0]:.1f}x · risk {risk * 100:.2f}%"}


def top3_sell(b: Board) -> list[dict[str, Any]]:
    k = TOP3_SLOT
    if not b.covered(k):
        return []
    out = []
    for i in np.argsort(np.where(np.isfinite(b.chg[:, k]), b.chg[:, k], 99.0), kind="stable")[:3]:
        high, low = b.h[i, :k + 1].max(), b.l[i, :k + 1].min()
        if not (b.rank[i] <= 20 and high > low and (b.c[i, k] - low) / (high - low) <= 0.2):
            continue
        entry, stop, t1, risk = _levels(-b.c[i, k], -high * 1.001, -1)
        out.append({"kind": "TOP3 SELL", "symbol": b.symbols[i], "slot": k, "entry": entry, "stop": stop, "t1": t1,
                    "note": f"{b.chg[i, k]:+.1f}% · rank {int(b.rank[i])} · risk {risk * 100:.2f}%"})
    return out


def points(b: Board, i: int, sd: int, slot: int, px_ok: bool) -> int | None:
    """9 point score us candle par. None = NIFTY ya zyada tar stocks ka data abhi nahi."""
    if not 0 <= slot < SLOTS or not b.covered(slot) or not np.isfinite(b.nifty[slot]) or not np.isfinite(b.chg[i, slot]):
        return None
    chg = b.chg[:, slot]
    lead = (chg[i] - b.nifty[slot]) * sd
    vol = b.vol_x[:, slot]
    valid = np.isfinite(chg)
    return int(sum(lead >= x for x in (2, 3, 4)) + (vol[i] >= 2) + (np.isfinite(vol[i]) and (vol > vol[i]).sum() < 20)
               + ((chg[valid] * sd > chg[i] * sd).sum() < 5) + bool(px_ok) + ((chg[valid] * sd > 0).mean() > 0.5)
               + ((b.c[i, slot] - b.vwap[i, slot]) * sd > 0))


def board_tags(b: Board) -> list[dict[str, Any]]:
    out = [t for i in range(len(b.symbols)) for sd in (1, -1) if (t := pakka(b, i, sd))]
    return out + top3_sell(b)


def calm_note(closes: np.ndarray, highs: np.ndarray, entry: float) -> str | None:
    """BUY signal calm breakout hai? closes/highs = pichhle pure din (aaj nahi)."""
    if len(closes) < 60:
        return None

    def ema(n: int) -> float:
        x, a = float(closes[0]), 2 / (n + 1)
        for v in closes[1:]:
            x += a * (float(v) - x)
        return x

    day = (closes[-1] / closes[-2] - 1) * 100
    if ema(20) > ema(50) and entry > highs[-20:].max() and day < 0.5:
        return f"trend upar · 20 din ka high toota · kal {day:+.1f}%"
    return None
