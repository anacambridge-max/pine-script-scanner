"""Prime Scanner - standalone desktop app.

One process does everything:
  * the live scanner worker (Upstox feed -> engine -> Supabase) runs in a
    background thread,
  * the dashboard opens in its own window (pywebview), not in a browser.

All runtime files (settings, database, log) live in
``~/Library/Application Support/Prime Scanner`` - no project folder needed.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

APP_NAME = "Prime Scanner"
DEFAULT_DASHBOARD_URL = "https://pine-script-scanner.vercel.app"

# APP_HOME must be set before any worker module reads its paths.
APP_HOME = Path(os.getenv("APP_HOME") or Path.home() / "Library" / "Application Support" / APP_NAME)
APP_HOME.mkdir(parents=True, exist_ok=True)
(APP_HOME / "data").mkdir(parents=True, exist_ok=True)
os.environ["APP_HOME"] = str(APP_HOME)
os.chdir(APP_HOME)

RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
ENV_FILE = APP_HOME / ".env"
LOG_FILE = APP_HOME / "scanner-app.log"
REQUIRED_KEYS = ("UPSTOX_ACCESS_TOKEN", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")

ENV_TEMPLATE = """# Prime Scanner settings. Save, then use menu Scanner > Restart Worker.
UPSTOX_ACCESS_TOKEN=
SUPABASE_URL=
SUPABASE_SERVICE_ROLE_KEY=
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
"""


# ---------------------------------------------------------------- logging
def setup_logging() -> None:
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 5_000_000:
            LOG_FILE.replace(LOG_FILE.with_suffix(".log.1"))
    except OSError:
        pass
    stream = open(LOG_FILE, "a", buffering=1, encoding="utf-8")
    sys.stdout = stream
    sys.stderr = stream
    print(f"\n===== {APP_NAME} start {time.strftime('%Y-%m-%d %H:%M:%S')} =====")


# ---------------------------------------------------------------- settings
def seed_settings() -> None:
    """Copy bundled seed.env into APP_HOME/.env on first run, or when the app
    was rebuilt with a different seed.env (e.g. a new Upstox token)."""
    seed = RESOURCE_DIR / "seed.env"
    marker = APP_HOME / ".seed_hash"
    if seed.exists():
        digest = hashlib.sha256(seed.read_bytes()).hexdigest()
        old = marker.read_text().strip() if marker.exists() else ""
        if not ENV_FILE.exists() or digest != old:
            shutil.copyfile(seed, ENV_FILE)
            marker.write_text(digest)
            print("[APP] settings seeded from bundled seed.env")
    if not ENV_FILE.exists():
        ENV_FILE.write_text(ENV_TEMPLATE)
    os.chmod(ENV_FILE, 0o600)


def load_env() -> None:
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ[key.strip()] = value


def missing_settings() -> list[str]:
    return [k for k in REQUIRED_KEYS if not os.getenv(k)]


# ---------------------------------------------------------------- guards
def take_single_instance_lock():
    handle = open(APP_HOME / "app.lock", "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return handle


def other_worker_running() -> bool:
    """A worker started from Terminal / the old app would fight for the same
    Upstox feed connection."""
    try:
        out = subprocess.run(["pgrep", "-f", "worker.scanner_worker"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return False
    return any(p.strip() and int(p) != os.getpid() for p in out.split())


# ---------------------------------------------------------------- worker
class WorkerThread:
    def __init__(self) -> None:
        self.worker = None
        self.quitting = False
        self.restart_requested = False
        self.thread = threading.Thread(target=self._loop, name="scanner-worker", daemon=True)

    def start(self) -> None:
        # ScannerWorker.run() installs SIGINT/SIGTERM handlers, which Python only
        # allows on the main thread. Skip them here; the app stops the worker itself.
        real = signal.signal

        def safe_signal(sig, handler):
            if threading.current_thread() is threading.main_thread():
                return real(sig, handler)
            return None

        signal.signal = safe_signal
        self.thread.start()

    def _loop(self) -> None:
        from worker.scanner_worker import ScannerWorker

        while not self.quitting:
            self.restart_requested = False
            try:
                load_env()
                self.worker = ScannerWorker()
                self.worker.run()
                print("[APP] worker stopped")
            except Exception:
                print("[APP] worker crashed:\n" + traceback.format_exc())
            finally:
                self.worker = None
            if self.quitting:
                break
            if not self.restart_requested:
                for _ in range(30):  # crash: wait 30s before retrying
                    if self.quitting or self.restart_requested:
                        break
                    time.sleep(1)

    def restart(self) -> None:
        self.restart_requested = True
        self._stop_current()

    def _stop_current(self) -> None:
        w = self.worker
        if w is not None:
            try:
                w.stop()
            except Exception:
                pass

    def shutdown(self) -> None:
        self.quitting = True
        self._stop_current()


# ---------------------------------------------------------------- window
def notice_page(title: str, body: str) -> str:
    return f"""<html><body style="font-family:-apple-system,sans-serif;background:#0b1020;color:#e8ecf5;
    display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
    <div style="max-width:560px;line-height:1.55"><h2>{title}</h2><p>{body}</p></div></body></html>"""


def selftest() -> None:
    """Run by build_app.sh on the finished bundle: proves every module is inside."""
    import json
    import pandas, numpy, pytz, requests  # noqa: F401
    import upstox_client  # noqa: F401
    import webview  # noqa: F401
    import engine  # noqa: F401
    import worker.scanner_worker  # noqa: F401
    from worker.hot_news_core import load_aliases
    assert load_aliases() is not None
    for name in ("stock_aliases.json", "hot_stock_exclusions.json"):
        json.loads((RESOURCE_DIR / "worker" / name).read_text(encoding="utf-8"))
    print("SELFTEST OK")


class ExportApi:
    """Called from the dashboard's Excel buttons. The app window (WKWebView) cannot save file downloads
    by itself, so the file is fetched here and saved to ~/Downloads."""

    def __init__(self, dashboard_url: str) -> None:
        self.base = dashboard_url.rstrip("/")

    def telegram(self, key: str, text: str) -> dict:
        """Send one Telegram message for the dashboard alerts (FINAL BUY / TOP BUY / ALIGNED), once per key per day."""
        import json
        try:
            from worker.telegram import send_text
            store = APP_HOME / "data" / "telegram_sent.json"
            today = time.strftime("%Y-%m-%d")
            try:
                data = json.loads(store.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            sent = [k for k in data.get("keys", []) if k.startswith(today)] if data.get("day") == today else []
            if key in sent:
                return {"ok": True, "sent": False}
            if not send_text(str(text)[:3500]):
                return {"ok": False, "error": "Telegram bot is not configured in .env"}
            sent.append(key)
            store.write_text(json.dumps({"day": today, "keys": sent}), encoding="utf-8")
            print(f"[APP] Telegram sent: {key}")
            return {"ok": True, "sent": True}
        except Exception as exc:
            print(f"[APP] Telegram failed: {exc!r}")
            return {"ok": False, "error": str(exc)[:200]}

    def save_export(self, days: str = "1") -> dict:
        import re
        import requests
        days = days if days == "all" or str(days).isdigit() else "1"
        try:
            response = requests.get(f"{self.base}/api/export", params={"days": days}, timeout=120)
            if response.status_code != 200:
                return {"ok": False, "error": f"dashboard answered {response.status_code}: {response.text[:200]}"}
            match = re.search(r'filename="([^"]+)"', response.headers.get("Content-Disposition", ""))
            name = match.group(1) if match else f"scanner-signals-{time.strftime('%Y-%m-%d')}.xlsx"
            target_dir = Path.home() / "Downloads"
            target_dir.mkdir(parents=True, exist_ok=True)
            path = target_dir / name
            path.write_bytes(response.content)
            subprocess.Popen(["open", "-R", str(path)])
            print(f"[APP] Excel saved: {path}")
            return {"ok": True, "path": str(path)}
        except Exception as exc:  # shown in the dashboard
            print(f"[APP] Excel export failed: {exc!r}")
            return {"ok": False, "error": str(exc)[:200]}


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    setup_logging()
    lock = take_single_instance_lock()
    seed_settings()
    load_env()

    import webview  # imported late so a missing pywebview shows in the log

    if lock is None:
        window = webview.create_window(APP_NAME, html=notice_page(
            "Already running", f"{APP_NAME} is already open. Close the other window first."))
        webview.start()
        return

    url = os.getenv("DASHBOARD_URL") or DEFAULT_DASHBOARD_URL
    export_api = ExportApi(url)
    runner = WorkerThread()
    problem = ""
    missing = missing_settings()
    if missing:
        problem = "Settings missing: " + ", ".join(missing) + ". Use menu Scanner > Edit Settings, then Restart Worker."
    elif other_worker_running():
        problem = ("Another scanner worker is running (Terminal or the old app). Stop it, "
                   "then use menu Scanner > Restart Worker, otherwise Upstox rejects the second connection.")
    else:
        runner.start()
        try:
            subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
        except Exception:
            pass
    if problem:
        print("[APP] " + problem)

    if problem:
        window = webview.create_window(APP_NAME, html=notice_page(APP_NAME + " needs attention", problem),
                                       width=1360, height=880, min_size=(900, 600))
    else:
        window = webview.create_window(APP_NAME, url=url, width=1360, height=880, min_size=(900, 600), js_api=export_api)

    def restart_worker() -> None:
        load_env()
        if missing_settings():
            return
        if runner.thread.is_alive():
            runner.restart()
        elif not other_worker_running():
            runner.thread = threading.Thread(target=runner._loop, name="scanner-worker", daemon=True)
            runner.quitting = False
            runner.start()

    def open_path(path: Path, text_edit: bool = False) -> None:
        subprocess.Popen(["open", "-t", str(path)] if text_edit else ["open", str(path)])

    from webview.menu import Menu, MenuAction

    menu = [Menu("Scanner", [
        MenuAction("Reload Dashboard", lambda: window.load_url(url)),
        MenuAction("Restart Worker", restart_worker),
        MenuAction("View Log", lambda: open_path(LOG_FILE)),
        MenuAction("Edit Settings (.env)", lambda: open_path(ENV_FILE, text_edit=True)),
        MenuAction("Open Data Folder", lambda: open_path(APP_HOME)),
    ])]

    webview.start(menu=menu)

    runner.shutdown()
    time.sleep(1.0)
    os._exit(0)  # daemon worker threads must not keep the app alive


if __name__ == "__main__":
    main()
