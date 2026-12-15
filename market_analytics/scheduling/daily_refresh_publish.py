#!/usr/bin/env python3
"""Run the scanner and publish ranks at the scheduled time on NSE trading days."""

from __future__ import annotations

import argparse
import fcntl
from collections import deque
import os
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, time as datetime_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests


from market_analytics import PROJECT_ROOT
ROOT = PROJECT_ROOT
INDIA_TZ = ZoneInfo("Asia/Kolkata")
NSE_HOLIDAY_URL = "https://www.nseindia.in/api/holiday-master?type=trading"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.in/resources/exchange-communication-holidays",
}
EQUITY_MARKET_CLOSE = datetime_time(15, 30)
LOG_DIR = ROOT / "logs"
RUN_LOCK_PATH = LOG_DIR / "daily_refresh_publish.lock"
OUT_LOG_PATH = LOG_DIR / "daily_refresh_publish.log"
ERR_LOG_PATH = LOG_DIR / "daily_refresh_publish_error.log"
LOG_FILES = (OUT_LOG_PATH, ERR_LOG_PATH)
POLL_SECONDS = 1.0
CONTEXT_LINES = 40


def parse_holiday_date(value: str) -> date:
    value = value.strip()
    for pattern in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            pass
    raise ValueError(f"Unrecognized date in NSE holiday response: {value!r}")


def get_nse_cash_market_holidays() -> dict[date, str]:
    """Fetch the official NSE trading calendar and return Cash Market holidays."""
    session = requests.Session()
    session.headers.update(HEADERS)
    response = session.get(NSE_HOLIDAY_URL, timeout=20)
    response.raise_for_status()
    payload = response.json()
    cash_holidays = payload.get("CM") or payload.get("cm")
    if not isinstance(cash_holidays, list):
        raise ValueError("NSE holiday response did not contain the Cash Market (CM) calendar")

    holidays: dict[date, str] = {}
    for item in cash_holidays:
        if not isinstance(item, dict):
            continue
        normalized = {str(key).lower().replace("_", ""): value for key, value in item.items()}
        raw_date = next(
            (normalized[key] for key in ("tradingdate", "date", "holidaydate") if normalized.get(key)),
            None,
        )
        if not raw_date:
            continue
        holiday_date = parse_holiday_date(str(raw_date))
        description = str(
            normalized.get("description") or normalized.get("holidaydescription") or "NSE trading holiday"
        )
        holidays[holiday_date] = description
    if not holidays:
        raise ValueError("NSE returned an empty Cash Market holiday calendar")
    return holidays


def latest_completed_market_date(now: datetime, holidays: dict[date, str]) -> date:
    """Return today's date after the equity close, otherwise the prior session."""
    candidate = now.date()
    if now.timetz().replace(tzinfo=None) < EQUITY_MARKET_CLOSE:
        candidate -= timedelta(days=1)
    while candidate.weekday() >= 5 or candidate in holidays:
        candidate -= timedelta(days=1)
    return candidate


