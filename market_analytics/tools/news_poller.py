"""Poll one news source on a fixed interval and alert on new rows.

Run one process per source so a slow or blocked source cannot delay the
others. Each process writes only to its own table and runs alert scoring
after a successful fetch.

    python3 -m market_analytics.tools.news_poller --source nse --interval 120

Sources: nse, bse, trendlyne, telegram, twitter.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from market_analytics import PROJECT_ROOT

ROOT = PROJECT_ROOT
DEFAULT_DATABASE = ROOT / "nse_stock_prices.sqlite3"
IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc

MARKET_START = 8 * 60   # 08:00 IST in minutes
MARKET_END = 17 * 60    # 17:00 IST in minutes


def _in_market_hours() -> bool:
    now = datetime.now(IST)
    if now.weekday() >= 5:
        return False
    mins = now.hour * 60 + now.minute
    return MARKET_START <= mins <= MARKET_END


def _enable_wal(db_path: Path) -> None:
    try:
        conn = sqlite3.connect(str(db_path), timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def _run_step(argv: list[str]) -> bool:
    try:
        result = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True)
        return result.returncode == 0
    except OSError:
        return False


def _fetch_and_save(source: str) -> bool:
    if source == "nse":
        return _run_step([sys.executable, "-m",
                          "market_analytics.tools.exchange_announcements",
                          "--days", "1"])
    if source == "bse":
        return _run_step([sys.executable, "-m",
                          "market_analytics.tools.exchange_announcements",
                          "--days", "1"])
    if source == "trendlyne":
        return _run_step([sys.executable, str(ROOT / "trendlyne_news.py")])
    if source == "telegram":
        return _run_step([sys.executable, str(ROOT / "telegram_news.py"),
                          "--channels-file", str(ROOT / "telegram_channels.txt"),
                          "--pages", "1"])
    if source == "twitter":
        return _run_step([sys.executable, str(ROOT / "twitter_news.py")])
    return False


NTFY_TOPIC = "partha_stock_news"


def _score_alerts(source: str) -> None:
    # In-process alert scoring + ntfy delivery + log delivery.
    # A file lock keeps two pollers from delivering the same alert twice.
    import fcntl
    lock_path = ROOT / "logs" / "scoring.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock_file = open(lock_path, "w")
    except OSError:
        lock_file = None
    if lock_file is not None:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            lock_file.close()
            print(f"[{source}] scoring skipped (another process holds the lock)", flush=True)
            return
    try:
        import importlib
        import os as _os
        mod = importlib.import_module("market_analytics.tools.news_alerts")
        _os.environ.setdefault("NTFY_TOPIC", NTFY_TOPIC)
        db = sqlite3.connect(str(DEFAULT_DATABASE), timeout=60)
        db.row_factory = sqlite3.Row
        try:
            mod.build(db, write=True, recent_days=1, high_impact_only=True)
            ntfy_report = mod.send_ntfy(db)
            log_report = mod.deliver(db)
            print(f"[{source}] alerts: ntfy={ntfy_report.get('delivered', 0)} "
                  f"log={log_report.get('delivered', 0)}", flush=True)
        finally:
            db.close()
    except Exception as error:  # noqa: BLE001 - keep daemon alive
        print(f"[{source}] alert scoring failed: {error}", flush=True)
    finally:
        if lock_file is not None:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                lock_file.close()
            except OSError:
                pass


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True,
                        choices=("nse", "bse", "trendlyne", "telegram", "twitter"))
    parser.add_argument("--interval", type=int, default=300,
                        help="Seconds between polls")
    parser.add_argument("--market-hours-only", action="store_true",
                        help="Poll only during market hours (08:00-17:00 IST)")
    parser.add_argument("--once", action="store_true",
                        help="Run a single poll and exit")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()

    source = args.source
    _enable_wal(args.database)
    print(f"[{source}] poller started, interval={args.interval}s", flush=True)

    backoff = 0
    while True:
        if args.once:
            _fetch_and_save(source)
            _score_alerts(source)
            return
        if args.market_hours_only and not _in_market_hours():
            # Slow poll outside market hours.
            _sleep(1800)
            continue

        ok = _fetch_and_save(source)
        if ok:
            backoff = 0
            _score_alerts(source)
            print(f"[{source}] poll ok {datetime.now(IST).isoformat(timespec='seconds')}",
                  flush=True)
        else:
            backoff = min(backoff + 1, 4)
            wait = 60 * (2 ** backoff)
            print(f"[{source}] poll failed; backing off {wait}s", flush=True)
            _sleep(wait)
            continue

        _sleep(args.interval)


if __name__ == "__main__":
    from pathlib import Path
    main()