"""Runs the two Pine ports on live 5-minute candles and stores their signals.

Scripts:
  PXS1    -> engine.pxs1_confluence.run_pxs1     (PRIME x S1 Confluence + W)
  MORNING -> engine.morning_prime_s1.run_morning_buy (NSE Morning Movers, BUY side)
  BRAHMOS -> engine.brahmos_v9.run_brahmos       (Brahmos Pro V9, 5m entries until 09:45)
  RT      -> engine.rest_then_run.run_rt         (daily watch MOVE: first 5m close above the watch level)

Flow, per instrument, on every completed 5-minute candle during the session:
  1. Take the instrument's 1-minute bars, aggregate to 5m (complete candles only).
  2. Run both ports over the recent 5m history with the stock's completed-day
     context (DailyContext, built once per day from Upstox daily candles).
  3. Store today's events in `pine_signals`. Writes are idempotent (upsert on the
     table's unique key), so a restart or a missed candle is repaired on the next run.

NIFTY 50 (5m) is fetched over REST and cached for about four minutes. Both ports
use it for the NIFTY-alignment filter on S1.

Nothing here touches the existing 3m engine. Any failure is caught by the caller.
"""
from __future__ import annotations

import math
import queue
import threading
import time
from datetime import date, timedelta
from typing import Any, Callable

import pandas as pd

from worker.tv_data import drop_tv_tail
import requests

from engine.brahmos_v9 import DailyWatch, daily_watch_state, index_roc20, run_brahmos
from engine.morning_prime_s1 import run_morning_buy
from engine.pine_common import IST, DailyContext
from engine.pxs1_confluence import run_pxs1
from engine.rest_then_run import RTWatch, rt_daily_state, run_rt

NIFTY_KEY = "NSE_INDEX|Nifty 50"
NIFTY_CACHE_SECONDS = 240
LOOKBACK_CALENDAR_DAYS = 12      # 5m history given to the ports (warm-up for EMA20/ATR)
SESSION_START = (9, 15)
SESSION_END = (15, 30)


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else x


def _kind_label(event: dict[str, Any]) -> str | None:
    """Map an engine event to the label shown in the dashboard panel.

    Returns None for events we do not store (for example S1_BLOCKED, which is noise).
    """
    kind = event.get("kind")
    side = event.get("side", "BUY")
    if kind == "PRIME":
        return f"PRIME {side}"
    if kind == "S1_SIGNAL":
        return f"S1 {side}"
    if kind == "S1_BUY":
        return "S1 BUY"
    if kind == "TOP_PICK":
        return f"TOP PICK {side}"
    if kind == "BOTH":
        return "BOTH BUY"
    if kind == "EVENING_W":
        return "EVENING_W"
    if kind == "BRAHMOS":
        return f"BRAHMOS {side}"
    if kind == "RT_MOVE":
        return f"RT MOVE {side}"
    return None


def build_rows(script: str, symbol: str, events: list[dict[str, Any]], trade_date: date) -> list[dict[str, Any]]:
    """Turn engine events for one symbol into `pine_signals` rows (today only)."""
    rows: list[dict[str, Any]] = []
    for event in events:
        ts = pd.Timestamp(event["ts"])
        if ts.tzinfo is None:
            ts = ts.tz_localize(IST)
        if ts.date() != trade_date:
            continue
        kind = _kind_label(event)
        if kind is None:
            continue
        note = event.get("note") or event.get("route") or event.get("reasons") or event.get("warnings")
        if script in ("PXS1", "MORNING"):
            # TradingView label parts: "3* W" (stars of the S1 master candle, W = yesterday closed near its high)
            head = " ".join(x for x in (f"{int(event['stars'])}*" if event.get("stars") else "", "W" if event.get("w") else "") if x)
            if head:
                note = f"{head} | {note}" if note else head
        rows.append({
            "trade_date": trade_date.isoformat(),
            "script": script,
            "symbol": symbol,
            "kind": kind,
            "bar_time": ts.isoformat(),
            "price": _num(event.get("entry")),
            "entry": _num(event.get("entry")),
            "stop_loss": _num(event.get("stop")),
            "target1": _num(event.get("t1")),
            "target2": _num(event.get("t2")),
            "note": str(note) if note else None,
        })
    return rows


def _daily_frame(frame: pd.DataFrame) -> pd.DataFrame:
    x = frame.copy()
    x["date"] = pd.to_datetime(x["timestamp"]).dt.date
    return x[["date", "open", "high", "low", "close", "volume"]]


