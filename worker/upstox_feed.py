from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Callable
import time
import threading

import pandas as pd
import requests


class UpstoxV3Feed:
    """Upstox V3 full-feed adapter with lightweight completed 1-minute candle emission."""

    def __init__(self, access_token: str, instrument_keys: list[str]):
        try:
            import upstox_client
        except ImportError as exc:
            raise RuntimeError("Install upstox-python-sdk before starting the live worker") from exc

        self._sdk = upstox_client
        self.access_token = access_token
        self.instrument_keys = list(instrument_keys)
        self._callbacks: list[Callable[[str, pd.DataFrame], None]] = []
        self._bars: dict[str, dict[pd.Timestamp, dict[str, float]]] = defaultdict(dict)

        self._live_started: set[str] = set()
        self._last_live_ts: dict[str, pd.Timestamp] = {}
        self._last_emitted_ts: dict[str, pd.Timestamp] = {}
        # Candles fetched for a gap; only the websocket thread writes them into _bars (see _merge_filled).
        self._filled: dict[str, dict[pd.Timestamp, dict[str, float]]] = {}
        self._message_count = 0
        # Latest price per instrument: the close of the newest 1-minute candle seen.
        self.latest_price: dict[str, tuple[float, pd.Timestamp]] = {}
        self.last_data_at = 0.0
        self.last_message_at = 0.0
        self.connected_at = 0.0
        self._last_message_log = 0.0
        self._closed = threading.Event()

        self.streamer = self._build_streamer()

    def _build_streamer(self):
        cfg = self._sdk.Configuration()
        cfg.access_token = self.access_token
        # Follow Upstox's documented V3 pattern: create the streamer first
        # and explicitly subscribe inside the open callback. This guarantees
        # the post-authentication subscription request is actually sent.
        streamer = self._sdk.MarketDataStreamerV3(
            self._sdk.ApiClient(cfg), [], "full"
        )

        # Keep reconnect ownership in ScannerWorker. The SDK's internal
        # reconnect thread can overlap with our worker-level rebuilds and
        # create multiple concurrent websocket handshakes. Upstox currently
        # allows only 2 normal websocket connections per user.
        streamer.auto_reconnect(False)

        streamer.on("open", self._on_open)
        streamer.on("message", self._on_message)
        streamer.on("error", self._on_error)
        streamer.on("close", self._on_close)
        return streamer

    def rebuild_streamer(self) -> None:
        self.last_data_at = 0.0
        try:
            self.streamer.disconnect()
        except Exception:
            pass
        self.streamer = self._build_streamer()

    def on_bar(self, callback: Callable[[str, pd.DataFrame], None]) -> None:
        self._callbacks.append(callback)

    def _on_open(self, *_args: Any) -> None:
        self._closed.clear()
        self.connected_at = time.time()
        print(
            f"Upstox V3 WebSocket connected; subscribing "
            f"{len(self.instrument_keys)} instruments..."
        )
        try:
            self.streamer.subscribe(self.instrument_keys, "full")
            print(f"Upstox V3 subscription sent: {len(self.instrument_keys)} instruments")
        except Exception as exc:
            print(f"Upstox V3 subscription error: {exc}")
            try:
                self.streamer.disconnect()
            except Exception:
                pass

    def _on_error(self, error: Any) -> None:
        print(f"Upstox V3 WebSocket error: {error}")

    def _on_close(self, *_args: Any) -> None:
        self._closed.set()
        print("Upstox V3 WebSocket closed")

    @staticmethod
    def _find_market_ff(feed: dict[str, Any]) -> dict[str, Any] | None:
        full = feed.get("fullFeed") or feed.get("ff") or feed.get("full_feed")
        if not full:
            return None
        return full.get("marketFF") or full.get("market_ff")

    @staticmethod
    def _extract_latest_i1(market_ff: dict[str, Any]) -> dict[str, Any] | None:
        ohlc = (market_ff.get("marketOHLC") or {}).get("ohlc") or []
        candles = [
            c for c in ohlc
            if c.get("interval") == "I1" and c.get("ts") is not None
        ]
        if not candles:
            return None
        # Upstox can send both current and previous I1 candles. Select by ts,
        # never by array position.
        return max(candles, key=lambda c: int(c["ts"]))

    def _on_message(self, message: dict[str, Any]) -> None:
        self._message_count += 1
        self.last_message_at = time.time()
        self._merge_filled()

        for instrument_key, feed in (message.get("feeds") or {}).items():
            market_ff = self._find_market_ff(feed)
            if not market_ff:
                continue

            candle = self._extract_latest_i1(market_ff)
            if not candle:
                continue

            ts = pd.to_datetime(
                int(candle["ts"]), unit="ms", utc=True
            ).tz_convert("Asia/Kolkata")

            if abs((pd.Timestamp.now(tz="Asia/Kolkata") - ts).total_seconds()) <= 120:
                self.last_data_at = time.time()

            self.latest_price[instrument_key] = (float(candle["close"]), ts)

            self._bars[instrument_key][ts] = {
                "timestamp": ts,
                "open": float(candle["open"]),
                "high": float(candle["high"]),
                "low": float(candle["low"]),
                "close": float(candle["close"]),
                "volume": float(candle.get("vol", candle.get("volume", 0))),
            }

            # The first live snapshot establishes the current candle. Do not
            # emit the previous session's last candle as a new live bar.
            if instrument_key not in self._live_started:
                self._live_started.add(instrument_key)
                self._last_live_ts[instrument_key] = ts
                self._last_emitted_ts[instrument_key] = max(
                    (x for x in self._bars[instrument_key] if x < ts),
                    default=ts,
                )
                continue

            previous_live_ts = self._last_live_ts[instrument_key]
            if ts <= previous_live_ts:
                continue

            # A new minute is now visible, so the preceding minute is closed.
            # Emit each newly completed candle once. Heavy Pandas/engine work
            # therefore runs at most once per instrument per minute, not once
            # per websocket tick.
            completed = sorted(
                x for x in self._bars[instrument_key]
                if self._last_emitted_ts[instrument_key] < x < ts
            )

            for completed_ts in completed:
                frame = pd.DataFrame(
                    [
                        row
                        for row_ts, row in self._bars[instrument_key].items()
                        if row_ts <= completed_ts
                    ]
                ).sort_values("timestamp").reset_index(drop=True)

                for callback in self._callbacks:
                    callback(instrument_key, frame)

                self._last_emitted_ts[instrument_key] = completed_ts

            self._last_live_ts[instrument_key] = ts

        # Print a compact feed-health line every 30 seconds instead of dumping
        # every websocket message to the terminal.
        now = time.time()
        if now - self._last_message_log >= 30:
            self._last_message_log = now
            print(
                f"[FEED] messages={self._message_count} "
                f"instruments_with_data={len(self._live_started)}"
            )

    # ------------------------------------------------------------------ gaps (Mac asleep, network lost)
    def session_gap(self, now: pd.Timestamp | None = None) -> list[pd.Timestamp]:
        """Closed minutes of today that most instruments do not have. The newest 3 minutes may still be on their way."""
        now = now or pd.Timestamp.now(tz="Asia/Kolkata")
        start = now.replace(hour=9, minute=15, second=0, microsecond=0, nanosecond=0)
        end = min(now.floor("min") - pd.Timedelta(minutes=3), start + pd.Timedelta(minutes=374))
        if end < start:
            return []
        books = [self._bars.get(key, {}) for key in self.instrument_keys]
        return [m for m in pd.date_range(start, end, freq="min") if 2 * sum(m in b for b in books) < len(books)]

    def _fetch_minutes(self, instrument_key: str, now: pd.Timestamp, days: int) -> dict[pd.Timestamp, dict[str, float]]:
        """Today's closed 1-minute candles plus the last few days, for one instrument."""
        encoded = requests.utils.quote(instrument_key, safe="")
        base = "https://api.upstox.com/v3/historical-candle"
        today, yesterday = now.date(), now.date() - timedelta(days=1)
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self.access_token}"}
        cutoff, out = now.floor("min"), {}
        for url in (f"{base}/intraday/{encoded}/minutes/1",
                    f"{base}/{encoded}/minutes/1/{yesterday}/{today - timedelta(days=days)}"):
            for attempt in range(4):
                response = requests.get(url, headers=headers, timeout=20)
                if response.status_code != 429:
                    break
                time.sleep(2 * (attempt + 1))
            response.raise_for_status()
            for c in response.json().get("data", {}).get("candles", []):
                ts = pd.to_datetime(c[0], utc=True).tz_convert("Asia/Kolkata") if len(c) >= 6 else None
                if ts is not None and ts < cutoff:
                    out[ts] = {"timestamp": ts, "open": float(c[1]), "high": float(c[2]), "low": float(c[3]),
                               "close": float(c[4]), "volume": float(c[5])}
        return out

    def fill_gap(self, now: pd.Timestamp | None = None, days: int = 5) -> int:
        """Fetch the missing candles. Returns how many instruments got today's data."""
        now = now or pd.Timestamp.now(tz="Asia/Kolkata")

        def job(key: str) -> int:
            try:
                bars = self._fetch_minutes(key, now, days)
            except Exception as exc:
                print(f"[GAP] {key}: {type(exc).__name__}")
                return 0
            if not any(ts.date() == now.date() for ts in bars):
                return 0
            self._filled[key] = bars
            return 1

        with ThreadPoolExecutor(max_workers=4) as pool:
            return sum(pool.map(job, self.instrument_keys))

    def _merge_filled(self) -> None:
        """Websocket thread only, so no other loop sees a book change under it."""
        while self._filled:
            key, bars = self._filled.popitem()
            book = self._bars[key]
            newest = max(bars)
            for ts, bar in bars.items():
                if ts < newest or ts not in book:   # the newest fetched minute may be younger than the live one
                    book[ts] = bar
            # Old minutes are replayed by the worker. Do not emit them one by one here: each would be dropped as stale.
            old = pd.Timestamp.now(tz="Asia/Kolkata") - pd.Timedelta(seconds=180)
            if key in self._last_emitted_ts:
                self._last_emitted_ts[key] = max(self._last_emitted_ts[key], min(newest, old))

    def seed_history(self, days: int = 60) -> None:
        """Seed 1-minute history using safe <=28-day API chunks.

        The live 3M engine only needs the previous trading session plus the
        current session, so the worker can bootstrap a small minute history at
        the open. Longer daily history is fetched separately for watchlists.
        """
        to_date = date.today()
        from_date = to_date - timedelta(days=max(days, 2))
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }

        for index, instrument_key in enumerate(self.instrument_keys):
            encoded = requests.utils.quote(instrument_key, safe="")
            chunk_to = to_date
            try:
                while chunk_to >= from_date:
                    chunk_from = max(from_date, chunk_to - timedelta(days=27))
                    url = (
                        f"https://api.upstox.com/v3/historical-candle/{encoded}/minutes/1/"
                        f"{chunk_to.isoformat()}/{chunk_from.isoformat()}"
                    )
                    response = requests.get(url, headers=headers, timeout=30)
                    response.raise_for_status()
                    candles = response.json().get("data", {}).get("candles", [])
                    for c in candles:
                        if len(c) < 6:
                            continue
                        ts = pd.to_datetime(c[0], utc=True).tz_convert("Asia/Kolkata")
                        self._bars[instrument_key][ts] = {
                            "timestamp": ts,
                            "open": float(c[1]),
                            "high": float(c[2]),
                            "low": float(c[3]),
                            "close": float(c[4]),
                            "volume": float(c[5]),
                        }
                    chunk_to = chunk_from - timedelta(days=1)

                if (index + 1) % 25 == 0:
                    print(f"Historical seed: {index + 1}/{len(self.instrument_keys)}")
            except Exception as exc:
                print(f"Historical seed failed for {instrument_key}: {exc}")

    def seed_current_session(self, now: pd.Timestamp | None = None) -> None:
        """Backfill today's closed 1-minute bars when the worker starts late.

        Upstox's dated historical endpoint excludes today's session. The
        separate intraday endpoint is required after the market opens.
        """
        now = now or pd.Timestamp.now(tz="Asia/Kolkata")
        if now.weekday() >= 5 or (now.hour, now.minute) < (9, 16):
            return
        cutoff = now.floor("min")
        session_start = now.replace(hour=9, minute=15, second=0, microsecond=0)
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self.access_token}"}
        loaded, failed = 0, 0
        for instrument_key in self.instrument_keys:
            encoded = requests.utils.quote(instrument_key, safe="")
            url = f"https://api.upstox.com/v3/historical-candle/intraday/{encoded}/minutes/1"
            try:
                response = requests.get(url, headers=headers, timeout=15)
                response.raise_for_status()
                count = 0
                for candle in response.json().get("data", {}).get("candles", []):
                    if len(candle) < 6:
                        continue
                    ts = pd.to_datetime(candle[0], utc=True).tz_convert("Asia/Kolkata")
                    if ts.date() != now.date() or ts < session_start or ts >= cutoff:
                        continue
                    self._bars[instrument_key][ts] = {
                        "timestamp": ts, "open": float(candle[1]), "high": float(candle[2]),
                        "low": float(candle[3]), "close": float(candle[4]), "volume": float(candle[5]),
                    }
                    count += 1
                loaded += bool(count)
            except Exception:
                failed += 1
        print(f"[INTRADAY BACKFILL] {loaded}/{len(self.instrument_keys)} instruments; failed={failed}")

    def get_daily_histories(
        self,
        lookback_days: int = 60,
        to_date: date | None = None,
    ) -> dict[str, pd.DataFrame]:
        """Fetch compact daily OHLCV history for the pre-open hot-stock scan.

        Upstox V3 supports daily candles with long historical ranges, so the
        morning scanner does not need to wait for the much heavier 1-minute
        seed. This keeps the pre-open news/technical scan independent from the
        live engine's minute-history bootstrap.
        """
        to_date = to_date or (date.today() - timedelta(days=1))
        from_date = to_date - timedelta(days=max(lookback_days, 30))
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }
        histories: dict[str, pd.DataFrame] = {}

        for index, instrument_key in enumerate(self.instrument_keys):
            encoded = requests.utils.quote(instrument_key, safe="")
            url = (
                f"https://api.upstox.com/v3/historical-candle/{encoded}/days/1/"
                f"{to_date.isoformat()}/{from_date.isoformat()}"
            )
            try:
                response = requests.get(url, headers=headers, timeout=20)
                response.raise_for_status()
                candles = response.json().get("data", {}).get("candles", [])
                rows = []
                for c in candles:
                    if len(c) < 6:
                        continue
                    ts = pd.to_datetime(c[0], utc=True).tz_convert("Asia/Kolkata")
                    rows.append({
                        "timestamp": ts,
                        "open": float(c[1]),
                        "high": float(c[2]),
                        "low": float(c[3]),
                        "close": float(c[4]),
                        "volume": float(c[5]),
                    })
                if rows:
                    histories[instrument_key] = (
                        pd.DataFrame(rows)
                        .sort_values("timestamp")
                        .reset_index(drop=True)
                    )
                if (index + 1) % 25 == 0:
                    print(f"Morning daily seed: {index + 1}/{len(self.instrument_keys)}")
            except Exception as exc:
                print(f"Morning daily history failed for {instrument_key}: {exc}")

        print(
            f"[MORNING] Daily history ready for {len(histories)}/"
            f"{len(self.instrument_keys)} instruments"
        )
        return histories

    def get_histories(self) -> dict[str, pd.DataFrame]:
        """Return a snapshot of seeded/live 1-minute histories for analysis."""
        return {
            key: pd.DataFrame(list(rows.values())).sort_values("timestamp").reset_index(drop=True)
            for key, rows in self._bars.items()
            if rows
        }

    def refresh_today_history(self) -> int:
        """Refresh the current trading day's 1-minute candles from Upstox V3.

        This is used after the market close so the D-1 scanner has a complete
        current-session dataset even if the websocket stopped emitting after
        the final live minute.
        """
        today = date.today()
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }
        refreshed = 0

        for instrument_key in self.instrument_keys:
            encoded = requests.utils.quote(instrument_key, safe="")
            url = (
                "https://api.upstox.com/v3/historical-candle/intraday/"
                f"{encoded}/minutes/1"
            )
            try:
                response = requests.get(url, headers=headers, timeout=20)
                response.raise_for_status()
                candles = response.json().get("data", {}).get("candles", [])
                for c in candles:
                    if len(c) < 6:
                        continue
                    ts = pd.to_datetime(c[0], utc=True).tz_convert("Asia/Kolkata")
                    if ts.date() != today:
                        continue
                    self._bars[instrument_key][ts] = {
                        "timestamp": ts,
                        "open": float(c[1]),
                        "high": float(c[2]),
                        "low": float(c[3]),
                        "close": float(c[4]),
                        "volume": float(c[5]),
                    }
                refreshed += 1
            except Exception as exc:
                print(f"[D-1 REFRESH WARNING] {instrument_key}: {exc}")

        print(
            f"[D-1] refreshed today's 1-minute history for "
            f"{refreshed}/{len(self.instrument_keys)} instruments"
        )
        return refreshed

    def connect(self) -> None:
        self._closed.clear()
        self.streamer.connect()

    def force_close(self) -> None:
        """Drop a connection that looks open but delivers nothing.

        The SDK does not always raise a close event for a silently dead socket,
        so release the waiter ourselves; ScannerWorker then rebuilds the streamer.
        """
        try:
            self.streamer.disconnect()
        except Exception:
            pass
        self._closed.set()

    def wait_until_closed(self, timeout: float = 3600) -> bool:
        """Wait while the SDK owns the active websocket connection."""
        return self._closed.wait(timeout)