def acquire_run_guard():
    """Take the single-run lock and record this process, or return None."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(RUN_LOCK_PATH, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.seek(0)
    handle.truncate()
    handle.write(f"{os.getpid()} {datetime.now(INDIA_TZ).isoformat(timespec='seconds')}\n")
    handle.flush()
    return handle


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def running_refresh() -> str | None:
    """Return a description of the refresh that is already running, if any."""
    try:
        owner = RUN_LOCK_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        owner = ""
    if owner:
        try:
            pid = int(owner.split()[0])
        except (IndexError, ValueError):
            pid = 0
        if pid and pid != os.getpid() and _process_alive(pid):
            return owner
    # Fall back to a live process check for runs started before the lock existed.
    try:
        found = subprocess.run(
            ["pgrep", "-fl", "daily_refresh_publish.py|market_analytics.value.population_pipeline"],
            capture_output=True, text=True, check=False,
        ).stdout.splitlines()
    except OSError:
        return None
    mine = str(os.getpid())
    for line in found:
        pid_text = line.split(maxsplit=1)[0] if line.strip() else ""
        if not pid_text.isdigit() or pid_text == mine:
            continue
        if "daily_refresh_publish.py" in line or "population_pipeline" in line:
            return line.strip()
    return None


def follow_live_logs() -> int:
    """Print new log lines until the running refresh exits, then return."""
    owner = running_refresh()
    detail = f" ({owner})" if owner else ""
    print(f"A refresh is already running{detail}, so this run will not start.", flush=True)
    print(f"Live logs: {OUT_LOG_PATH}", flush=True)
    print(f"Errors:    {ERR_LOG_PATH}", flush=True)
    print("Press Ctrl-C to stop watching. The running refresh keeps going.", flush=True)
    streams: dict[Path, object] = {}
    offsets: dict[Path, int] = {}
    try:
        while running_refresh() is not None:
            for path in LOG_FILES:
                if path not in streams:
                    try:
                        stream = path.open("r", encoding="utf-8", errors="replace")
                        # Show the last lines first so the reader has context.
                        if path == OUT_LOG_PATH:
                            for line in deque(stream, maxlen=CONTEXT_LINES):
                                print(line.rstrip("\n"), flush=True)
                        stream.seek(0, os.SEEK_END)
                        streams[path] = stream
                        offsets[path] = stream.tell()
                    except OSError:
                        continue
                stream = streams[path]
                stream.seek(offsets[path])
                while True:
                    line = stream.readline()
                    if not line:
                        break
                    print(line.rstrip("\n"), flush=True)
                offsets[path] = stream.tell()
            time.sleep(POLL_SECONDS)
        for path, stream in streams.items():
            stream.seek(offsets[path])
            while True:
                line = stream.readline()
                if not line:
                    break
                print(line.rstrip("\n"), flush=True)
            offsets[path] = stream.tell()
        print("The running refresh has finished.", flush=True)
        return 0
    except KeyboardInterrupt:
        print("\nStopped watching. The running refresh continues.", flush=True)
        return 0
    finally:
        for stream in streams.values():
            stream.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-only", action="store_true",
        help="Check whether today is an NSE trading day without running the scanner.",
    )
    args = parser.parse_args()

    # Only one refresh may write to the database at a time. A second start
    # prints a message and follows the live logs instead of failing on a lock.
    # Check live processes first: a run started before the lock file existed
    # holds no lock, but it still blocks a second start.
    run_guard = None
    if not args.check_only:
        if running_refresh() is None:
            run_guard = acquire_run_guard()
        if run_guard is None:
            return follow_live_logs()

    now = datetime.now(INDIA_TZ)
    today = now.date()
    if today.weekday() >= 5:
        print(f"Skipping {today}: weekend.", flush=True)
        return 0

    try:
        holidays = get_nse_cash_market_holidays()
    except Exception as error:
        # Fail closed so the job never publishes a same-day snapshot on an
        # unverified exchange holiday.
        print(
            f"Skipping {today}: could not verify the NSE holiday calendar; "
            f"scanner and publisher were not run. {type(error).__name__}: {error}",
            flush=True,
        )
        return 2

    if not any(day.year == today.year for day in holidays):
        print(
            f"Skipping {today}: NSE has not published a Cash Market holiday list for {today.year}; "
            "update the holiday source before relying on the scheduled run.",
            flush=True,
        )
        return 2

    if today in holidays:
        print(f"Skipping {today}: NSE market holiday ({holidays[today]}).", flush=True)
        return 0
    print(f"{today} is an NSE Cash Market trading day.", flush=True)
    if args.check_only:
        print("Check only: scanner and publisher were not run.", flush=True)
        return 0

    expected_market_date = latest_completed_market_date(now, holidays)
    try:
        subprocess.run(
            [sys.executable, str(ROOT / "new_code_transcipt_load_only.py")],
            cwd=ROOT,
            check=True,
        )
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Momentum scanner failed ({error}); continuing with the Value refresh.", flush=True)

    # The scanner seeds market-cap bands from the dated AMFI reference, which
    # leaves newly listed and unsymbolled companies unclassified. Fill those in
    # before the publishers read the table so the pages do not show
    # "Unclassified" for symbols that do have a market cap.
    try:
        from market_analytics.market_cap_backfill import backfill_market_cap_categories

        backfill = backfill_market_cap_categories()
        sectors = backfill["sectors"]
        print(
            "Market-cap backfill: "
            f"{backfill['matched_by_company_name']} by company name, "
            f"{backfill['matched_by_yahoo_market_cap']} from Yahoo market cap, "
            f"{len(backfill['assumed_small_cap'])} assumed Small Cap, "
            f"{len(backfill['unresolved'])} unbanded; "
            f"{len(sectors['filled_symbols'])} sectors filled, "
            f"{sectors['blank_after']} symbols still without a sector.",
            flush=True,
        )
    except Exception as error:  # noqa: BLE001 - a classification gap must not stop the refresh
        print(f"Market-cap backfill skipped ({type(error).__name__}: {error}).", flush=True)

    with sqlite3.connect(ROOT / "nse_stock_prices.sqlite3") as connection:
        snapshot = connection.execute(
            "SELECT MAX(snapshot_date) FROM momentum_rank_history WHERE model='V2'"
        ).fetchone()[0]
        latest_price_date = connection.execute(
            "SELECT data_date FROM momentum_rank_history "
            "WHERE model='V2' AND snapshot_date=? "
            "GROUP BY data_date ORDER BY COUNT(*) DESC, data_date DESC LIMIT 1",
            (snapshot,),
        ).fetchone()[0] if snapshot else None

        latest_value_price_date = connection.execute(
            "SELECT MAX(trade_date) FROM daily_prices "
            "WHERE close IS NOT NULL AND trade_date<=?",
            (expected_market_date.isoformat(),),
        ).fetchone()[0]

    # Refresh Value even when Momentum has no rank for the latest completed
    # session. Its preview can still use the newest available close; publishing
    # remains gated on Momentum matching that completed market session.
    value_command = [
        sys.executable,
        "-u",
        "-m",
        "market_analytics.value.population_pipeline",
        "--step",
        "all",
    ]
    if latest_value_price_date:
        value_command.extend(("--as-of", latest_value_price_date))
    subprocess.run(value_command, cwd=ROOT, check=True)

    subprocess.run(
        [sys.executable, "-u", str(ROOT / "growth_ranking.py")],
        cwd=ROOT,
        check=True,
    )

    # Download FII holdings (best-effort; NSE XBRL filings may not be available).
    try:
        subprocess.run(
            [sys.executable, "-u", str(ROOT / "market_analytics" / "momentum" / "download_fii_holdings.py")],
            cwd=ROOT,
            check=False,
        )
        print("FII holdings download attempted.", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"FII holdings download failed ({error}); continuing.", flush=True)

    # Regenerate momentum signals (Buy/Sell/Hold) from the latest price data.
    try:
        subprocess.run(
            [sys.executable, "-u", str(ROOT / "market_analytics" / "momentum" / "generate_signals.py")],
            cwd=ROOT,
            check=True,
        )
        print("Momentum signals regenerated.", flush=True)
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"Momentum signals generation failed ({error}); continuing.", flush=True)

    if snapshot != expected_market_date.isoformat() or latest_price_date != expected_market_date.isoformat():
        print(
            f"Value and Growth refresh completed for price date {latest_value_price_date or 'unavailable'}. "
            f"Not publishing: latest Momentum snapshot is {snapshot or 'missing'} and "
            f"latest price date in it is {latest_price_date or 'missing'}; "
            f"expected latest completed NSE session {expected_market_date}.",
            flush=True,
        )
        return 3
    subprocess.run([str(ROOT / "scripts" / "publish_ranks.sh")], cwd=ROOT, check=True)
    print("Daily refresh and GitHub Pages publish completed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