class PineSignalRunner:
    def __init__(
        self,
        store: Any,
        feed_getter: Callable[[], Any],
        aggregate: Callable[[pd.DataFrame, int], pd.DataFrame],
        timeframe_closed: Callable[[pd.Timestamp, int], bool],
        access_token: str,
    ) -> None:
        self.store = store
        self.feed_getter = feed_getter
        self.aggregate = aggregate
        self.timeframe_closed = timeframe_closed
        self.access_token = access_token
        self.daily: dict[str, DailyContext] = {}
        self.brahmos: dict[str, DailyWatch | None] = {}
        self.rt: dict[str, RTWatch | None] = {}
        self._nifty_roc = float('nan')
        self.symbol_map: dict[str, str] = {}
        self._daily_day: date | None = None
        self._daily_busy = False
        self._nifty: pd.DataFrame | None = None
        self._nifty_at: pd.Timestamp | None = None
        self._written: set[tuple] = set()
        self._written_day: date | None = None
        self._nifty_busy = False
        # Supabase writes run on their own thread so a slow network never blocks the feed.
        self._queue: queue.Queue = queue.Queue(maxsize=5000)
        threading.Thread(target=self._writer, daemon=True, name="pine-writer").start()

    def _writer(self) -> None:
        while True:
            rows = self._queue.get()
            try:
                self.store.upsert_pine_signals(rows)
            except Exception as exc:
                print(f"[PINE] write failed, will retry on next candle: {exc!r}")
                for row in rows:
                    self._written.discard((row["trade_date"], row["script"], row["symbol"], row["kind"], row["bar_time"]))
            finally:
                self._queue.task_done()

    # ------------------------------------------------------------------ daily
    def _ensure_daily(self, today: date) -> None:
        if self._daily_day == today or self._daily_busy:
            return
        self._daily_busy = True

        def job() -> None:
            try:
                feed = self.feed_getter()
                histories = feed.get_daily_histories(
                    lookback_days=400, to_date=today - timedelta(days=1)
                )
                contexts: dict[str, DailyContext] = {}
                for key, frame in histories.items():
                    try:
                        contexts[key] = DailyContext(_daily_frame(frame))
                    except Exception as exc:  # one bad stock must not block the rest
                        print(f"[PINE] daily context failed for {key}: {exc!r}")
                brahmos: dict[str, DailyWatch | None] = {}
                for key, ctx in contexts.items():
                    try:
                        brahmos[key] = daily_watch_state(ctx.open, ctx.high, ctx.low, ctx.close)
                    except Exception as exc:
                        print(f"[PINE] brahmos daily state failed for {key}: {exc!r}")
                self.brahmos = brahmos
                rt: dict[str, RTWatch | None] = {}
                for key, ctx in contexts.items():
                    try:
                        rt[key] = rt_daily_state(ctx.open, ctx.high, ctx.low, ctx.close)
                    except Exception as exc:
                        print(f"[PINE] rest-then-run state failed for {key}: {exc!r}")
                self.rt = rt
                self._nifty_roc = self._fetch_nifty_daily_roc(today)
                watching = sum(1 for w in brahmos.values() if w and w.waiting)
                rt_watching = sum(1 for w in rt.values() if w and w.active)
                print(f"[PINE] brahmos watchlist: {watching} stocks, rest-then-run watch: {rt_watching} stocks, "
                      f"NIFTY roc20={self._nifty_roc:.2f}")
                self._publish_watchlists(today, brahmos, rt)
                self.daily = contexts
                self._daily_day = today
                print(f"[PINE] daily context ready for {len(contexts)} instruments")
            except Exception as exc:
                print(f"[PINE] daily history failed: {exc!r}")
            finally:
                self._daily_busy = False

        threading.Thread(target=job, daemon=True, name="pine-daily").start()


    def _publish_watchlists(self, today: date, brahmos: dict, rt: dict) -> None:
        """Write today's Brahmos / Rest-Then-Run setups (kind WATCH) so the dashboard can list them
        before any trigger and can flag every other signal on those stocks."""
        symbols = self.symbol_map or {}
        stamp = pd.Timestamp(today.isoformat() + " 08:00", tz=IST).isoformat()
        rows: list[dict[str, Any]] = []
        for key, w in brahmos.items():
            if not (w and w.waiting) or key not in symbols:
                continue
            rows.append({
                "trade_date": today.isoformat(), "script": "BRAHMOS", "symbol": symbols[key], "kind": "WATCH",
                "bar_time": stamp, "price": _num(w.prev_close), "entry": _num(w.level), "stop_loss": _num(w.low),
                "target1": None, "target2": None, "note": f"Brahmos setup | level {w.level:.2f}",
            })
        for key, w in rt.items():
            if not (w and w.active) or key not in symbols:
                continue
            rows.append({
                "trade_date": today.isoformat(), "script": "RT", "symbol": symbols[key], "kind": "WATCH",
                "bar_time": stamp, "price": None, "entry": _num(w.level), "stop_loss": None,
                "target1": None, "target2": None,
                "note": f"Rest-then-run watch | {w.fresh_kind or 'ACTIVE'} | level {w.level:.2f}",
            })
        for i in range(0, len(rows), 200):
            self._queue.put(rows[i:i + 200])
        print(f"[PINE] watchlist published: {sum(1 for r in rows if r['script']=='BRAHMOS')} Brahmos, "
              f"{sum(1 for r in rows if r['script']=='RT')} RT")

    def _fetch_nifty_daily_roc(self, today: date) -> float:
        """NIFTY 20-day rate of change as of yesterday's close (for the Brahmos RS star)."""
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self.access_token}"}
        encoded = requests.utils.quote(NIFTY_KEY, safe="")
        url = (f"https://api.upstox.com/v3/historical-candle/{encoded}/days/1/"
               f"{(today - timedelta(days=1)).isoformat()}/{(today - timedelta(days=80)).isoformat()}")
        try:
            response = requests.get(url, headers=headers, timeout=15)
            response.raise_for_status()
            candles = sorted(response.json().get("data", {}).get("candles", []), key=lambda c: c[0])
            closes = [float(c[4]) for c in candles if len(c) >= 5]
            return index_roc20(closes) if len(closes) > 20 else float("nan")
        except Exception as exc:
            print(f"[PINE] NIFTY daily fetch failed: {exc!r}")
            return float("nan")

    # ------------------------------------------------------------------ nifty
    def _nifty_5m(self, today: date) -> pd.DataFrame | None:
        now = pd.Timestamp.now(tz=IST)
        stale = not (self._nifty_at and (now - self._nifty_at).total_seconds() < NIFTY_CACHE_SECONDS)
        if stale and not self._nifty_busy:
            self._nifty_busy = True
            threading.Thread(target=self._refresh_nifty, args=(today,), daemon=True, name="pine-nifty").start()
        return self._nifty

    def _refresh_nifty(self, today: date) -> None:
        try:
            self._fetch_nifty(today)
        finally:
            self._nifty_busy = False

    def _fetch_nifty(self, today: date) -> None:
        now = pd.Timestamp.now(tz=IST)
        self._nifty_at = now  # back off for the cache window even if this attempt fails
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self.access_token}"}
        encoded = requests.utils.quote(NIFTY_KEY, safe="")
        from_date = today - timedelta(days=LOOKBACK_CALENDAR_DAYS)
        urls = [
            f"https://api.upstox.com/v3/historical-candle/{encoded}/minutes/5/{(today - timedelta(days=1)).isoformat()}/{from_date.isoformat()}",
            f"https://api.upstox.com/v3/historical-candle/intraday/{encoded}/minutes/5",
        ]
        candles: list[list] = []
        for url in urls:
            try:
                response = requests.get(url, headers=headers, timeout=10)
                response.raise_for_status()
                candles.extend(response.json().get("data", {}).get("candles", []))
            except Exception as exc:
                print(f"[PINE] NIFTY 5m fetch failed ({url.split('/')[-1]}): {exc!r}")
        rows = []
        for c in candles:
            if len(c) < 6:
                continue
            rows.append({
                "ts": pd.to_datetime(c[0], utc=True).tz_convert(IST),
                "open": float(c[1]), "high": float(c[2]), "low": float(c[3]),
                "close": float(c[4]), "volume": float(c[5]),
            })
        if rows:
            self._nifty = pd.DataFrame(rows).drop_duplicates("ts").sort_values("ts").reset_index(drop=True)

    def _emit(self, symbol: str, instrument_key: str, stock: pd.DataFrame, daily: Any, nifty: Any,
              today: date, label: str) -> int:
        """Run every Pine port on this stock's 5m frame and queue today's rows. Returns rows queued."""
        stock = drop_tv_tail(stock, "ts")  # same candle series as the TradingView chart (ends 15:10)
        if nifty is not None:
            nifty = drop_tv_tail(nifty, "ts")
        rows: list[dict[str, Any]] = []
        for script, runner in (("PXS1", run_pxs1), ("MORNING", run_morning_buy)):
            events = runner(stock, daily, nifty)
            rows.extend(build_rows(script, symbol, events, today))
        rows.extend(build_rows("RT", symbol, run_rt(stock, self.rt.get(instrument_key)), today))
        rows.extend(build_rows("BRAHMOS", symbol, run_brahmos(stock, self.brahmos.get(instrument_key), self._nifty_roc), today))

        fresh = []
        for row in rows:
            key = (row["trade_date"], row["script"], row["symbol"], row["kind"], row["bar_time"])
            if key not in self._written:
                fresh.append(row)
        if fresh:
            for row in fresh:
                self._written.add((row["trade_date"], row["script"], row["symbol"], row["kind"], row["bar_time"]))
            try:
                self._queue.put_nowait(fresh)
            except queue.Full:
                print(f"[PINE] write queue full, dropped {len(fresh)} row(s) for {symbol}")
                for row in fresh:
                    self._written.discard((row["trade_date"], row["script"], row["symbol"], row["kind"], row["bar_time"]))
                return 0
            print(f"[PINE] {symbol}: queued {len(fresh)} signal(s) at {label}")
        return len(fresh)

    def backfill_today(self, histories: dict[str, pd.DataFrame], wait_seconds: int = 240) -> int:
        """Replay today's completed 5m candles through every Pine port once.

        The live path only evaluates a candle when it closes. After a (re)start, or after the market
        closed, this rebuilds today's signals from the seeded 1-minute history so every panel is filled.
        The engines are stateful over the whole day, so one pass over the full frame returns all of
        today's events; rows already written are skipped.
        """
        today = pd.Timestamp.now(tz=IST).date()
        self._ensure_daily(today)
        deadline = time.time() + wait_seconds
        while self._daily_day != today and time.time() < deadline:
            time.sleep(2)
        if self._daily_day != today:
            print("[PINE] backfill skipped: daily context not ready")
            return 0
        self._fetch_nifty(today)
        total = 0
        symbols = self.symbol_map or {}
        for key, one_minute in histories.items():
            daily = self.daily.get(key)
            symbol = symbols.get(key)
            if daily is None or symbol is None or one_minute is None or one_minute.empty:
                continue
            try:
                frame = self.aggregate(one_minute, 5)
                if frame.empty:
                    continue
                frame = frame[frame["source_count"] == 5]  # only completed 5m candles
                frame = frame[frame["timestamp"].dt.date >= today - timedelta(days=LOOKBACK_CALENDAR_DAYS)]
                if frame.empty or not (frame["timestamp"].dt.date == today).any():
                    continue
                stock = frame.rename(columns={"timestamp": "ts"})[["ts", "open", "high", "low", "close", "volume"]]
                total += self._emit(symbol, key, stock, daily, self._nifty, today, "backfill")
            except Exception as exc:
                print(f"[PINE] backfill failed for {symbol}: {exc!r}")
        print(f"[PINE] backfill done: {total} row(s) queued from today's history")
        return total

    # ------------------------------------------------------------------ main
    def on_minute(self, symbol: str, instrument_key: str, one_minute: pd.DataFrame,
                  completed_1m_ts: pd.Timestamp) -> None:
        now = pd.Timestamp.now(tz=IST)
        today = now.date()
        self._ensure_daily(today)
        if self._written_day != today:
            self._written = set()
            self._written_day = today

        start = completed_1m_ts.replace(hour=SESSION_START[0], minute=SESSION_START[1], second=0, microsecond=0)
        end = completed_1m_ts.replace(hour=SESSION_END[0], minute=SESSION_END[1], second=0, microsecond=0)
        if not (start <= completed_1m_ts <= end):
            return
        if not self.timeframe_closed(completed_1m_ts, 5):
            return

        daily = self.daily.get(instrument_key)
        if daily is None:
            return

        frame = self.aggregate(one_minute, 5)
        if frame.empty:
            return
        last = frame.iloc[-1]
        # The newest 5m candle must be complete and end at this 1m bar.
        if int(last["source_count"]) != 5 or pd.Timestamp(last["timestamp"]) + pd.Timedelta(minutes=4) != completed_1m_ts:
            return

        frame = frame[frame["timestamp"].dt.date >= today - timedelta(days=LOOKBACK_CALENDAR_DAYS)]
        stock = frame.rename(columns={"timestamp": "ts"})[["ts", "open", "high", "low", "close", "volume"]]
        nifty = self._nifty_5m(today)

        self._emit(symbol, instrument_key, stock, daily, nifty, today, f"{completed_1m_ts:%H:%M}")
